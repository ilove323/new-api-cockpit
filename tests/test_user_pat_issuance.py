"""Real isolated PostgreSQL + loopback New API contract; no real credentials."""

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from cryptography.fernet import Fernet
from new_api_cockpit import site_keys, key_migration

from database import MonitorTestCase
from new_api_cockpit import (
    auth,
    quota,
    quota_schedule,
    user_management as manage,
    user_pat,
)


CONNECT = psycopg.connect
SOURCE_DSN = os.environ.get("TEST_SCHEDULE_DATABASE_URL")
SOURCE_SQL = (
    Path(__file__).resolve().parents[1] / "sql/source_pat_function.sql"
).read_text()
TOKEN_COLUMNS = (
    "id,user_id,name,status,expired_time,remain_quota,used_quota,"
    'unlimited_quota,model_limits_enabled,model_limits,allow_ips,"group",'
    "cross_group_retry,auto_groups"
)


class OwnerApiHandler(BaseHTTPRequestHandler):
    """The official PAT hash/owner contract, implemented only for this fixture."""

    def log_message(self, *_args):
        pass

    def reply(self, status, data=None):
        raw = json.dumps({"success": status == 200, "data": data}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def exchange(self):
        raw = self.headers.get("Authorization", "")
        fingerprint = hashlib.sha256(raw.removeprefix("Bearer ").encode()).hexdigest()
        path = urlsplit(self.path).path
        scope = (
            "profile:read"
            if path == "/api/user/self"
            else "user:read"
            if path.startswith("/api/user/") and self.command == "GET"
            else "user:write"
            if path.startswith("/api/user/")
            else "api_key:reveal"
            if path.endswith("/key")
            else "api_key:read"
            if self.command == "GET"
            else "api_key:write"
        )
        with CONNECT(self.server.source_dsn, row_factory=dict_row) as conn:
            principal = conn.execute(
                "SELECT u.id,u.username,u.role,u.status,p.scopes,p.expires_at "
                "FROM user_access_tokens p JOIN users u ON u.id=p.user_id "
                "WHERE p.token_hash=%s AND u.deleted_at IS NULL",
                (fingerprint,),
            ).fetchone()
            with self.server.events_lock:
                self.server.events.append(
                    {
                        "method": self.command,
                        "path": path,
                        "subject": principal["id"] if principal else None,
                        "fingerprint": fingerprint,
                    }
                )
            if (
                not principal
                or principal["status"] != 1
                or 0 < principal["expires_at"] <= time.time()
            ):
                return self.reply(401)
            if scope not in json.loads(principal["scopes"]):
                return self.reply(403)
            owner = principal["id"]
            if path == "/api/user/self" and self.command == "GET":
                return self.reply(
                    200,
                    {
                        key: principal[key]
                        for key in ("id", "username", "role", "status")
                    },
                )
            body = (
                json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                if self.command in {"POST", "PUT"}
                else {}
            )
            if path.startswith("/api/user/"):
                if principal["role"] < 10:
                    return self.reply(403)
                user_match = re.fullmatch(r"/api/user/([1-9][0-9]*)", path)
                user_id = int(user_match[1]) if user_match else body.get("id")
                target = conn.execute(
                    "SELECT * FROM users WHERE id=%s AND deleted_at IS NULL",
                    (user_id,),
                ).fetchone()
                if not target:
                    return self.reply(404)
                if (
                    principal["role"] != 100
                    and principal["role"] <= target["role"]
                    and owner != user_id
                ):
                    return self.reply(403)
                if user_match and self.command == "GET":
                    return self.reply(
                        200,
                        {k: v for k, v in target.items() if k != "deleted_at"},
                    )
                if path == "/api/user/" and self.command == "PUT":
                    fields = [key for key in manage.USER_FIELDS if key in body]
                    conn.execute(
                        sql.SQL("UPDATE users SET {} WHERE id=%s").format(
                            sql.SQL(",").join(
                                sql.SQL("{}=%s").format(sql.Identifier(k))
                                for k in fields
                            )
                        ),
                        [*[body[key] for key in fields], user_id],
                    )
                    conn.commit()
                    return self.reply(200)
                if (
                    path == "/api/user/manage"
                    and self.command == "POST"
                    and body.get("action") == "add_quota"
                ):
                    units = int(body["value"])
                    delta = units if body["mode"] == "add" else -units
                    conn.execute(
                        "UPDATE users SET quota=quota+%s WHERE id=%s", (delta, user_id)
                    )
                    conn.commit()
                    return self.reply(200)
                return self.reply(404)
            token_match = re.fullmatch(r"/api/token/([1-9][0-9]*)(/key)?", path)
            if token_match:
                token_id = int(token_match[1])
            elif path == "/api/token/" and self.command == "PUT":
                token_id = body.get("id")
            else:
                token_id = None
            token = None
            if token_id is not None:
                token = conn.execute(
                    "SELECT " + TOKEN_COLUMNS + ",key FROM tokens "
                    "WHERE id=%s AND user_id=%s AND deleted_at IS NULL",
                    (token_id, owner),
                ).fetchone()
                if not token:
                    return self.reply(404)
            if token_match and token_match[2] and self.command == "POST":
                return self.reply(200, {"key": token["key"]})
            if token_match and self.command == "GET":
                return self.reply(200, {k: v for k, v in token.items() if k != "key"})
            if token_match and self.command == "DELETE":
                conn.execute(
                    "UPDATE tokens SET deleted_at=clock_timestamp() WHERE id=%s AND user_id=%s",
                    (token_id, owner),
                )
                conn.commit()
                return self.reply(200)
            if path == "/api/token/" and self.command in {"POST", "PUT"}:
                fields = [
                    key for key in manage.TOKEN_FIELDS if key != "id" and key in body
                ]
                if urlsplit(self.path).query == "status_only=true":
                    fields = ["status"]
                values = [
                    Jsonb(body[k]) if k == "auto_groups" else body[k] for k in fields
                ]
                if self.command == "POST":
                    conn.execute(
                        sql.SQL("INSERT INTO tokens ({}) VALUES ({})").format(
                            sql.SQL(",").join(
                                map(sql.Identifier, ["user_id", "key", *fields])
                            ),
                            sql.SQL(",").join(
                                sql.Placeholder() for _ in range(len(fields) + 2)
                            ),
                        ),
                        [owner, "sk_fixture_" + uuid4().hex, *values],
                    )
                else:
                    conn.execute(
                        sql.SQL(
                            "UPDATE tokens SET {} WHERE id=%s AND user_id=%s"
                        ).format(
                            sql.SQL(",").join(
                                sql.SQL("{}=%s").format(sql.Identifier(k))
                                for k in fields
                            )
                        ),
                        [*values, token_id, owner],
                    )
                conn.commit()
                return self.reply(200)
            return self.reply(404)

    do_GET = exchange
    do_POST = exchange
    do_PUT = exchange
    do_DELETE = exchange


@unittest.skipUnless(SOURCE_DSN, "Requires an isolated PostgreSQL fixture database")
class UserPatIssuanceTest(MonitorTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Own a new source database rather than altering other suites' public
        # tables. This DSN is explicitly designated as a fixture by the runner.
        with CONNECT(SOURCE_DSN, autocommit=True) as conn:
            if not conn.execute(
                "SELECT rolsuper OR rolcreatedb FROM pg_roles WHERE rolname=current_user"
            ).fetchone()[0]:
                raise unittest.SkipTest(
                    "Requires CREATEDB on the isolated test instance"
                )
            cls.source_name = "cockpit_issuance_" + uuid4().hex[:16]
            conn.execute(
                sql.SQL("CREATE DATABASE {}").format(sql.Identifier(cls.source_name))
            )
        cls.source_dsn = make_conninfo(
            **{**conninfo_to_dict(SOURCE_DSN), "dbname": cls.source_name}
        )
        try:
            with CONNECT(cls.source_dsn) as conn:
                conn.execute("""CREATE TABLE users (
                    id bigint PRIMARY KEY,username text NOT NULL,display_name text DEFAULT '',
                    "group" text DEFAULT 'a',role integer NOT NULL,status integer NOT NULL,
                    quota bigint DEFAULT 1000000,used_quota bigint DEFAULT 0,
                    remark text DEFAULT '',access_token text UNIQUE,
                    access_token_created_at bigint,deleted_at timestamptz);
                    CREATE TABLE user_access_tokens (
                    id bigserial PRIMARY KEY,user_id bigint NOT NULL,name varchar(64),
                    token_hash varchar(64) UNIQUE,token_hint varchar(8),scopes varchar(2048),
                    expires_at bigint NOT NULL,last_used_at bigint NOT NULL,
                    last_used_ip varchar(64) NOT NULL,created_at bigint NOT NULL);
                    CREATE TABLE tokens (
                    id bigserial PRIMARY KEY,user_id bigint NOT NULL,key text NOT NULL UNIQUE,
                    name text DEFAULT '',status integer DEFAULT 1,expired_time bigint DEFAULT -1,
                    created_time bigint DEFAULT 0,accessed_time bigint DEFAULT 0,
                    remain_quota bigint DEFAULT 0,used_quota bigint DEFAULT 0,
                    unlimited_quota boolean DEFAULT false,model_limits_enabled boolean DEFAULT false,
                    model_limits text DEFAULT '',allow_ips text DEFAULT '',"group" text DEFAULT '',
                    cross_group_retry boolean DEFAULT false,auto_groups jsonb DEFAULT '[]',
                    deleted_at timestamptz);
                    CREATE TABLE options (key text PRIMARY KEY,value text);""")
                conn.execute(SOURCE_SQL)
        except BaseException:
            cls.drop_source()
            raise

    @classmethod
    def drop_source(cls):
        with CONNECT(SOURCE_DSN, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                    sql.Identifier(cls.source_name)
                )
            )

    @classmethod
    def tearDownClass(cls):
        cls.drop_source()
        super().tearDownClass()

    def source(self, *, write=False):
        return CONNECT(
            self.source_dsn,
            row_factory=dict_row,
            options="-c default_transaction_read_only=" + ("off" if write else "on"),
        )

    def setUp(self):
        super().setUp()
        with self.source(write=True) as conn:
            conn.execute(
                "TRUNCATE cockpit_pat_issuances,user_access_tokens,tokens,users,options "
                "RESTART IDENTITY"
            )
            conn.execute("""INSERT INTO users(id,username,role,status,"group") VALUES
                (1,'root',100,1,'admins'),(2,'alice',1,1,'a'),
                (3,'manager',10,1,'admins'),(4,'bob',1,1,'a'),(5,'disabled',1,2,'a');
                INSERT INTO options VALUES ('GroupRatio','{"a":1,"b":1,"admins":1}'),
                    ('UserUsableGroups','{"a":"A","b":"B"}');
                INSERT INTO tokens(id,user_id,key,name,remain_quota,"group",allow_ips) VALUES
                    (10,2,'sk_fixture_alice10','first',1000000,'a','127.0.0.1'),
                    (11,2,'sk_fixture_alice11','second',2000000,'a',''),
                    (12,4,'sk_fixture_bob12','bob',3000000,'a','');
                SELECT setval(pg_get_serial_sequence('tokens','id'),12);""")
            self.admin_value = "nap_" + "A" * 43
            conn.execute(
                "INSERT INTO user_access_tokens "
                "(user_id,name,token_hash,token_hint,scopes,expires_at,last_used_at,last_used_ip,created_at) "
                "VALUES (1,'fixture admin',%s,'AAAA',%s,0,0,'',1)",
                (
                    hashlib.sha256(self.admin_value.encode()).hexdigest(),
                    json.dumps(
                        [*sorted(user_pat.PERSONAL_SCOPES), "user:read", "user:write"]
                    ),
                ),
            )
        self.instance = str(uuid4())
        self.key = Fernet.generate_key()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), OwnerApiHandler)
        self.server.daemon_threads = True
        self.server.source_dsn = self.source_dsn
        self.server.events = []
        self.server.events_lock = threading.Lock()
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    site_keys.MASTER: self.key.decode(),
                    "NEW_API_INTERNAL_URL": f"http://127.0.0.1:{self.server.server_port}",
                },
            )
        )
        with self.connect() as conn:
            key_migration.initialize(
                conn, {"COCKPIT_PAT_SOURCE_INSTANCE_ID": self.instance}
            )
        self.enterContext(patch.object(user_pat, "_source_connection", self.source))
        self.enterContext(patch.object(quota, "connect", self.source))
        self.enterContext(
            patch.object(
                auth.psycopg, "connect", lambda *_args, **_kwargs: self.source()
            )
        )
        self.actor = manage.actor("root")
        self.owner = manage.target(self.actor, 2, enabled=True)
        self.supplied = user_pat.RequestCredential(
            self.admin_value,
            auth.VerifiedPat(
                self.actor, user_pat.PERSONAL_SCOPES | {"user:read", "user:write"}
            ),
        )

    def resolve(self, owner=None, scopes=None):
        return user_pat.get_user_pat(
            owner or self.owner,
            scopes or {"api_key:read"},
            actor_id=self.actor["id"],
        )

    def stored(self, owner=2):
        with self.connect() as conn:
            return conn.execute(
                "SELECT * FROM cockpit_admin_pats WHERE source_instance_id=%s AND user_id=%s",
                (self.instance, owner),
            ).fetchone()

    def source_rows(self, query, params=()):
        with self.source() as conn:
            return conn.execute(query, params).fetchall()

    def action(self, token_id, action, changes=None):
        return manage.single_action(
            "root",
            "token",
            token_id,
            {"action": action, "changes": changes or {}},
            pat_credential=self.supplied,
        )

    def audit_count(self):
        with self.connect() as conn:
            return conn.execute(
                "SELECT count(*) AS n FROM user_management_operations WHERE action='user.pat_create'"
            ).fetchone()["n"]

    def test_real_key_crud_reveal_groups_and_status_use_ordinary_owner_pat(self):
        detail = manage.detail("root", "token", 10, pat_credential=self.supplied)
        self.assertEqual(detail["user_id"], 2)
        value = self.resolve()
        row = self.stored()
        grant = self.source_rows("SELECT * FROM user_access_tokens WHERE user_id=2")[0]
        self.assertEqual(set(json.loads(grant["scopes"])), user_pat.PERSONAL_SCOPES)
        self.assertEqual(grant["expires_at"], 0)
        self.assertEqual(
            grant["token_hash"], hashlib.sha256(value.encode()).hexdigest()
        )
        self.assertNotIn(value, row["ciphertext"])
        self.assertEqual(row["state"], "active")
        self.assertEqual(
            self.action(10, "reveal")["result"]["key"], "sk_fixture_alice10"
        )
        self.action(10, "edit", {"name": "edited"})
        self.action(10, "group", {"group": "b"})
        self.action(10, "disable")
        self.action(10, "enable")
        current = self.source_rows("SELECT * FROM tokens WHERE id=10")[0]
        self.assertEqual(
            (current["name"], current["group"], current["status"]), ("edited", "b", 1)
        )
        self.assertEqual(
            (current["remain_quota"], current["expired_time"], current["allow_ips"]),
            (1000000, -1, "127.0.0.1"),
        )
        self.action(2, "create", {"name": "created", "group": "a", "amount_yuan": "2"})
        created = self.source_rows("SELECT id FROM tokens WHERE name='created'")[0][
            "id"
        ]
        self.action(created, "delete")
        self.assertIsNotNone(
            self.source_rows("SELECT deleted_at FROM tokens WHERE id=%s", (created,))[
                0
            ]["deleted_at"]
        )
        self.assertEqual(self.audit_count(), 1)
        self.assertTrue(all(e["subject"] == 2 for e in self.server.events))
        self.assertTrue(
            all(e["fingerprint"] == grant["token_hash"] for e in self.server.events)
        )
        self.assertTrue(
            all(
                r["access_token"] is None
                for r in self.source_rows("SELECT access_token FROM users")
            )
        )
        with self.connect() as conn:
            self.assertNotIn(
                value,
                str(
                    conn.execute("SELECT * FROM user_management_operations").fetchall()
                ),
            )

    def remove_fixture_admin_pat(self):
        with self.source(write=True) as conn:
            conn.execute("DELETE FROM user_access_tokens WHERE user_id=1")

    def test_missing_manager_pat_handles_management_manual_and_scheduled_quota(self):
        self.remove_fixture_admin_pat()
        self.assertEqual(self.source_rows("SELECT id FROM user_access_tokens"), [])
        detail = manage.detail("manager", "user", 2)
        self.assertEqual(detail["username"], "alice")
        manager = manage.actor("manager")
        value = user_pat.get_user_pat(manager, {"user:write"}, actor_id=3)
        row = self.stored(owner=3)
        grant = self.source_rows("SELECT * FROM user_access_tokens")[0]
        self.assertEqual(grant["user_id"], 3)
        self.assertEqual(
            set(json.loads(grant["scopes"])), user_pat.MANAGED_ADMIN_SCOPES
        )
        self.assertEqual(grant["expires_at"], 0)
        self.assertEqual(row["credential_origin"], "issued")
        self.assertNotIn(value, row["ciphertext"])
        manage.single_action(
            "manager", "user", 2, {"action": "group", "changes": {"group": "b"}}
        )
        manual = quota.apply(
            "manager", {"user_ids": [2], "mode": "add", "amount_yuan": "1"}
        )
        self.assertEqual(manual["results"][0]["state"], "success")
        scheduled = quota_schedule.actor(user_id=3)
        self.assertEqual(scheduled["access_token"], value)
        quota._call_manage(scheduled, 2, "add", 1000000)
        target = self.source_rows('SELECT "group",quota FROM users WHERE id=2')[0]
        self.assertEqual(
            target, {"group": "b", "quota": 2000000 + int(quota.QUOTA_PER_YUAN)}
        )
        self.assertEqual(self.stored(owner=3)["generation_id"], row["generation_id"])
        self.assertEqual(len(self.source_rows("SELECT id FROM user_access_tokens")), 1)
        self.assertEqual(self.audit_count(), 1)
        self.assertTrue(all(event["subject"] == 3 for event in self.server.events))
        self.assertTrue(
            all(
                event["fingerprint"] == grant["token_hash"]
                for event in self.server.events
            )
        )

    def test_missing_admin_pat_works_when_manual_or_scheduled_quota_is_first(self):
        self.remove_fixture_admin_pat()
        manual = quota.apply(
            "root", {"user_ids": [2], "mode": "add", "amount_yuan": "1"}
        )
        self.assertEqual(manual["results"][0]["state"], "success")
        self.assertEqual(self.stored(owner=1)["created_by"], 1)
        scheduled = quota_schedule.actor(user_id=3)
        self.assertEqual(self.stored(owner=3)["created_by"], 3)
        quota._call_manage(scheduled, 2, "add", 1000000)
        self.assertEqual(self.audit_count(), 2)
        self.assertEqual(
            {
                row["user_id"]
                for row in self.source_rows("SELECT user_id FROM user_access_tokens")
            },
            {1, 3},
        )

    def test_admin_own_key_and_management_reuse_same_pat_in_both_orders(self):
        self.remove_fixture_admin_pat()
        with self.source(write=True) as conn:
            conn.execute(
                "INSERT INTO tokens(id,user_id,key,name) VALUES(20,1,'sk_fixture_root','root'),(21,3,'sk_fixture_manager','manager')"
            )
        for username, user_id, token_id, key_first in (
            ("root", 1, 20, True),
            ("manager", 3, 21, False),
        ):
            with self.subTest(user=user_id):
                first_kind, first_id = ("token", token_id) if key_first else ("user", 2)
                second_kind, second_id = (
                    ("user", 2) if key_first else ("token", token_id)
                )
                manage.detail(username, first_kind, first_id)
                before = self.stored(owner=user_id)
                manage.detail(username, second_kind, second_id)
                after = self.stored(owner=user_id)
                for field in (
                    "generation_id",
                    "ciphertext",
                    "token_hash",
                    "upstream_token_id",
                ):
                    self.assertEqual(before[field], after[field])
                self.assertEqual(set(after["scopes"]), user_pat.MANAGED_ADMIN_SCOPES)
                self.assertEqual(
                    len(
                        self.source_rows(
                            "SELECT id FROM user_access_tokens WHERE user_id=%s",
                            (user_id,),
                        )
                    ),
                    1,
                )
        self.assertEqual(self.audit_count(), 2)

    def test_concurrent_admin_key_and_management_share_one_issuance(self):
        self.remove_fixture_admin_pat()
        with ThreadPoolExecutor(max_workers=2) as pool:
            values = list(
                pool.map(
                    lambda scope: self.resolve(owner=self.actor, scopes={scope}),
                    ("api_key:read", "user:write"),
                )
            )
        self.assertEqual(len(set(values)), 1)
        self.assertEqual(len(self.source_rows("SELECT id FROM user_access_tokens")), 1)
        self.assertEqual(self.audit_count(), 1)
        self.assertEqual(
            set(self.stored(owner=1)["scopes"]), user_pat.MANAGED_ADMIN_SCOPES
        )

    def test_inbound_narrow_admin_pat_never_falls_back_to_wider_managed_pat(self):
        self.remove_fixture_admin_pat()
        managed = self.resolve(owner=self.actor, scopes={"user:write"})
        before = self.stored(owner=1)
        count = len(self.server.events)
        supplied = user_pat.RequestCredential(
            self.admin_value,
            auth.VerifiedPat(self.actor, frozenset({"profile:read", "user:read"})),
        )
        with self.assertRaisesRegex(user_pat.CredentialError, "缺少"):
            user_pat.get_user_pat(
                self.actor, {"user:write"}, actor_id=1, supplied=supplied
            )
        self.assertNotEqual(managed, supplied.value)
        self.assertEqual(self.stored(owner=1), before)
        self.assertEqual(len(self.server.events), count)

    def make_legacy_personal_admin(self, *, pending=False):
        self.remove_fixture_admin_pat()
        value = self.resolve(owner=self.actor)
        original = self.stored(owner=1)
        with self.source(write=True) as conn:
            conn.execute(
                "UPDATE user_access_tokens SET scopes=%s WHERE user_id=1",
                (json.dumps(sorted(user_pat.PERSONAL_SCOPES)),),
            )
            # Simulate the previously deployed schema, not a new grant narrowed
            # behind an existing administrative receipt. Installation backfills
            # the exact original personal profile for this historical receipt.
            conn.execute("ALTER TABLE cockpit_pat_issuances DROP COLUMN issued_scopes")
            conn.execute(SOURCE_SQL)
        with self.connect() as conn:
            conn.execute(
                "UPDATE cockpit_admin_pats SET scopes=%s,state=%s WHERE user_id=1",
                (
                    Jsonb(sorted(user_pat.PERSONAL_SCOPES)),
                    "pending" if pending else "active",
                ),
            )
        return value, original

    def test_existing_personal_admin_pat_upgrades_same_token_and_ciphertext(self):
        value, original = self.make_legacy_personal_admin()
        self.assertEqual(self.resolve(owner=self.actor, scopes={"user:write"}), value)
        current = self.stored(owner=1)
        for field in ("generation_id", "ciphertext", "token_hash", "upstream_token_id"):
            self.assertEqual(current[field], original[field])
        self.assertEqual(set(current["scopes"]), user_pat.MANAGED_ADMIN_SCOPES)
        self.assertEqual(self.audit_count(), 1)
        self.assertEqual(len(self.source_rows("SELECT id FROM user_access_tokens")), 1)

    def test_source_profile_upgrade_commit_before_local_update_recovers_same_pat(self):
        value, original = self.make_legacy_personal_admin(pending=True)
        with self.connect() as conn:
            conn.execute(
                "UPDATE cockpit_admin_pats SET audit_recorded=false WHERE user_id=1"
            )
        with patch.object(
            manage,
            "_record_pat_creation",
            side_effect=RuntimeError("fixture after upgrade"),
        ):
            with self.assertRaises(RuntimeError):
                self.resolve(owner=self.actor, scopes={"user:write"})
        self.assertEqual(set(self.stored(owner=1)["scopes"]), user_pat.PERSONAL_SCOPES)
        self.assertEqual(
            set(
                json.loads(
                    self.source_rows("SELECT scopes FROM user_access_tokens")[0][
                        "scopes"
                    ]
                )
            ),
            user_pat.MANAGED_ADMIN_SCOPES,
        )
        self.assertEqual(self.resolve(owner=self.actor, scopes={"user:write"}), value)
        self.assertEqual(
            self.stored(owner=1)["generation_id"], original["generation_id"]
        )
        self.assertEqual(self.audit_count(), 1)

    def test_admin_reduced_to_personal_profile_is_not_silently_reexpanded(self):
        self.remove_fixture_admin_pat()
        self.resolve(owner=self.actor, scopes={"user:write"})
        with self.source(write=True) as conn:
            conn.execute(
                "UPDATE user_access_tokens SET scopes=%s WHERE user_id=1",
                (json.dumps(sorted(user_pat.PERSONAL_SCOPES)),),
            )
        count = len(self.server.events)
        with self.assertRaisesRegex(user_pat.CredentialError, "不会自动补建"):
            self.resolve(owner=self.actor, scopes={"user:write"})
        self.assertEqual(self.stored(owner=1)["state"], "blocked")
        self.assertEqual(len(self.server.events), count)
        self.assertEqual(len(self.source_rows("SELECT id FROM user_access_tokens")), 1)

    def test_ordinary_owner_cannot_request_administrative_scopes(self):
        with self.assertRaisesRegex(user_pat.CredentialError, "无权获得"):
            self.resolve(scopes={"user:write"})
        self.assertIsNone(self.stored())
        self.assertEqual(
            self.source_rows("SELECT id FROM user_access_tokens WHERE user_id=2"), []
        )

    def test_registered_narrow_admin_pat_does_not_trigger_managed_expansion(self):
        with self.source(write=True) as conn:
            conn.execute(
                "UPDATE user_access_tokens SET scopes=%s WHERE user_id=1",
                (json.dumps(sorted(user_pat.PERSONAL_SCOPES)),),
            )
        user_pat.bind(1, self.admin_value)
        with self.assertRaisesRegex(user_pat.CredentialError, "缺少"):
            self.resolve(owner=self.actor, scopes={"user:write"})
        self.assertEqual(self.stored(owner=1)["credential_origin"], "registered")
        self.assertEqual(self.source_rows("SELECT * FROM cockpit_pat_issuances"), [])
        self.assertEqual(self.audit_count(), 0)

    def test_batch_group_preview_does_not_issue_then_wave_reuses_one_owner(self):
        preview = manage.preview_group(
            "root", {"token_ids": [10, 11], "target_group": "b"}
        )
        self.assertIsNone(self.stored())
        self.assertEqual(self.server.events, [])
        result = manage.apply_wave(
            "root", preview["operation_id"], pat_credential=self.supplied
        )
        self.assertTrue(result["done"])
        self.assertEqual(
            [r["state"] for r in result["results"]], ["success", "success"]
        )
        self.assertEqual(
            {
                r["group"]
                for r in self.source_rows(
                    'SELECT "group" FROM tokens WHERE id IN (10,11)'
                )
            },
            {"b"},
        )
        self.assertEqual(
            len(self.source_rows("SELECT id FROM user_access_tokens WHERE user_id=2")),
            1,
        )
        self.assertEqual(self.audit_count(), 1)
        self.assertTrue(all(e["subject"] == 2 for e in self.server.events))

    def test_concurrent_resolvers_issue_one_pat_and_one_audit(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            values = list(pool.map(lambda _: self.resolve(), range(4)))
        self.assertEqual(len(set(values)), 1)
        self.assertEqual(
            len(self.source_rows("SELECT id FROM user_access_tokens WHERE user_id=2")),
            1,
        )
        self.assertEqual(
            len(self.source_rows("SELECT * FROM cockpit_pat_issuances")), 1
        )
        self.assertEqual(self.audit_count(), 1)

    def test_source_commit_before_local_activation_recovers_same_generation(self):
        with patch.object(
            manage, "_record_pat_creation", side_effect=RuntimeError("fixture crash")
        ):
            with self.assertRaisesRegex(RuntimeError, "fixture crash"):
                self.resolve()
        pending = self.stored()
        self.assertEqual(pending["state"], "pending")
        self.assertEqual(self.server.events, [])
        value = self.resolve()
        active = self.stored()
        self.assertEqual(active["generation_id"], pending["generation_id"])
        self.assertEqual(
            hashlib.sha256(value.encode()).hexdigest(), pending["token_hash"]
        )
        self.assertEqual(
            len(self.source_rows("SELECT id FROM user_access_tokens WHERE user_id=2")),
            1,
        )
        self.assertEqual(self.audit_count(), 1)

    def test_crash_after_audit_commit_does_not_duplicate_audit(self):
        record = manage._record_pat_creation

        def record_then_crash(*args, **kwargs):
            record(*args, **kwargs)
            raise RuntimeError("fixture crash after journal")

        with patch.object(
            manage, "_record_pat_creation", side_effect=record_then_crash
        ):
            with self.assertRaises(RuntimeError):
                self.resolve()
        self.assertEqual(self.audit_count(), 1)
        self.resolve()
        self.assertEqual(self.audit_count(), 1)

    def test_other_admin_recovery_keeps_original_issuer_audit_snapshot(self):
        with patch.object(
            manage, "_record_pat_creation", side_effect=RuntimeError("fixture crash")
        ):
            with self.assertRaises(RuntimeError):
                self.resolve()
        pending = self.stored()
        with self.source(write=True) as conn:
            conn.execute("UPDATE users SET username='renamed-root' WHERE id=1")
        value = user_pat.get_user_pat(self.owner, {"api_key:read"}, actor_id=3)
        self.assertEqual(
            hashlib.sha256(value.encode()).hexdigest(), pending["token_hash"]
        )
        with self.connect() as conn:
            audit = conn.execute(
                "SELECT operator_id,operator_name FROM user_management_operations "
                "WHERE action='user.pat_create'"
            ).fetchall()
        self.assertEqual(audit, [{"operator_id": 1, "operator_name": "root"}])
        self.assertEqual(self.stored()["created_by"], 1)

    def assert_mutation_waits_for_issuance(self, mutation):
        entered = threading.Event()
        release = threading.Event()
        attempted = threading.Event()
        ensure_source = user_pat._ensure_source_pat
        lock_user = user_pat._lock_user_pat
        calls = 0
        calls_lock = threading.Lock()

        def paused_source(*args):
            entered.set()
            if not release.wait(10):
                raise RuntimeError("fixture issuance barrier timed out")
            return ensure_source(*args)

        def observed_lock(*args):
            nonlocal calls
            with calls_lock:
                calls += 1
                if calls == 2:
                    attempted.set()
            return lock_user(*args)

        with (
            patch.object(user_pat, "_ensure_source_pat", side_effect=paused_source),
            patch.object(user_pat, "_lock_user_pat", side_effect=observed_lock),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            resolver = pool.submit(self.resolve, self.actor)
            try:
                self.assertTrue(entered.wait(5), "issuer did not hold the user lock")
                mutator = pool.submit(mutation)
                self.assertTrue(
                    attempted.wait(5), "mutator did not attempt the same lock"
                )
                self.assertFalse(mutator.done(), "mutation bypassed pending issuance")
            finally:
                release.set()
            resolver.result(timeout=10)
            mutator.result(timeout=10)

    def test_explicit_bind_serializes_with_pending_issuance(self):
        self.assert_mutation_waits_for_issuance(
            lambda: user_pat.bind(1, self.admin_value)
        )
        row = self.stored(owner=1)
        self.assertEqual(
            (row["credential_origin"], row["state"]), ("registered", "active")
        )
        self.assertIsNone(row["generation_id"])
        self.assertEqual(
            self.resolve(owner=self.actor, scopes={"user:read"}), self.admin_value
        )

    def test_explicit_unbind_serializes_with_pending_issuance(self):
        self.assert_mutation_waits_for_issuance(lambda: user_pat.unbind(1))
        self.assertIsNone(self.stored(owner=1))
        self.assertEqual(
            len(
                self.source_rows("SELECT * FROM cockpit_pat_issuances WHERE user_id=1")
            ),
            1,
        )

    def test_revocation_after_commit_before_activation_never_resurrects(self):
        with patch.object(
            manage, "_record_pat_creation", side_effect=RuntimeError("fixture crash")
        ):
            with self.assertRaises(RuntimeError):
                self.resolve()
        with self.source(write=True) as conn:
            conn.execute("DELETE FROM user_access_tokens WHERE user_id=2")
        for _ in range(2):
            with self.assertRaisesRegex(user_pat.CredentialError, "不会自动补建"):
                self.resolve()
        self.assertEqual(self.stored()["state"], "blocked")
        self.assertEqual(
            self.source_rows("SELECT id FROM user_access_tokens WHERE user_id=2"), []
        )
        self.assertEqual(
            len(self.source_rows("SELECT * FROM cockpit_pat_issuances")), 1
        )
        self.assertEqual(self.server.events, [])

    def test_reduced_scope_blocks_without_replacement(self):
        self.resolve()
        count = len(self.server.events)
        with self.source(write=True) as conn:
            conn.execute(
                "UPDATE user_access_tokens SET scopes='[\"profile:read\"]' WHERE user_id=2"
            )
        with self.assertRaisesRegex(user_pat.CredentialError, "不会自动补建"):
            self.resolve(scopes={"api_key:write"})
        self.assertEqual(len(self.server.events), count)
        self.assertEqual(self.stored()["state"], "blocked")
        self.assertEqual(
            len(self.source_rows("SELECT id FROM user_access_tokens WHERE user_id=2")),
            1,
        )

    def test_wrong_key_and_swapped_owner_ciphertext_never_reach_upstream(self):
        self.resolve()
        count = len(self.server.events)
        with patch.dict(os.environ, {site_keys.MASTER: Fernet.generate_key().decode()}):
            with self.assertRaisesRegex(user_pat.CredentialError, "无法解密"):
                self.resolve()
        with self.connect() as conn:
            conn.execute("UPDATE cockpit_admin_pats SET user_id=4 WHERE user_id=2")
        bob = manage.target(self.actor, 4, enabled=True)
        with self.assertRaisesRegex(user_pat.CredentialError, "无法解密"):
            self.resolve(owner=bob)
        self.assertEqual(len(self.server.events), count)
        self.assertEqual(
            self.source_rows("SELECT id FROM user_access_tokens WHERE user_id=4"), []
        )

    def test_missing_function_keeps_pending_secret_and_never_sends_business(self):
        with self.source(write=True) as conn:
            conn.execute(
                "DROP FUNCTION statistics_ensure_user_pat_v2(bigint,bigint,uuid,uuid,text,text)"
            )
        self.addCleanup(self.install_source_function)
        with self.assertRaisesRegex(manage.ManagementError, "尚未安装"):
            manage.detail("root", "token", 10, pat_credential=self.supplied)
        pending = self.stored()
        self.assertEqual(pending["state"], "pending")
        self.assertEqual(self.server.events, [])
        self.install_source_function()
        value = self.resolve()
        self.assertEqual(
            hashlib.sha256(value.encode()).hexdigest(), pending["token_hash"]
        )

    def install_source_function(self):
        with self.source(write=True) as conn:
            conn.execute(SOURCE_SQL)

    def test_limit_keeps_same_pending_generation_and_does_not_send_business(self):
        with self.source(write=True) as conn:
            for n in range(20):
                conn.execute(
                    "INSERT INTO user_access_tokens "
                    "(user_id,name,token_hash,token_hint,scopes,expires_at,last_used_at,last_used_ip,created_at) "
                    "VALUES (2,'fixture limit',%s,'ZZZZ','[]',1,0,'',1)",
                    (hashlib.sha256(f"fixture limit {n}".encode()).hexdigest(),),
                )
        with self.assertRaisesRegex(manage.ManagementError, "20 个 PAT 上限"):
            manage.detail("root", "token", 10, pat_credential=self.supplied)
        pending = self.stored()
        self.assertEqual(pending["state"], "pending")
        self.assertEqual(self.server.events, [])
        self.assertEqual(
            len(self.source_rows("SELECT id FROM user_access_tokens WHERE user_id=2")),
            20,
        )
        with self.source(write=True) as conn:
            conn.execute(
                "DELETE FROM user_access_tokens WHERE id=(SELECT min(id) FROM user_access_tokens WHERE user_id=2)"
            )
        self.resolve()
        self.assertEqual(self.stored()["generation_id"], pending["generation_id"])
        self.assertEqual(
            len(self.source_rows("SELECT id FROM user_access_tokens WHERE user_id=2")),
            20,
        )

    def test_unauthorized_actor_and_disabled_owner_cannot_create_pending(self):
        for actor_id, owner in (
            (4, self.owner),
            (3, self.actor),
            (1, {"id": 5, "username": "disabled", "role": 1, "status": 2}),
        ):
            with self.subTest(actor=actor_id, owner=owner["id"]):
                with self.assertRaises(user_pat.CredentialError):
                    user_pat.get_user_pat(owner, {"api_key:read"}, actor_id=actor_id)
        self.assertEqual(self.server.events, [])
        with self.connect() as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) AS n FROM cockpit_admin_pats").fetchone()[
                    "n"
                ],
                0,
            )


if __name__ == "__main__":
    unittest.main()
