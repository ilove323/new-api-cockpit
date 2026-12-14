"""Synthetic legacy site round trip, only the isolated monitoring schema."""

import json
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken

from database import MonitorTestCase
from new_api_cockpit import key_migration, notifications, site_keys, user_pat


def key():
    return Fernet.generate_key().decode("ascii")


class KeySeparationTest(unittest.TestCase):
    def test_independent_purposes_and_no_empty_or_truncated_master(self):
        with patch.dict(os.environ, {site_keys.MASTER: key()}):
            payload = site_keys.cipher("notifications").encrypt(b"test")
            self.assertEqual(
                site_keys.cipher("notifications").decrypt(payload), b"test"
            )
            with self.assertRaises(InvalidToken):
                site_keys.cipher("pat").decrypt(payload)
        for invalid in ("", "x", "YWJj", "错误"):
            with (
                patch.dict(os.environ, {site_keys.MASTER: invalid}),
                self.assertRaises(ValueError),
            ):
                site_keys.cipher("notifications")


class ExistingSiteTest(MonitorTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {site_keys.MASTER: key()}))
        self.legacy = {
            "COCKPIT_PAT_SOURCE_INSTANCE_ID": str(uuid4()),
            "COCKPIT_PAT_ENCRYPTION_KEY": key(),
            "NOTIFICATION_ENCRYPTION_KEY": key(),
        }
        self.source = self.legacy["COCKPIT_PAT_SOURCE_INSTANCE_ID"]

    def populate(self):
        sample = json.dumps(
            [self.source, 21, "admin-management", "nap_" + "F" * 43]
        ).encode()
        self.old_pat = Fernet(self.legacy["COCKPIT_PAT_ENCRYPTION_KEY"])
        self.old_alert = Fernet(self.legacy["NOTIFICATION_ENCRYPTION_KEY"])
        self.original_alert = self.old_alert.encrypt(
            b"pretend private setting"
        ).decode()
        self.original_pat = self.old_pat.encrypt(sample).decode()
        with self.connect() as conn:
            conn.execute(
                "UPDATE notification_email_settings SET secret_encrypted=%s",
                (self.original_alert,),
            )
            conn.execute(
                "INSERT INTO cockpit_admin_pats (source_instance_id,user_id,ciphertext) VALUES (%s,21,%s)",
                (self.source, self.original_pat),
            )

    def encrypted(self):
        with self.connect() as conn:
            return conn.execute("""SELECT ciphertext, secret_encrypted FROM cockpit_admin_pats
                 CROSS JOIN notification_email_settings WHERE user_id=21""").fetchone()

    def convert(self, legacy=None, reverse=False):
        with self.connect() as conn:
            return key_migration.initialize(conn, legacy, reverse=reverse)

    def test_upgrade_twice_then_rollback_including_a_post_switch_edit(self):
        self.populate()
        self.assertEqual(self.convert(self.legacy), {"pat": 1, "notifications": 1})
        self.assertEqual(site_keys.source_id(), self.source)
        switched = self.encrypted()
        self.assertNotEqual(switched["ciphertext"], self.original_pat)
        self.assertEqual(
            site_keys.cipher("pat").decrypt(switched["ciphertext"]),
            self.old_pat.decrypt(self.original_pat),
        )
        self.assertEqual(
            notifications.decrypt(switched["secret_encrypted"]),
            "pretend private setting",
        )
        self.assertTrue(self.convert()["already_initialized"])
        self.assertTrue(self.convert(self.legacy)["already_initialized"])
        self.assertEqual(self.encrypted(), switched)
        with self.connect() as conn:
            conn.execute(
                "UPDATE notification_email_settings SET secret_encrypted=%s",
                (notifications.cipher().encrypt(b"new setting").decode(),),
            )
        with self.assertRaises(ValueError):
            self.convert(
                {**self.legacy, "NOTIFICATION_ENCRYPTION_KEY": key()}, reverse=True
            )
        self.convert(self.legacy, reverse=True)
        restored = self.encrypted()
        self.assertEqual(
            self.old_alert.decrypt(restored["secret_encrypted"]), b"new setting"
        )
        self.assertEqual(
            self.old_pat.decrypt(restored["ciphertext"]),
            self.old_pat.decrypt(self.original_pat),
        )

    def test_failed_late_conversion_rolls_back_and_partial_setup_is_rejected(self):
        self.populate()
        for settings in (
            None,
            {**self.legacy, "COCKPIT_PAT_ENCRYPTION_KEY": key()},
            {**self.legacy, "COCKPIT_PAT_SOURCE_INSTANCE_ID": str(uuid4())},
        ):
            with self.assertRaises(ValueError):
                self.convert(settings)
            row = self.encrypted()
            self.assertEqual(
                (row["ciphertext"], row["secret_encrypted"]),
                (self.original_pat, self.original_alert),
            )
        self.convert(self.legacy)
        with patch.dict(os.environ, {site_keys.MASTER: key()}):
            with self.assertRaises(ValueError):
                self.convert()
            with self.assertRaises(user_pat.CredentialError):
                user_pat._settings()

    def test_empty_instance_gets_one_stable_source(self):
        self.convert()
        original = site_keys.source_id()
        self.convert()
        site_keys._read_identity.cache_clear()
        self.assertEqual(site_keys.source_id(), original)
        with self.assertRaises(ValueError):
            self.convert(self.legacy)
