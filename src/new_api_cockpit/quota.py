"""Administrator quota changes via New API's atomic add/subtract endpoint.

The reporting application's PostgreSQL connection remains read-only.  Quota
changes are never implemented by overwriting users.quota in this process.
"""

import hashlib
import json
import logging
import os
import urllib.error
import urllib.request
from decimal import Decimal, DecimalException, localcontext
from concurrent.futures import ThreadPoolExecutor

import psycopg
from psycopg.rows import dict_row

from new_api_cockpit import currency_display, user_pat, operation_records
from new_api_cockpit.money import Adjustment, explicit_amount
from new_api_cockpit.integrations.new_api.account import NoRedirect


QUOTA_PER_YUAN = Decimal("500000")
CONCURRENT_REQUESTS = 5
MAX_AMOUNT = Decimal("1000000000")


class QuotaError(ValueError):
    pass


class QuotaRequestUncertain(QuotaError):
    """A sent mutation may have committed; never automatically retry it."""


class QuoteChanged(QuotaError):
    """No changes in this batch were dispatched."""


QUOTE_CHANGED = "站点汇率或每美元额度已变更或无效，请重新预览未执行的用户。"


def connect():
    return psycopg.connect(
        connect_timeout=8,
        row_factory=dict_row,
        options="-c default_transaction_read_only=on -c statement_timeout=10000",
    )


def list_users():
    """Return account counters and display settings from one read-only snapshot."""
    with connect() as conn:
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        site, display = currency_display.read_site(conn)
        rows = conn.execute(
            """SELECT id,username,COALESCE(display_name,'') AS display_name,
                      COALESCE("group",'') AS user_group,
                      role,status,quota,used_quota,COALESCE(remark,'') AS remark,
                      (SELECT count(*) FROM tokens WHERE user_id=users.id AND deleted_at IS NULL) AS token_count
               FROM users WHERE deleted_at IS NULL ORDER BY id"""
        ).fetchall()
    # Keep the public fields explicit even if the query later needs more columns.
    return {
        "currency_display": display,
        "rows": [
            {
                "id": row["id"],
                "username": row["username"],
                "display_name": row["display_name"],
                "user_group": row["user_group"],
                "role": row["role"],
                "status": row["status"],
                "remark": row.get("remark", ""),
                "token_count": row.get("token_count", 0),
                "quota": row["quota"],
                "used_quota": row["used_quota"],
                "quota_usd": str(site.from_quota(row["quota"], "USD")),
                "used_quota_usd": str(site.from_quota(row["used_quota"], "USD")),
                # Legacy clients expect the fixed scale, not a site FX conversion.
                "quota_yuan": str(Decimal(row["quota"]) / QUOTA_PER_YUAN),
                "used_quota_yuan": str(Decimal(row["used_quota"]) / QUOTA_PER_YUAN),
            }
            for row in rows
        ],
    }


def validate_request(body):
    """Only the legacy form has a fixed unit count before the site read."""
    if not isinstance(body, dict):
        raise QuotaError("请求体必须是对象。")
    ids = body.get("user_ids")
    if not isinstance(ids, list) or not ids:
        raise QuotaError("请至少选择一个用户。")
    if any(type(value) is not int or value <= 0 for value in ids) or len(
        set(ids)
    ) != len(ids):
        raise QuotaError("用户 ID 必须是互不重复的正整数。")
    mode = body.get("mode")
    if mode not in ("add", "subtract"):
        raise QuotaError("只允许增加或减少额度，不允许覆盖。")
    if "amount_units" in body:
        raise QuotaError("请提交金额和币种，由服务端换算额度。")
    if explicit_amount(body):
        if body.get("currency") not in ("USD", "CNY") or "amount" not in body:
            raise QuotaError("请输入金额并选择 USD 或 CNY。")
        return ids, mode, None, None
    return ids, mode, *legacy_amount(body.get("amount_yuan"))


def legacy_amount(value):
    """Compatibility only: old amount_yuan always meant 500000 units per 1."""
    try:
        raw = str(value)
        if len(raw) > 128:
            raise ValueError()
        amount = Decimal(raw)
        # Check finiteness/range BEFORE arithmetic: sNaN and enormous
        # exponents otherwise raise outside the application's JSON handler.
        if not amount.is_finite() or not 0 < amount <= MAX_AMOUNT:
            raise ValueError()
        if amount.as_tuple().exponent < -128:
            raise ValueError()
        with localcontext() as context:
            context.prec = max(32, len(amount.as_tuple().digits) + 6)
            units = amount * QUOTA_PER_YUAN
            if units != units.to_integral_value():
                raise ValueError()
    except (DecimalException, ValueError):
        raise QuotaError("请输入有效金额。") from None
    return int(units), amount


def _preview_check(operator_id, ids, mode, adjustment):
    """Detect stale form data. Not an authorization token or an idempotency key."""
    site = adjustment.site
    # Integer ratios distinguish exact input changes, but not 7.3 versus 7.30.
    fields = (
        operator_id,
        ids,
        mode,
        adjustment.amount.as_integer_ratio(),
        adjustment.currency,
        adjustment.units,
        site.quota_per_unit.as_integer_ratio(),
        site.usd_cny_rate.as_integer_ratio() if adjustment.currency == "CNY" else None,
    )
    return hashlib.sha256(
        json.dumps(fields, separators=(",", ":")).encode()
    ).hexdigest()


def _confirmed_amount(conn, body):
    if not isinstance(body.get("quote"), dict):
        raise QuotaError("请先预览并提交预览返回的 quote。")
    try:
        site, _ = currency_display.read_site(conn)
    except ValueError:
        raise QuoteChanged(QUOTE_CHANGED) from None
    if not site.matches(body["quote"], body["currency"]):
        raise QuoteChanged(QUOTE_CHANGED)
    return Adjustment.parse(body, site)


def _operator(conn, username, *, pat_credential=None, require_pat=True):
    scoped = user_pat.configured() or pat_credential is not None
    row = conn.execute(
        (
            "SELECT id,username,role,status FROM users"
            if scoped
            else "SELECT id,username,role,status,access_token FROM users"
        )
        + " WHERE username=%s AND deleted_at IS NULL LIMIT 1",
        (username,),
    ).fetchone()
    if not row or row["role"] < 10 or row["status"] != 1:
        raise QuotaError("管理员账号已失效，请重新登录。")
    if scoped and require_pat:
        return with_user_pat(row, supplied=pat_credential)
    if not scoped and not row["access_token"]:
        raise QuotaError("当前管理员尚未生成 New API PAT，无法通过官方接口调整额度。")
    return row


def with_user_pat(operator, *, supplied=None):
    try:
        value = user_pat.get_user_pat(
            operator, {"user:write"}, actor_id=operator["id"], supplied=supplied
        )
    except user_pat.CredentialError as exc:
        raise QuotaError(str(exc)) from None
    return {**operator, "access_token": value}


def _targets(conn, ids, operator):
    rows = conn.execute(
        """SELECT id,username,role,quota FROM users
           WHERE id=ANY(%s) AND deleted_at IS NULL""",
        (ids,),
    ).fetchall()
    by_id = {row["id"]: row for row in rows}
    if len(by_id) != len(ids):
        raise QuotaError("所选用户有账号不存在或已删除，请刷新列表。")
    for user_id in ids:
        target = by_id[user_id]
        if operator["role"] != 100 and operator["role"] <= target["role"]:
            raise QuotaError(f"没有权限调整用户 {target['username']} 的额度。")
    return by_id


def preview(username, body, *, pat_credential=None):
    ids, mode, units, amount = validate_request(body)
    explicit = units is None
    with connect() as conn:
        if explicit:
            conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            site, _ = currency_display.read_site(conn)
            adjustment = Adjustment.parse(body, site)
            units = adjustment.units
        operator = _operator(
            conn, username, pat_credential=pat_credential, require_pat=False
        )
        targets = _targets(conn, ids, operator)
    delta = units if mode == "add" else -units
    if explicit:
        with localcontext(prec=150):
            total = adjustment.amount * len(ids)
        price = adjustment.snapshot()
        price["quote"]["check"] = _preview_check(operator["id"], ids, mode, adjustment)
        if len(ids) > CONCURRENT_REQUESTS:
            # The browser posts one wave at a time. Direct API clients may
            # still confirm the whole list with the original quote.
            price["wave_checks"] = [
                _preview_check(
                    operator["id"], ids[i : i + CONCURRENT_REQUESTS], mode, adjustment
                )
                for i in range(0, len(ids), CONCURRENT_REQUESTS)
            ]
        other = "CNY" if adjustment.currency == "USD" else "USD"

        def equivalent(quota):
            return str(site.from_quota(quota, other)) if site.usd_cny_rate else None

        return {
            **price,
            "mode": mode,
            "total_amount": str(total),
            "equivalent_amount": equivalent(units),
            "equivalent_total_amount": equivalent(units * len(ids)),
            "users": [
                {
                    "id": uid,
                    "username": targets[uid]["username"],
                    "before": str(
                        site.from_quota(targets[uid]["quota"], adjustment.currency)
                    ),
                    "estimated_after": str(
                        site.from_quota(
                            targets[uid]["quota"] + delta, adjustment.currency
                        )
                    ),
                    "equivalent_before": equivalent(targets[uid]["quota"]),
                    "equivalent_after": equivalent(targets[uid]["quota"] + delta),
                }
                for uid in ids
            ],
        }
    return {
        "mode": mode,
        "amount_yuan": str(amount),
        "users": [
            {
                "id": user_id,
                "username": targets[user_id]["username"],
                "before_yuan": str(Decimal(targets[user_id]["quota"]) / QUOTA_PER_YUAN),
                "estimated_after_yuan": str(
                    Decimal(targets[user_id]["quota"] + delta) / QUOTA_PER_YUAN
                ),
            }
            for user_id in ids
        ],
    }


def _call_manage(operator, user_id, mode, units):
    base = os.environ.get("NEW_API_INTERNAL_URL", "http://new-api:3000").rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise QuotaError("NEW_API_INTERNAL_URL 必须是 HTTP(S) 地址。")
    request = urllib.request.Request(
        base + "/api/user/manage",
        data=json.dumps(
            {"id": user_id, "action": "add_quota", "mode": mode, "value": units}
        ).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + operator["access_token"],
            "New-Api-User": str(operator["id"]),
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.build_opener(NoRedirect()).open(
            request, timeout=15
        ) as response:
            result = json.load(response)
    except urllib.error.HTTPError as exc:
        raise QuotaRequestUncertain(
            f"New API 返回 HTTP {exc.code}；该用户的操作结果需人工核对。"
        ) from None
    except (urllib.error.URLError, TimeoutError, ValueError):
        raise QuotaRequestUncertain(
            "New API 请求结果不明确；不要重试该用户，先核对实际额度和审计日志。"
        ) from None
    if not isinstance(result, dict) or type(result.get("success")) is not bool:
        raise QuotaRequestUncertain(
            "New API 响应无效，操作结果不明确，请先核对额度和审计日志。"
        )
    if not result["success"]:
        raise QuotaError("New API 拒绝了调整，请核对用户权限及额度限制。")


def apply(username, body, *, pat_credential=None):
    ids, mode, units, amount = validate_request(body)
    explicit = units is None
    with connect() as conn:
        if explicit:
            adjustment = _confirmed_amount(conn, body)
            units = adjustment.units
            pricing = adjustment.snapshot()
        else:
            pricing = {
                "amount_yuan": str(amount),
                "quote": currency_display.audit_quote(conn),
            }
        operator = _operator(conn, username, pat_credential=pat_credential)
        if explicit and body["quote"].get("check") != _preview_check(
            operator["id"], ids, mode, adjustment
        ):
            raise QuoteChanged("管理员、名单、操作或金额与预览不符，请重新预览。")
        targets = _targets(conn, ids, operator)
    operation_id = operation_records.begin_quota(
        operator,
        username,
        targets,
        ids,
        mode,
        units,
        pricing=pricing,
    )

    def attempt(user_id):
        try:
            _call_manage(operator, user_id, mode, units)
        except QuotaError as exc:
            return {
                "id": user_id,
                "username": targets[user_id]["username"],
                "ok": False,
                "state": "unknown"
                if isinstance(exc, QuotaRequestUncertain)
                else "failed",
                "message": str(exc),
            }
        except Exception as exc:
            # Do not leak request credentials or imply that a failed response
            # means the upstream mutation did not happen.
            logging.getLogger(__name__).error(
                "Quota request error for user %s (%s)", user_id, type(exc).__name__
            )
            return {
                "id": user_id,
                "username": targets[user_id]["username"],
                "ok": False,
                "state": "unknown",
                "message": "请求结果不明确，请先核对实际额度和审计日志，不要直接重试。",
            }
        return {
            "id": user_id,
            "username": targets[user_id]["username"],
            "ok": True,
            "state": "success",
        }

    results = []
    stopped = None
    with ThreadPoolExecutor(max_workers=CONCURRENT_REQUESTS) as pool:
        for offset in range(0, len(ids), CONCURRENT_REQUESTS):
            # The UI submits one wave per request. Direct API callers can also
            # submit a larger list. Recheck before each subsequent wave.
            if explicit and offset:
                try:
                    with connect() as conn:
                        _confirmed_amount(conn, body)
                except (ValueError, psycopg.Error):
                    stopped = "无法确认原换算配置，请重新预览未执行的用户。"
                    break
            wave_ids = ids[offset : offset + CONCURRENT_REQUESTS]
            operation_records.start_quota_wave(operation_id, wave_ids)
            wave = list(pool.map(attempt, wave_ids))
            operation_records.finish_quota(operation_id, wave, final=False)
            results.extend(wave)
            if any(not row["ok"] for row in wave):
                break  # Account for all in-flight requests, but never start another wave.
    operation_records.finish_quota(operation_id, [], final=True)
    return {
        "operation_id": str(operation_id),
        "mode": mode,
        **(pricing if explicit else {"amount_yuan": str(amount)}),
        **({"stopped_reason": stopped} if stopped else {}),
        "results": results,
        "completed": len(results) == len(ids) and all(row["ok"] for row in results),
        "remaining_user_ids": ids[len(results) :],
    }
