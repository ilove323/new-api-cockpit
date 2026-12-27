"""Recover per-tariff information from log snapshots, without replaying requests."""

import json
import re
from decimal import Decimal

from .expression_prices import DIMENSIONS, PRICE_FIELDS
from .historical_prices import historical_tier, number, request_prices

UNITS = {
    "token": "Token",
    "request": "按次",
    "image": "按张",
    "task": "任务",
    "dynamic": "动态计价",
}


def decode(raw, kind):
    if isinstance(raw, kind):
        return raw
    if not raw or not isinstance(raw, str) or len(raw) > 65536:
        return None
    try:
        result = json.loads(raw, parse_float=Decimal)
        return result if isinstance(result, kind) else None
    except (ValueError, RecursionError):
        return None


def rule_info(raw, expected):
    if not raw:
        return (None, "缺少请求倍率记录") if expected else (Decimal(1), "")
    rules = decode(raw, list)
    if not rules or len(rules) > 128:
        return None, "请求规则记录不完整"
    factor = Decimal(1)
    states = []
    for r in rules:
        if not isinstance(r, dict) or not isinstance(r.get("matched"), bool):
            return None, "请求规则记录不完整"
        k = number(r.get("multiplier"))
        if k is None:
            return None, "请求倍率异常"
        if r["matched"]:
            factor *= k
        if factor.adjusted() > 48:
            return None, "请求倍率异常"
        states.append(
            f"{'命中' if r['matched'] else '未命中'} ×{k} {str(r.get('cond') or '')[:256]}"
        )
    return factor, "；".join(states)[:1500]


def observed(snapshot):
    """Return prices and presentation fields, kept together in each grouping key."""
    tier = None
    reason = ""
    if snapshot.get("expr_b64"):
        tier, reason = historical_tier(snapshot)
        prices = (
            {k: tier[k] for k in PRICE_FIELDS}
            if tier and tier["billing_unit"] == "token"
            else None
        )
    else:
        prices = request_prices(snapshot)
    tier = tier or {}
    unit = tier.get("billing_unit", "token" if prices else "")
    fixed = number(snapshot.get("fixed_price"))
    if fixed is None:
        fixed = tier.get("fixed_price")
    if fixed is not None and not prices:
        unit = "image" if unit == "image" else "request"
    if snapshot.get("billing_unit") == "request" and unit == "token":
        prices = None
        unit = "request"
        reason = "计费单位与快照冲突"
    factor, rules = rule_info(snapshot.get("request_rules"), tier.get("rule"))
    if not unit and not reason:
        reason = "缺少历史价格"
    if unit == "dynamic":
        reason = "动态计价，无固定单价"
    if unit == "task" and not tier.get("task_rates"):
        reason = "任务用量动态计价"
    if factor is None:
        reason = rules
    # Per-request provenance is distinct from the currently configured pricing_mode.
    method = "unknown"
    if snapshot.get("expr_b64"):
        method = "expression"
    elif prices:
        method = "ratio"
    elif fixed is not None or number(snapshot.get("model_price")) is not None:
        method = "fixed"
    return prices, dict(
        billing_method=method,
        billing_unit=unit or "unknown",
        fixed_price=fixed,
        rule_multiplier=factor if rules else None,
        rule_summary=rules or None,
        pricing_status=reason or "已拆分",
        price_condition=tier.get("condition"),
        historical_tier=snapshot.get("matched_tier") or "",
        pricing_rule=tier.get("dynamic_rule") or tier.get("rule") or None,
        task_plugin=snapshot.get("plugin_key"),
        task_rates=tier.get("task_rates") or {},
        task_rule=tier.get("task_expression") if not tier.get("task_rates") else None,
    )


def task_counts(buckets):
    counts = {}
    for b in buckets:
        facts = decode((b.get("price_snapshot") or {}).get("usage_facts"), dict)
        if not facts:
            return {}
        for k, v in facts.items():
            value = number(v)
            if value is not None and re.fullmatch(r"[\w.:-]{1,96}", k):
                counts[k] = counts.get(k, 0) + value * int(b["request_count"])
    return counts


def effective_rates(prices, source):
    """Resolve missing long-term rates only for actual usage, never for matching."""
    base = prices.get("write_price")
    if base is None:
        base = prices.get("input_price")
    if base is None:
        return {}
    return {
        f"write_{ttl}_price": base * factor
        for ttl, factor in (("1h", Decimal("1.6")), ("12h", 2))
        if source.get(f"write_{ttl}_tokens")
        and prices.get(f"write_{ttl}_price") is None
    }


def token_terms(source, prices):
    """Use measured counts for totals; only normalize quantities for the price trial."""
    snap = source.get("price_snapshot") or {}
    expr = bool(snap.get("expr_b64"))
    counts = {v: int(source.get(k) or 0) for v, (_, k, _) in DIMENSIONS.items()}
    counts["p"] = int(source["pricing_input_tokens"])
    short = int(source["cache_write_tokens"]) - counts["cc1h"] - counts["cc12h"]
    if short < 0:
        return None
    counts["cc"] = short
    rates = prices.copy()
    if expr:
        if rates["cache_price"] is None:
            counts["p"] += counts["cr"]
            counts["cr"] = 0
        if rates["write_price"] is None:
            counts["p"] += short
            counts["cc"] = 0
        rates.update(effective_rates(prices, source))
        # img_cr is taken out of BOTH raw cached and image counts. New API's
        # billing_tokens already stores normalized quantities for these logs.
        if snap.get("normalized_media"):
            if all(
                source.get("priced_" + k) is not None
                for k in ("input", "output", "read", "write")
            ):
                counts["p"] = int(source["priced_input"])
            else:
                return None
            counts["c"] = int(source["priced_output"])
            counts["cr"] = int(source["priced_read"])
            counts["cc"] = (
                int(source["priced_write"])
                if rates.get("write_price") is not None
                else 0
            )
            if rates.get("cache_price") is None:
                counts["cr"] = 0
            for v in ("img", "img_cr", "ai", "img_o", "ao", "cc1h", "cc12h"):
                if prices.get(DIMENSIONS[v][0]) is None:
                    counts[v] = 0
        else:
            if counts["img_cr"]:
                if rates.get("image_cache_price") is None:
                    counts["img_cr"] = 0
                else:
                    if counts["img_cr"] > min(
                        source["cache_read_tokens"], counts["img"]
                    ):
                        return None
                    counts["img"] -= counts["img_cr"]
                    if rates.get("cache_price") is not None:
                        counts["cr"] -= counts["img_cr"]
                    else:
                        counts["p"] -= counts["img_cr"]
            for v, base in (("img", "p"), ("ai", "p"), ("img_o", "c"), ("ao", "c")):
                if rates.get(DIMENSIONS[v][0]) is None:
                    counts[v] = 0
                elif snap.get("usage_semantic") != "anthropic":
                    counts[base] = max(0, counts[base] - counts[v])
    else:
        # Ordinary ratios are not a tiered multimodal tariff.
        for v in ("img", "img_cr", "ai", "img_o", "ao"):
            counts[v] = 0
    result = []
    for var, (field, _, label) in DIMENSIONS.items():
        n = counts[var]
        price = rates.get(field)
        if n < 0:
            return None
        if var not in ("p", "c", "cr", "cc") and not n:
            continue
        result.append(
            dict(
                label="计价输入" if var == "p" else label,
                tokens=n,
                price=price,
                weighted=n * price if price is not None else None if n else Decimal(0),
            )
        )
    return result
