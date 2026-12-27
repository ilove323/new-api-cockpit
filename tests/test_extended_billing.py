"""Price reconstruction never changes the source ledger. Synthetic logs only."""

import base64
from decimal import Decimal as D
import json
import unittest
from openpyxl import load_workbook

from new_api_cockpit import report
from new_api_cockpit.expression_prices import parse_prices
from new_api_cockpit.metadata_fallback import aggregate


def log(expr, name="base", **meta):
    other = dict(
        expr_b64=base64.b64encode(expr.encode()).decode(),
        matched_tier=name,
        group_ratio=2,
        **meta,
    )
    return dict(
        user_id=12,
        username="demo",
        token_id=1,
        token_name="sample",
        group_name="grp",
        created_at=1,
        id=1,
        model_name="m",
        prompt_tokens=100,
        completion_tokens=20,
        quota=10000,
        other=json.dumps(other),
    )


def rows(records, current, plugin=None):
    options = {
        "billing_setting.billing_mode": {"m": "tiered_expr"},
        "billing_setting.billing_expr": {"m": current},
    }
    if plugin:
        options["billing_setting.plugin_billing_expr"] = plugin
    return report.decorate(aggregate(records, False), options)


class ExtendedBilling(unittest.TestCase):
    def test_three_tiers_long_cache_and_media(self):
        expr = 'v1: len <= 272000 ? tier("base", p*8 + cr*.4 + cc*10 + cc12h*20 + ai*8 + c*40) : len<512000 ? tier("plus",p*16+c*60) : tier("large",p*24+c*80)'
        bucket = log(
            expr,
            cache_tokens=10,
            cache_write_tokens=8,
            cache_creation_tokens_12h=3,
            audio_input=4,
        )
        (row,) = rows([bucket], expr)
        self.assertEqual(
            [x["name"] for x in row["price_tiers"]], ["base", "plus", "large"]
        )
        self.assertEqual(row["tier_name"], "base")
        self.assertEqual((row["write_short_tokens"], row["write_12h_tokens"]), (5, 3))
        self.assertEqual(
            row["cost_formula"]["calculated"],
            D(78 * 8 + 4 + 50 + 60 + 32 + 800) * 2 / 1000000,
        )
        self.assertEqual(row["amount"], D(".02"))
        book = load_workbook(
            report.export_excel(
                [row], "2026-12-01", "2026-12-02", usd_cny_rate=D("7.2"), by_token=True
            )
        )
        sheet = book.active
        cols = dict(zip(*(list(sheet.values)[1:3])))
        self.assertEqual(cols["12小时缓存写入价格（元/M）"], 144)
        self.assertEqual(cols["音频输入价格（元/M）"], 57.6)
        self.assertEqual(sheet["P3"].value, 0.144)
        self.assertEqual(sheet["P4"].value, "=SUM(P3:P3)")
        self.assertEqual(book["表达式价格"]["J3"].value, 144)
        self.assertEqual(book["表达式价格"]["H5"].value, "已拆分")
        self.assertEqual(row["write_12h_price"], 20)

    def test_equivalent_ratio_and_expression_stay_separate(self):
        expr = 'len <= 200 ? tier("a",p*2+c*10+cr*0.2+cc*2.5) : tier("b",p*4+c*20)'
        direct = log(expr, "a", cache_tokens=3, cache_write_tokens=2)
        legacy = dict(
            direct,
            id=2,
            other=json.dumps(
                dict(
                    model_price=-1,
                    model_ratio=1,
                    completion_ratio=5,
                    cache_ratio=0.1,
                    group_ratio=2,
                    cache_creation_ratio_5m=1.25,
                    cache_tokens=3,
                    cache_write_tokens=2,
                )
            ),
        )
        for expression, name in [(expr, "a"), ("p*2+c*10+cr*0.2+cc*2.5", "")]:
            direct = log(expression, name, cache_tokens=3, cache_write_tokens=2)
            result = rows([direct, legacy, dict(legacy, id=3)], expression)
            self.assertEqual(len(result), 2)
            split = {r["billing_method"]: r for r in result}
            self.assertEqual(split["ratio"]["request_count"], 2)
            self.assertEqual(split["expression"]["request_count"], 1)
            self.assertEqual(split["expression"]["historical_tier"], name)
            self.assertEqual(split["ratio"]["historical_tier"], "")
            self.assertIsNone(split["ratio"]["price_condition"])
            self.assertEqual(report.totals(result)["amount"], D("0.06"))
            self.assertEqual(
                sum(r["cost_formula"]["calculated"] for r in result), D("0.0023736")
            )
            sheet = load_workbook(
                report.export_excel(
                    result, "2026-12-01", "2026-12-01", usd_cny_rate=D(1)
                )
            ).active
            index = [c.value for c in sheet[2]].index("计费方式")
            self.assertCountEqual(
                [sheet[i][index].value for i in (3, 4)], ["倍率计费", "表达式计费"]
            )

    def test_changed_long_price_splits_and_preserves_quota(self):
        current = 'tier("base",p*1+c*2+cc*3+cc1h*6)'
        old = current.replace("cc1h*6", "cc1h*7")
        result = rows(
            [
                log(v, cache_write_tokens=10, cache_creation_tokens_1h=4)
                for v in [current, old]
            ],
            current,
        )
        self.assertEqual(len(result), 2)
        self.assertEqual(
            result[0]["cost_formula"]["calculated"],
            D(90 + 40 + 6 * 3 + 4 * 6) * 2 / 1000000,
        )
        self.assertEqual(result[1]["write_1h_price"], 7)
        self.assertEqual(result[1]["tier_name"], "-")
        self.assertEqual(report.totals(result)["amount"], D(".04"))

    def test_long_lived_default_is_not_short_price(self):
        expr = 'tier("base",p*2+c*3+cc*5)'
        (row,) = rows(
            [
                log(
                    expr,
                    cache_write_tokens=10,
                    cache_creation_tokens_1h=4,
                    cache_creation_tokens_12h=2,
                )
            ],
            expr,
        )
        self.assertEqual(
            row["cost_formula"]["calculated"],
            D(90 * 2 + 60 + 4 * 5 + 4 * 8 + 2 * 10) * 2 / 1000000,
        )

    def test_official_image_cache_normalized_log(self):
        expr = 'tier("base",p*1+c*2+img*3+img_cr*4+img_o*5+cr*6+ai*7+ao*8)'
        bt = dict(
            p=60,
            c=10,
            cr=5,
            cc=0,
            cc1h=0,
            cc12h=0,
            img=20,
            img_cr=10,
            img_o=7,
            ai=5,
            ao=3,
        )
        (row,) = rows([log(expr, cache_tokens=15, billing_tokens=bt)], expr)
        self.assertEqual(row["total_tokens"], 120)
        self.assertEqual(
            row["cost_formula"]["calculated"],
            D(60 + 20 + 60 + 40 + 35 + 30 + 35 + 24) * 2 / 1000000,
        )

    def test_fixed_image_rules_and_task_prices(self):
        expr = 'tier("base",fixed(0.12))*image_count*(param("quality") == "hd" ? 2 : 1)'
        (row,) = rows(
            [
                log(
                    expr,
                    image_count=3,
                    billing_unit="request",
                    fixed_price=".12",
                    request_rules=[dict(cond="hd", matched=True, multiplier=2)],
                )
            ],
            expr,
        )
        self.assertEqual(row["cost_formula"]["calculated"], D("1.44"))
        self.assertEqual(row["billing_unit"], "image")
        self.assertIsNone(row["input_price"])
        task = 'tier("base",u("seconds") * 0.2)'
        (row,) = rows(
            [
                log(
                    task,
                    usage_facts={"seconds": 5},
                    admin_info={"task_plugin": {"key": "clip"}},
                )
            ],
            expr,
            {"clip::m": task},
        )
        self.assertEqual(row["task_plugin"], "clip")
        self.assertEqual(row["price_tiers"][0]["billing_unit"], "task")
        self.assertEqual(row["cost_formula"]["calculated"], 2)

    def test_dynamic_and_unsupported_never_lose_quota(self):
        for expr in (
            'tier("base",max(p*3,100))',
            'tier("base",p*2+new_unit*5)',
            'tier("base",p*2+fixed(1))',
            'tier("base",__import__("os"))',
        ):
            (row,) = rows([log(expr)], expr)
            self.assertIsNone(row["cost_formula"]["calculated"])
            self.assertNotEqual(row["pricing_status"], "已拆分")
            self.assertEqual(row["amount"], D(".02"))
        self.assertIn("new_unit", parse_prices('tier("base",p*2+new_unit*5)')[1])
