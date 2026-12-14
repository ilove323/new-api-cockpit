"""Use fictitious credentials; only the monitoring storage can use real SQL."""

from contextlib import redirect_stderr
from io import StringIO
import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from cryptography.fernet import Fernet
from new_api_cockpit import site_keys, key_migration
from database import MonitorTestCase

from new_api_cockpit import (
    admin_pat,
    auth,
    quota,
    quota_schedule,
    user_management,
    user_pat,
)


PAT = "nap_" + "X" * 43
OWNER_PAT = "nap_" + "O" * 43
ADMIN = {"id": 18, "username": "fixture-admin", "role": 10, "status": 1}


def identity(scopes=None, **changes):
    return auth.VerifiedPat(
        {**ADMIN, **changes},
        frozenset(
            {"profile:read", "user:read", "user:write"} if scopes is None else scopes
        ),
    )


class AdminPatTest(unittest.TestCase):
    def test_cli_never_echoes_a_pat_pasted_as_command_argument(self):
        for args in (["bind", "18", PAT], ["bind", PAT]):
            with (
                self.subTest(count=len(args)),
                patch.object(sys, "argv", ["admin_pat", *args]),
                redirect_stderr(StringIO()) as stderr,
                self.assertRaises(SystemExit),
            ):
                admin_pat.main()
            self.assertNotIn(PAT, stderr.getvalue())

    def test_scoped_request_never_elevates_via_registration(self):
        supplied = user_pat.RequestCredential(PAT, identity({"user:read"}))
        self.assertNotIn(PAT, repr(supplied))
        with patch.object(user_pat.balance, "connect") as connect:
            self.assertEqual(
                user_pat.get_user_pat(
                    ADMIN, {"user:read"}, actor_id=ADMIN["id"], supplied=supplied
                ),
                PAT,
            )
            with self.assertRaisesRegex(user_pat.CredentialError, "缺少"):
                user_pat.get_user_pat(
                    ADMIN, {"user:write"}, actor_id=ADMIN["id"], supplied=supplied
                )
            with self.assertRaisesRegex(user_pat.CredentialError, "执行用户"):
                user_pat.get_user_pat(
                    {**ADMIN, "id": 19}, {"user:read"}, actor_id=19, supplied=supplied
                )
            connect.assert_not_called()

    def test_wrong_scope_or_subject_never_reaches_provider(self):
        supplied = user_pat.RequestCredential(PAT, identity())
        with patch.object(user_pat, "get_user_pat") as resolve:
            with self.assertRaises(user_management.Forbidden):
                user_management.call_api(
                    ADMIN,
                    ADMIN["id"],
                    "/api/token/3",
                    pat_credential=supplied,
                    required_scope="user:read",
                )
            with self.assertRaises(user_management.Forbidden):
                user_management.call_api(
                    ADMIN,
                    19,
                    "/api/user/19",
                    pat_credential=supplied,
                    required_scope="user:read",
                )
            resolve.assert_not_called()

    def test_user_management_and_own_key_share_same_actor_and_pat(self):
        supplied = user_pat.RequestCredential(
            PAT, identity({"user:read", "api_key:read"})
        )
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = (
            b'{"success":true,"data":{"id":19}}'
        )
        with (
            patch.object(
                user_management.urllib.request, "build_opener", return_value=opener
            ),
            patch.object(user_management, "owner_pat") as legacy,
        ):
            result = user_management.call_api(
                ADMIN,
                ADMIN["id"],
                "/api/user/19",
                pat_credential=supplied,
                required_scope="user:read",
            )
            result_key = user_management.call_api(
                ADMIN,
                ADMIN["id"],
                "/api/token/42",
                pat_credential=supplied,
                required_scope="api_key:read",
            )
        self.assertEqual(result, {"id": 19})
        self.assertEqual(result_key, result)
        self.assertEqual(
            [c.args[0].selector for c in opener.open.call_args_list],
            ["/api/user/19", "/api/token/42"],
        )
        for call in opener.open.call_args_list:
            req = call.args[0]
            self.assertEqual(req.get_header("Authorization"), "Bearer " + PAT)
            self.assertEqual(req.get_header("New-api-user"), str(ADMIN["id"]))
        legacy.assert_not_called()

    def test_cross_user_key_uses_owner_pat_not_requesting_admin_pat(self):
        owner = {**ADMIN, "id": 19, "role": 1}
        supplied = user_pat.RequestCredential(PAT, identity())
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = (
            b'{"success":true,"data":null}'
        )
        with (
            patch.object(user_pat, "configured", return_value=False),
            patch.object(user_pat, "get_user_pat", return_value=OWNER_PAT) as resolve,
            patch.object(user_management, "owner_pat") as legacy,
            patch.object(user_management, "target", return_value=owner),
            patch.object(user_management, "token_owner", return_value=(owner, 42)),
            patch.object(
                user_management.urllib.request, "build_opener", return_value=opener
            ),
        ):
            user_management._perform(
                ADMIN, "token", 42, "delete", {}, pat_credential=supplied
            )
            resolve.assert_called_once_with(
                owner, {"api_key:write"}, actor_id=ADMIN["id"], supplied=None
            )
            legacy.assert_not_called()
        req = opener.open.call_args.args[0]
        self.assertEqual(req.get_method(), "DELETE")
        self.assertEqual(req.selector, "/api/token/42")
        self.assertEqual(req.get_header("Authorization"), "Bearer " + OWNER_PAT)
        self.assertNotEqual(req.get_header("Authorization"), "Bearer " + PAT)
        self.assertEqual(req.get_header("New-api-user"), str(owner["id"]))

    def test_cross_user_resolution_authorizes_actor_then_resolves_owner(self):
        owner = {**ADMIN, "id": 19, "role": 1}
        source, cipher = str(uuid4()), object()
        with (
            patch.object(user_pat, "_settings", return_value=(source, cipher)),
            patch.object(user_pat, "_authorize_actor") as authorize,
            patch.object(user_pat, "_resolve_stored", return_value=OWNER_PAT) as stored,
        ):
            self.assertEqual(
                user_pat.get_user_pat(owner, {"api_key:write"}, actor_id=ADMIN["id"]),
                OWNER_PAT,
            )
        authorize.assert_called_once_with(owner, ADMIN["id"])
        stored.assert_called_once_with(
            owner, {"api_key:write"}, ADMIN["id"], source, cipher
        )

    def test_unauthorized_cross_user_actor_cannot_resolve_or_issue_owner_pat(self):
        owner = {**ADMIN, "id": 19, "role": 1}
        with (
            patch.object(user_pat, "_settings", return_value=(str(uuid4()), object())),
            patch.object(
                user_pat,
                "_authorize_actor",
                side_effect=user_pat.CredentialError("无权管理目标用户。"),
            ) as authorize,
            patch.object(user_pat, "_resolve_stored") as stored,
        ):
            with self.assertRaisesRegex(user_pat.CredentialError, "无权"):
                user_pat.get_user_pat(owner, {"api_key:write"}, actor_id=20)
        authorize.assert_called_once_with(owner, 20)
        stored.assert_not_called()

    def test_subject_identity_verification_does_not_require_an_admin_role(self):
        account = {**ADMIN, "id": 19, "role": 1}
        with (
            patch.object(auth, "_upstream_user", return_value=account),
            patch.object(auth.psycopg, "connect") as connect,
        ):
            connect.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = {
                "scopes": '["profile:read","api_key:read"]'
            }
            with self.assertRaises(auth.LoginForbidden):
                auth.verify_pat(PAT)
            self.assertEqual(auth.verify_pat(PAT, allow_user=True)["id"], 19)

    def test_scheduled_and_manual_quota_resolve_executing_admin(self):
        conn = MagicMock()
        conn.__enter__.return_value = conn
        conn.execute.return_value.fetchone.return_value = ADMIN
        with (
            patch.object(user_pat, "configured", return_value=True),
            patch.object(quota, "connect", return_value=conn),
            patch.object(user_pat, "get_user_pat", return_value=PAT) as resolve,
        ):
            self.assertEqual(
                quota_schedule.actor(user_id=ADMIN["id"])["access_token"], PAT
            )
            self.assertEqual(
                quota._operator(conn, ADMIN["username"])["access_token"], PAT
            )
            self.assertEqual(resolve.call_count, 2)
            for call in resolve.call_args_list:
                self.assertEqual(call.args, (ADMIN, {"user:write"}))
                self.assertEqual(call.kwargs["actor_id"], ADMIN["id"])
            for call in conn.execute.call_args_list:
                self.assertNotIn("access_token", call.args[0])
            resolve.side_effect = user_pat.CredentialError("凭证已撤销。")
            with self.assertRaisesRegex(quota.QuotaError, "撤销"):
                quota_schedule.actor(user_id=ADMIN["id"])


class AdminPatStorageTest(MonitorTestCase):
    def setUp(self):
        super().setUp()
        self.source = str(uuid4())
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    site_keys.MASTER: Fernet.generate_key().decode("ascii"),
                },
            )
        )
        with self.connect() as conn:
            key_migration.initialize(
                conn, {"COCKPIT_PAT_SOURCE_INSTANCE_ID": self.source}
            )
        self.verify = self.enterContext(
            patch.object(auth, "verify_pat", return_value=identity())
        )

    def test_enrollment_is_encrypted_bound_and_never_auto_recovers_revocation(self):
        with self.assertRaisesRegex(user_pat.CredentialError, "执行用户"):
            user_pat.bind(19, PAT)
        self.bind_twice()
        self.assertEqual(
            user_pat.get_user_pat(ADMIN, {"user:write"}, actor_id=ADMIN["id"]), PAT
        )
        self.verify.side_effect = auth.LoginRequired("fixture revoked")
        with self.assertRaisesRegex(user_pat.CredentialError, "撤销"):
            user_pat.get_user_pat(ADMIN, {"user:write"}, actor_id=ADMIN["id"])
        user_pat.unbind(ADMIN["id"])
        with self.connect() as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) AS n FROM cockpit_admin_pats").fetchone()[
                    "n"
                ],
                0,
            )

    def test_missing_administrator_binding_uses_the_same_managed_issuance(self):
        with (
            patch.object(user_pat, "_authorize_actor", return_value=ADMIN),
            patch.object(
                user_pat,
                "_ensure_source_pat",
                return_value={
                    "upstream_token_id": 42,
                    "issuance_state": "created",
                    "scopes": user_pat.MANAGED_ADMIN_SCOPES,
                },
            ) as issue,
        ):
            value = user_pat.get_user_pat(ADMIN, {"user:write"}, actor_id=ADMIN["id"])
            self.assertRegex(value, user_pat.PAT_FORMAT)
            issue.assert_called_once()
            with self.connect() as conn:
                row = conn.execute("SELECT * FROM cockpit_admin_pats").fetchone()
            self.assertEqual(row["credential_origin"], "issued")
            self.assertEqual(row["state"], "active")
            self.assertEqual(set(row["scopes"]), user_pat.MANAGED_ADMIN_SCOPES)
            self.assertNotIn(value, row["ciphertext"])

    def bind_twice(self):
        user_pat.bind(ADMIN["id"], PAT)
        user_pat.bind(ADMIN["id"], PAT)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT user_id,ciphertext FROM cockpit_admin_pats"
            ).fetchall()
        self.assertEqual([row["user_id"] for row in rows], [ADMIN["id"]])
        self.assertNotIn(PAT, rows[0]["ciphertext"])

    def test_wrong_source_and_wrong_encryption_key_are_rejected(self):
        user_pat.bind(ADMIN["id"], PAT)
        other_source = str(uuid4())
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO cockpit_admin_pats(source_instance_id,user_id,ciphertext) "
                "SELECT %s,user_id,ciphertext FROM cockpit_admin_pats",
                (other_source,),
            )
        with patch.object(site_keys, "source_id", return_value=other_source):
            with self.assertRaisesRegex(user_pat.CredentialError, "无法解密"):
                user_pat.get_user_pat(ADMIN, {"user:write"}, actor_id=ADMIN["id"])
        with patch.dict(
            os.environ,
            {site_keys.MASTER: Fernet.generate_key().decode("ascii")},
        ):
            with self.assertRaisesRegex(user_pat.CredentialError, "无法解密"):
                user_pat.get_user_pat(ADMIN, {"user:write"}, actor_id=ADMIN["id"])

    def test_pre_refactor_ciphertext_works_for_both_scopes_without_rebinding(self):
        key = site_keys.cipher("pat")
        original = key.encrypt(
            json.dumps([self.source, ADMIN["id"], "admin-management", PAT]).encode()
        ).decode("ascii")
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO cockpit_admin_pats(source_instance_id,user_id,ciphertext) VALUES (%s,%s,%s)",
                (self.source, ADMIN["id"], original),
            )
        self.verify.return_value = identity({"user:read", "api_key:read"})
        for scope in ("user:read", "api_key:read"):
            self.assertEqual(
                user_pat.get_user_pat(ADMIN, {scope}, actor_id=ADMIN["id"]), PAT
            )
        with self.connect() as conn:
            self.assertEqual(
                conn.execute("SELECT ciphertext FROM cockpit_admin_pats").fetchone()[
                    "ciphertext"
                ],
                original,
            )
