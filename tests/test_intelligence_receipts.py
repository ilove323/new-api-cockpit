"""Exact charging attribution against an isolated New API-style receipt table."""

from decimal import Decimal
from email.message import Message
from types import SimpleNamespace
import json
import unittest
from unittest.mock import patch

from database import DSN, isolated_schema
from new_api_cockpit import intelligence as intel
from new_api_cockpit.intelligence_usage import Meter

from test_intelligence import ACTOR, MEMBER, KEY, RAW_KEY
from test_intelligence_generation import LUNA, draw, gateway
from test_intelligence_stream import openai_wire

ID = "fixture-receipt-0007"


class CorrelationTests(unittest.TestCase):
    def test_missing_ambiguous_or_sensitive_ids_cannot_initiate_a_lookup(self):
        for ids in [
            [],
            [ID, ID],
            ["https://other.invalid/"],
            [RAW_KEY],
            ["Bearer " + KEY],
            [KEY + "-25"],
            ["sk-fake"],
        ]:
            headers = Message()
            for value in ids:
                headers["X-Oneapi-Request-Id"] = value
            meter = Meter(token_id=11)
            meter.headers(SimpleNamespace(status=200, headers=headers), KEY + "-25")
            with (
                self.subTest(ids=len(ids)),
                patch.object(intel.quota, "connect") as conn,
            ):
                result = meter.details(ACTOR, LUNA, 0)
                conn.assert_not_called()
                self.assertIsNone(result["request_id"])
                self.assertIsNone(result["usage"]["input_tokens"])
                self.assertIsNone(result["tokens_per_second"])
                self.assertEqual(result["cost"], {"status": "unknown"})


@unittest.skipUnless(DSN, "Requires a disposable PostgreSQL test database")
class ConsumptionReceiptTests(unittest.TestCase):
    def setUp(self):
        self.connect = self.enterContext(isolated_schema())
        self.enterContext(patch.object(intel.quota, "connect", self.connect))
        with self.connect() as db:
            db.execute("""CREATE TABLE logs(
                request_id text,user_id int,token_id int,token_name text, model_name text,
                type int,quota bigint,prompt_tokens int,completion_tokens int,channel_id int,other text);
                CREATE TABLE options(key text PRIMARY KEY,value text);
                INSERT INTO options VALUES('QuotaPerUnit','1000000'),('general_setting.quota_display_type','CNY'),('USDExchangeRate','6.8');""")

    def log(self, **overrides):
        row = dict(
            request_id=ID,
            user_id=1,
            token_id=11,
            token_name=intel.KEY_NAME,
            model=LUNA,
            kind=2,
            quota=62500,
            inp=11,
            out=29,
            channel=25,
            other=json.dumps(
                {
                    "reasoning_effort": "high",
                    "stream_status": {"status": "ok"},
                    "private": "fixture-secret",
                }
            ),
        )
        row.update(overrides)
        with self.connect() as db:
            db.execute(
                "INSERT INTO logs VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                tuple(row.values()),
            )

    def test_receipt_updates_total_but_not_response_thinking_breakdown(self):
        self.log(
            other=json.dumps(
                {"usage": {"output_tokens_details": {"thinking_tokens": 13}}}
            )
        )
        self.log(
            request_id="fixture-receipt-0008", other=json.dumps({"reasoning_tokens": 9})
        )
        for request_id, reported, expected in [
            (ID, 20, 20),
            (ID, 0, 0),
            (ID, None, 13),
            ("fixture-receipt-0008", None, 9),
        ]:
            with self.subTest(request_id=request_id, reported=reported):
                meter = Meter(request_id=request_id, token_id=11, http_status=200)
                meter.usage(
                    {
                        "output_tokens": 28,
                        "output_tokens_details": {"thinking_tokens": reported},
                    }
                )
                details = meter.details(ACTOR, LUNA, 1000)
                self.assertEqual(
                    details["usage"],
                    dict(
                        source="log",
                        input_tokens=11,
                        output_tokens=29,
                        reasoning_tokens=expected,
                    ),
                )
                self.assertEqual(details["tokens_per_second"], 29)
                self.assertEqual(
                    Decimal(details["cost"]["amount_usd"]), Decimal("0.0625")
                )

    def test_result_correlates_an_http_header_to_exactly_one_owners_dedicated_key_and_model(
        self,
    ):
        for non_match in [
            {"request_id": ID + "-other"},
            {"user_id": 2},
            {"token_id": 22},
            {"token_name": "other"},
            {"model": "different"},
            {"kind": 5},
        ]:
            self.log(quota=987654, **non_match)
        self.log()

        def respond(handler):
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.send_header("x-oneapi-request-id", ID)
            handler.send_header("Connection", "close")
            handler.end_headers()
            handler.wfile.write(openai_wire())

        with gateway(respond) as (calls, _):
            result = draw()
        self.assertEqual(len(calls), 1)
        self.assertTrue(result["complete"])
        self.assertEqual(result["request_id"], ID)
        self.assertEqual(
            result["usage"],
            {
                "source": "log",
                "input_tokens": 11,
                "output_tokens": 29,
                "reasoning_tokens": None,
            },
        )
        cost = result["cost"]
        self.assertEqual(cost["status"], "confirmed")
        self.assertEqual(Decimal(cost["amount_usd"]), Decimal("0.0625"))
        self.assertEqual(cost["currency_display"]["usd_cny_rate"], Decimal("6.8"))
        self.assertEqual(cost["currency_display"]["default_currency"], "CNY")
        self.assertEqual(cost["reported_effort"], "high")
        self.assertEqual(cost["channel_id"], 25)
        self.assertNotIn("fixture-secret", str(result))

    def test_member_can_see_their_charge_but_not_the_channel_or_other_metadata(self):
        self.log(
            user_id=MEMBER["id"],
            quota=0,
            other=json.dumps(
                {"reasoning_effort": KEY, "stream_status": {"status": "error"}}
            ),
        )
        details = Meter(token_id=11, request_id=ID, http_status=200).details(
            MEMBER, LUNA, 1000
        )
        self.assertEqual(details["tail_warning"], "GATEWAY_STREAM_ERROR")
        self.assertEqual(details["cost"]["amount_usd"], "0")
        self.assertNotIn("channel_id", details["cost"])
        self.assertNotIn(KEY, str(details))
        self.assertEqual(details["tokens_per_second"], 29)

    def test_missing_or_duplicate_receipts_never_become_a_zero_or_another_users_charge(
        self,
    ):
        self.log(user_id=2)
        for situation in ("missing", "ambiguous", "unavailable"):
            if situation == "ambiguous":
                self.log()
                self.log()
            if situation == "unavailable":
                with self.connect() as db:
                    db.execute("ALTER TABLE logs DROP COLUMN request_id")
            meter = Meter(token_id=11, request_id=ID, http_status=200)
            meter.usage({"prompt_tokens": 9, "completion_tokens": 17})
            result = meter.details(ACTOR, LUNA, 100)
            self.assertEqual(
                result["cost"]["status"],
                "pending" if situation == "missing" else "unknown",
            )
            self.assertNotIn("amount_usd", result["cost"])
            self.assertEqual(result["usage"]["source"], "response")
            self.assertEqual(result["usage"]["output_tokens"], 17)
