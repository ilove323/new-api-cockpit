"""Site-local currency snapshot. No I/O, global rate cache or balance mutations."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext

QUOTA_PER_USD = 500_000
# Same per-user adjustment ceiling as the existing quota endpoint, in base units.
MAX_ADJUSTMENT_QUOTA = 1_000_000_000 * QUOTA_PER_USD
# New API operation_setting/payment_setting_old.go. Only absent settings inherit it.
NEW_API_DEFAULT_USD_CNY_RATE = Decimal("7.3")
_MISSING = object()
_ONE = Decimal(1)


def _decimal(value: object) -> Decimal:
    """Bound both the coefficient and exponent before expanding a decimal."""
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError("金额必须为十进制数。")
    try:
        if isinstance(value, str) and (len(value) > 128 or "_" in value):
            raise ValueError
        number = Decimal(value)
        # Keep the coefficient bounded and reject exponents so small that
        # a valid-looking rate could become zero in the browser.
        if (
            not number.is_finite()
            or not -323 <= number.adjusted() <= 128
            or len(number.as_tuple().digits) > 128
        ):
            raise ValueError
    except (InvalidOperation, ValueError):
        raise ValueError("金额无效或超出范围。") from None
    return number


def rate_value(raw) -> Decimal | None:
    """An invalid stored value disables RMB; it never selects a fallback rate."""
    try:
        # Older display callers also supplied JSON numbers rather than DB text.
        rate = _decimal(str(raw) if isinstance(raw, float) else raw)
    except ValueError:
        return None
    return rate if 0 < rate <= 1_000_000 else None


def quota_unit(raw: object) -> Decimal:
    """A stored unit is a divisor, not the USD/CNY exchange rate."""
    try:
        value = _decimal(raw)
        if value > 0:
            return value
    except ValueError:
        pass
    raise ValueError("站点 QuotaPerUnit 无效，请检查每美元额度设置。")


@dataclass(frozen=True, slots=True)
class SiteMoney:
    """Reuse one immutable quote from the current site's existing options read."""

    usd_cny_rate: Decimal | None
    rate_source: str = "USDExchangeRate"
    quota_per_unit: Decimal = Decimal(QUOTA_PER_USD)

    @classmethod
    def from_options(cls, options: Mapping[str, object]) -> "SiteMoney":
        raw = options.get("USDExchangeRate", _MISSING)
        unit = quota_unit(options.get("QuotaPerUnit", QUOTA_PER_USD))
        if raw is _MISSING:
            return cls(NEW_API_DEFAULT_USD_CNY_RATE, "new_api_default", unit)
        return cls(rate_value(raw), quota_per_unit=unit)

    def _rate(self, currency: str) -> Decimal:
        if currency == "USD":
            return _ONE
        if currency not in ("CNY", "RMB"):
            raise ValueError("请选择 USD 或 RMB。")
        if self.usd_cny_rate is None:
            raise ValueError("站点 USDExchangeRate 无效，无法换算人民币。")
        return self.usd_cny_rate

    def usd_to_cny(self, usd: Decimal) -> Decimal:
        """Bulk read path for already numeric report amounts and unit prices."""
        return usd * self._rate("CNY")

    def quote(self):
        return {
            "quota_per_unit": str(self.quota_per_unit),
            "usd_cny_rate": str(self.usd_cny_rate)
            if self.usd_cny_rate is not None
            else None,
        }

    def matches(self, quote, currency):
        """Compare the effective inputs, not client-computed units or rounded labels."""
        if not isinstance(quote, dict):
            return False
        try:
            return _decimal(quote.get("quota_per_unit")) == self.quota_per_unit and (
                currency == "USD"
                or _decimal(quote.get("usd_cny_rate")) == self.usd_cny_rate
            )
        except ValueError:
            return False

    def convert(self, amount: str | int | Decimal, source: str, target: str) -> Decimal:
        """Display only. Keep the original amount and currency for submission."""
        value = _decimal(amount)
        src, dst = self._rate(source), self._rate(target)
        if src == dst:
            return value
        with localcontext(
            prec=max(38, len(value.as_tuple().digits) + len(dst.as_tuple().digits))
        ):
            return self.usd_to_cny(value) if source == "USD" else value / src

    def from_quota(self, units: int, currency: str) -> Decimal:
        """Read balances and charges, including negative balances and zero."""
        if type(units) is not int:
            raise ValueError("配额必须为整数。")
        with localcontext(prec=38):
            usd = Decimal(units) / self.quota_per_unit
        return self.convert(usd, "USD", currency)

    def to_quota(self, amount: str | int | Decimal, currency: str) -> int:
        """Positive adjustment magnitude. The caller applies add/subtract once."""
        value = _decimal(amount)
        if value <= 0:
            raise ValueError("调整金额必须大于零。")
        # Divide two exact decimals as integer ratios. Rounding an intermediate
        # USD value could turn a fraction just below a half step into a tie.
        value_n, value_d = value.as_integer_ratio()
        rate_n, rate_d = self._rate(currency).as_integer_ratio()
        unit_n, unit_d = self.quota_per_unit.as_integer_ratio()
        numerator = value_n * unit_n * rate_d
        denominator = value_d * unit_d * rate_n
        if not denominator <= numerator <= MAX_ADJUSTMENT_QUOTA * denominator:
            raise ValueError("调整金额不足一个配额单位或超过单人上限。")
        units, remainder = divmod(numerator, denominator)
        return units + int(2 * remainder >= denominator)


def explicit_amount(data: Mapping) -> bool:
    """Never silently reinterpret a partial/mixed currency request as legacy."""
    explicit = any(k in data for k in ("amount", "currency", "quote"))
    if explicit and "amount_yuan" in data:
        raise ValueError("不能同时使用 amount_yuan 和币种金额。")
    return explicit


@dataclass(frozen=True, slots=True)
class Adjustment:
    """Positive per-target amount; direction is applied by the caller exactly once."""

    amount: Decimal
    currency: str
    site: SiteMoney
    units: int

    @classmethod
    def parse(cls, data: Mapping, site: SiteMoney, *, allow_zero=False):
        currency = data.get("currency")
        if currency not in ("CNY", "USD") or "amount_yuan" in data:
            raise ValueError("请明确指定 USD 或 CNY 和对应的金额。")
        value = _decimal(data.get("amount"))
        if not value and allow_zero:
            site._rate(currency)
            return cls(Decimal(0), currency, site, 0)
        if value > 1_000_000_000:
            raise ValueError("金额超出单人上限。")
        return cls(value, currency, site, site.to_quota(value, currency))

    def snapshot(self):
        return {
            "amount": str(self.amount),
            "currency": self.currency,
            "amount_units": self.units,
            "quote": self.site.quote(),
        }
