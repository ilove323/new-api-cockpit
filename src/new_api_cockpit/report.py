"""Read-only database aggregates, current prices and numeric Excel output."""

import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import partial
from io import BytesIO
from itertools import groupby
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.cell_range import CellRange, MultiCellRange

from . import metadata_fallback
from . import currency_display as display_currency
from .usage_queries import (
    FAILURE_SQL,
    SITE_USAGE_SQL,
    GROUP_OPTIONS_SQL,
    TOKEN_OPTIONS_SQL,
    scoped_sql,
)
from .expression_prices import parse_prices, PRICE_VARS, DIMENSIONS, EXTRA_COUNTS
from .billing_usage import COUNTERS
from .billing_detail import observed, task_counts, token_terms, UNITS, effective_rates
from .historical_prices import (
    PRICE_FIELDS,
    SNAPSHOT_KEYS,
    matching_current_price,
    number,
    price_key,
)

TZ = ZoneInfo("Asia/Shanghai")
TOKEN_FIELDS = [
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
]
HEADERS = [
    "用户名",
    "显示名",
    "消费请求数",
    "模型",
    "档位",
    "总Token",
    "输入Token",
    "输出Token",
    "缓存读取Token",
    "缓存写入Token",
    "倍率",
    "输入价格（元/M）",
    "输出价格（元/M）",
    "缓存读价格（元/M）",
    "普通缓存写入价格（元/M）",
    "消费金额（元）",
]
FIELDS = [
    "username",
    "display_name",
    "request_count",
    "model_name",
    "tier_name",
    "total_tokens",
    *TOKEN_FIELDS,
    "group_ratio",
    "input_price",
    "output_price",
    "cache_price",
    "write_price",
    "amount",
]


def parse_boundary(value, end=False):
    """Accept dates or minute/second timestamps in Beijing time."""
    try:
        if len(value) == 10:
            return datetime.combine(
                date.fromisoformat(value), time(23, 59, 59) if end else time(), TZ
            )
        for fmt in (
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M",
            "%Y-%m-%d %H:%M",
        ):
            try:
                return datetime.strptime(value, fmt).replace(tzinfo=TZ)
            except ValueError:
                continue
    except (ValueError, TypeError):
        pass
    raise ValueError("请选择有效的开始、结束时间（北京时间）。")


def period(start, end):
    """Include the selected end second; SQL uses an exclusive upper bound."""
    first, last = parse_boundary(start), parse_boundary(end, end=True)
    if last < first:
        raise ValueError("结束时间不能早于开始时间。")
    if last - first >= timedelta(days=367):
        raise ValueError("单次查询最多 367 天，请缩小时间范围。")
    return int(first.timestamp()), int(last.timestamp()) + 1


def current_prices(model, options):
    """Use configured prices only: missing current prices remain unknown."""

    def value(key):
        raw = options.get(key, {}).get(model)
        return number(raw)

    ratio = value("ModelRatio")
    base = ratio * 2 if ratio is not None else None
    result = {"input_price": base}
    for field, key in [
        ("output_price", "CompletionRatio"),
        ("cache_price", "CacheRatio"),
        ("write_price", "CreateCacheRatio"),
    ]:
        multiplier = value(key)
        result[field] = (
            base * multiplier if base is not None and multiplier is not None else None
        )
    # Per-request pricing has no meaningful per-million-token price.
    if value("ModelPrice") is not None:
        result = dict.fromkeys(result)
    return result


def price_details(model, options):
    """Use the model's active billing mode, even when both configs exist."""
    if options.get("billing_setting.billing_mode", {}).get(model) != "tiered_expr":
        return {
            **current_prices(model, options),
            "pricing_mode": "ratio",
            "price_tiers": [],
        }
    tiers, reason = parse_prices(
        options.get("billing_setting.billing_expr", {}).get(model)
    )
    prices = dict.fromkeys([*list(PRICE_VARS.values())])
    if tiers and len(tiers) == 1:
        prices.update({field: tiers[0][field] for field in PRICE_VARS.values()})
    return {
        **prices,
        "pricing_mode": "expression",
        "price_tiers": tiers,
        "price_reason": reason,
    }


def group_usage(buckets):
    """Group compact SQL buckets once, without a nested JSON round trip.

    Read the counters as integers (PostgreSQL SUM(bigint) returns numeric).
    The order of hash aggregation is unspecified: break time ties by log ID.
    """
    dimensions = ("user_id", "username", "token_id", "token_name", "model_name")
    grouped = {}
    for raw in buckets:
        dimension = tuple(raw.pop(k) for k in dimensions)
        for field in metadata_fallback.TOKENS:
            raw[field] = int(raw[field])
        for field in COUNTERS:
            if raw.get(field) is not None:
                raw[field] = int(raw[field])
        grouped.setdefault(dimension, []).append(raw)
    result = []
    for key, items in grouped.items():
        latest = max(items, key=lambda b: (b["latest_at"], b["latest_id"]))
        result.append(
            bucket_row(dict(zip(dimensions, key)), items, latest["group_ratio"])
        )
    return result


def bucket_row(source, buckets, ratio):
    """Sum logged counters for one price/ratio row, never deriving them from fees."""
    row = dict(source, tier_usage=buckets, group_ratio=ratio)
    for field in (
        "request_count",
        "raw_input_tokens",
        "pricing_input_tokens",
        "total_tokens",
        *TOKEN_FIELDS,
    ):
        row[field] = sum(int(bucket[field]) for bucket in buckets)
    for field in COUNTERS:
        if not field.startswith("priced_"):
            known = [int(b[field]) for b in buckets if b.get(field) is not None]
            row[field] = sum(known) if known else None
    short = (
        row["cache_write_tokens"]
        - (row["write_1h_tokens"] or 0)
        - (row["write_12h_tokens"] or 0)
    )
    row["write_short_tokens"] = short if short >= 0 else None
    row["amount"] = sum(
        (Decimal(str(bucket["amount"])) for bucket in buckets), Decimal(0)
    )
    return row


def expand_price_rows(rows, options):
    """Group observed prices and ratios; matching prices retain current tier names."""
    expanded = []
    current = {}
    historical = {}
    for source in rows:
        if source.get("metadata_error_count") or not source.get("tier_usage"):
            expanded.append(
                dict(
                    source,
                    tier_name="-",
                    pricing_mode="unknown",
                    price_tiers=[],
                    **dict.fromkeys(PRICE_FIELDS),
                )
            )
            continue
        model = source["model_name"]
        plugins = {}
        for bucket in source["tier_usage"]:
            plugin = (bucket.get("price_snapshot") or {}).get("plugin_key") or ""
            plugins.setdefault(plugin, []).append(bucket)
        for index, (plugin, buckets) in enumerate(plugins.items()):
            key = (model, plugin)
            if key not in current:
                override = (
                    options.get("billing_setting.plugin_billing_expr", {}).get(
                        f"{plugin}::{model}"
                    )
                    if plugin
                    else None
                )
                opts = (
                    {
                        "billing_setting.billing_mode": {model: "tiered_expr"},
                        "billing_setting.billing_expr": {model: override},
                    }
                    if override
                    else options
                )
                current[key] = price_details(model, opts)
            subrows = expand_historical_rows(
                dict(source, tier_usage=buckets), current[key], historical
            )
            if index:
                for row in subrows:
                    row.update(failure_codes={}, failure_count=0)
            expanded.extend(subrows)
    return expanded


def expand_historical_rows(source, details, prices_by_snapshot):
    """Keep each observed price/ratio pair separate, regardless of request date."""
    candidates = (
        details["price_tiers"] if details["pricing_mode"] == "expression" else []
    )
    if details["pricing_mode"] == "ratio" and details["input_price"] is not None:
        candidates = [
            {"name": "-", **{field: details.get(field) for field in PRICE_FIELDS}}
        ]
    grouped = {}
    usage = source["tier_usage"]
    if len(usage) > 1:
        usage = sorted(
            usage,
            key=lambda item: (
                item.get("matched_tier") or "",
                item.get("group_name") or "",
                item.get("latest_at", 0),
                item.get("latest_id", 0),
            ),
        )
    for raw in usage:
        bucket = dict(raw)
        snapshot = bucket.get("price_snapshot") or {}
        signature = tuple(snapshot.get(field) for field in SNAPSHOT_KEYS)
        if signature in prices_by_snapshot:
            historical, info = prices_by_snapshot[signature]
        else:
            historical, info = observed(snapshot)
            # Per report, not a shared cache of deployment pricing/expressions.
            if len(prices_by_snapshot) < 1024:
                prices_by_snapshot[signature] = historical, info
        match = matching_current_price(historical, candidates, bucket)
        if match:
            key = ("current", match["name"], price_key(historical))
            display = {field: historical.get(field) for field in PRICE_FIELDS}
            tier_name = match["name"]
        elif historical is not None:
            key = ("historical", price_key(historical))
            display = {field: historical.get(field) for field in PRICE_FIELDS}
            tier_name = "-"
        else:
            # An unpriced request must never borrow a tariff from another row.
            key = (
                ("other", signature)
                if info["billing_unit"] != "unknown"
                else ("unknown", bucket.get("latest_id"))
            )
            display = dict.fromkeys(PRICE_FIELDS)
            tier_name = "-"
        ratio = number(bucket.get("group_ratio"))
        bucket["group_ratio"] = ratio
        key = (
            *key,
            ratio,
            info["billing_unit"],
            info["rule_multiplier"],
            info["rule_summary"],
            info["pricing_rule"],
            # A ratio record and an expression snapshot can identify the
            # same current tariff. Only unmatched tiers need separate labels.
            None if match else info["price_condition"],
            None if match else info["historical_tier"],
        )
        if info["billing_unit"] in ("request", "image", "task", "dynamic"):
            tier_name = info["historical_tier"] or "-"
        if key not in grouped:
            grouped[key] = {
                "tier_name": tier_name,
                "prices": display,
                "billing": dict(info),
                "matched": bool(match),
                "ratio": ratio,
                "buckets": [],
            }
        elif match:
            # Only attribute a historical condition or tier to the whole row
            # if every contributing snapshot reported the same value.
            billing = grouped[key]["billing"]
            for field, empty in (("price_condition", None), ("historical_tier", "")):
                if billing[field] != info[field]:
                    billing[field] = empty
        grouped[key]["buckets"].append(bucket)

    order = {tier["name"]: i for i, tier in enumerate(candidates)}
    ordered = sorted(
        grouped.values(),
        key=lambda group: (
            order.get(group["tier_name"], len(order)),
            group["tier_name"],
            tuple("" if x is None else str(x) for x in price_key(group["prices"])),
            group["ratio"] is None,
            group["ratio"] or Decimal(0),
        ),
    )
    result = []
    for index, item in enumerate(ordered):
        buckets = item["buckets"]
        row = bucket_row(source, buckets, item["ratio"])
        row.update(details)
        row.update(item["prices"])
        row.update(item["billing"])
        row["matched_current"] = item["matched"]
        if row["billing_unit"] == "task":
            row["task_counts"] = task_counts(buckets)
        row["tier_name"] = item["tier_name"]
        row["pricing_buckets"] = buckets
        if item["ratio"] is None:
            row.update(
                metadata_error_count=row["request_count"],
                pricing_mode="unknown",
                tier_name="-",
                price_tiers=[],
                **dict.fromkeys(PRICE_FIELDS),
            )
        if index:
            row["failure_codes"] = {}
            row["failure_count"] = 0
        result.append(row)
    return result


def historical_cost_formula(row):
    """Explain request-time prices and ratios without changing logged usage."""
    prices = {field: row.get(field) for field in PRICE_FIELDS}
    grouped = {}
    for source in row["pricing_buckets"]:
        ratio = source["group_ratio"]
        unit = row.get("billing_unit", "token")
        terms = token_terms(source, prices) if unit == "token" else []
        calculated = None
        count = int(source["request_count"])
        if ratio is not None and row.get("pricing_status", "已拆分") == "已拆分":
            factor = ratio * (
                row["rule_multiplier"] if row.get("rule_multiplier") is not None else 1
            )
            if unit in ("image", "request") and row.get("fixed_price") is not None:
                qty = source.get("image_count") if unit == "image" else count
                if qty is not None:
                    calculated = factor * qty * row["fixed_price"]
            elif unit == "task" and row.get("task_rates"):
                facts = task_counts([source])
                if row["task_rates"].keys() <= facts.keys():
                    calculated = factor * sum(
                        facts[k] * v for k, v in row["task_rates"].items()
                    )
            elif (
                terms
                and any(price is not None for price in prices.values())
                and all(term["weighted"] is not None for term in terms)
            ):
                calculated = sum(term["weighted"] for term in terms) * factor / 1000000
        terms = terms or []
        key = (ratio, tuple((term["label"], term["price"]) for term in terms))
        if key not in grouped:
            grouped[key] = dict(
                ratio=ratio,
                terms=terms,
                request_count=int(source["request_count"]),
                calculated=calculated,
                actual=Decimal(str(source["amount"])),
            )
            continue
        target = grouped[key]
        target["request_count"] += int(source["request_count"])
        target["actual"] += Decimal(str(source["amount"]))
        for term, extra in zip(target["terms"], terms):
            term["tokens"] += extra["tokens"]
            term["weighted"] = (
                term["weighted"] + extra["weighted"]
                if term["weighted"] is not None and extra["weighted"] is not None
                else None
            )
        target["calculated"] = (
            target["calculated"] + calculated
            if target["calculated"] is not None and calculated is not None
            else None
        )
    buckets = list(grouped.values())
    calculated = (
        sum((bucket["calculated"] for bucket in buckets), Decimal(0))
        if buckets and all(bucket["calculated"] is not None for bucket in buckets)
        else None
    )
    return dict(
        mode="historical",
        prices=prices,
        buckets=buckets,
        calculated=calculated,
        difference=row["amount"] - calculated if calculated is not None else None,
        matched_tier=row.get("matched_current", row["tier_name"] != "-"),
    )


def decorate(rows, options):
    rows = expand_price_rows(rows, options)
    for row in rows:
        row["display_name"] = (row.get("display_name") or "").strip()
        if row.get("metadata_error_count") or not row.get("pricing_buckets"):
            row.update(
                cost_formula=dict(
                    mode="unknown",
                    calculated=None,
                    difference=None,
                    actual=row["amount"],
                    metadata_error_count=row.get("metadata_error_count", 0),
                ),
            )
            continue
        for field in ["total_tokens", "request_count", *TOKEN_FIELDS]:
            row[field] = int(row[field])
        if row.get("pricing_input_tokens") is not None:
            row["pricing_input_tokens"] = int(row["pricing_input_tokens"])
        row["cost_formula"] = historical_cost_formula(row)
        if row["billing_unit"] == "token" and (
            row["pricing_buckets"][0].get("price_snapshot") or {}
        ).get("expr_b64"):
            prices = row["cost_formula"]["prices"]
            effective = effective_rates(prices, row)
            prices.update(effective)
            row.update(effective)
        if (
            row.get("pricing_status") == "已拆分"
            and row["cost_formula"]["calculated"] is None
        ):
            row["pricing_status"] = "缺少历史用量明细"
    return rows


def load_site_name():
    """Read New API branding on page load so configuration changes take effect."""
    with psycopg.connect(
        connect_timeout=8,
        options="-c default_transaction_read_only=on -c statement_timeout=10000",
    ) as conn:
        row = conn.execute(
            "SELECT value FROM options WHERE key = %s", ("SystemName",)
        ).fetchone()
    return (row[0] or "").strip() if row and (row[0] or "").strip() else "New API"


def _user_key(row):
    """A name is a display label, not a stable identity."""
    uid = row["user_id"]
    return (uid, None if uid is not None else row.get("username"))


def _latest(row):
    return max(
        (
            (bucket["latest_at"], bucket["latest_id"])
            for bucket in row.get("tier_usage") or []
            if "latest_at" in bucket and "latest_id" in bucket
        ),
        default=(row.get("latest_at", -1), row.get("latest_id", -1)),
    )


def _key(row, by_token):
    return (
        _user_key(row),
        row["model_name"],
        row.get("token_id") if by_token else None,
    )


def _combine_aliases(rows, failures, by_token):
    """Fold renamed principals before splitting tariffs. Unknown metadata
    remains separate from valid price buckets, even for the same KEY.
    """
    users, tokens, grouped = {}, {}, {}
    for collection in (rows, failures):
        for row in collection:
            user = _user_key(row)
            stamp = _latest(row)
            if row.get("username") and (user not in users or users[user][0] < stamp):
                users[user] = (stamp, row["username"])
            token = (user, row.get("token_id"))
            if (
                by_token
                and row.get("token_name")
                and (token not in tokens or tokens[token][0] < stamp)
            ):
                tokens[token] = (stamp, row["token_name"])
            if collection is rows and row.get("tier_usage"):
                key = _key(row, by_token)
                if key in grouped:
                    grouped[key]["tier_usage"].extend(row["tier_usage"])
                    grouped[key]["total_tokens"] += row["total_tokens"]
                else:
                    grouped[key] = row
    if grouped:
        rows[:] = [
            r
            for r in rows
            if not r.get("tier_usage") or grouped[_key(r, by_token)] is r
        ]
    for collection in (rows, failures):
        for row in collection:
            user = _user_key(row)
            if user in users:
                row["username"] = users[user][1]
            token = (user, row.get("token_id"))
            if by_token and token in tokens:
                row["token_name"] = tokens[token][1]


def merge_failures(rows, failures, by_token):
    """Attach failure counts exactly once per identity, never once per tariff."""
    _combine_aliases(rows, failures, by_token)
    by_key = {}
    for row in rows:
        by_key.setdefault(_key(row, by_token), row)
    for failure in failures:
        key = _key(failure, by_token)
        row = by_key.get(key)
        if row is None:
            row = dict(
                user_id=failure["user_id"],
                username=failure["username"],
                token_id=failure["token_id"],
                token_name=failure["token_name"] if by_token else "",
                model_name=failure["model_name"],
                request_count=0,
                raw_input_tokens=0,
                input_tokens=0,
                output_tokens=0,
                cache_write_tokens=0,
                cache_read_tokens=0,
                pricing_input_tokens=0,
                total_tokens=0,
                amount=Decimal(0),
                group_ratio=None,
            )
            rows.append(row)
            by_key[key] = row
        codes = row.setdefault("failure_codes", {})
        code = failure["status_code"]
        codes[code] = codes.get(code, 0) + int(failure["failure_count"])

    def code_order(item):
        code = item[0]
        return (
            (0, int(code))
            if code.isascii() and code.isdigit() and len(code) <= 10
            else (1, code)
        )

    for row in rows:
        codes = row.get("failure_codes", {})
        row["failure_codes"] = dict(sorted(codes.items(), key=code_order))
        row["failure_count"] = sum(codes.values())
    rows.sort(
        key=lambda row: (
            row["username"] or "",
            row["user_id"] or 0,
            row.get("token_name") or "",
            row.get("token_id") or 0,
            -(row["total_tokens"] or 0),
            row["model_name"] or "",
        )
    )
    return rows


def load_report(
    start,
    end,
    *,
    by_token=False,
    token_ids=None,
    groups=None,
    include_failures=False,
    channel_ids=None,
    excluded_channel_ids=None,
    currency_display=None,
    dimensions=None,
):
    """Load either user-model totals or user-token-model totals read-only."""
    first, last = period(start, end)
    with psycopg.connect(
        connect_timeout=8,
        row_factory=dict_row,
        options="-c default_transaction_read_only=on -c statement_timeout=60000",
    ) as conn:
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        conn.execute("SET TRANSACTION READ ONLY")
        # Use the existing pricing read for the entire report, including
        # token/selection queries, fallback and export. No extra round trip.
        records = conn.execute(
            "SELECT key, value FROM options WHERE key = ANY(%s)",
            (
                [
                    "ModelRatio",
                    "CompletionRatio",
                    "CacheRatio",
                    "CreateCacheRatio",
                    "ModelPrice",
                    "billing_setting.billing_mode",
                    "billing_setting.billing_expr",
                    "billing_setting.plugin_billing_expr",
                    *display_currency.DISPLAY_OPTIONS,
                ],
            ),
        ).fetchall()
        settings = display_currency.settings({r["key"]: r["value"] for r in records})
        params = dict(
            quota_per_unit=settings["quota_per_unit"],
            start=first,
            end=last,
            by_token=by_token,
            token_ids=token_ids,
            groups=groups,
            channel_ids=channel_ids,
            excluded_channel_ids=excluded_channel_ids,
        )
        scope = partial(
            scoped_sql, predicates=dimensions.bind(params) if dimensions else ""
        )
        if channel_ids is not None and not channel_ids:
            if currency_display is not None:
                currency_display.update(settings)
            return []
        # Savepoints retain the SAME read-only repeatable-read snapshot on a
        # cast failure. Fallback is exceptional, streamed and never skips fees.
        try:
            with conn.transaction():
                rows = conn.execute(
                    scope(SITE_USAGE_SQL, channel_ids, excluded_channel_ids),
                    params,
                ).fetchall()
            invalid = any(
                row.pop("metadata_invalid", False) or not row["group_ratio"].is_finite()
                for row in rows
            )
        except (
            psycopg.errors.InvalidTextRepresentation,
            psycopg.errors.NumericValueOutOfRange,
            psycopg.errors.UntranslatableCharacter,
        ):
            invalid = True
        if invalid:
            rows = metadata_fallback.load(conn, params, scope)
        else:
            rows = group_usage(rows)
        failures = []
        if include_failures:
            try:
                with conn.transaction():
                    failures = conn.execute(
                        scope(FAILURE_SQL, channel_ids, excluded_channel_ids),
                        params,
                    ).fetchall()
            except (
                psycopg.errors.InvalidTextRepresentation,
                psycopg.errors.NumericValueOutOfRange,
                psycopg.errors.UntranslatableCharacter,
            ):
                failures = metadata_fallback.load(conn, params, scope, failures=True)
        merge_failures(rows, failures, by_token)
        user_ids = list({row["user_id"] for row in rows})
        names = {}
        if user_ids:
            display_rows = conn.execute(
                "SELECT id, COALESCE(display_name, '') AS display_name FROM users WHERE id = ANY(%s)",
                (user_ids,),
            ).fetchall()
            names = {record["id"]: record["display_name"] for record in display_rows}
        for row in rows:
            row["display_name"] = names.get(row["user_id"], "")
    if currency_display is not None:
        currency_display.update(settings)
    options = {
        r["key"]: json.loads(r["value"] or "{}")
        for r in records
        if r["key"] not in display_currency.DISPLAY_OPTIONS
    }
    return decorate(rows, options)


def _load_usage_options(
    query,
    start,
    end,
    *,
    include_failures=False,
    channel_ids=None,
    excluded_channel_ids=None,
    dimensions=None,
):
    """Use the report's time, log types and channel rules for filter options."""
    first, last = period(start, end)
    if channel_ids is not None and not channel_ids:
        return []
    params = dict(
        types=[2, 5] if include_failures else [2],
        start=first,
        end=last,
        channel_ids=channel_ids,
        excluded_channel_ids=excluded_channel_ids,
    )
    with psycopg.connect(
        connect_timeout=8,
        row_factory=dict_row,
        options="-c default_transaction_read_only=on -c statement_timeout=60000",
    ) as conn:
        return conn.execute(
            scoped_sql(
                query,
                channel_ids,
                excluded_channel_ids,
                predicates=dimensions.bind(params) if dimensions else "",
            ),
            params,
        ).fetchall()


def load_token_options(
    start,
    end,
    *,
    include_failures=False,
    channel_ids=None,
    excluded_channel_ids=None,
    dimensions=None,
):
    """Return the latest name of each token used in the selected interval."""
    return _load_usage_options(
        TOKEN_OPTIONS_SQL,
        start,
        end,
        include_failures=include_failures,
        channel_ids=channel_ids,
        excluded_channel_ids=excluded_channel_ids,
        dimensions=dimensions,
    )


def load_group_options(
    start,
    end,
    *,
    include_failures=False,
    channel_ids=None,
    excluded_channel_ids=None,
    dimensions=None,
):
    """Return groups used in the selected interval."""
    return _load_usage_options(
        GROUP_OPTIONS_SQL,
        start,
        end,
        include_failures=include_failures,
        channel_ids=channel_ids,
        excluded_channel_ids=excluded_channel_ids,
        dimensions=dimensions,
    )


def known_sum(rows, field):
    values = [r[field] for r in rows]
    return None if any(value is None for value in values) else sum(values)


def totals(rows, start=None, end=None):
    rows = [row for row in rows if row["request_count"] > 0]
    tokens = known_sum(rows, "total_tokens")
    amount = sum((r["amount"] for r in rows), Decimal(0))
    result = {
        "total_tokens": tokens,
        "amount": amount,
        "request_count": sum(r["request_count"] for r in rows),
        "users": len({_user_key(r) for r in rows}),
        "models": len({r["model_name"] for r in rows}),
        **{field: known_sum(rows, field) for field in TOKEN_FIELDS},
    }
    if start is not None and end is not None:
        first, last = period(start, end)
        # Use the entire selected interval, including idle time and the end second.
        seconds = last - first
        result.update(
            duration_seconds=seconds,
            tpm=Decimal(tokens) * 60 / seconds if tokens is not None else None,
            rpm=Decimal(result["request_count"]) * 60 / seconds,
        )
    return result


def rankings(rows):
    """Aggregate before ranking; normalized totals avoid counting caches twice."""
    users, models = {}, {}
    for row in rows:
        if row["request_count"] <= 0:
            continue
        key = _user_key(row)
        user = users.setdefault(
            key,
            dict(
                user_id=key[0],
                username=row["username"],
                display_name=row.get("display_name", ""),
                amount=Decimal(0),
                total_tokens=0,
                **dict.fromkeys(TOKEN_FIELDS, 0),
            ),
        )
        for field in ["amount", "total_tokens", *TOKEN_FIELDS]:
            user[field] = (
                None
                if user[field] is None or row[field] is None
                else user[field] + row[field]
            )
        models[row["model_name"]] = (
            models.get(row["model_name"], Decimal(0)) + row["amount"]
        )
    return {
        "model_amount": sorted(
            (dict(model_name=k, amount=v) for k, v in models.items()),
            key=lambda r: (-r["amount"], r["model_name"] or ""),
        ),
        "user_tokens": sorted(
            users.values(),
            key=lambda r: (
                r["total_tokens"] is None,
                -(r["total_tokens"] or 0),
                r["username"] or "",
                r["user_id"] or 0,
            ),
        ),
        "user_amount": sorted(
            users.values(),
            key=lambda r: (-r["amount"], r["username"] or "", r["user_id"] or 0),
        ),
    }


def append_literal(sheet, values):
    """Tag external text *before* append; sheet.max_row scans the entire sheet."""

    def literal(value):
        if not isinstance(value, str):
            return value
        cell = WriteOnlyCell(sheet, value=ILLEGAL_CHARACTERS_RE.sub("�", value))
        cell.data_type = "s"
        return cell

    sheet.append(literal(value) for value in values)


def _model_summary(rows, by_token):
    groups = {}
    for r in rows:
        groups.setdefault(
            (_user_key(r), r.get("token_id") if by_token else None), []
        ).append(r)
    for items in groups.values():
        yield dict(
            items[0],
            **totals(items),
            model_name="全部所选模型",
            tier_name="-",
            group_ratio=None,
            **dict.fromkeys(PRICE_FIELDS),
        )


def _rate_text(rates):
    return (
        "；".join(f"{name}: {value:f}" for name, value in (rates or {}).items()) or None
    )


def _extra_headers(rows):
    result = {}
    for price, count, label in DIMENSIONS.values():
        if count in EXTRA_COUNTS and any(
            row.get(count) or row.get(price) is not None for row in rows
        ):
            result[count] = label + " Token"
            if price not in FIELDS:
                result[price] = label + "价格（元/M）"
    for key, label in (
        ("billing_unit", "计费单位"),
        ("fixed_price", "固定价格（元/次或张）"),
        ("image_count", "计费图片数"),
        ("task_plugin", "任务插件"),
        ("task_counts", "任务用量"),
        ("task_rates", "任务单价（元/单位）"),
        ("rule_multiplier", "请求规则倍率"),
        ("rule_summary", "请求规则命中"),
        ("pricing_rule", "计价规则"),
        ("task_rule", "任务规则"),
        ("historical_tier", "日志档位"),
        ("pricing_status", "单价说明"),
    ):
        if any(row.get(key) not in (None, "", {}) for row in rows):
            result[key] = label
    return result


def export_excel(
    rows,
    start,
    end,
    *,
    usd_cny_rate,
    filtered=False,
    by_token=False,
    summarize_models=False,
    read_at=None,
):
    """Merge user cells, retain numeric prices and calculate totals with SUM."""
    rows = display_currency.rmb_rows(
        [r for r in rows if r["request_count"] > 0], usd_cny_rate
    )
    ranked = rankings(rows)
    if summarize_models:
        rows = list(_model_summary(rows, by_token))
    fields = FIELDS + (["token_id", "token_name"] if by_token else [])
    headers = HEADERS + (["令牌 ID", "令牌名称"] if by_token else [])
    extra = {} if summarize_models else _extra_headers(rows)
    fields.extend(extra)
    headers.extend(extra.values())
    right = get_column_letter(len(fields))
    # Display labels only. Keep raw dimensions until after aggregation, so a
    # real user named “未知用户” cannot absorb an unowned log entry.
    owners = {}
    for row in rows:
        owners.setdefault(row["username"], set()).add(_user_key(row))

    def excel_value(row, field):
        value = row.get(field)
        if field in ("task_counts", "task_rates"):
            return _rate_text(value)
        if field == "billing_unit":
            return UNITS.get(value)
        if (
            field in ("task_rule", "pricing_rule")
            and value
            and row.get("billing_unit") in ("dynamic", "task")
        ):
            divisor = " ÷ 1000000" if row["billing_unit"] == "dynamic" else ""
            return f"({value}){divisor} × {usd_cny_rate}（元）"
        if field == "username":
            label = value or "未知用户"
            if not value or len(owners[value]) > 1:
                uid = row["user_id"]
                return (
                    f"{label}（ID {uid}）" if uid is not None else f"{label}（无 ID）"
                )
        if field == "model_name" and not value:
            return "未知模型"
        return value

    wb = Workbook()
    ws = wb.active
    ws.title = "用户模型用量"
    first, last = parse_boundary(start), parse_boundary(end, end=True)
    ws.append(
        [
            "统计时间",
            f"{first:%Y-%m-%d %H:%M:%S} 至 {last:%Y-%m-%d %H:%M:%S}（北京时间）",
        ]
    )
    ws["C1"] = f"币种：RMB；1 USD = {usd_cny_rate} RMB（站点汇率）"
    if read_at:
        label = "当前筛选明细" if filtered else "整个账本区间"
        ws["C1"] = (
            f"{ws['C1'].value} · {label} · 读取于 {read_at:%Y-%m-%d %H:%M:%S}（北京时间）"
        )
    # All spans are disjoint and the subordinate cells are intentionally
    # empty. Install the ranges together instead of openpyxl's per-range
    # membership scan, quadratic when thousands of users each have two models.
    spans = [CellRange(f"C1:{right}1")]
    ws.append(headers)
    last = 2
    for _, items in groupby(rows, key=_user_key):
        begin = last + 1
        for item in items:
            last += 1
            values = [excel_value(item, f) for f in fields]
            if last > begin:
                values[0] = values[1] = None
            append_literal(ws, values)
        if last > begin:
            spans.extend(CellRange(f"{col}{begin}:{col}{last}") for col in ("A", "B"))
    ws.merged_cells = MultiCellRange(spans)
    ws.append(["总计"])
    for col in (3, 6, 7, 8, 9, 10, 16):
        letter = get_column_letter(col)
        if col == 16 or all(r[FIELDS[col - 1]] is not None for r in rows):
            ws.cell(last + 1, col, f"=SUM({letter}3:{letter}{last})" if rows else 0)
    centered = Alignment(vertical="center")
    for cells in ws.iter_rows(min_row=3, max_row=last + 1, max_col=len(fields)):
        for c in cells:
            c.alignment = centered
            if c.column not in (1, 2, 4, 5, 17, 18):
                c.number_format = (
                    "#,##0" if c.column in (3, 6, 7, 8, 9, 10) else "#,##0.######"
                )
    for c in ws[2]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="156B59")
    for i, width in enumerate(
        [24, 24, 18, 36, 18, 30, 22, 22, 30, 22, 12, 24, 24, 24, 24, 22], 1
    ):
        ws.column_dimensions[get_column_letter(i)].width = width
    for col, field in enumerate(fields, 1):
        if field not in extra:
            continue
        letter = get_column_letter(col)
        ws.column_dimensions[letter].width = (
            29 if field not in ("task_rule", "pricing_rule", "rule_summary") else 54
        )
        if field in EXTRA_COUNTS and all(row.get(field) is not None for row in rows):
            ws.cell(last + 1, col, f"=SUM({letter}3:{letter}{last})")
    ws.freeze_panes = "F3"
    ws.auto_filter.ref = f"A2:{right}{last}"
    if by_token:
        ws.column_dimensions["Q"].width = 18
        ws.column_dimensions["R"].width = 30
    for title, key, columns in [
        (
            "模型消费",
            "model_amount",
            [("模型", "model_name"), ("消费金额（元）", "amount")],
        ),
        (
            "用户Token用量",
            "user_tokens",
            [
                ("用户名", "username"),
                ("显示名", "display_name"),
                ("总Token", "total_tokens"),
                ("输入Token", "input_tokens"),
                ("输出Token", "output_tokens"),
                ("缓存读取Token", "cache_read_tokens"),
                ("缓存写入Token", "cache_write_tokens"),
            ],
        ),
        (
            "用户消费",
            "user_amount",
            [
                ("用户名", "username"),
                ("显示名", "display_name"),
                ("消费金额（元）", "amount"),
            ],
        ),
    ]:
        sheet = wb.create_sheet(title)
        sheet.append(["统计时间", ws["B1"].value])
        if key == "user_tokens":
            sheet.cell(1, 3, ws["C1"].value)
            sheet.merge_cells("C1:H1")
        sheet.append(["序号", *[label for label, _ in columns]])
        for rank, row in enumerate(ranked[key], 1):
            append_literal(
                sheet, [rank, *[excel_value(row, field) for _, field in columns]]
            )
        end_row = 2 + len(ranked[key])
        sheet.append(["总计"])
        for col, (_, field) in enumerate(columns, 2):
            if field not in ("username", "display_name", "model_name") and all(
                row[field] is not None for row in ranked[key]
            ):
                letter = get_column_letter(col)
                sheet.cell(
                    end_row + 1,
                    col,
                    f"=SUM({letter}3:{letter}{end_row})" if ranked[key] else 0,
                )
        for col, (_, field) in enumerate(columns, 2):
            sheet.column_dimensions[get_column_letter(col)].width = (
                36 if field == "username" else 24
            )
            for line in range(3, end_row + 2):
                sheet.cell(line, col).number_format = (
                    "#,##0.######" if field == "amount" else "#,##0"
                )
        for c in sheet[2]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="156B59")
        sheet.freeze_panes = "D3" if key.startswith("user_") else "C3"
        sheet.auto_filter.ref = f"A2:{get_column_letter(len(columns) + 1)}{end_row}"
    summary = wb.create_sheet("区间汇总")
    summary.append(["统计时间", ws["B1"].value])
    summary.cell(1, 3, ws["C1"].value)
    summary.column_dimensions["C"].width = 60
    summary.append(["指标", "数值"])
    for title, col in [
        ("消费金额（元）", "P"),
        ("总Token", "F"),
        ("输入Token", "G"),
        ("输出Token", "H"),
        ("缓存读取Token", "I"),
        ("缓存写入Token", "J"),
        ("消费请求数", "C"),
    ]:
        summary.append(
            [
                title,
                f"='用户模型用量'!{col}{last + 1}"
                if ws[f"{col}{last + 1}"].value is not None
                else None,
            ]
        )
    first_second, last_second = period(start, end)
    summary.append(["区间分钟数", f"=({last_second}-{first_second})/60"])
    summary.append(
        ["区间平均 TPM", "=B4/B10" if summary["B4"].value is not None else None]
    )
    summary.append(["区间平均 RPM", "=B9/B10"])
    summary.column_dimensions["A"].width = 26
    summary.column_dimensions["B"].width = 62
    for row in range(3, 13):
        summary.cell(row, 2).number_format = (
            "#,##0" if row in (4, 5, 6, 7, 8, 9) else "#,##0.######"
        )
    for c in summary[2]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="156B59")
    summary.freeze_panes = "B3"
    expression_rows = {
        (row["model_name"] or "", row.get("task_plugin") or ""): row
        for row in rows
        if not summarize_models and row.get("pricing_mode") == "expression"
    }
    if expression_rows:
        prices = wb.create_sheet("表达式价格")
        prices.append(
            [
                "当前配置（元/百万 Token）；固定价格按次或按张，任务按用量单位。历史金额取消费日志。"
            ]
        )
        names = [v[2] + "价格" for v in DIMENSIONS.values()]
        labels = [
            "模型",
            "档位",
            "适用条件",
            *names[:4],
            "拆分状态",
            *names[4:],
            "计费单位",
            "固定价格（元/次或张）",
            "任务插件",
            "任务单价（元/单位）",
            "附加规则 / 动态计价",
        ]
        prices.append(labels)
        for (model, plugin), row in sorted(expression_rows.items()):
            for t in row["price_tiers"] or [{}]:
                unit = t.get("billing_unit", "token")
                note = "已拆分" if t else row.get("price_reason") or "缺少价格表达式"
                rule = t.get("dynamic_rule") or (
                    t.get("task_expression") if not t.get("task_rates") else None
                )
                if rule:
                    note = "动态计价"
                    divisor = " ÷ 1000000" if unit == "dynamic" else ""
                    rule = f"({rule}){divisor} × {usd_cny_rate}（元）"
                amounts = [t.get(f) for f in PRICE_FIELDS]
                append_literal(
                    prices,
                    [
                        model,
                        t.get("name"),
                        t.get("condition"),
                        *amounts[:4],
                        note,
                        *amounts[4:],
                        UNITS.get(unit) if t else None,
                        t.get("fixed_price"),
                        plugin or None,
                        _rate_text(t.get("task_rates")),
                        "；".join(filter(None, [rule, t.get("rule")])) or None,
                    ],
                )
        for cell_ in prices[2]:
            cell_.font = Font(bold=True, color="FFFFFF")
            cell_.fill = PatternFill("solid", fgColor="156B59")
        for i in range(1, len(labels) + 1):
            prices.column_dimensions[get_column_letter(i)].width = (
                52 if i in (3, len(labels)) else 26
            )
        for rr in prices.iter_rows(min_row=3):
            for cell_ in rr:
                if cell_.data_type == "n":
                    cell_.number_format = "#,##0.#########"
        prices.freeze_panes = "D3"
        prices.auto_filter.ref = f"A2:{get_column_letter(len(labels))}{prices.max_row}"
    result = BytesIO()
    wb.save(result)
    result.seek(0)
    return result
