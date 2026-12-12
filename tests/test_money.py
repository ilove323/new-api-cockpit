"""Currency and quota boundaries. No database, HTTP client or live balance writes."""

from decimal import Decimal, localcontext
from unittest import TestCase

from new_api_cockpit import currency_display
from new_api_cockpit.money import SiteMoney


class SiteMoneyTest(TestCase):
    def setUp(self):
        self.site = SiteMoney.from_options({"USDExchangeRate": "7.30"})

    def test_same_quota_different_sites_and_rate_change_between_requests(self):
        options = {"USDExchangeRate": "7.00", "Price": "2"}
        other = SiteMoney.from_options(options)
        options["USDExchangeRate"] = "6.90"
        updated = SiteMoney.from_options(options)
        for site, expected in ((self.site, 730), (other, 700), (updated, 690)):
            with self.subTest(expected=expected):
                self.assertEqual(site.from_quota(50_000_000, "USD"), 100)
                self.assertEqual(site.from_quota(50_000_000, "CNY"), expected)
                self.assertEqual(site.to_quota(str(expected), "CNY"), 50_000_000)

    def test_only_an_absent_rate_uses_the_default(self):
        default = SiteMoney.from_options({"Price": "3"})
        self.assertEqual(default.from_quota(500_000, "CNY"), Decimal("7.3"))
        self.assertEqual(default.rate_source, "new_api_default")
        for bad in (None, "", "0", "-2", "NaN", "Infinity", "1e-9999999", "oops"):
            with self.subTest(rate=bad):
                site = SiteMoney.from_options({"USDExchangeRate": bad})
                self.assertEqual(site.rate_source, "USDExchangeRate")
                self.assertEqual(site.from_quota(500_000, "USD"), 1)
                self.assertEqual(site.to_quota("1", "USD"), 500_000)
                with self.assertRaises(ValueError):
                    site.from_quota(500_000, "CNY")
                with self.assertRaises(ValueError):
                    site.to_quota("1", "RMB")

    def test_same_number_in_two_currencies_is_not_the_same_adjustment(self):
        self.assertEqual(self.site.to_quota("100", "RMB"), 6_849_315)
        self.assertEqual(self.site.to_quota("100", "USD"), 50_000_000)
        # The direction is applied by the caller, never via a negative input.
        self.assertEqual(
            self.site.to_quota("730", "CNY"), self.site.to_quota("100", "USD")
        )

    def test_site_quota_per_dollar_is_separate_from_the_exchange_rate(self):
        site = SiteMoney.from_options(
            {"QuotaPerUnit": "1000000", "USDExchangeRate": "7"}
        )
        self.assertEqual(site.from_quota(1_000_000, "CNY"), 7)
        self.assertEqual(site.to_quota("7", "CNY"), 1_000_000)
        self.assertEqual(site.to_quota("1", "USD"), 1_000_000)
        self.assertEqual(site.convert("2", "USD", "CNY"), 14)
        for raw in ("0", "-1", "bad", "NaN"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                SiteMoney.from_options({"QuotaPerUnit": raw})

    def test_display_accepts_negative_balances_and_does_not_round_small_values(self):
        self.assertEqual(self.site.from_quota(-500_000, "CNY"), Decimal("-7.30"))
        self.assertEqual(self.site.from_quota(0, "USD"), 0)
        self.assertEqual(self.site.from_quota(1, "RMB"), Decimal("0.0000146"))
        self.assertEqual(self.site.convert("0.0049", "USD", "CNY"), Decimal("0.03577"))
        self.assertEqual(self.site.convert("730", "CNY", "USD"), 100)

    def test_existing_numeric_export_and_quota_snapshot_agree_on_cny(self):
        # Existing report callers can supply JSON numbers. Preserve decimal text
        # rather than importing the binary representation of 0.1 into Decimal.
        data = [{"amount": 0.1, "input_price": "0.0049", "write_price": None}]
        row = currency_display.rmb_rows(data, 7.3)[0]
        self.assertEqual(row["amount"], self.site.from_quota(50_000, "CNY"))
        self.assertEqual(row["input_price"], Decimal("0.03577"))
        self.assertIsNone(row["write_price"])

    def test_unrounded_conversions_preserve_quota_but_display_labels_do_not(self):
        # ¥100 displays as $13.70 but $13.70 entered as a new value is ¥100.01.
        usd = self.site.convert("100", "CNY", "USD")
        self.assertEqual(f"{usd:.2f}", "13.70")
        self.assertEqual(self.site.to_quota("13.70", "USD"), 6_850_000)
        for _ in range(10):
            cny = self.site.convert(usd, "USD", "CNY")
            usd = self.site.convert(cny, "CNY", "USD")
        self.assertEqual(self.site.to_quota(usd, "USD"), 6_849_315)
        self.assertEqual(self.site.to_quota(cny, "CNY"), 6_849_315)

    def test_half_a_quota_step_rounds_up_only_at_the_final_step(self):
        # At 7.30, 1.5 quota is exactly ¥0.0000219. A rounded intermediate
        # division would make the value just below this boundary indistinguishable.
        with localcontext() as ctx:
            ctx.prec = 6
            self.assertEqual(
                self.site.to_quota("0.00002189999999999999999999999999", "CNY"), 1
            )
            self.assertEqual(self.site.to_quota("0.0000219", "CNY"), 2)
            self.assertEqual(self.site.to_quota("0.000003", "USD"), 2)

    def test_adjustment_bounds_apply_to_the_actual_quota_before_rounding(self):
        self.assertEqual(self.site.to_quota("0.0000146", "CNY"), 1)
        self.assertEqual(self.site.to_quota("7300000000", "CNY"), 500_000_000_000_000)
        for value, currency in (
            ("0.00001459", "CNY"),
            ("0.0000019", "USD"),
            ("7300000000.000001", "CNY"),
            ("1000000000.0000001", "USD"),
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.site.to_quota(value, currency)

    def test_ambiguous_or_invalid_writes_cannot_turn_into_quota(self):
        for value in (
            None,
            True,
            0.1,
            "",
            "0",
            "-1",
            "NaN",
            "sNaN",
            "Infinity",
            "1e9999999",
            "1e-9999999",
            "9" * 1000,
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.site.to_quota(value, "USD")
        for unit in ("", None, "EUR", "QUOTA"):
            with self.subTest(unit=unit), self.assertRaises(ValueError):
                self.site.to_quota("100", unit)
