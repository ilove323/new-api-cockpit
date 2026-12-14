"""Use real isolated PostgreSQL transactions. Never submit a model request."""

from concurrent.futures import ThreadPoolExecutor
import os
import time
import unittest
from unittest.mock import patch

import psycopg
from database import MonitorTestCase
from new_api_cockpit import receipt_transfer
from new_api_cockpit.features.image_studio import receipts

BODY = {
    "token_id": 1,
    "model": "gpt-image-test",
    "prompt": "private words",
    "parameters": {},
}
DIGEST = receipts.digest_request(BODY)


class ReceiptTest(unittest.TestCase):
    def test_canonical_digest_binds_content_order_and_operation(self):
        self.assertEqual(
            DIGEST, receipts.digest_request(dict(reversed(list(BODY.items()))))
        )
        self.assertNotEqual(
            DIGEST, receipts.digest_request({**BODY, "prompt": "another"})
        )
        self.assertNotEqual(
            receipts.digest_request(BODY), receipts.digest_request(BODY, images=[])
        )
        images = [{"data": b"first"}, {"data": b"second"}]
        self.assertNotEqual(
            receipts.digest_request(BODY, images=images),
            receipts.digest_request(BODY, images=images[::-1]),
        )
        self.assertNotEqual(
            receipts.digest_request(BODY, images=images),
            receipts.digest_request(BODY, images=images, mask={"data": b"mask"}),
        )

    def test_invalid_ttl_and_identity_do_not_connect(self):
        with patch.object(receipts, "_monitor_connection") as connect:
            for ttl in ["", "5", "604801", "invalid"]:
                with (
                    patch.dict(os.environ, IMAGE_STUDIO_RECEIPT_TTL=ttl),
                    self.assertRaises(receipts.ReceiptError),
                ):
                    receipts.claim(4, "user-request", DIGEST)
            with self.assertRaises(receipts.ReceiptError):
                receipts.claim(0, "bad", DIGEST)
            connect.assert_not_called()

    def test_store_outage_does_not_retry_or_leak_error(self):
        with patch.object(
            receipts,
            "_monitor_connection",
            side_effect=psycopg.OperationalError("private"),
        ) as connect:
            with self.assertRaises(receipts.ReceiptError) as caught:
                receipts.claim(4, "user-request", DIGEST)
        self.assertEqual(connect.call_count, 1)
        self.assertNotIn("private", str(caught.exception))
        self.assertEqual(caught.exception.status, 503)


class ReceiptTransactions(MonitorTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(receipts, "_monitor_connection", self.connect))
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO cockpit_site_identity(source_id,key_version,verifier) VALUES(gen_random_uuid(),1,'test')"
            )

    def test_competing_requests_commit_exactly_one_claim(self):
        def worker(_):
            try:
                return receipts.claim(4, "fixture-request", DIGEST)
            except receipts.ReceiptError as exc:
                self.assertEqual(exc.code, "IMAGE_REQUEST_DUPLICATE")
                self.assertTrue(exc.uncertain)

        with ThreadPoolExecutor(max_workers=8) as pool:
            wins = list(filter(None, pool.map(worker, range(12))))
        self.assertEqual(len(wins), 1)
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM image_generation_receipts").fetchone()
            self.assertEqual(row["state"], "dispatched")
            self.assertNotIn("fixture-request", str(row))
            self.assertNotIn(BODY["prompt"], str(row))
        self.assertTrue(receipts.health())
        self.assertTrue(wins[0].finish("succeeded"))
        self.assertTrue(receipts.claim(5, "fixture-request", DIGEST).finish("failed"))

    def test_terminal_status_and_expiry_are_preserved(self):
        for state in ("dispatched", "unknown", "succeeded", "failed"):
            rid = "test-request-" + state
            r = receipts.claim(7, rid, DIGEST)
            with self.connect() as conn:
                expiry = conn.execute(
                    "SELECT expires_at FROM image_generation_receipts WHERE generation=%s",
                    (r.generation,),
                ).fetchone()["expires_at"]
            if state != "dispatched":
                self.assertTrue(r.finish(state))
            with self.assertRaises(receipts.ReceiptError) as caught:
                receipts.claim(7, rid, DIGEST)
            self.assertEqual(caught.exception.details["receipt_state"], state)
            self.assertEqual(
                caught.exception.uncertain, state in ("unknown", "dispatched")
            )
            with self.assertRaises(receipts.ReceiptError) as caught:
                receipts.claim(7, rid, "0" * 64)
            self.assertEqual(caught.exception.code, "IMAGE_REQUEST_CONFLICT")
            with self.connect() as conn:
                self.assertEqual(
                    conn.execute(
                        "SELECT expires_at FROM image_generation_receipts WHERE generation=%s",
                        (r.generation,),
                    ).fetchone()["expires_at"],
                    expiry,
                )

    def test_expired_reuse_is_immune_to_late_finish_and_pruning(self):
        old = receipts.claim(5, "fixture-request", DIGEST)
        receipts.claim(6, "fixture-request", DIGEST)
        with self.connect() as conn:
            conn.execute(
                "UPDATE image_generation_receipts SET expires_at=now()-interval '1 minute'"
            )
        current = receipts.claim(5, "fixture-request", DIGEST)
        self.assertNotEqual(old.generation, current.generation)
        with self.assertLogs(receipts.__name__, level="WARNING"):
            self.assertFalse(old.finish("failed"))
            with patch.object(
                receipts, "_monitor_connection", side_effect=psycopg.OperationalError()
            ):
                self.assertFalse(current.finish("succeeded"))
        with self.connect() as conn:
            self.assertEqual(receipts.expire(conn), 1)
        self.assertTrue(current.finish("succeeded"))
        with self.assertLogs(receipts.__name__, level="WARNING"):
            self.assertFalse(current.finish("unknown"))

    def test_legacy_import_export_is_idempotent_and_fails_on_conflict(self):
        r = receipts.claim(4, "recovered-id", DIGEST)
        self.assertTrue(r.finish("unknown"))
        with self.connect() as conn:
            exported = list(receipt_transfer.export_active(conn))
            conn.execute("TRUNCATE image_generation_receipts")
            self.assertEqual(receipt_transfer.import_active(conn, exported), 1)
            self.assertEqual(receipt_transfer.import_active(conn, exported), 0)
            self.assertEqual(exported, list(receipt_transfer.export_active(conn)))
        with self.assertRaises(receipts.ReceiptError):
            receipts.claim(4, "recovered-id", DIGEST)
        with self.assertRaises(ValueError), self.connect() as conn:
            receipt_transfer.import_active(
                conn,
                [dict(exported[0], owner_id=7), dict(exported[0], digest="0" * 64)],
            )
        with self.connect() as conn:
            self.assertEqual(exported, list(receipt_transfer.export_active(conn)))
            expired = dict(
                exported[0],
                owner_id=20,
                started_at=int(time.time()) - 120,
                expires_ms=int(time.time() * 1000) - 10,
            )
            self.assertEqual(receipt_transfer.import_active(conn, [expired]), 0)
