"""Report, Excel and owner usage must reconcile with the original integer log entries."""

from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
import json
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

from database import DSN, isolated_schema
from new_api_cockpit import report
from new_api_cockpit.app import app
from new_api_cockpit.features.account_mcp import service
from new_api_cockpit.historical_prices import request_prices
from session_fixture import fixture_identity, session_auth

DAY = "2026-10-01"
OWNER = {"id": 1, "username": "same"}
RATE = {
    "model_price": -1,
    "model_ratio": 1,
    "completion_ratio": 5,
    "cache_ratio": 0.1,
    "group_ratio": 1,
    "cache_tokens": 3,
    "cache_write_tokens": 2,
}


class PriceBoundaryTest(unittest.TestCase):
    def test_incomplete_query_template_cannot_broaden_the_selected_scope(self):
        with self.assertRaises(ValueError):
            report.scoped_sql("SELECT count(*) FROM logs", [7])

    def test_invalid_ratios_are_not_free_or_negative_tariffs(self):
        for field, value in (
            ("model_ratio", "1e9999999"),
            ("completion_ratio", -2),
            ("cache_ratio", "-0.01"),
            ("model_price", -2),
            ("cache_creation_ratio_5m", "NaN"),
        ):
            with self.subTest(field=field):
                self.assertIsNone(request_prices({**RATE, field: value}))
        self.assertEqual(request_prices(RATE)["output_price"], 10)

    def test_midnight_default_is_authorized_empty_but_explicit_empty_is_an_error(self):
        midnight = datetime(2026, 10, 1, 0, 0, tzinfo=report.TZ)
        with (
            patch.object(service, "datetime", wraps=datetime) as clock,
            patch.object(service.upstream, "read") as grant,
            patch.object(service.quota, "connect") as db,
        ):
            clock.now.return_value = midnight
            result = service.usage(OWNER, "fixture", {})
            self.assertEqual(result["start"], result["end_exclusive"])
            self.assertEqual(result["totals"]["request_count"], 0)
            self.assertEqual(Decimal(result["totals"]["amount"]), 0)
            grant.assert_called_once()
            db.assert_not_called()
        with self.assertRaises(ValueError):
            service.period({"start": DAY, "end": DAY}, now=midnight)


@unittest.skipUnless(DSN, "Requires a disposable PostgreSQL database")
class ReconcileTest(unittest.TestCase):
    def setUp(self):
        self.connect = self.enterContext(isolated_schema())
        with self.connect() as conn:
            conn.execute("""CREATE TABLE logs(id bigint PRIMARY KEY,created_at bigint,type int,
              user_id bigint,username text, token_id bigint,token_name text,model_name text,
              "group" text,channel_id bigint,quota bigint,prompt_tokens bigint,completion_tokens bigint,other text);
              CREATE TABLE users(id int PRIMARY KEY,display_name text);
              CREATE TABLE options(key text PRIMARY KEY,value text);
              INSERT INTO options VALUES('QuotaPerUnit','500000'),('USDExchangeRate','7');
              INSERT INTO users VALUES (1,'A'),(2,'B')""")
        self.enterContext(patch.object(report.psycopg, "connect", self.connect))
        self.enterContext(patch.object(service.quota, "connect", self.connect))
        self.enterContext(patch.object(service.upstream, "read"))
        self.enterContext(
            patch("new_api_cockpit.app.request_identity", side_effect=fixture_identity)
        )
        self.first, self.end = report.period(DAY, DAY)

    def add(
        self,
        index,
        *,
        ts=None,
        kind=2,
        user=1,
        username="same",
        token=7,
        name="new",
        model="model",
        quota=500000,
        channel=1,
        other=RATE,
    ):
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO logs VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'group',%s,%s,10,2,%s)",
                (
                    index,
                    ts if ts is not None else self.first,
                    kind,
                    user,
                    username,
                    token,
                    name,
                    model,
                    channel,
                    quota,
                    other if isinstance(other, str) else json.dumps(other),
                ),
            )

    def own(self):
        return service.usage(OWNER, "fixture", {"start": DAY, "end": "2026-10-02"})

    def test_channel_filter_applies_to_both_kinds_in_a_read_only_snapshot(self):
        self.add(1, channel=11, quota=250000)
        self.add(2, channel=12, quota=5000000)
        self.add(3, channel=11, kind=5, other={"status_code": 429})
        self.add(4, channel=12, kind=5, other={"status_code": 502})

        @contextmanager
        def observed(*args, **kw):
            with self.connect() as conn:
                yield conn
                self.assertEqual(
                    conn.execute("SHOW transaction_read_only").fetchone()[
                        "transaction_read_only"
                    ],
                    "on",
                )
                self.assertEqual(
                    conn.execute("SHOW transaction_isolation").fetchone()[
                        "transaction_isolation"
                    ],
                    "repeatable read",
                )

        with patch.object(report.psycopg, "connect", observed):
            records = report.load_report(
                DAY, DAY, channel_ids=[11], include_failures=True
            )
            self.assertEqual(len(records), 1)
            self.assertEqual(
                (records[0]["request_count"], records[0]["amount"]), (1, Decimal("0.5"))
            )
            self.assertEqual(records[0]["failure_codes"], {"429": 1})
            site = {}
            self.assertEqual(
                report.load_report(
                    DAY,
                    DAY,
                    channel_ids=[],
                    include_failures=True,
                    currency_display=site,
                ),
                [],
            )
            self.assertEqual(Decimal(site["usd_cny_rate"]), 7)

    def test_integer_ledger_matches_all_dimensions_owner_and_rmb_excel(self):
        self.add(1, username="old", name="old")
        self.add(2)
        self.add(3, token=None, name=None)
        self.add(4, username=None, model="claude-test")
        self.add(5, model=None, ts=self.end - 1)
        self.add(6, user=2, token=9, quota=0)
        self.add(
            7,
            kind=5,
            username="old",
            name="outdated",
            ts=self.first,
            other={"status_code": 429},
        )
        self.add(
            8,
            kind=5,
            user=3,
            username="failed",
            token=12,
            model="only-failed",
            other={"status_code": 500},
        )
        self.add(9, user=1, ts=self.end)
        self.add(10, ts=self.first - 1)
        self.add(11, user=99, channel=88, other="bad-json")
        with self.connect() as conn:
            raw = conn.execute(
                "SELECT count(*) AS n, sum(quota) AS units FROM logs WHERE type=2 AND created_at>=%s AND created_at<%s AND channel_id=1",
                (self.first, self.end),
            ).fetchone()
        self.assertEqual(raw, {"n": 6, "units": 2500000})
        for tokens in (False, True):
            with self.subTest(tokens=tokens):
                rows = report.load_report(
                    DAY, DAY, by_token=tokens, include_failures=True, channel_ids=[1]
                )
                for detail in rows:
                    if detail["cache_write_tokens"]:
                        self.assertIsNone(detail["cost_formula"]["calculated"])
                totals = report.totals(rows)
                self.assertEqual(totals["amount"], 5)
                self.assertEqual(totals["request_count"], 6)
                self.assertEqual((totals["users"], totals["models"]), (2, 3))
                self.assertEqual(totals["total_tokens"], 77)  # 5*12 plus 17 for Claude
                self.assertEqual(sum(r["failure_count"] for r in rows), 2)
                self.assertEqual(
                    [r["user_id"] for r in report.rankings(rows)["user_amount"]], [1, 2]
                )
                billable = report.load_report(
                    DAY, DAY, by_token=tokens, channel_ids=[1]
                )
                book = load_workbook(
                    report.export_excel(billable, DAY, DAY, usd_cny_rate=Decimal(7))
                )
                self.assertEqual(
                    [book["用户消费"][cell].value for cell in ("B3", "B4")],
                    ["same（ID 1）", "same（ID 2）"],
                )
                sheet = book["用户模型用量"]
                self.assertEqual(
                    sum(sheet.cell(i, 16).value for i in range(3, sheet.max_row)), 35
                )
        own = self.own()
        self.assertEqual(Decimal(own["totals"]["amount"]), 5)
        self.assertEqual(
            (own["totals"]["request_count"], own["totals"]["total_tokens"]), (5, 65)
        )

    def test_latest_names_and_failures_are_assigned_once_across_renamed_keys_and_tariffs(
        self,
    ):
        self.add(1, kind=5, username="old", name="outdated", other={"status_code": 429})
        self.add(2, username="prior", name="prior")
        self.add(3, other={**RATE, "group_ratio": 2})
        self.add(4, kind=5, other={"status_code": 429})
        self.add(5, name="current", ts=self.first + 1)
        rows = report.load_report(DAY, DAY, by_token=True, include_failures=True)
        self.assertEqual(
            {(r["username"], r["token_name"]) for r in rows}, {("same", "current")}
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(sum(r["failure_count"] for r in rows), 2)
        self.assertEqual(sum(r["amount"] for r in rows), 3)
        self.add(6, kind=5, name="after", ts=self.first + 1, other={"status_code": 503})
        rows = report.load_report(DAY, DAY, by_token=True, include_failures=True)
        self.assertEqual({r["token_name"] for r in rows}, {"after"})
        self.assertEqual(sum(r["failure_count"] for r in rows), 3)

    def test_fallback_preserves_missing_dimensions_unknown_caches_and_owner(self):
        self.add(1, model=None, token=None, username=None)
        self.add(2, other="{broken", model="claude-test")
        self.add(3, kind=5, other="{broken")
        self.add(4, user=2, other="{broken", quota=9500000, channel=20)
        self.add(5, other={**RATE, "model_ratio": "1e9999999"})
        rows = report.load_report(DAY, DAY, channel_ids=[1], include_failures=True)
        self.assertEqual(report.totals(rows)["amount"], 3)
        self.assertEqual(report.totals(rows)["request_count"], 3)
        self.assertIsNone(report.totals(rows)["total_tokens"])
        self.assertEqual(sum(r["failure_count"] for r in rows), 1)
        self.assertIsNone(
            next(r for r in rows if r["model_name"] == "model")["input_price"]
        )
        own = self.own()
        self.assertEqual(Decimal(own["totals"]["amount"]), 3)
        self.assertEqual(own["totals"]["request_count"], 3)
        self.assertIsNone(own["totals"]["total_tokens"])

    def test_one_malformed_row_cannot_make_a_nested_price_stop_other_accounts(self):
        self.add(1, quota=250000, other={**RATE, "model_ratio": {"unexpected": 1.25}})
        self.add(2, model="priced", user=2, token=8)
        for fallback in (False, True):
            if fallback:
                self.add(3, model="bad-json", other="{bad", quota=125000)
            with self.subTest(fallback=fallback):
                rows = report.load_report(DAY, DAY)
                by_model = {r["model_name"]: r for r in rows}
                self.assertEqual(
                    report.totals(rows)["amount"],
                    Decimal("1.75" if fallback else "1.5"),
                )
                unpriced = by_model["model"]
                self.assertEqual(unpriced["input_tokens"], 5)
                self.assertEqual(unpriced["cache_read_tokens"], 3)
                self.assertIsNone(unpriced["input_price"])
                self.assertIsNone(unpriced["cost_formula"]["calculated"])
                self.assertEqual(by_model["priced"]["input_price"], 2)
                self.assertEqual(by_model["priced"]["amount"], 1)

    def test_failure_codes_only_expose_scalars_in_sql_and_fallback(self):
        self.add(1, kind=5, other={"status_code": {"internal": 1.25}})
        self.add(2, kind=5, other={"status_code": "429"})
        self.add(3, kind=5, other={"status_code": 502})
        self.add(4, kind=5, other={"status_code": True})
        self.add(5, kind=5, other={"status_code": 429}, channel=9)
        for fallback in (False, True):
            if fallback:
                self.add(6, kind=5, other="bad")
            with self.subTest(fallback=fallback):
                rows = report.load_report(
                    DAY, DAY, include_failures=True, channel_ids=[1]
                )
                self.assertEqual(len(rows), 1)
                self.assertEqual(
                    rows[0]["failure_codes"],
                    {"429": 1, "502": 1, "未知": 3 if fallback else 2},
                )
                self.assertEqual(report.totals(rows)["request_count"], 0)

    def test_unused_metadata_cannot_erase_valid_tariffs_on_fallback(self):
        import base64

        expr = base64.b64encode(b'tier("real", p * 4 + c * 20)').decode()
        malformed = {"unexpected": 1.25}
        cases = [
            ("ratio", dict(RATE, matched_tier=malformed), 2, None),
            (
                "five-minutes",
                dict(RATE, cache_creation_ratio_5m=2, cache_creation_ratio=malformed),
                2,
                4,
            ),
            (
                "expr",
                dict(RATE, expr_b64=expr, matched_tier="real", model_ratio=malformed),
                4,
                None,
            ),
            ("bad-tier", dict(RATE, expr_b64=expr, matched_tier=malformed), None, None),
            ("bad-expr", dict(RATE, expr_b64=malformed), None, None),
            (
                "bad-rate",
                dict(RATE, cache_creation_ratio_5m=malformed, cache_creation_ratio=3),
                None,
                None,
            ),
        ]
        for index, (name, data, _, _) in enumerate(cases, 1):
            self.add(index, model=name, other=data)
        for fallback in (False, True):
            if fallback:
                self.add(7, model="unrelated", other="incomplete")
            rows = {r["model_name"]: r for r in report.load_report(DAY, DAY)}
            for name, _, price, write in cases:
                with self.subTest(model=name, fallback=fallback):
                    row = rows[name]
                    self.assertEqual(
                        (row["input_price"], row["write_price"]), (price, write)
                    )
                    self.assertEqual(row["amount"], 1)

    def test_free_request_counts_and_failure_only_does_not_reach_kpis(self):
        self.add(1, quota=0)
        self.add(2, user=2, kind=5, username="other", model="failed")
        r = app.test_client().get(
            "/cockpit/api/statistics/usage?start="
            + DAY
            + "&end="
            + DAY
            + "&include_failures=1",
            auth=session_auth("admin"),
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(
            (
                r.json["totals"]["users"],
                r.json["totals"]["models"],
                r.json["totals"]["request_count"],
            ),
            (1, 1, 1),
        )
        self.assertEqual(len(r.json["rows"]), 2)
        self.assertEqual(
            [row["user_id"] for row in r.json["rankings"]["user_tokens"]], [1]
        )

    def test_export_range_vs_multi_selection_and_split_modes(self):
        from io import BytesIO

        self.add(1, name="=not a formula")
        self.add(2, model="other", name="=not a formula")
        self.add(3, user=2, token=9)
        self.add(4, user=3, token=10)
        self.add(5, kind=5, quota=123456789)
        self.add(6, model="not selected", name="=not a formula")
        self.add(7, token=11)
        self.add(8, name="=not a formula")
        self.add(9, user=1, token=7, channel=2, name="=not a formula")
        self.add(10, user=None, username=None, model=None, token=None, other="not json")
        with self.connect() as conn:
            conn.execute("""UPDATE logs SET "group"='other' WHERE id=8;
                            UPDATE logs SET "group"='' WHERE id=3;
                            UPDATE logs SET quota=0 WHERE id=3""")
        client = app.test_client()
        url = f"/cockpit/api/statistics/export?start={DAY}&end={DAY}&scope_id=7&currency=USD&include_failures=1"
        auth = session_auth("test_admin")

        def workbook(suffix, body=None):
            with (
                patch(
                    "new_api_cockpit.app.scope_context",
                    return_value=dict(id=7, kind="tag", tag_value="one"),
                ),
                patch(
                    "new_api_cockpit.app.report_scope_kwargs",
                    return_value={"channel_ids": [1]},
                ),
            ):
                if body:
                    res = client.post(
                        url + suffix,
                        auth=auth,
                        json=body,
                        headers={"X-Statistics-Request": "1"},
                    )
                else:
                    res = client.get(url + suffix, auth=auth)
            self.assertEqual(res.status_code, 200, res.json if res.is_json else None)
            book = load_workbook(BytesIO(res.data))
            res.close()
            return book

        def total(sheet):
            return sum(sheet.cell(i, 16).value for i in range(3, sheet.max_row))

        full = workbook("&export_scope=ledger")
        self.assertEqual(
            [c.value for c in full.active[2][15:]],
            [
                "消费金额（元）",
                "普通缓存写入 Token",
                "计费单位",
                "计费方式",
                "单价说明",
            ],
        )
        exported = list(full.active.rows)[2:-1]
        valid = [r for r in exported if r[16].value is not None]
        self.assertEqual(sum(r[16].value for r in valid), 14)
        self.assertTrue(all(r[17].value == "Token" for r in valid))
        self.assertEqual(len(exported) - len(valid), 1)  # damaged metadata stays blank
        self.assertIn("整个账本区间", full.active["C1"].value)
        self.assertEqual(total(full.active), 49)
        mode = "&export_scope=filtered&by_token=1"
        filters = "&user_id=1&user_id=2&token_id=7&token_id=9&token_id=10&model=model&model=other&group=group&group="
        filtered = workbook(mode + filters)
        sheet = filtered.active
        self.assertEqual(total(sheet), 14)
        self.assertIn("筛选明细", sheet["C1"].value)
        self.assertIn("读取于", sheet["C1"].value)
        self.assertEqual(
            [sheet.cell(i, 17).value for i in range(3, sheet.max_row)], [7, 7, 9]
        )
        self.assertEqual(sheet["R3"].value, "=not a formula")
        self.assertEqual(sheet["R3"].data_type, "s")
        self.assertEqual(sheet["L3"].value, 14)
        self.assertEqual(sheet["P5"].value, 0)
        self.assertNotIn("失败请求", list(sheet.values)[1])
        body = dict(
            user_id=["2", "1"],
            model=["model", "other"],
            group=["", "group"],
            token_id=["7", "9", "10"],
        )
        summary = workbook(mode + "&model_mode=summary", body)
        self.assertEqual(total(summary.active), 14)
        self.assertEqual(summary.active.max_row, 5)
        self.assertEqual(summary.active["C3"].value, 2)
        self.assertIsNone(summary.active["L3"].value)
        self.assertEqual(summary["模型消费"].max_row, 5)
        self.assertEqual(summary["用户消费"]["D3"].value, 14)
        missing = workbook(mode + "&missing_user=1&missing_model=1&missing_token=1")
        self.assertEqual(total(missing.active), 7)
        self.assertIsNone(missing.active["Q3"].value)
        self.assertIsNone(missing.active["I4"].value)
        # Never silently widen a malformed selection, or accept a body scope.
        for suffix in (
            "&export_scope=filtered&user_id=-1",
            "&export_scope=filtered&token_id=99999999999999999999",
            "&export_scope=ledger&model=other",
            "&export_scope=undefined",
            "&export_scope=filtered&by_token=2",
        ):
            self.assertEqual(client.get(url + suffix, auth=auth).status_code, 400)
        for body in (
            {"scope_id": ["1"]},
            {"model": []},
            {"user_id": [1]},
            {"group": "x"},
        ):
            self.assertEqual(
                client.post(
                    url + mode,
                    json=body,
                    auth=auth,
                    headers={"X-Statistics-Request": "1"},
                ).status_code,
                400,
            )

    def test_filters_apply_before_decoding_even_on_fallback_and_filter_option_routes(
        self,
    ):
        from io import BytesIO

        self.add(1, model="gpt-b", username="=danger", token=10)
        self.add(2, model="claude-a", username="=danger", token=20)
        self.add(
            3,
            model="claude-a",
            user=2,
            username="elsewhere",
            token=30,
            other="{corrupt",
        )
        self.add(
            4,
            model="claude-a",
            user=2,
            username="elsewhere",
            kind=5,
            token=40,
            other="{corrupt",
        )
        self.add(
            5,
            model="claude-a",
            username="=danger",
            kind=5,
            token=20,
            other=dict(status_code=429),
        )
        self.add(6, model="claude-a", username="older", token=21)
        with self.connect() as conn:
            conn.execute("""UPDATE logs SET "group"='other' WHERE user_id=2""")
        client = app.test_client()

        def query(suffix, **params):
            r = client.get(
                "/cockpit/api/statistics/" + suffix,
                auth=session_auth("admin"),
                query_string={"start": DAY, "end": DAY, **params},
            )
            self.assertEqual(r.status_code, 200)
            return r

        with patch.object(
            report.metadata_fallback,
            "load",
            side_effect=AssertionError("read unrelated user's invalid log"),
        ):
            empty = query("usage", user="absent").json
            self.assertEqual(empty["rows"], [])
            self.assertEqual(empty["totals"]["rpm"], "0")
            only = query("usage", model="gpt-b").json
            self.assertEqual([r["model_name"] for r in only["rows"]], ["gpt-b"])
            self.assertEqual(Decimal(only["totals"]["amount"]), 1)
            res = query("export", user="=danger", model="claude-a")
            workbook = load_workbook(BytesIO(res.data))
            res.close()
            self.assertEqual(workbook.active["D3"].value, "claude-a")
            self.assertEqual(workbook.active.max_row, 4)
            self.assertEqual(workbook.active["C3"].value, 1)
            args = {"user_id": 1, "model": "claude-a", "include_failures": "1"}
            rows = query("usage/by-token", **args).json["rows"]
            self.assertEqual(sum(r["request_count"] for r in rows), 2)
            self.assertEqual(sum(r["failure_count"] for r in rows), 1)
            tokens = query("usage/tokens", **args).json["rows"]
            self.assertEqual({r["token_id"] for r in tokens}, {20, 21})
            self.assertEqual(
                query("usage/groups", **args).json["rows"], [{"group_name": "group"}]
            )
            self.assertEqual(
                query("usage/by-selection", **args, token_id=20).json["rows"][0][
                    "request_count"
                ],
                1,
            )
        broken = query("usage", user_id=2, model="claude-a", include_failures="1").json
        self.assertEqual(broken["totals"]["request_count"], 1)
        self.assertEqual(broken["rows"][0]["failure_count"], 1)
        self.assertEqual(broken["rows"][0]["metadata_error_count"], 1)

    def test_nullable_ids_zero_values_and_expression_buckets_survive_both_paths(self):
        import base64

        expr = 'len <= 10 ? tier("a", p * 2 + cr * 0.2 + cc * 2.5 + c * 10) : tier("b", p * 4 + cr * 0.4 + cc * 5 + c * 20)'
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO options VALUES('billing_setting.billing_mode',%s),('billing_setting.billing_expr',%s)",
                (json.dumps({"model": "tiered_expr"}), json.dumps({"model": expr})),
            )
        self.add(1, token=0, name="", model="", user=0, username="")
        self.add(2, token=None, name="", model=None, user=None, username="")
        self.add(3, token=7, other=dict(RATE, cache_creation_ratio_5m=1.25))
        self.add(
            4,
            token=7,
            other=dict(
                RATE,
                expr_b64=base64.b64encode(expr.encode()).decode(),
                matched_tier="a",
            ),
        )
        self.add(
            5,
            token=7,
            other=dict(
                RATE,
                expr_b64=base64.b64encode(expr.encode()).decode(),
                matched_tier="b",
            ),
        )
        for fallback in (False, True):
            if fallback:
                self.add(6, token=11, other="not valid")
            rows = report.load_report(DAY, DAY, by_token=True)
            priced = [
                r for r in rows if r["model_name"] == "model" and r["token_id"] == 7
            ]
            self.assertCountEqual(
                [
                    (
                        r["billing_method"],
                        r["tier_name"],
                        r["request_count"],
                        r["amount"],
                        r["write_price"],
                    )
                    for r in priced
                ],
                [
                    ("ratio", "a", 1, 1, Decimal("2.5")),
                    ("expression", "a", 1, 1, Decimal("2.5")),
                    ("expression", "b", 1, 1, Decimal(5)),
                ],
            )
            self.assertEqual(report.totals(priced)["amount"], 3)
            self.assertEqual({r["model_name"] for r in rows}, {"model", None, ""})
            self.assertEqual(report.totals(rows)["request_count"], 5 + int(fallback))
            for ident in (None, 0):
                selected = report.load_report(
                    DAY, DAY, by_token=True, token_ids=[ident]
                )
                self.assertEqual(
                    [(r["user_id"], r["token_id"]) for r in selected], [(ident, ident)]
                )

    def test_mcp_model_cutoff_keeps_all_fees_and_excludes_other_users_even_on_bad_json(
        self,
    ):
        # A missing owner predicate would include a same-name caller's invalid
        # metadata, attempting fallback and adding 10 units to the true total.
        self.add(1, user=2, model="not-mine", quota=5000000, other="corrupt")
        for i in range(20):
            self.add(
                i + 2, model=f"own-{i:02}", other=dict(RATE, group_ratio="unsupported")
            )
        with patch.object(
            report.metadata_fallback,
            "account_usage",
            side_effect=AssertionError("must not read foreign metadata"),
        ):
            result = self.own()
            self.assertFalse(result["models_may_be_truncated"])
            self.assertEqual(Decimal(result["totals"]["amount"]), 20)
            self.assertEqual(result["totals"]["input_tokens"], 100)
            self.assertEqual(
                [m["model"] for m in result["models"]],
                [f"own-{i:02}" for i in range(20)],
            )
        self.add(22, model="largest", quota=2000000)
        fast = self.own()
        self.assertTrue(fast["models_may_be_truncated"])
        self.assertEqual(Decimal(fast["totals"]["amount"]), 24)
        self.assertEqual(len(fast["models"]), 20)
        self.assertEqual(fast["models"][0]["model"], "largest")
        self.add(23, model="claude-bad", other="broken", quota=1000000)
        slow = self.own()
        self.assertTrue(slow["models_may_be_truncated"])
        self.assertEqual(slow["totals"]["request_count"], 22)
        self.assertEqual(Decimal(slow["totals"]["amount"]), 26)
        self.assertEqual(slow["totals"]["input_tokens"], 115)
        self.assertIsNone(slow["totals"]["total_tokens"])
        self.assertEqual(
            [r["model"] for r in slow["models"][:3]],
            ["largest", "claude-bad", "own-00"],
        )
        self.assertNotIn("not-mine", str(slow))
