"""Run: .venv/bin/python -m unittest discover -s tests."""

from session_fixture import fixture_identity, session_auth

import base64
import gzip
import re
import unittest
from io import BytesIO
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from unittest.mock import ANY, patch
from openpyxl import load_workbook

from new_api_cockpit.app import app
from new_api_cockpit.report import (
    current_prices,
    price_details,
    decorate,
    export_excel,
    period,
    totals,
    rankings,
    TOKEN_FIELDS,
    load_site_name,
    historical_cost_formula,
    merge_failures,
)


class ReportTest(unittest.TestCase):
    def test_expression_prices_single_and_tiered(self):
        options = {
            "ModelRatio": {"claude-sonnet-5": 99},
            "billing_setting.billing_mode": {
                "claude-sonnet-5": "tiered_expr",
                "gpt-5.6-sol": "tiered_expr",
            },
            "billing_setting.billing_expr": {
                "claude-sonnet-5": 'tier("standard", p * 2 + cr * 0.2 + cc * 2.5 + cc1h * 4 + c * 10)',
                "gpt-5.6-sol": 'len <= 272000 ? tier("0_272k", p * 4 + cr * 0.4 + cc * 5 + c * 20) : tier("272k_plus", p * 8 + cr * 0.8 + cc * 10 + c * 30)',
            },
        }
        one = price_details("claude-sonnet-5", options)
        self.assertEqual(one["input_price"], Decimal(2))
        self.assertEqual(one["write_1h_price"], Decimal(4))
        self.assertEqual(one["output_price"], Decimal(10))
        self.assertEqual(one["pricing_mode"], "expression")
        self.assertEqual(one["price_tiers"][0]["name"], "standard")
        two = price_details("gpt-5.6-sol", options)
        self.assertIsNone(two["input_price"])
        self.assertEqual(
            [t["input_price"] for t in two["price_tiers"]], [Decimal(4), Decimal(8)]
        )
        self.assertEqual(two["price_tiers"][1]["condition"], "len > 272000")
        self.assertEqual(
            price_details(
                "gpt-6-astra",
                {
                    "billing_setting.billing_mode": {"gpt-6-astra": "tiered_expr"},
                    "billing_setting.billing_expr": {
                        "gpt-6-astra": 'tier("x", p * 1 + fixed(2))'
                    },
                },
            )["price_tiers"],
            [],
        )

    def test_expression_amount_and_usage_preserved(self):
        original = dict(
            user_id=2,
            username="a",
            model_name="claude-sonnet-5",
            request_count=3,
            total_tokens=100,
            input_tokens=10,
            output_tokens=20,
            cache_read_tokens=40,
            cache_write_tokens=30,
            pricing_input_tokens=10,
            group_ratio=Decimal(4),
            amount=Decimal("1.25"),
        )
        options = {
            "billing_setting.billing_mode": {"claude-sonnet-5": "tiered_expr"},
            "billing_setting.billing_expr": {
                "claude-sonnet-5": 'tier("standard", p * 2 + cr * 0.2 + cc * 2.5 + cc1h * 4 + c * 10)'
            },
        }
        original["tier_usage"] = [
            dict(
                original,
                raw_input_tokens=10,
                latest_id=1,
                price_snapshot=dict(
                    expr_b64=base64.b64encode(
                        options["billing_setting.billing_expr"][
                            "claude-sonnet-5"
                        ].encode()
                    ).decode(),
                    matched_tier="standard",
                ),
            )
        ]
        row = decorate([original], options)[0]
        self.assertEqual(row["cache_read_tokens"], 40)
        self.assertEqual(row["total_tokens"], 100)
        self.assertEqual(row["amount"], Decimal("1.25"))
        self.assertEqual(row["cost_formula"]["calculated"], Decimal("0.001212"))
        self.assertEqual(row["cost_formula"]["buckets"][0]["terms"][3]["tokens"], 30)
        self.assertEqual(
            row["cost_formula"]["buckets"][0]["terms"][3]["price"], Decimal("2.5")
        )
        wb = load_workbook(
            export_excel([row], "2026-09-01", "2026-09-01", usd_cny_rate=Decimal("1"))
        )
        self.assertIn("表达式价格", wb.sheetnames)
        self.assertEqual(wb["表达式价格"]["D3"].value, 2)
        self.assertEqual(wb["表达式价格"]["G3"].value, 2.5)
        self.assertEqual(wb["表达式价格"]["H3"].value, "已拆分")
        self.assertEqual(wb["用户模型用量"]["P3"].value, 1.25)

    def test_single_tier_expression_matches_example(self):
        prices = price_details(
            "claude-sonnet-5",
            {
                "billing_setting.billing_mode": {"claude-sonnet-5": "tiered_expr"},
                "billing_setting.billing_expr": {
                    "claude-sonnet-5": 'tier("standard", p * 2 + cr * 0.2 + cc * 2.5 + cc1h * 4 + c * 10)'
                },
            },
        )
        row = dict(
            **prices,
            input_tokens=1623,
            output_tokens=226,
            cache_read_tokens=0,
            cache_write_tokens=0,
            group_ratio=Decimal(4),
            amount=Decimal("0.022024"),
        )
        formula = self.trial(row)
        self.assertEqual(formula["calculated"], Decimal("0.022024"))
        self.assertEqual(formula["difference"], 0)
        row["cache_write_tokens"] = 100
        self.assertEqual(self.trial(row)["calculated"], Decimal("0.023024"))

    def test_tier_rows_keep_actual_amounts_and_numeric_prices(self):
        options = {
            "billing_setting.billing_mode": {"gpt-5.6-sol": "tiered_expr"},
            "billing_setting.billing_expr": {
                "gpt-5.6-sol": 'len <= 272000 ? tier("short", p * 4 + cr * 0.4 + cc * 5 + c * 20) : tier("long", p * 8 + cr * 0.8 + cc * 10 + c * 30)'
            },
        }
        buckets = []
        for index, (tier, ratio, amount) in enumerate(
            [("short", "1", "0.001"), ("long", "2", "0.002"), ("", "1", "0.003")], 1
        ):
            buckets.append(
                dict(
                    matched_tier=tier,
                    price_snapshot=dict(
                        expr_b64=base64.b64encode(
                            options["billing_setting.billing_expr"][
                                "gpt-5.6-sol"
                            ].encode()
                        ).decode(),
                        matched_tier=tier,
                    ),
                    group_ratio=ratio,
                    amount=amount,
                    request_count=1,
                    raw_input_tokens=105,
                    pricing_input_tokens=100,
                    input_tokens=100,
                    output_tokens=10,
                    cache_read_tokens=5,
                    cache_write_tokens=0,
                    total_tokens=115,
                    latest_at=index,
                    latest_id=index,
                )
            )
        source = dict(
            user_id=1,
            username="tester",
            display_name="",
            model_name="gpt-5.6-sol",
            token_id=0,
            token_name="",
            request_count=3,
            raw_input_tokens=315,
            pricing_input_tokens=300,
            input_tokens=300,
            output_tokens=30,
            cache_read_tokens=15,
            cache_write_tokens=0,
            total_tokens=345,
            group_ratio=Decimal(1),
            amount=Decimal("0.006"),
            tier_usage=buckets,
            failure_codes={"429": 1},
            failure_count=1,
        )
        rows = decorate([source], options)
        self.assertEqual([row["tier_name"] for row in rows], ["short", "long", "-"])
        self.assertEqual(
            [row["input_price"] for row in rows], [Decimal(4), Decimal(8), None]
        )
        self.assertEqual(
            [row["amount"] for row in rows],
            [Decimal("0.001"), Decimal("0.002"), Decimal("0.003")],
        )
        self.assertEqual(sum(row["request_count"] for row in rows), 3)
        self.assertEqual(totals(rows)["total_tokens"], 345)
        self.assertEqual(totals(rows)["amount"], Decimal("0.006"))
        self.assertEqual(sum(row["failure_count"] for row in rows), 1)
        self.assertIsNone(rows[-1]["cost_formula"]["calculated"])
        wb = load_workbook(
            export_excel(rows, "2026-09-22", "2026-09-22", usd_cny_rate=Decimal("1"))
        )
        ws = wb["用户模型用量"]
        self.assertEqual(
            [ws[f"E{line}"].value for line in (3, 4, 5)], ["short", "long", "-"]
        )
        self.assertEqual([ws[f"L{line}"].value for line in (3, 4, 5)], [4, 8, None])
        self.assertEqual(ws["P6"].value, "=SUM(P3:P5)")

    def test_missing_or_unrecognized_tariff_never_borrows_current_low_price(self):
        expr = 'len <= 272000 ? tier("short", p * 4 + c * 20) : tier("long", p * 8 + c * 30)'
        options = {
            "billing_setting.billing_mode": {"m": "tiered_expr"},
            "billing_setting.billing_expr": {"m": expr},
        }
        for snapshot in (
            None,
            {},
            {
                "expr_b64": base64.b64encode(expr.encode()).decode(),
                "matched_tier": "obsolete",
            },
        ):
            with self.subTest(snapshot=snapshot):
                bucket = dict(
                    request_count=1,
                    raw_input_tokens=100,
                    input_tokens=100,
                    pricing_input_tokens=100,
                    output_tokens=10,
                    total_tokens=110,
                    cache_read_tokens=0,
                    cache_write_tokens=0,
                    group_ratio="1",
                    amount="0.001",
                    price_snapshot=snapshot,
                )
                (row,) = decorate([dict(model_name="m", tier_usage=[bucket])], options)
                self.assertEqual((row["tier_name"], row["input_price"]), ("-", None))
                self.assertIsNone(row["cost_formula"]["calculated"])
                self.assertEqual(
                    (row["amount"], row["total_tokens"]), (Decimal("0.001"), 110)
                )

    @staticmethod
    def trial(row):
        usage = dict(row, request_count=1, pricing_input_tokens=row["input_tokens"])
        return historical_cost_formula(
            dict(row, pricing_buckets=[usage], tier_name="-")
        )

    def test_cost_formula_decimal_and_difference(self):
        row = dict(
            input_tokens=1000000,
            output_tokens=200000,
            cache_read_tokens=300000,
            cache_write_tokens=100000,
            input_price=Decimal(2),
            output_price=Decimal(10),
            cache_price=Decimal(".2"),
            write_price=Decimal("2.5"),
            group_ratio=Decimal(3),
            amount=Decimal("13"),
        )
        result = self.trial(row)
        self.assertEqual(result["calculated"], Decimal("12.93"))
        self.assertEqual(result["difference"], Decimal(".07"))
        row["input_price"] = None
        self.assertIsNone(self.trial(row)["calculated"])
        row["input_tokens"] = 0
        self.assertEqual(self.trial(row)["calculated"], Decimal("6.93"))

    def test_site_name_database_and_fallback(self):
        with patch("new_api_cockpit.report.psycopg.connect") as connect:
            conn = connect.return_value.__enter__.return_value
            for value, expected in [
                (("示例网关",), "示例网关"),
                (None, "New API"),
                (("",), "New API"),
            ]:
                conn.execute.return_value.fetchone.return_value = value
                self.assertEqual(load_site_name(), expected)
            self.assertEqual(conn.execute.call_args.args[1], ("SystemName",))

    def test_site_name_rendered_and_escaped(self):
        with (
            patch("new_api_cockpit.app.request_identity", side_effect=fixture_identity),
            patch(
                "new_api_cockpit.app.load_site_name", return_value="示例网关<script>"
            ),
        ):
            response = app.test_client().get(
                "/cockpit/statistics/", auth=session_auth("admin")
            )
            text = response.get_data(as_text=True)
            self.assertIn("示例网关&lt;script&gt;", text)
            self.assertIn("用量统计</title>", text)
            self.assertIn("令牌汇总", text)
            self.assertIn("分令牌", text)
            self.assertIn(
                'data-model-mode="summary" aria-pressed="false">模型汇总', text
            )
            self.assertIn('data-model-mode="model" aria-pressed="true">分模型', text)
            self.assertIn("data-token-column hidden", text)
            self.assertIn('id="token-filter"', text)
            self.assertIn("筛选令牌", text)
            self.assertIn('id="group-filter"', text)
            self.assertIn("筛选分组", text)
            self.assertIn('data-column-toggle="tier_name" checked>档位', text)
            self.assertIn('<th data-column="tier_name">档位</th>', text)
            self.assertIn('data-preset="current-month">本月', text)
            self.assertIn('data-settings-tab="balance"', text)
            self.assertIn('data-settings-tab="notification"', text)
            self.assertIn('id="usage-channel-options"', text)
            script = Path(app.static_folder, "app.js").read_text()
            self.assertIn("filter-search", script)
            self.assertIn("row.style.display=matched?'':'none'", script)
            self.assertIn("输入关键字筛选", script)
            self.assertIn("function aggregateModels(data)", script)
            self.assertIn("modelMode==='summary'", script)
            self.assertIn("const modelSummaryColumns", script)
            self.assertIn("input.checked=false;input.disabled=true", script)
            presets = Path(app.static_folder, "presets.js").read_text()
            self.assertIn("preset === 'current-month'", presets)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            urls = re.findall(
                r"/cockpit/static/statistics\.(?:js|css)\?v=[0-9a-f]+", text
            )
            self.assertEqual(len(urls), 2)
            client = app.test_client()
            for url in urls:
                plain = client.get(url)
                self.assertEqual(plain.status_code, 200)
                self.assertIn("immutable", plain.headers["Cache-Control"])
                self.assertNotIn("示例网关", plain.text)
                compressed = client.get(url, headers={"Accept-Encoding": "gzip"})
                self.assertEqual(gzip.decompress(compressed.data), plain.data)
                self.assertLess(len(compressed.data), len(plain.data))
                self.assertIn("Accept-Encoding", compressed.headers["Vary"])
                self.assertNotEqual(plain.headers["ETag"], compressed.headers["ETag"])
                self.assertEqual(
                    client.get(
                        url, headers={"If-None-Match": plain.headers["ETag"]}
                    ).status_code,
                    304,
                )
                self.assertEqual(
                    client.get(url + "bad").headers["Cache-Control"], "no-store"
                )
                if ".css?" in url:
                    self.assertIn("[hidden] { display: none !important; }", plain.text)

    def setUp(self):
        self.rows = decorate(
            [
                dict(
                    user_id=1,
                    username="=danger",
                    display_name="测试显示名",
                    model_name="claude-a",
                    total_tokens=100,
                    request_count=2,
                    input_tokens=10,
                    output_tokens=20,
                    cache_write_tokens=30,
                    cache_read_tokens=40,
                    amount=Decimal("10"),
                    group_ratio=Decimal("3.8"),
                ),
                dict(
                    user_id=1,
                    username="=danger",
                    display_name="测试显示名",
                    model_name="gpt-b",
                    total_tokens=900,
                    request_count=4,
                    input_tokens=800,
                    output_tokens=100,
                    cache_write_tokens=0,
                    cache_read_tokens=500,
                    amount=Decimal("1"),
                    group_ratio=Decimal("1"),
                ),
            ],
            {},
        )

    def test_period_inclusive_shanghai(self):
        self.assertEqual(period("2026-07-26", "2026-08-25"), (1784995200, 1787673600))
        with self.assertRaises(ValueError):
            period("2026-08-25", "2026-07-26")
        with self.assertRaises(ValueError):
            period("bad", "2026-08-25")

    def test_token_breakdown(self):
        result = totals(self.rows)
        self.assertEqual([result[k] for k in TOKEN_FIELDS], [810, 120, 540, 30])
        self.assertEqual(result["total_tokens"], 1000)
        self.assertEqual(
            set(result),
            {
                *TOKEN_FIELDS,
                "total_tokens",
                "amount",
                "users",
                "models",
                "request_count",
            },
        )

    def test_failure_counts_merge_and_keep_failure_only_dimensions(self):
        rows = [
            dict(
                user_id=1,
                username="user",
                token_id=10,
                token_name="key",
                model_name="model-a",
                total_tokens=100,
            )
        ]
        failures = [
            dict(
                user_id=1,
                username="user",
                token_id=10,
                token_name="key-new",
                model_name="model-a",
                status_code="502",
                failure_count=1,
                latest_at=2,
            ),
            dict(
                user_id=1,
                username="user",
                token_id=10,
                token_name="key-new",
                model_name="model-a",
                status_code="429",
                failure_count=3,
                latest_at=3,
            ),
            dict(
                user_id=2,
                username="failure-only",
                token_id=20,
                token_name="failed-key",
                model_name="model-b",
                status_code="503",
                failure_count=2,
                latest_at=4,
            ),
        ]
        merged = merge_failures(rows, failures, by_token=True)
        by_model = {row["model_name"]: row for row in merged}
        self.assertEqual(by_model["model-a"]["failure_codes"], {"429": 3, "502": 1})
        self.assertEqual(by_model["model-a"]["failure_count"], 4)
        self.assertEqual(by_model["model-a"]["token_name"], "key-new")
        self.assertEqual(by_model["model-b"]["request_count"], 0)
        self.assertEqual(by_model["model-b"]["total_tokens"], 0)
        self.assertEqual(by_model["model-b"]["amount"], 0)

    def test_interval_average_rates(self):
        start, end = "2026-09-01T00:00:00", "2026-09-01T00:01:59"
        result = totals(self.rows, start, end)
        self.assertEqual(result["duration_seconds"], 120)
        self.assertEqual(result["tpm"], 500)
        self.assertEqual(result["rpm"], 3)
        single = totals(self.rows[:1], start, end)
        self.assertEqual(single["tpm"], 50)
        self.assertEqual(single["rpm"], 1)
        empty = totals([], start, end)
        self.assertEqual((empty["tpm"], empty["rpm"]), (0, 0))
        second = totals(self.rows, start, start)
        self.assertEqual((second["tpm"], second["rpm"]), (60000, 360))
        day = totals(self.rows, "2026-09-01", "2026-09-01")
        self.assertEqual(day["duration_seconds"], 86400)

    def test_rankings_aggregate_users_before_sorting(self):
        other = dict(
            self.rows[0],
            user_id=2,
            username="other",
            amount=Decimal("20"),
            total_tokens=50,
        )
        result = rankings([*self.rows, other])
        self.assertEqual(
            [r["username"] for r in result["user_tokens"]], ["=danger", "other"]
        )
        self.assertEqual(
            [r["username"] for r in result["user_amount"]], ["other", "=danger"]
        )
        self.assertEqual(result["user_tokens"][0]["total_tokens"], 1000)
        self.assertEqual(result["user_tokens"][0]["display_name"], "测试显示名")
        self.assertEqual(result["model_amount"][0]["amount"], 30)

    def test_time_boundaries(self):
        a, b = period("2026-07-26T18:20:30", "2026-07-26T18:20:30")
        self.assertEqual(b - a, 1)
        self.assertEqual(a, 1784995200 + 18 * 3600 + 20 * 60 + 30)
        self.assertEqual(period("2026-07-26 18:20", "2026-07-26T18:21:00")[1] - a, 31)
        with self.assertRaises(ValueError):
            period("2026-07-26T19:00:00", "2026-07-26T18:59:59")
        with self.assertRaises(ValueError):
            period("2026-07-26T19:00:00Z", "2026-07-27")

    def test_excel_exact_time(self):
        ws = load_workbook(
            export_excel(
                [],
                "2026-07-26T18:20:30",
                "2026-07-26T19:21:31",
                usd_cny_rate=Decimal("1"),
            )
        ).active
        self.assertEqual(
            ws["B1"].value, "2026-07-26 18:20:30 至 2026-07-26 19:21:31（北京时间）"
        )

    def test_prices_missing_not_zero(self):
        options = {
            "ModelRatio": {"claude-a": 5},
            "CompletionRatio": {"claude-a": 5},
            "CacheRatio": {"claude-a": 0.1},
        }
        self.assertEqual(
            current_prices("claude-a", options),
            dict(input_price=10, output_price=50, cache_price=1, write_price=None),
        )

    def test_excel_numbers_merge_formulas_and_literal_names(self):
        ws = load_workbook(
            export_excel(
                self.rows, "2026-07-26", "2026-08-25", usd_cny_rate=Decimal("1")
            )
        ).active
        self.assertIn("A3:A4", str(ws.merged_cells))
        self.assertIn("B3:B4", str(ws.merged_cells))
        self.assertEqual(ws["A3"].data_type, "s")
        self.assertEqual(ws["A3"].value, "=danger")
        self.assertEqual(ws["B2"].value, "显示名")
        self.assertEqual(ws["B3"].value, "测试显示名")
        self.assertEqual(ws["C2"].value, "消费请求数")
        self.assertEqual(ws["K2"].value, "倍率")
        self.assertEqual(ws["E2"].value, "档位")
        self.assertEqual(ws["D3"].data_type, "s")
        self.assertEqual(ws["P3"].data_type, "n")
        self.assertEqual(ws["P5"].value, "=SUM(P3:P4)")
        for col in "CFGHIJP":
            self.assertEqual(ws[f"{col}3"].data_type, "n")
            self.assertEqual(ws[f"{col}5"].value, f"=SUM({col}3:{col}4)")
        self.assertEqual(ws.max_column, 16)
        self.assertNotIn("计价非缓存输入Token", [c.value for c in ws[2]])

    def test_export_external_text_merging_and_formula_boundaries_across_sheets(self):
        rows = []
        for owner, count in [(11, 2), (12, 1), (13, 3)]:
            for index in range(count):
                rows.append(
                    dict(
                        self.rows[0],
                        user_id=owner,
                        username=f"=account-{owner}",
                        display_name="#N/A",
                        model_name=f"=provider-{index}",
                        tier_name="=1+1",
                        token_id=owner,
                        token_name="=SUM(A1:A2)",
                        pricing_mode="expression",
                        price_tiers=[
                            dict(
                                name="=tier",
                                condition="=condition",
                                input_price=Decimal("0.125"),
                                output_price=Decimal("3"),
                                cache_price=None,
                                write_price=None,
                            )
                        ],
                        input_price=Decimal("0.125"),
                        amount=Decimal("0.000012"),
                    )
                )
        book = load_workbook(
            export_excel(
                rows,
                "2026-01-01",
                "2026-01-31",
                usd_cny_rate=Decimal("7.3"),
                filtered=True,
                by_token=True,
            )
        )
        details = book.active
        self.assertEqual(
            {str(r) for r in details.merged_cells.ranges},
            {"C1:R1", "A3:A4", "B3:B4", "A6:A8", "B6:B8"},
        )
        self.assertEqual(details.auto_filter.ref, "A2:R8")
        self.assertEqual(details.freeze_panes, "F3")
        for cell in ("A3", "B3", "D3", "E3", "R3"):
            self.assertEqual(details[cell].data_type, "s")
        self.assertEqual(details["B3"].value, "#N/A")
        self.assertEqual(details["P9"].value, "=SUM(P3:P8)")
        self.assertEqual(details["P9"].data_type, "f")
        self.assertEqual(details["P3"].value, 0.0000876)
        self.assertEqual(details["L3"].value, 0.9125)
        for title in ("模型消费", "用户消费", "用户Token用量"):
            self.assertEqual(book[title]["B3"].data_type, "s")
        for cell in ("A3", "B3", "C3"):
            self.assertEqual(book["表达式价格"][cell].data_type, "s")
        self.assertEqual(book["表达式价格"]["D3"].value, 0.9125)
        self.assertEqual(book["区间汇总"]["B3"].value, "='用户模型用量'!P9")

    def test_excel_ranking_sheets(self):
        wb = load_workbook(
            export_excel(
                self.rows, "2026-07-26", "2026-08-25", usd_cny_rate=Decimal("1")
            )
        )
        self.assertEqual(
            wb.sheetnames,
            ["用户模型用量", "模型消费", "用户Token用量", "用户消费", "区间汇总"],
        )
        self.assertEqual(wb["用户Token用量"]["C3"].value, "测试显示名")
        self.assertEqual(wb["用户Token用量"]["D3"].value, 1000)
        self.assertEqual(wb["用户消费"]["C3"].value, "测试显示名")
        self.assertEqual(wb["用户消费"]["D3"].value, 11)
        self.assertEqual(wb["用户消费"]["B3"].data_type, "s")
        self.assertEqual(wb["用户消费"]["C3"].data_type, "s")
        self.assertEqual(wb["用户消费"]["D4"].value, "=SUM(D3:D3)")
        summary = wb["区间汇总"]
        self.assertEqual(summary["B4"].value, "='用户模型用量'!F5")
        self.assertEqual(summary["B9"].value, "='用户模型用量'!C5")
        self.assertEqual(summary["B11"].value, "=B4/B10")
        self.assertEqual(summary["B12"].value, "=B9/B10")

    def test_empty_excel_no_circular_formula(self):
        ws = load_workbook(
            export_excel([], "2026-07-26", "2026-08-25", usd_cny_rate=Decimal("1"))
        ).active
        self.assertEqual(ws["F3"].value, 0)
        self.assertEqual(ws["P3"].value, 0)

    def test_optional_columns_do_not_change_excel_or_query_failures(self):
        with (
            patch("new_api_cockpit.app.request_identity", side_effect=fixture_identity),
            patch("new_api_cockpit.app.load_report", return_value=self.rows) as load,
        ):
            books = []
            for suffix in ["", "&include_failures=0", "&include_failures=1", "&dev=2"]:
                response = app.test_client().get(
                    "/cockpit/api/statistics/export?start=2026-07-26&end=2026-08-25"
                    + suffix,
                    auth=session_auth("test_admin"),
                )
                self.assertEqual(response.status_code, 200)
                wb = load_workbook(BytesIO(response.data))
                self.assertEqual(wb.active.max_column, 16)
                books.append([[list(row) for row in ws.values] for ws in wb.worksheets])
                self.assertNotIn("include_failures", load.call_args.kwargs)
                response.close()
            self.assertTrue(all(book == books[0] for book in books[1:]))

    def test_failure_aggregation_requires_explicit_selection_on_all_report_routes(self):
        routes = [
            ("usage", "load_report", {"by_token": False}),
            ("usage/by-token", "load_report", {"by_token": True}),
            (
                "usage/by-selection&token_id=1&group=default",
                "load_report",
                {"by_token": False, "token_ids": [1], "groups": ["default"]},
            ),
            ("usage/tokens", "load_token_options", {}),
            ("usage/groups", "load_group_options", {}),
        ]
        with patch(
            "new_api_cockpit.app.request_identity", side_effect=fixture_identity
        ):
            for route, loader, kwargs in routes:
                path, _, filters = route.partition("&")
                for flag in (
                    "",
                    "&include_failures=0",
                    "&dev=1",
                    "&dev=2",
                    "&include_failures=1",
                ):
                    with (
                        self.subTest(route=route, flag=flag),
                        patch("new_api_cockpit.app." + loader, return_value=[]) as load,
                    ):
                        response = app.test_client().get(
                            "/cockpit/api/statistics/"
                            + path
                            + "?start=2026-07-26&end=2026-08-25&"
                            + filters
                            + flag,
                            auth=session_auth("test_admin"),
                        )
                        self.assertEqual(response.status_code, 200)
                        expected = dict(kwargs)
                        if route == "usage":
                            expected["currency_display"] = ANY
                        if flag == "&include_failures=1":
                            expected["include_failures"] = True
                        load.assert_called_once_with(
                            "2026-07-26", "2026-08-25", **expected
                        )
                        response.close()

    def test_auth_and_user_model_filters(self):
        with patch(
            "new_api_cockpit.app.request_identity",
            side_effect=lambda: (
                user
                if (user := fixture_identity()) and user["username"] == "test_admin"
                else None
            ),
        ):
            client = app.test_client()
            self.assertEqual(
                client.get("/cockpit/api/statistics/usage").status_code, 401
            )
            with patch(
                "new_api_cockpit.app.load_report", return_value=deepcopy(self.rows)
            ):
                response = client.get(
                    "/cockpit/api/statistics/usage?start=2026-07-26&end=2026-08-25",
                    auth=session_auth("test_admin"),
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json["totals"]["amount"], "11")
                self.assertEqual(response.json["totals"]["request_count"], 6)
                response = client.get(
                    "/cockpit/api/statistics/usage?user=absent&start=2026-07-26&end=2026-08-25",
                    auth=session_auth("test_admin"),
                )
                self.assertEqual(response.json["rows"], [])
                self.assertEqual(response.json["totals"]["rpm"], "0")
                response = client.get(
                    "/cockpit/api/statistics/usage?model=gpt-b&start=2026-07-26&end=2026-08-25",
                    auth=session_auth("test_admin"),
                )
                self.assertEqual(len(response.json["rows"]), 1)
                self.assertEqual(response.json["rows"][0]["model_name"], "gpt-b")
                self.assertEqual(response.json["totals"]["amount"], "1")
                response = client.get(
                    "/cockpit/api/statistics/export?user=%3Ddanger&model=claude-a&start=2026-07-26&end=2026-08-25",
                    auth=session_auth("test_admin"),
                )
                workbook = load_workbook(BytesIO(response.data))
                self.assertEqual(workbook.active["D3"].value, "claude-a")
                self.assertEqual(workbook.active.max_row, 4)
            self.assertEqual(
                client.get(
                    "/cockpit/statistics/", auth=session_auth("admin")
                ).status_code,
                302,
            )

    def test_token_detail_endpoint_is_separate_from_excel(self):
        token_rows = [dict(self.rows[0], token_id=7, token_name="key-a")]
        with (
            patch("new_api_cockpit.app.request_identity", side_effect=fixture_identity),
            patch("new_api_cockpit.app.load_report", return_value=token_rows) as load,
        ):
            response = app.test_client().get(
                "/cockpit/api/statistics/usage/by-token?start=2026-07-26&end=2026-08-25",
                auth=session_auth("test_admin"),
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["rows"][0]["token_name"], "key-a")
            load.assert_called_once_with("2026-07-26", "2026-08-25", by_token=True)

    def test_token_group_options_and_filtered_summary_endpoints(self):
        token_rows = [dict(token_id=7, token_name="key-a")]
        with (
            patch("new_api_cockpit.app.request_identity", side_effect=fixture_identity),
            patch(
                "new_api_cockpit.app.load_token_options", return_value=token_rows
            ) as options,
            patch(
                "new_api_cockpit.app.load_group_options",
                return_value=[{"group_name": "auto"}],
            ) as groups,
            patch("new_api_cockpit.app.load_report", return_value=self.rows) as load,
        ):
            client = app.test_client()
            response = client.get(
                "/cockpit/api/statistics/usage/tokens?start=2026-07-26&end=2026-08-25",
                auth=session_auth("test_admin"),
            )
            self.assertEqual(response.json["rows"], token_rows)
            options.assert_called_once_with("2026-07-26", "2026-08-25")
            response = client.get(
                "/cockpit/api/statistics/usage/groups?start=2026-07-26&end=2026-08-25",
                auth=session_auth("test_admin"),
            )
            self.assertEqual(response.json["rows"], [{"group_name": "auto"}])
            groups.assert_called_once_with("2026-07-26", "2026-08-25")
            response = client.get(
                "/cockpit/api/statistics/usage/by-selection?start=2026-07-26&end=2026-08-25&token_id=9&token_id=7&group=auto&by_token=1",
                auth=session_auth("test_admin"),
            )
            self.assertEqual(response.status_code, 200)
            load.assert_called_once_with(
                "2026-07-26",
                "2026-08-25",
                by_token=True,
                token_ids=[7, 9],
                groups=["auto"],
            )
            response = client.get(
                "/cockpit/api/statistics/usage/by-selection?start=2026-07-26&end=2026-08-25&token_id=bad",
                auth=session_auth("test_admin"),
            )
            self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
