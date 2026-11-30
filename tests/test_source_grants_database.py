"""Source grants against a NEW, network-disabled PostgreSQL fixture only.

TEST_SOURCE_GRANTS_DATABASE_URL must name cockpit_grants_fixture_<suffix>,
owned by fixture_admin. Never use a site database: this suite owns public
tables and fixture roles, and rejects other databases before any writes.
"""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from new_api_cockpit import auth, pat_permissions


DSN = os.environ.get("TEST_SOURCE_GRANTS_DATABASE_URL")
CONNECT = psycopg.connect
ROOT = Path(__file__).resolve().parents[1]
USER = {"id": 1, "username": "fixture-admin", "role": 100, "status": 1}
PAT = "nap_synthetic_source_grants_fixture"
PERSONAL_SCOPES = [
    "account_security:read",
    "account_security:write",
    "api_key:read",
    "api_key:reveal",
    "api_key:write",
    "profile:read",
    "profile:write",
    "usage:read",
    "wallet:read",
    "wallet:write",
]
ADMIN_SCOPES = sorted([*PERSONAL_SCOPES, "user:read", "user:write"])


@unittest.skipUnless(DSN, "Requires a new, isolated source-grants PostgreSQL fixture")
class SourceGrantsDatabaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with CONNECT(DSN) as conn:
            database, user, listeners = conn.execute(
                "SELECT current_database(), current_user, current_setting('listen_addresses')"
            ).fetchone()
            if (
                not database.startswith("cockpit_grants_fixture_")
                or user != "fixture_admin"
                or listeners != ""
            ):
                raise RuntimeError("Refusing a non-fixture or network-enabled database")
            if conn.execute(
                "SELECT EXISTS(SELECT 1 FROM pg_tables WHERE schemaname='public')"
            ).fetchone()[0]:
                raise RuntimeError("Fixture must not contain existing public tables")
            conn.execute("CREATE ROLE newapi_owner NOLOGIN")
            conn.execute("CREATE ROLE cockpit_reader NOLOGIN")
            conn.execute("CREATE ROLE fixture_anon NOLOGIN")
            conn.execute("GRANT USAGE, CREATE ON SCHEMA public TO newapi_owner")
            conn.execute("SET ROLE newapi_owner")
            conn.execute("""CREATE TABLE public.users(
                id bigint PRIMARY KEY, role integer, status integer,
                deleted_at timestamptz, access_token text UNIQUE,
                access_token_created_at bigint);
                CREATE TABLE public.tokens(id bigint);
                CREATE TABLE public.logs(id bigint);
                CREATE TABLE public.options(id bigint);
                CREATE TABLE public.channels(id bigint);
                CREATE TABLE public.abilities(
                    "group" text, model text, enabled boolean, channel_id bigint,
                    priority bigint, weight bigint, unrelated text);
                CREATE TABLE public.user_access_tokens(
                    id bigserial PRIMARY KEY, user_id bigint NOT NULL,
                    name varchar(64), token_hash varchar(64) UNIQUE NOT NULL,
                    token_hint varchar(8), scopes varchar(2048),
                    expires_at bigint, last_used_at bigint, last_used_ip varchar(64),
                    created_at bigint, unrelated text);
                INSERT INTO public.users(id,role,status)
                    VALUES(1,100,1),(2,1,1),(3,10,1),(4,10,1),(5,1,2),(6,1,NULL);
                INSERT INTO public.users(id,role,status,deleted_at) VALUES(7,1,1,now());""")
            conn.execute((ROOT / "sql/source_pat_function.sql").read_text())
            cls.grants = "\n".join(
                line
                for line in (ROOT / "deploy/full-stack/source-grants.sql")
                .read_text()
                .splitlines()
                if not line.startswith("\\set ")
            )
            conn.execute(cls.grants)
            conn.execute(
                """INSERT INTO public.user_access_tokens
                (token_hash,user_id,scopes,expires_at,unrelated)
                VALUES(%s,1,%s,-1,'not-readable')""",
                (
                    hashlib.sha256(PAT.encode()).hexdigest(),
                    json.dumps(["profile:read", "log:read"]),
                ),
            )

    @classmethod
    def tearDownClass(cls):
        with CONNECT(DSN) as conn:
            conn.execute(
                "DROP FUNCTION public.statistics_ensure_user_pat(bigint,bigint,text)"
            )
            conn.execute(
                "DROP FUNCTION public.statistics_ensure_user_pat_v2(bigint,bigint,uuid,uuid,text,text)"
            )
            conn.execute("DROP TABLE public.cockpit_pat_issuances")
            conn.execute("""DROP TABLE public.user_access_tokens, public.abilities,
                public.users, public.tokens, public.logs, public.options, public.channels""")
            conn.execute("DROP OWNED BY cockpit_reader, newapi_owner, fixture_anon")
            conn.execute("DROP ROLE cockpit_reader, newapi_owner, fixture_anon")

    def setUp(self):
        # Every row is fictitious and this suite owns the isolated cluster.
        with CONNECT(DSN) as conn:
            conn.execute("DELETE FROM public.cockpit_pat_issuances")
            conn.execute(
                "DELETE FROM public.user_access_tokens WHERE token_hash<>%s",
                (hashlib.sha256(PAT.encode()).hexdigest(),),
            )
            conn.execute("UPDATE public.users SET access_token=NULL,role=1 WHERE id=2")
            conn.execute("UPDATE public.users SET role=10 WHERE id IN (3,4)")

    def reader(self, **kwargs):
        options = kwargs.pop("options", "") + " -c role=cockpit_reader"
        return CONNECT(DSN, options=options, **kwargs)

    def test_reader_can_select_only_the_declared_pat_and_ability_columns(self):
        with self.reader(row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT token_hash,user_id,scopes,expires_at FROM user_access_tokens"
            ).fetchone()
            self.assertEqual(row["user_id"], 1)
            conn.execute(
                'SELECT "group",model,enabled,channel_id,priority,weight FROM abilities'
            )
            for table in ("users", "tokens", "logs", "options", "channels"):
                conn.execute("SELECT * FROM " + table)
        for query in (
            "SELECT * FROM user_access_tokens",
            "SELECT unrelated FROM user_access_tokens",
            "SELECT unrelated FROM abilities",
            "SELECT * FROM cockpit_pat_issuances",
            "DELETE FROM cockpit_pat_issuances",
            "INSERT INTO cockpit_pat_issuances(source_instance_id) VALUES(NULL)",
            "UPDATE user_access_tokens SET scopes='[\"*\"]'",
            "INSERT INTO user_access_tokens(token_hash) VALUES('synthetic')",
            "DELETE FROM user_access_tokens",
            "UPDATE users SET role=100",
            "UPDATE tokens SET id=2",
        ):
            with self.subTest(query=query), self.reader() as conn:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(query)

    def test_auth_uses_real_reader_grants_and_rejects_expiry_owner_and_revocation(self):
        def fixture_connect(*args, **kwargs):
            self.assertFalse(args)
            return self.reader(**kwargs)

        with (
            patch.object(auth.account, "read", return_value=USER),
            patch.object(auth.psycopg, "connect", side_effect=fixture_connect),
        ):
            actor = auth.verify_pat(PAT)
            self.assertEqual(actor.scopes, {"profile:read", "log:read"})
            pat_permissions.require_access(actor, "usage", "GET")
            with self.assertRaises(auth.LoginForbidden):
                pat_permissions.require_access(actor, "management_action", "POST")
            for expires_at, owner_id in ((int(time.time()) - 60, 1), (-1, 2)):
                with CONNECT(DSN) as conn:
                    conn.execute(
                        "UPDATE user_access_tokens SET expires_at=%s,user_id=%s",
                        (expires_at, owner_id),
                    )
                try:
                    with self.assertRaises(auth.LoginRequired):
                        auth.verify_pat(PAT)
                finally:
                    with CONNECT(DSN) as conn:
                        conn.execute(
                            "UPDATE user_access_tokens SET expires_at=-1,user_id=1"
                        )
        with (
            patch.object(
                auth.account,
                "read",
                side_effect=auth.account.AccountError("fixture-revoked", 401),
            ),
            patch.object(auth.psycopg, "connect") as connect,
        ):
            with self.assertRaises(auth.LoginRequired):
                auth.verify_pat(PAT)
            connect.assert_not_called()

    def test_grants_are_idempotent_and_allow_an_old_schema_without_scoped_pats(self):
        with CONNECT(DSN) as conn:
            conn.execute("SET ROLE newapi_owner")
            conn.execute(self.grants)
            conn.execute("ALTER TABLE user_access_tokens RENAME TO fixture_scoped_pats")
            conn.execute(self.grants)
            self.assertIsNone(
                conn.execute(
                    "SELECT to_regclass('public.user_access_tokens')"
                ).fetchone()[0]
            )
            # Do not leave the temporary old-schema case visible to another test.
            conn.rollback()

    def test_function_is_not_public_and_cannot_grant_scoped_token_write_access(self):
        with self.reader() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT statistics_ensure_user_pat(1,2,%s)", ("F" * 32,)
                ).fetchone()[0],
                "F" * 32,
            )
        with self.reader() as conn:
            with self.assertRaises(psycopg.errors.RaiseException):
                conn.execute("SELECT statistics_ensure_user_pat(2,1,%s)", ("G" * 32,))
        with CONNECT(DSN) as conn:
            permitted = conn.execute(
                """SELECT has_function_privilege('fixture_anon',
                    'public.statistics_ensure_user_pat(bigint,bigint,text)','EXECUTE')"""
            ).fetchone()[0]
            self.assertFalse(permitted)

    def issue(
        self,
        *,
        source=None,
        generation=None,
        token_hash=None,
        hint="X123",
        actor=1,
        target=2,
    ):
        values = (
            actor,
            target,
            source or uuid4(),
            generation or uuid4(),
            token_hash
            or hashlib.sha256(b"nap_source_fixture" + uuid4().bytes).hexdigest(),
            hint,
        )
        with self.reader(row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT * FROM public.statistics_ensure_user_pat_v2(%s,%s,%s,%s,%s,%s)",
                values,
            ).fetchone()
        return values, row

    def test_v2_issues_only_permanent_full_personal_scopes_without_legacy_write(self):
        values, row = self.issue()
        self.assertEqual(row["issuance_state"], "created")
        with CONNECT(DSN, row_factory=dict_row) as conn:
            grant = conn.execute(
                "SELECT * FROM user_access_tokens WHERE id=%s",
                (row["upstream_token_id"],),
            ).fetchone()
            receipt = conn.execute("SELECT * FROM cockpit_pat_issuances").fetchone()
            legacy = conn.execute(
                "SELECT access_token FROM users WHERE id=2"
            ).fetchone()["access_token"]
        self.assertIsNone(legacy)
        self.assertEqual(grant["user_id"], 2)
        self.assertEqual(grant["token_hash"], values[4])
        self.assertEqual(grant["token_hint"], values[5])
        self.assertEqual(json.loads(grant["scopes"]), PERSONAL_SCOPES)
        self.assertEqual(
            (grant["expires_at"], grant["last_used_at"], grant["last_used_ip"]),
            (0, 0, ""),
        )
        self.assertGreater(grant["created_at"], 0)
        self.assertEqual(receipt["user_id"], 2)
        self.assertEqual(receipt["upstream_token_id"], grant["id"])
        self.assertEqual(receipt["generation_id"], values[3])
        self.assertEqual(receipt["issued_scopes"], PERSONAL_SCOPES)
        with self.reader() as conn:
            again = conn.execute(
                "SELECT * FROM statistics_ensure_user_pat_v2(%s,%s,%s,%s,%s,%s)", values
            ).fetchone()
        self.assertEqual(again, (grant["id"], "existing"))

    def read_issued(self, upstream_id):
        with CONNECT(DSN, row_factory=dict_row) as conn:
            grant = conn.execute(
                "SELECT * FROM user_access_tokens WHERE id=%s", (upstream_id,)
            ).fetchone()
            receipt = conn.execute(
                "SELECT * FROM cockpit_pat_issuances WHERE upstream_token_id=%s",
                (upstream_id,),
            ).fetchone()
        return grant, receipt

    def call_issued(self, values):
        with self.reader() as conn:
            return conn.execute(
                "SELECT * FROM statistics_ensure_user_pat_v2(%s,%s,%s,%s,%s,%s)",
                values,
            ).fetchone()

    def seed_old_personal_profile(self, upstream_id):
        with CONNECT(DSN) as conn:
            conn.execute(
                "UPDATE user_access_tokens SET scopes=%s WHERE id=%s",
                (json.dumps(PERSONAL_SCOPES), upstream_id),
            )
            conn.execute(
                "UPDATE cockpit_pat_issuances SET issued_scopes=%s::jsonb "
                "WHERE upstream_token_id=%s",
                (json.dumps(PERSONAL_SCOPES), upstream_id),
            )

    def test_v2_administrative_owners_get_one_complete_cockpit_profile(self):
        # Both ordinary administrators and root use the same function/store.
        for actor, target in ((3, 3), (1, 4), (1, 1)):
            with self.subTest(actor=actor, target=target):
                values, row = self.issue(actor=actor, target=target)
                upstream_id = row["upstream_token_id"]
                grant, receipt = self.read_issued(upstream_id)
                self.assertEqual(json.loads(grant["scopes"]), ADMIN_SCOPES)
                self.assertEqual(receipt["issued_scopes"], ADMIN_SCOPES)
                self.assertEqual(grant["user_id"], target)
                self.assertEqual(grant["expires_at"], 0)
                self.assertEqual(grant["token_hash"], values[4])
                self.assertEqual(self.call_issued(values), (upstream_id, "existing"))
                self.assertFalse(
                    {"billing:write", "option:write", "channel:read"}
                    & set(json.loads(grant["scopes"]))
                )

    def test_v2_legacy_admin_profile_upgrades_same_token_once(self):
        values, row = self.issue(actor=3, target=3)
        upstream_id = row["upstream_token_id"]
        self.seed_old_personal_profile(upstream_id)
        before_grant, before_receipt = self.read_issued(upstream_id)
        self.assertEqual(self.call_issued(values), (upstream_id, "existing"))
        grant, receipt = self.read_issued(upstream_id)
        self.assertEqual(json.loads(grant.pop("scopes")), ADMIN_SCOPES)
        self.assertEqual(receipt.pop("issued_scopes"), ADMIN_SCOPES)
        before_grant.pop("scopes")
        before_receipt.pop("issued_scopes")
        self.assertEqual(grant, before_grant)
        self.assertEqual(receipt, before_receipt)
        self.assertEqual(self.call_issued(values), (upstream_id, "existing"))
        # Removing both admin scopes after upgrade must not look like old data.
        with CONNECT(DSN) as conn:
            conn.execute(
                "UPDATE user_access_tokens SET scopes=%s WHERE id=%s",
                (json.dumps(PERSONAL_SCOPES), upstream_id),
            )
        self.assertEqual(self.call_issued(values), (upstream_id, "changed"))
        grant, receipt = self.read_issued(upstream_id)
        self.assertEqual(json.loads(grant["scopes"]), PERSONAL_SCOPES)
        self.assertEqual(receipt["issued_scopes"], ADMIN_SCOPES)

    def test_v2_upgrade_migration_backfills_old_receipts_without_replacing_token(self):
        values, row = self.issue(actor=3, target=3)
        upstream_id = row["upstream_token_id"]
        with CONNECT(DSN) as conn:
            conn.execute("SET ROLE newapi_owner")
            conn.execute(
                "UPDATE user_access_tokens SET scopes=%s WHERE id=%s",
                (json.dumps(PERSONAL_SCOPES), upstream_id),
            )
            # Simulate the exact deployed source receipt schema before this fix.
            conn.execute("ALTER TABLE cockpit_pat_issuances DROP COLUMN issued_scopes")
            conn.execute((ROOT / "sql/source_pat_function.sql").read_text())
            conn.execute(self.grants)
        grant, receipt = self.read_issued(upstream_id)
        self.assertEqual(receipt["issued_scopes"], PERSONAL_SCOPES)
        self.assertEqual(self.call_issued(values), (upstream_id, "existing"))
        upgraded_grant, upgraded_receipt = self.read_issued(upstream_id)
        self.assertEqual(upgraded_grant["token_hash"], grant["token_hash"])
        self.assertEqual(upgraded_receipt["generation_id"], receipt["generation_id"])
        self.assertEqual(upgraded_receipt["issued_scopes"], ADMIN_SCOPES)

    def test_v2_legacy_admin_upgrade_is_atomic_and_never_revives_deleted_pat(self):
        values, row = self.issue(actor=3, target=3)
        upstream_id = row["upstream_token_id"]
        self.seed_old_personal_profile(upstream_id)
        with self.reader() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT * FROM statistics_ensure_user_pat_v2(%s,%s,%s,%s,%s,%s)",
                    values,
                ).fetchone(),
                (upstream_id, "existing"),
            )
            conn.rollback()
        grant, receipt = self.read_issued(upstream_id)
        self.assertEqual(json.loads(grant["scopes"]), PERSONAL_SCOPES)
        self.assertEqual(receipt["issued_scopes"], PERSONAL_SCOPES)
        with CONNECT(DSN) as conn:
            conn.execute("DELETE FROM user_access_tokens WHERE id=%s", (upstream_id,))
        self.assertEqual(self.call_issued(values), (upstream_id, "revoked"))
        grant, receipt = self.read_issued(upstream_id)
        self.assertIsNone(grant)
        self.assertEqual(receipt["issued_scopes"], PERSONAL_SCOPES)

    def test_v2_legacy_admin_upgrade_never_repairs_a_previously_narrowed_pat(self):
        values, row = self.issue(actor=3, target=3)
        upstream_id = row["upstream_token_id"]
        self.seed_old_personal_profile(upstream_id)
        narrowed = [scope for scope in PERSONAL_SCOPES if scope != "api_key:reveal"]
        with CONNECT(DSN) as conn:
            conn.execute(
                "UPDATE user_access_tokens SET scopes=%s WHERE id=%s",
                (json.dumps(narrowed), upstream_id),
            )
        before = self.read_issued(upstream_id)
        self.assertEqual(self.call_issued(values), (upstream_id, "changed"))
        self.assertEqual(self.read_issued(upstream_id), before)

    def test_v2_owner_promotion_adds_only_user_scopes_demotion_does_not_rewrite(self):
        values, row = self.issue(actor=1, target=2)
        upstream_id = row["upstream_token_id"]
        with CONNECT(DSN) as conn:
            conn.execute("UPDATE users SET role=10 WHERE id=2")
        self.assertEqual(self.call_issued(values), (upstream_id, "existing"))
        grant, receipt = self.read_issued(upstream_id)
        self.assertEqual(json.loads(grant["scopes"]), ADMIN_SCOPES)
        self.assertEqual(receipt["issued_scopes"], ADMIN_SCOPES)
        with CONNECT(DSN) as conn:
            conn.execute("UPDATE users SET role=1 WHERE id=2")
        self.assertEqual(self.call_issued(values), (upstream_id, "changed"))
        self.assertEqual(self.read_issued(upstream_id), (grant, receipt))

    def test_v2_revocation_and_changed_metadata_never_reissue(self):
        values, row = self.issue()
        with self.reader() as conn:
            changed = conn.execute(
                "SELECT * FROM statistics_ensure_user_pat_v2(%s,%s,%s,%s,%s,%s)",
                (*values[:3], uuid4(), values[4], values[5]),
            ).fetchone()
        self.assertEqual(changed, (row["upstream_token_id"], "changed"))
        with CONNECT(DSN) as conn:
            conn.execute(
                "UPDATE user_access_tokens SET scopes='[\"profile:read\"]' WHERE id=%s",
                (row["upstream_token_id"],),
            )
        with self.reader() as conn:
            changed = conn.execute(
                "SELECT * FROM statistics_ensure_user_pat_v2(%s,%s,%s,%s,%s,%s)", values
            ).fetchone()
        self.assertEqual(changed, (row["upstream_token_id"], "changed"))
        with CONNECT(DSN) as conn:
            conn.execute(
                "DELETE FROM user_access_tokens WHERE id=%s",
                (row["upstream_token_id"],),
            )
        with self.reader() as conn:
            revoked = conn.execute(
                "SELECT * FROM statistics_ensure_user_pat_v2(%s,%s,%s,%s,%s,%s)", values
            ).fetchone()
        self.assertEqual(revoked, (row["upstream_token_id"], "revoked"))
        with CONNECT(DSN) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM user_access_tokens WHERE user_id=2"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM cockpit_pat_issuances").fetchone()[
                    0
                ],
                1,
            )

    def test_v2_requires_authorized_actor_target_metadata_and_private_execution(self):
        for actor, target in ((2, 1), (3, 4), (1, 5), (1, 6), (1, 7), (99, 2), (1, 99)):
            with (
                self.subTest(actor=actor, target=target),
                self.assertRaises(psycopg.errors.RaiseException),
            ):
                self.issue(actor=actor, target=target)
        for changes in ({"token_hash": "NOT-A-HASH"}, {"hint": "longer"}):
            with (
                self.subTest(changes=changes),
                self.assertRaises(psycopg.errors.RaiseException),
            ):
                self.issue(**changes)
        # Ordinary administrators may manage lower-role users and their own PAT.
        self.assertEqual(self.issue(actor=3, target=2)[1]["issuance_state"], "created")
        self.assertEqual(self.issue(actor=3, target=3)[1]["issuance_state"], "created")
        with CONNECT(DSN) as conn:
            self.assertFalse(
                conn.execute(
                    "SELECT has_function_privilege('fixture_anon','public.statistics_ensure_user_pat_v2(bigint,bigint,uuid,uuid,text,text)','EXECUTE')"
                ).fetchone()[0]
            )
            self.assertFalse(
                conn.execute(
                    "SELECT has_table_privilege('cockpit_reader','public.cockpit_pat_issuances','SELECT,INSERT,UPDATE,DELETE')"
                ).fetchone()[0]
            )

    def test_v2_counts_expired_rows_and_is_transactional(self):
        with CONNECT(DSN) as conn:
            conn.execute(
                "INSERT INTO user_access_tokens(user_id,token_hash,expires_at) SELECT 2,md5(i::text)||md5((i+100)::text),1 FROM generate_series(1,20) AS i"
            )
        with self.assertRaisesRegex(psycopg.errors.RaiseException, "PAT limit reached"):
            self.issue()
        with CONNECT(DSN) as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) FROM cockpit_pat_issuances").fetchone()[
                    0
                ],
                0,
            )
            conn.execute("DELETE FROM user_access_tokens WHERE user_id=2")
        values = (
            1,
            2,
            uuid4(),
            uuid4(),
            hashlib.sha256(b"fixture-rollback").hexdigest(),
            "Y123",
        )
        with self.reader() as conn:
            conn.execute(
                "SELECT * FROM statistics_ensure_user_pat_v2(%s,%s,%s,%s,%s,%s)", values
            )
            conn.rollback()
        with CONNECT(DSN) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM user_access_tokens WHERE user_id=2"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM cockpit_pat_issuances").fetchone()[
                    0
                ],
                0,
            )
        with self.reader() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT * FROM statistics_ensure_user_pat_v2(%s,%s,%s,%s,%s,%s)",
                    values,
                ).fetchone()[1],
                "created",
            )

    def test_v2_parallel_same_generation_creates_one_grant(self):
        source, generation = uuid4(), uuid4()
        token_hash = hashlib.sha256(b"fixture-concurrent").hexdigest()

        def call(_index):
            return self.issue(
                source=source, generation=generation, token_hash=token_hash
            )[1]

        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(call, range(4)))
        self.assertEqual(
            sorted(row["issuance_state"] for row in rows),
            ["created", "existing", "existing", "existing"],
        )
        self.assertEqual(len({row["upstream_token_id"] for row in rows}), 1)
        with CONNECT(DSN) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM user_access_tokens WHERE user_id=2"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM cockpit_pat_issuances").fetchone()[
                    0
                ],
                1,
            )

    def test_v2_installation_can_be_repeated_without_losing_receipts(self):
        values, row = self.issue()
        admin_values, admin_row = self.issue(actor=3, target=3)
        with CONNECT(DSN) as conn:
            conn.execute("SET ROLE newapi_owner")
            conn.execute((ROOT / "sql/source_pat_function.sql").read_text())
            conn.execute(self.grants)
        with self.reader() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT * FROM statistics_ensure_user_pat_v2(%s,%s,%s,%s,%s,%s)",
                    values,
                ).fetchone(),
                (row["upstream_token_id"], "existing"),
            )
        admin_id = admin_row["upstream_token_id"]
        self.assertEqual(self.call_issued(admin_values), (admin_id, "existing"))
        grant, receipt = self.read_issued(admin_id)
        self.assertEqual(json.loads(grant["scopes"]), ADMIN_SCOPES)
        self.assertEqual(receipt["issued_scopes"], ADMIN_SCOPES)


if __name__ == "__main__":
    unittest.main()
