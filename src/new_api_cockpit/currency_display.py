"""Presentation-only USD/RMB conversion; never reprice or write source charges."""

from decimal import Decimal

from .expression_prices import PRICE_FIELDS
from .money import NEW_API_DEFAULT_USD_CNY_RATE, SiteMoney, rate_value

__all__ = [
    "NEW_API_DEFAULT_USD_CNY_RATE",
    "rate_value",
    "site_and_settings",
    "read_site",
    "audit_quote",
    "settings",
    "rmb_rows",
]

DISPLAY_OPTIONS = (
    "general_setting.quota_display_type",
    "USDExchangeRate",
    "QuotaPerUnit",
)


def site_and_settings(options):
    """Use one validated site quote for both conversion and UI metadata."""
    site = SiteMoney.from_options(options)
    # New API defaults to USD. Neither TOKENS nor a custom currency is RMB.
    display = options.get("general_setting.quota_display_type")
    return site, {
        "base_currency": "USD",
        "default_currency": "CNY" if display == "CNY" else "USD",
        "quota_per_unit": site.quota_per_unit,
        "usd_cny_rate": site.usd_cny_rate,
        "rate_source": site.rate_source,
    }


def settings(options):
    return site_and_settings(options)[1]


def read_site(conn):
    """Read only currency options, on the caller's source connection."""
    rows = conn.execute(
        "SELECT key, value FROM options WHERE key = ANY(%s)",
        (list(DISPLAY_OPTIONS),),
    ).fetchall()
    return site_and_settings({row["key"]: row["value"] for row in rows})


def audit_quote(conn):
    """Fixed-unit instructions never depend on an exchange rate."""
    try:
        site, _ = read_site(conn)
    except ValueError:
        return None
    return site.quote()


def rmb_rows(rows, rate):
    """Copy only exported money fields; tokens, ratios and original DTOs survive."""
    site = SiteMoney(rate_value(rate))
    if site.usd_cny_rate is None:
        raise ValueError(
            "站点 USDExchangeRate 无效，无法导出 RMB，请先修正汇率。"
        ) from None

    def convert(value):
        if value is None:
            return None
        return site.usd_to_cny(
            value if isinstance(value, Decimal) else Decimal(str(value))
        )

    prices = (*PRICE_FIELDS, "fixed_price")

    def rates(row):
        return {
            name: convert(price)
            for name, price in (row.get("task_rates") or {}).items()
        }

    result = []
    for row in rows:
        copied = dict(row)
        for key in (*prices, "amount"):
            if key in row:
                copied[key] = convert(row[key])
        if "task_rates" in row:
            copied["task_rates"] = rates(row)
        if "price_tiers" in row:
            copied["price_tiers"] = [
                dict(
                    tier,
                    task_rates=rates(tier),
                    **{key: convert(tier.get(key)) for key in prices},
                )
                for tier in row["price_tiers"] or []
            ]
        result.append(copied)
    return result
