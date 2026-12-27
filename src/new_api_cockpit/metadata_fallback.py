"""Exceptional-path aggregation for corrupt metadata, compatible with PG 15+.

The ordinary query remains PostgreSQL-aggregated. On metadata cast failures a
server cursor streams the same filtered interval, retaining every billed quota.
No source DDL/functions, guessed cache counts or current-price substitutions.
"""

import json
from decimal import Decimal, DecimalException

from .billing_usage import add_optional
from .money import QUOTA_PER_USD
from .usage_queries import REPORT_FALLBACK_SQL
from .historical_prices import SNAPSHOT_KEYS, active_keys, number as price_number

TOKENS = (
    "raw_input_tokens",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "pricing_input_tokens",
    "total_tokens",
)


def metadata(raw):
    def invalid_constant(_):
        raise ValueError()

    value = (
        json.loads(
            raw.strip() or "{}", parse_constant=invalid_constant, parse_float=Decimal
        )
        if raw
        else {}
    )
    if not isinstance(value, dict):
        raise ValueError()
    return value


def text(value):
    # Match jsonb ->> representation for scalar snapshot fields.
    if value is None:
        return None
    if type(value) not in (str, int, Decimal):
        raise ValueError("Expected a scalar log field")
    raw = str(value)
    if "\x00" in raw:
        raise ValueError("Invalid log text")
    raw.encode("utf-8")  # Unpaired surrogates cannot be stored in snapshots.
    return raw


def price_snapshot(record):
    """Keep all valid fields, but never use a different price in place of a malformed one."""
    snapshot = {}
    for key in SNAPSHOT_KEYS:
        try:
            raw = record.get(key)
            if key in ("usage_facts", "request_rules") and isinstance(
                raw, (list, dict)
            ):
                raw = json.dumps(raw, ensure_ascii=False, sort_keys=True, default=str)
            elif key == "plugin_key":
                info = record.get("admin_info")
                plugin = info.get("task_plugin") if isinstance(info, dict) else None
                raw = plugin.get("key") if isinstance(plugin, dict) else None
            elif key == "normalized_media":
                raw = "1" if isinstance(record.get("billing_tokens"), dict) else None
            snapshot[key] = text(raw)
        except ValueError:
            if key in active_keys(record):
                return {}
            snapshot[key] = None
    return snapshot


def numeric(value, default, integer=False):
    raw = text(value)
    if raw is None or raw == "":
        return default
    if len(raw) > 128:
        raise ValueError()
    number = Decimal(raw)
    if not number.is_finite() or number < 0 or abs(number.as_tuple().exponent) > 128:
        raise ValueError()
    if integer:
        if number != number.to_integral_value() or number > 9223372036854775807:
            raise ValueError()
        return int(number)
    return number


def token_counts(r):
    """Conserve every count knowable without metadata, even on malformed rows."""
    p, c = r["prompt_tokens"] or 0, r["completion_tokens"] or 0
    separate = (r["model_name"] or "").lower().startswith("claude")
    try:
        o = metadata(r["other"])
        cr = numeric(o.get("cache_tokens"), 0, True)
        cw = numeric(
            o.get("cache_write_tokens")
            if o.get("cache_write_tokens") not in (None, "")
            else o.get("cache_creation_tokens"),
            0,
            True,
        )
    except (ValueError, TypeError, DecimalException, RecursionError):
        o = cr = cw = None
    clean = p if separate else None if o is None else max(p - cr - cw, 0)
    total = p + c if not separate else None if o is None else p + c + cr + cw
    return o, dict(zip(TOKENS, (p, clean, c, cr, cw, clean, total)))


def add_counts(target, counts):
    for field, value in counts.items():
        target[field] = (
            None if value is None or target[field] is None else target[field] + value
        )


def account_usage(records, unit, limit):
    """Keep one counter per model, not every tariff or request, on bad JSON."""

    def summary(model=None, total=False):
        return dict(
            model_name=model,
            is_total=total,
            request_count=0,
            quota=Decimal(0),
            **dict.fromkeys(TOKENS, 0),
        )

    total = summary(total=True)
    models = {}
    for record in records:
        model = record["model_name"]
        if model not in models:
            models[model] = summary(model)
        _, counts = token_counts(record)
        for item in (models[model], total):
            item["request_count"] += 1
            item["quota"] += record["quota"] or 0
            add_counts(item, counts)
    ranked = sorted(
        models.values(),
        key=lambda row: (
            -row["quota"],
            row["model_name"] is None,
            row["model_name"] or "",
        ),
    )
    rows = [total, *ranked[:limit]]
    for row in rows:
        row["amount"] = row.pop("quota") / unit
    return rows


def aggregate(records, by_token, *, failures=False, quota_per_unit=QUOTA_PER_USD):
    groups, unknown = {}, {}
    for r in records:
        token_id = r["token_id"] if by_token else 0
        token_name = (r["token_name"] or "").strip() or "未知令牌" if by_token else ""
        dimension = (r["user_id"], r["username"], token_id, token_name, r["model_name"])
        latest = (r["created_at"], r["id"])
        if failures:
            try:
                o = metadata(r["other"])
                code = text(o.get("status_code")) or "未知"
            except (ValueError, TypeError, DecimalException, RecursionError):
                code = "未知"
            # Failure SQL groups by token ID, not its changing name.
            key = (r["user_id"], r["username"], token_id, r["model_name"], code)
            row = groups.setdefault(
                key,
                dict(
                    user_id=r["user_id"],
                    username=r["username"],
                    token_id=token_id,
                    token_name=token_name,
                    model_name=r["model_name"],
                    status_code=code,
                    failure_count=0,
                    latest_at=0,
                    latest_id=0,
                ),
            )
            row["failure_count"] += 1
            if latest > (row["latest_at"], row["latest_id"]):
                row.update(
                    latest_at=latest[0], latest_id=latest[1], token_name=token_name
                )
            continue
        quota = Decimal(r["quota"] or 0)
        o, counts = token_counts(r)
        if o is None:
            row = unknown.setdefault(
                dimension,
                dict(
                    zip(
                        ("user_id", "username", "token_id", "token_name", "model_name"),
                        dimension,
                    )
                ),
            )
            if "quota" not in row:
                row.update(
                    request_count=0,
                    metadata_error_count=0,
                    quota=Decimal(0),
                    group_ratio=None,
                    **dict.fromkeys(TOKENS, 0),
                )
            row["quota"] += quota
            if latest > (row.get("latest_at", -1), row.get("latest_id", -1)):
                row.update(latest_at=latest[0], latest_id=latest[1])
            row["request_count"] += 1
            row["metadata_error_count"] += 1
            add_counts(row, counts)
            continue
        ratio = (
            price_number(o.get("group_ratio"))
            if o.get("group_ratio") not in (None, "")
            else Decimal(1)
        )
        snapshot = price_snapshot(o)
        matched = snapshot.get("matched_tier") or ""
        bucket_key = (matched, r["group_name"], ratio, tuple(snapshot.items()))
        entry = groups.setdefault(
            dimension, {"buckets": {}, "latest": (-1, -1), "ratio": None}
        )
        bucket = entry["buckets"].setdefault(
            bucket_key,
            dict(
                matched_tier=matched,
                group_name=r["group_name"],
                group_ratio=str(ratio) if ratio is not None else None,
                price_snapshot=snapshot,
                request_count=0,
                quota=Decimal(0),
                latest_at=0,
                latest_id=0,
                **dict.fromkeys(TOKENS, 0),
            ),
        )
        add_counts(bucket, counts)
        add_optional(bucket, o)
        bucket["request_count"] += 1
        bucket["quota"] += quota
        if latest > (bucket["latest_at"], bucket["latest_id"]):
            bucket.update(latest_at=latest[0], latest_id=latest[1])
        if latest > entry["latest"]:
            entry.update(latest=latest, ratio=ratio)
    if failures:
        return list(groups.values())
    rows = []
    for dimension, entry in groups.items():
        buckets = sorted(
            entry["buckets"].values(),
            key=lambda b: (
                b["matched_tier"],
                b["group_name"],
                b["group_ratio"] is None,
                Decimal(b["group_ratio"] or 0),
                b["latest_at"],
                b["latest_id"],
            ),
        )
        # Match the source SQL: aggregate integer quota before dividing.
        for bucket in buckets:
            bucket["amount"] = bucket.pop("quota") / quota_per_unit
        rows.append(
            dict(
                zip(
                    ("user_id", "username", "token_id", "token_name", "model_name"),
                    dimension,
                )
            )
            | dict(
                tier_usage=buckets,
                amount=sum((b["amount"] for b in buckets), Decimal(0)),
                request_count=sum(b["request_count"] for b in buckets),
                group_ratio=entry["ratio"],
                **{field: sum(b[field] for b in buckets) for field in TOKENS},
            )
        )
    for row in unknown.values():
        row["amount"] = row.pop("quota") / quota_per_unit
        rows.append(row)
    return sorted(
        rows,
        key=lambda r: (
            r["username"] or "",
            r["user_id"] or 0,
            r["token_name"],
            r["token_id"] or 0,
            r["total_tokens"] is None,
            -(r["total_tokens"] or 0),
            r["model_name"] or "",
        ),
    )


def load(conn, params, scope_sql, *, failures=False):
    query = scope_sql(
        REPORT_FALLBACK_SQL, params["channel_ids"], params["excluded_channel_ids"]
    )
    with conn.cursor(name="metadata_fallback") as cursor:
        cursor.itersize = 1000
        cursor.execute(query, dict(params, kind=5 if failures else 2))
        return aggregate(
            cursor,
            params["by_token"],
            failures=failures,
            quota_per_unit=params["quota_per_unit"],
        )
