"""Budget ledger: one lossless storage scale, one site quote per presentation."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext

import psycopg
from flask import g, has_request_context
from psycopg.rows import dict_row

from . import currency_display
from .money import QUOTA_PER_USD, SiteMoney

# The monitor's numeric(24,6) columns encode two millionths per quota.
# This is a fixed storage scale, NOT the site's configurable quota per USD.
LEDGER_SCALE = Decimal(QUOTA_PER_USD)
STEP = Decimal("0.000001")
ALERT_FIELDS = ("budget", "spent", "remaining", "threshold")


class QuoteChanged(ValueError):
    """The form no longer describes the current site's conversion."""


def stored_quota(quota):
    """Keep every raw quota exactly, including when the site divisor changes."""
    return Decimal(quota) / LEDGER_SCALE


@dataclass(frozen=True)
class LedgerMoney:
    site: SiteMoney
    display: dict
    name: str

    @classmethod
    def from_options(cls, options):
        site, display = currency_display.site_and_settings(options)
        name = (options.get("SystemName") or "").strip() or "New API"
        return cls(site, display, name)

    @property
    def currency(self):
        return self.display["default_currency"] if self.site.usd_cny_rate else "USD"

    def amounts(self, row, fields, currency):
        # Convert only after aggregation. In particular, never subtract rounded
        # display values to recover the remainder or a historical difference.
        with localcontext(prec=60):
            return {
                key: self.site.convert(
                    Decimal(row[key]) * LEDGER_SCALE / self.site.quota_per_unit,
                    "USD",
                    currency,
                )
                if row.get(key) is not None
                else None
                for key in fields
            }

    def view(self, row, *fields):
        currencies = ("USD", "CNY") if self.site.usd_cny_rate else ("USD",)
        return dict(row, amounts={c: self.amounts(row, fields, c) for c in currencies})

    def setting(self, value, currency, quote):
        if currency not in ("USD", "CNY"):
            raise ValueError("预算和报警阈值请使用 RMB 或 USD。")
        if not self.site.matches(quote, currency):
            raise QuoteChanged("站点换算配置已变化，请重新打开余额设置。")
        # A monitoring budget is not a wallet adjustment. Its only rounding is
        # to the precision of the budget column, not an integer wallet quota.
        with localcontext(prec=60):
            raw = (
                self.site.convert(value, currency, "USD")
                * self.site.quota_per_unit
                / LEDGER_SCALE
            )
            if raw >= 10**18:
                raise ValueError("金额超过账本存储上限。")
            result = raw.quantize(STEP, rounding=ROUND_HALF_UP)
            if result >= 10**18 or (value and not result):
                raise ValueError("金额超出账本可保存的精度或范围。")
            return result

    def status(self, data):
        state = data["state"]
        if state:
            historical, current = (
                state.get("archived_amount"),
                state.get("current_amount"),
            )
            spent = (
                historical + current
                if historical is not None and current is not None
                else None
            )
            state = self.view(
                dict(state, spent=spent),
                "archived_amount",
                "current_amount",
                "spent",
                "remaining",
            )
        return dict(
            data,
            currency_display=self.display,
            settings=self.view(data["settings"], "budget", "threshold"),
            state=state,
            months=[self.view(row, "amount") for row in data["months"]],
            alerts=[self.view(row, *ALERT_FIELDS) for row in data["alerts"]],
        )


def load():
    """Use only this site's options. No model calls or shared rate cache."""
    if has_request_context() and "ledger_money" in g:
        return g.ledger_money
    with psycopg.connect(
        connect_timeout=8,
        row_factory=dict_row,
        options="-c default_transaction_read_only=on -c statement_timeout=10000",
    ) as conn:
        rows = conn.execute(
            "SELECT key,value FROM options WHERE key=ANY(%s)",
            ([*currency_display.DISPLAY_OPTIONS, "SystemName"],),
        )
        ledger = LedgerMoney.from_options({r["key"]: r["value"] for r in rows})
    if has_request_context():
        # A manual check may also send notifications and return an API result.
        g.ledger_money = ledger
    return ledger


def status(data):
    return load().status(data) if data.get("configured") else data
