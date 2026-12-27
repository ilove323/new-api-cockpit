"""OpenAPI contract and documentation safety metadata, without database access.

Routes are described explicitly: this is not a route scanner pretending to know
request/response shapes. The documentation client consumes the same operation
metadata for headers, confirmation and examples. Backend authorization remains
the authority; these annotations do not grant permissions.
"""

import json
import re
from functools import cache
from importlib.metadata import PackageNotFoundError, version

from .expression_prices import PRICE_FIELDS, EXTRA_COUNTS
from . import intelligence_policy as drawing_policy


def obj(properties=None, required=(), **extra):
    return {
        "type": "object",
        "properties": properties or {},
        **({"required": list(required)} if required else {}),
        **extra,
    }


def array(items, **extra):
    return {"type": "array", "items": items, **extra}


def ref(name):
    return {"$ref": "#/components/schemas/" + name}


def text(description="", **extra):
    return {
        "type": "string",
        **({"description": description} if description else {}),
        **extra,
    }


def integer(minimum=0, **extra):
    return {"type": "integer", "minimum": minimum, **extra}


def choice(*values):
    return {"type": "string", "enum": list(values)}


BOOL = {"type": "boolean"}
MONEY = text("元；十进制字符串，API 不按表格的两位小数截断。", examples=["100.00"])
REPORT_MONEY = text(
    "原始 USD 账面金额；RMB 展示按 currency_display 的站点汇率换算。",
    examples=["1.25"],
)
LEGACY_QUOTA = text(
    "兼容字段：原始额度除以固定值 500000，不是按站点汇率换算的人民币。",
    examples=["100"],
)
CURRENCY_DISPLAY = obj(
    {
        "base_currency": {"const": "USD", "type": "string"},
        "default_currency": choice("USD", "CNY"),
        "quota_per_unit": text("本站每美元对应的额度数。", examples=["500000"]),
        "usd_cny_rate": {"type": ["string", "null"]},
        "rate_source": choice("USDExchangeRate", "new_api_default"),
    },
    description="跟随站点显示币种，CNY 对应 RMB，其他展示类型按 USD。网页局部切换不改变 API 返回的 USD 金额。",
)
AMOUNT = {
    **LEGACY_QUOTA,
    "description": "旧接口输入，1 对应 500000 额度，须精确换算为整数。不能与 amount/currency 混用。",
}
QUOTE = obj(
    {
        "quota_per_unit": text("每美元额度。"),
        "usd_cny_rate": {"type": ["string", "null"]},
    },
    ("quota_per_unit", "usd_cny_rate"),
    description="预览或列表读取时的站点配置，不是执行凭据。服务端核对后按最新配置计算。",
)
INPUT_MONEY = {
    "amount": text(
        "每人或每个 KEY 的十进制金额；CNY 表示人民币。", examples=["100.00"]
    ),
    "currency": choice("USD", "CNY"),
    "amount_yuan": AMOUNT,
}
PREVIEW_QUOTE = {
    **QUOTE,
    "properties": {
        **QUOTE["properties"],
        "check": text(
            "原样提交，用于核对本次预览的管理员、名单、方向、金额和换算设置。"
        ),
    },
    "required": [*QUOTE["required"], "check"],
}
RESULT_MONEY = {**INPUT_MONEY, "amount_units": integer(), "quote": QUOTE}


def money_variants(*, confirm=False):
    return [
        {
            "required": ["amount_yuan"],
            "not": {
                "anyOf": [{"required": [k]} for k in ("amount", "currency", "quote")]
            },
        },
        {
            "required": ["amount", "currency"] + (["quote"] if confirm else []),
            "not": {"required": ["amount_yuan"]},
        },
    ]


def quota_request(*, confirm=False):
    return obj(
        {
            "user_ids": ID_LIST,
            "mode": choice("add", "subtract"),
            **INPUT_MONEY,
            **({"quote": PREVIEW_QUOTE} if confirm else {}),
        },
        ("user_ids", "mode"),
        oneOf=money_variants(confirm=confirm),
    )


NULL_MONEY = {**MONEY, "type": ["string", "null"]}
NULL_REPORT_MONEY = {**REPORT_MONEY, "type": ["string", "null"]}
REPORT_PRICES = {
    key: {
        **NULL_REPORT_MONEY,
        "description": "请求发生时的 USD / 百万 Token 单价，无法还原时为 null。",
    }
    for key in PRICE_FIELDS
}
NULL_COUNT = {"type": ["integer", "null"], "minimum": 0}
TIME = text("ISO 8601 时间，含时区。", format="date-time")
ID_LIST = array(integer(1), minItems=1, uniqueItems=True)
GROUP_LIST = array(text(maxLength=256), minItems=1, maxItems=1000, uniqueItems=True)
CHANNEL = choice("feishu_app", "dingtalk_webhook", "wecom_webhook", "email")
WECOM_MEMBERS = array(
    text(maxLength=64, pattern=r"^[A-Za-z0-9_.@-]{1,64}$"), maxItems=100
)
WECOM_MOBILES = array(
    text(maxLength=21, pattern=r"^(?:\+?[0-9]{5,20}|@all)$"), maxItems=100
)
SCOPE = {
    "name": "scope_id",
    "in": "query",
    "description": "上游账本 ID，省略为全部；从账本列表取得，不是用户组。",
    "schema": integer(1),
    "example": 1,
}


def query(name, schema, description="", required=False, example=None):
    result = {
        "name": name,
        "in": "query",
        "required": required,
        "schema": schema,
        "description": description,
    }
    if example is not None:
        result["example"] = example
    if schema.get("type") == "array":
        result.update(style="form", explode=True)
    return result


DATES = [
    query(
        "start", text(), "北京时间起始日期/分钟/秒，不带时区偏移。", True, "2026-10-01"
    ),
    query(
        "end",
        text(),
        "北京时间结束边界，包含该秒/当天；区间最多 367 天。",
        True,
        "2026-10-09",
    ),
]
DIAGNOSTICS = [
    query(
        "include_failures", choice("1"), "增加失败次数和错误码；默认不读取失败日志。"
    ),
    query(
        "details",
        choice("lazy"),
        "配置监控库时将公式保存为 15 分钟快照；省略返回完整详情。",
    ),
]
USER_NAME = query("user", text(), "精确匹配单个日志用户名，与按 ID 筛选二选一。")


DETAIL_MODE = [
    query(
        "missing_token", choice("1"), "同时选择令牌 ID 为 NULL 的日志（与 0 不同）。"
    ),
    query("by_token", choice("1"), "过滤后按令牌拆行。"),
]
TOKEN_FILTERS = [
    query("token_id", array(integer(), maxItems=500), "重复参数，按令牌 ID 筛选。"),
    query(
        "group", array(text(maxLength=128), maxItems=500), "重复参数；空值匹配空分组。"
    ),
]
EXPORT_MODE = [
    query("export_scope", choice("ledger", "filtered"), "整个账本区间或筛选明细。"),
    query(
        "model_mode",
        choice("summary", "model"),
        "筛选明细按模型汇总或分模型，默认分模型。",
    ),
]
MISSING_DIMENSIONS = [
    query(
        "missing_user", choice("1"), "同时选择无用户 ID 且用户名为 NULL 的历史记录。"
    ),
    query("missing_model", choice("1"), "同时选择模型名为 NULL 的历史记录。"),
]
DIMENSION_LISTS = [
    query("user_id", array(integer(), maxItems=500), "重复参数，按用户 ID 筛选。"),
    query(
        "unowned_user",
        array(text(maxLength=256), maxItems=500),
        "无用户 ID 时精确匹配日志名。",
    ),
    query(
        "model",
        array(text(maxLength=512), maxItems=500),
        "可重复；旧版不指定范围的导出只接受单个模型。",
    ),
]
USER_MODEL = [USER_NAME, *MISSING_DIMENSIONS, *DIMENSION_LISTS]


def ledger_amounts(*keys):
    amounts = obj({key: {"type": ["string", "null"]} for key in keys})
    return obj(
        {"USD": amounts, "CNY": amounts},
        ("USD",),
        description="按当前配置换算的十进制金额。汇率无效时不提供 CNY。",
    )


LEDGER_INPUT = {
    "oneOf": [
        {"type": "null", "description": "保留未编辑的原值。"},
        obj(
            {
                "amount": text("非负，最多两位小数，上限 999999999999。"),
                "currency": choice("USD", "CNY"),
            },
            ("amount", "currency"),
        ),
    ]
}
LEDGER_SETTINGS = {
    "enabled": BOOL,
    "version": integer(1),
    "start_month": text("1970-01 至本月。", pattern=r"^\d{4}-\d{2}$"),
}
LEDGER_KEYS = (*LEDGER_SETTINGS, "budget", "threshold")


SCHEMAS = {
    "Error": obj(
        {"error": text(), "code": text(), "login_url": text(), "uncertain": BOOL},
        ("error",),
    ),
    "Scope": obj(
        {
            "id": integer(1),
            "kind": choice("all", "tag", "ungrouped"),
            "tag_value": text(),
        },
        ("id", "kind", "tag_value"),
    ),
    "Balance": obj(
        {
            "code": {"type": "integer", "const": 0},
            "data": obj(
                {
                    "site": text(),
                    "currency": choice("CNY", "USD"),
                    "scope": ref("Scope"),
                    **{
                        key: {
                            "type": "number",
                            "description": "按本次 currency 返回的金额。",
                        }
                        for key in (
                            "total_quota",
                            "used_quota",
                            "remaining_quota",
                            "alert_threshold",
                        )
                    },
                    "usage_percent": {"type": ["number", "null"]},
                    "checked_at": TIME,
                },
                (
                    "site",
                    "currency",
                    "total_quota",
                    "used_quota",
                    "remaining_quota",
                    "alert_threshold",
                    "checked_at",
                ),
            ),
        }
    ),
    "Alert": obj(
        {
            "scope": ref("Scope"),
            "has_alert": BOOL,
            "alert": {
                "type": ["object", "null"],
                "description": "当前报警；无报警为 null。按站点 currency（USD 或 CNY）返回金额。",
            },
        }
    ),
    "UsageFormula": obj(
        {
            "mode": choice("historical", "unknown"),
            "prices": obj(REPORT_PRICES),
            "matched_tier": BOOL,
            "buckets": array(
                obj(
                    {
                        "ratio": {"type": ["string", "null"]},
                        "request_count": integer(),
                        "actual": REPORT_MONEY,
                        "calculated": NULL_REPORT_MONEY,
                        "terms": array(
                            obj(
                                {
                                    "label": text(),
                                    "tokens": integer(),
                                    "price": {"type": ["string", "null"]},
                                    "weighted": {"type": ["string", "null"]},
                                }
                            )
                        ),
                    }
                )
            ),
            "actual": {
                **REPORT_MONEY,
                "description": "unknown 模式保留的日志金额（USD）。",
            },
            "calculated": NULL_REPORT_MONEY,
            "difference": {
                **NULL_REPORT_MONEY,
                "description": "实际消费减试算金额（USD），无法完整计算时为 null。",
            },
            "metadata_error_count": integer(),
        },
        ("mode", "calculated", "difference"),
        description="行金额取 amount。historical 按请求价格和倍率分桶，实际消费见 buckets[].actual。unknown 不试算。精简列表通过详情接口取得同一份公式。",
    ),
    "UsageRow": obj(
        {
            "user_id": NULL_COUNT,
            "username": {"type": ["string", "null"]},
            "display_name": text(),
            "model_name": {"type": ["string", "null"]},
            "tier_name": text(),
            "token_id": NULL_COUNT,
            "token_name": text(),
            "request_count": integer(),
            **{
                key: NULL_COUNT
                for key in (
                    "total_tokens",
                    "input_tokens",
                    "output_tokens",
                    "cache_read_tokens",
                    "cache_write_tokens",
                )
            },
            **REPORT_PRICES,
            **{key: NULL_COUNT for key in EXTRA_COUNTS},
            "fixed_price": NULL_REPORT_MONEY,
            "billing_method": choice("ratio", "expression", "fixed", "unknown"),
            "billing_unit": choice(
                "token", "image", "request", "task", "dynamic", "unknown"
            ),
            "pricing_status": text(),
            "historical_tier": text(),
            "rule_multiplier": NULL_MONEY,
            **{
                k: {"type": ["string", "null"]}
                for k in (
                    "task_plugin",
                    "rule_summary",
                    "pricing_rule",
                    "price_condition",
                    "task_rule",
                )
            },
            "task_rates": obj(additionalProperties=REPORT_MONEY),
            "task_counts": obj(additionalProperties=text()),
            "group_ratio": {
                **NULL_MONEY,
                "description": "请求日志记录的分组倍率；不同倍率分别成行。",
            },
            "amount": {
                **REPORT_MONEY,
                "description": "日志实际消费的原始 USD 值，不以当前价格重计，也不随网页币种切换。",
            },
            "failure_count": integer(),
            "failure_codes": {"type": "object", "additionalProperties": integer()},
            "cost_formula": ref("UsageFormula"),
            "report_id": text(format="uuid"),
            "row_id": integer(),
        }
    ),
    "Usage": obj(
        {
            "scope": ref("Scope"),
            "start": text(),
            "end": text(),
            "rows": array(ref("UsageRow")),
            "totals": obj(
                {"amount": REPORT_MONEY, "total_tokens": NULL_COUNT},
                description="金额、各项 Token、请求数、用户/模型数、区间秒数及平均 TPM/RPM。",
            ),
            "rankings": obj(
                description="model_amount、user_tokens、user_amount 排名。"
            ),
            "updated_at": TIME,
            "currency_display": CURRENCY_DISPLAY,
        }
    ),
    "Settings": {
        "oneOf": [
            obj(
                {
                    **LEDGER_SETTINGS,
                    "budget": LEDGER_INPUT,
                    "threshold": LEDGER_INPUT,
                    "quote": QUOTE,
                },
                (*LEDGER_KEYS, "quote"),
            ),
            obj(
                {**LEDGER_SETTINGS, "budget": LEGACY_QUOTA, "threshold": LEGACY_QUOTA},
                LEDGER_KEYS,
                **{"not": {"required": ["quote"]}},
                description="无 quote 时两项均为原账本单位。",
            ),
        ]
    },
    "BalanceStatus": obj(
        {
            "configured": BOOL,
            "scope": ref("Scope"),
            "currency_display": CURRENCY_DISPLAY,
            "settings": obj(
                {
                    "enabled": BOOL,
                    "version": integer(1),
                    "start_month": text(format="date"),
                    "budget": LEGACY_QUOTA,
                    "threshold": LEGACY_QUOTA,
                    "amounts": ledger_amounts("budget", "threshold"),
                }
            ),
            "state": {
                "type": ["object", "null"],
                "properties": {
                    "amounts": ledger_amounts(
                        "current_amount", "archived_amount", "spent", "remaining"
                    )
                },
                "description": "最近检查的本月、已归档消费、累计消费、余额、截止时间及错误。",
            },
            "months": array(
                obj(
                    {
                        "month": text(),
                        "amount": LEGACY_QUOTA,
                        "amounts": ledger_amounts("amount"),
                    }
                )
            ),
            "alerts": array(
                obj(
                    {
                        "amounts": ledger_amounts(
                            "budget", "spent", "remaining", "threshold"
                        )
                    }
                )
            ),
            "valid": BOOL,
            "stale": BOOL,
        },
        ("configured",),
    ),
    "HistoryRow": obj(
        {
            "month": text(),
            "scope_id": integer(1),
            "scope_name": text(),
            "channel_id": {"type": ["integer", "null"]},
            "channel_name": text(),
            **{
                k: {**LEGACY_QUOTA, "type": ["string", "null"]}
                for k in ("before", "after", "difference")
            },
            "amounts": ledger_amounts("before", "after", "difference"),
        },
        ("month", "before", "after", "difference", "amounts"),
    ),
    "Notification": obj(
        {
            "channel": CHANNEL,
            "enabled": BOOL,
            "version": integer(1),
            "last_attempt_at": {"type": ["string", "null"]},
            "last_success_at": {"type": ["string", "null"]},
            "last_error": text(),
            "app_id": text(),
            "receive_id_type": choice("chat_id", "user_id"),
            "receive_id": text(),
            "secret_configured": BOOL,
            "webhook_configured": BOOL,
            "signing_enabled": BOOL,
            "signing_secret_configured": BOOL,
            "mentioned_list": WECOM_MEMBERS,
            "mentioned_mobile_list": WECOM_MOBILES,
            "smtp_host": text(),
            "smtp_port": integer(1, maximum=65535),
            "smtp_security": choice("smtp", "starttls", "smtps"),
            "auth_enabled": BOOL,
            "username": text(),
            "password_configured": BOOL,
            "from_address": text(),
            "from_name": text(),
            "recipients": array(text()),
        },
        description="只返回所选渠道的非敏感字段和凭据配置标记，不回传凭据。",
    ),
    "User": obj(
        {
            "id": integer(1),
            "username": text(),
            "display_name": text(),
            "user_group": text(),
            "role": integer(),
            "status": {"type": "integer", "enum": [1, 2]},
            "remark": text(),
            "token_count": integer(),
            "quota": {"type": "integer"},
            "quota_yuan": LEGACY_QUOTA,
            "used_quota_yuan": LEGACY_QUOTA,
        }
    ),
    "UserBalance": {
        "allOf": [
            ref("User"),
            obj(
                {
                    "used_quota": {
                        "type": "integer",
                        "description": "账户累计已用额度。",
                    },
                    "quota_usd": {
                        **REPORT_MONEY,
                        "description": "剩余额度（USD），可为负数。",
                    },
                    "used_quota_usd": {
                        **REPORT_MONEY,
                        "description": "账户累计已用额度（USD）。",
                    },
                },
                ("used_quota", "quota_usd", "used_quota_usd"),
            ),
        ]
    },
    "UserDetail": obj(
        {
            "id": integer(1),
            "username": text(),
            "display_name": text(),
            "group": text(),
            "remark": text(),
            "status": {"type": "integer"},
            "role": integer(),
            "available_groups": array(text()),
        }
    ),
    "Key": obj(
        {
            "id": integer(1),
            "user_id": integer(1),
            "name": text(),
            "masked_key": text(),
            "token_group": text(),
            "group": text(),
            "status": {"type": "integer"},
            "effective_status": {"type": "integer"},
            "expired_time": {"type": "integer"},
            "remain_quota": {"type": "integer"},
            "used_quota": {"type": "integer"},
            "remain_quota_yuan": LEGACY_QUOTA,
            "used_quota_yuan": LEGACY_QUOTA,
            "remain_quota_usd": REPORT_MONEY,
            "used_quota_usd": REPORT_MONEY,
            "unlimited_quota": BOOL,
            "model_limits_enabled": BOOL,
            "model_limits": text(),
            "allow_ips": text(),
            "cross_group_retry": BOOL,
            "auto_groups": array(text()),
            "available_groups": array(text()),
        },
        description="列表使用 masked_key；详情不返回明文 KEY。",
    ),
    "KeyFilters": obj(
        {
            "user_statuses": array({"type": "integer", "enum": [1, 2]}, default=[1]),
            "token_statuses": array(
                {"type": "integer", "enum": [1, 2, 3, 4]}, default=[1, 2, 3, 4]
            ),
            "user_groups": {**array(text(maxLength=64)), "type": ["array", "null"]},
            "token_groups": {**array(text(maxLength=64)), "type": ["array", "null"]},
            "user_id": integer(1),
            "search": text(maxLength=200),
            "page": integer(1, default=1),
            "page_size": integer(1, maximum=100, default=50),
        },
        description="组精确匹配，搜索为字面关键字；按用户分页。数组省略/null 不限制，空数组不匹配。",
    ),
    "ActionResult": obj(
        {
            "ok": BOOL,
            "operation_id": text(format="uuid"),
            "result": {
                "type": ["object", "null"],
                "description": "通常 null；KEY reveal 返回 key 明文，仅明确调用才提供。",
            },
        }
    ),
    "QuotaRequest": quota_request(),
    "QuotaConfirmation": quota_request(confirm=True),
    "QuotaPreview": obj(
        {
            "mode": choice("add", "subtract"),
            **RESULT_MONEY,
            "quote": PREVIEW_QUOTE,
            "wave_checks": array(
                text(),
                description="超过 5 人时，按原顺序每 5 人一组的校验值。整批提交使用原始 quote。",
            ),
            "equivalent_amount": {
                "type": ["string", "null"],
                "description": "每人实际额度折算为另一币种的金额，汇率不可用时为 null。",
            },
            "equivalent_total_amount": {
                "type": ["string", "null"],
                "description": "整批实际增减额度按预览汇率折算的另一币种总额。",
            },
            "total_amount": text("所选人数乘每人输入金额。"),
            "users": array(
                obj(
                    {
                        "id": integer(1),
                        "username": text(),
                        "before": text("当前余额，按输入币种。"),
                        "estimated_after": text("按整数增减额度估算，按输入币种。"),
                        "equivalent_before": {
                            "type": ["string", "null"],
                            "description": "另一币种的当前余额。",
                        },
                        "equivalent_after": {
                            "type": ["string", "null"],
                            "description": "另一币种的预计余额。",
                        },
                        "before_yuan": LEGACY_QUOTA,
                        "estimated_after_yuan": LEGACY_QUOTA,
                    }
                )
            ),
        }
    ),
    "QuotaResult": obj(
        {
            "operation_id": text(format="uuid"),
            "mode": text(),
            **RESULT_MONEY,
            "stopped_reason": text("批次之间换算设置变化时的停止原因。"),
            "results": array(
                obj(
                    {
                        "id": integer(1),
                        "username": text(),
                        "ok": BOOL,
                        "state": choice("success", "failed", "unknown"),
                        "message": text(),
                    }
                )
            ),
            "completed": BOOL,
            "remaining_user_ids": array(integer(1)),
        }
    ),
    "Schedule": obj(
        {
            "enabled": BOOL,
            "period": choice("daily", "weekly", "monthly"),
            "operation": choice("add", "subtract"),
            **INPUT_MONEY,
            "groups": GROUP_LIST,
            "version": integer(1),
        },
        ("enabled", "period", "operation", "groups"),
        oneOf=money_variants(),
    ),
    "OperationCounts": obj(
        {
            "total": integer(description="已发起人数或操作项数，不包含未发起的目标。"),
            "success": integer(),
            "failed": integer(),
            "uncertain": integer(description="结果不明确或请求中。"),
            "planned": integer(
                description="定时调额启动时的计划人数。旧记录可能没有此字段。"
            ),
            "unsent": integer(description="尚未发起的人数，含资格变化已跳过的用户。"),
            "skipped": integer(
                description="因个人资格变化跳过的人数，包含在 unsent 内。"
            ),
        }
    ),
    "Record": obj(
        {
            "id": {"type": ["string", "integer"]},
            "source": choice("management", "schedule"),
            "occurred_at": TIME,
            "operator_id": integer(),
            "operator_name": text(),
            "action": text(),
            "state": text(),
            "parameters": obj(),
            "counts": ref("OperationCounts"),
            "message": text("定时任务的中断或停止原因。"),
            "target_users": array(obj()),
            "target_user_count": integer(),
            "target_rule": obj(),
        }
    ),
    "Session": obj(
        {
            "id": integer(1),
            "username": text(),
            "role": integer(),
            "session_id": text(),
            "expires_at": integer(),
        },
        description="浏览器会话身份；不包含 JWT 或 PAT。",
    ),
}


IMAGE_STUDIO_SCHEMAS = {
    "ImageStudioToken": obj(
        {
            "id": integer(1),
            "name": text(),
            "key_masked": text("脱敏摘要；不返回模型 KEY 原值。"),
            "group": text("令牌实际分组，不限制名称。"),
            "status": integer(),
            "expired_time": {
                "type": "integer",
                "description": "Unix 秒；-1 永不过期。",
            },
            "remain_quota": {"type": "integer", "description": "原始 quota 单位。"},
            "unlimited_quota": BOOL,
            "usable": BOOL,
            "unavailable_reason": text(),
        },
        (
            "id",
            "name",
            "key_masked",
            "group",
            "status",
            "expired_time",
            "remain_quota",
            "unlimited_quota",
            "usable",
            "unavailable_reason",
        ),
    ),
    "ImageStudioTokens": obj(
        {
            "tokens": array(ref("ImageStudioToken")),
            "token_manager_path": {"type": "string", "const": "/keys"},
        },
        ("tokens", "token_manager_path"),
    ),
    "ImageStudioModelRequest": obj(
        {"token_id": integer(1, maximum=2147483647)},
        ("token_id",),
        additionalProperties=False,
    ),
    "ImageStudioContractRevision": text(
        "models 返回的有效路由契约摘要；提交时复核，变化返回 409，未调用模型。",
        pattern=r"^[0-9a-f]{64}$",
    ),
    "ImageStudioAllowedParameters": obj(
        {
            "sizes": array(text()),
            "custom_size": BOOL,
            "qualities": array(text()),
            "formats": array(choice("png", "jpeg", "webp")),
            "backgrounds": array(text()),
            "input_fidelity": array(text()),
            "max_images": integer(0, maximum=4),
            "allowed_fields": array(
                choice(
                    "size",
                    "quality",
                    "output_format",
                    "background",
                    "output_compression",
                    "input_fidelity",
                )
            ),
        },
        (
            "sizes",
            "custom_size",
            "qualities",
            "formats",
            "backgrounds",
            "input_fidelity",
            "max_images",
            "allowed_fields",
        ),
        description="生成/编辑分别声明；实际参数取所有可路由渠道的交集。",
    ),
    "ImageStudioInputLimits": obj(
        {
            "mime_types": array(
                choice("image/png", "image/jpeg", "image/webp"), minItems=1
            ),
            "max_bytes": integer(1, maximum=8388608),
            "max_pixels": integer(1, maximum=16000000),
            "max_total_pixels": integer(1, maximum=32000000),
            "max_dimension": integer(1, maximum=16000),
            "max_aspect_ratio": integer(1, maximum=100),
        },
        (
            "mime_types",
            "max_bytes",
            "max_pixels",
            "max_total_pixels",
            "max_dimension",
            "max_aspect_ratio",
        ),
    ),
    "ImageStudioModel": obj(
        {
            "id": text("精确模型 ID；日期快照不继承基础型号授权。"),
            "revision": ref("ImageStudioContractRevision"),
            "generation": {
                "anyOf": [
                    obj(
                        {"parameters": ref("ImageStudioAllowedParameters")},
                        ("parameters",),
                    ),
                    {"type": "null"},
                ]
            },
            "edit": {
                "anyOf": [
                    obj(
                        {
                            "parameters": ref("ImageStudioAllowedParameters"),
                            "inputs": ref("ImageStudioInputLimits"),
                            "local_strategy": choice(
                                "native-mask", "reference-only", "unavailable"
                            ),
                            "max_images": integer(1, maximum=4),
                        },
                        ("parameters", "local_strategy", "max_images", "inputs"),
                    ),
                    {"type": "null"},
                ]
            },
            "unavailable_reason": text("未配置或共同契约冲突时的简短说明。"),
        },
        ("id", "revision", "generation", "edit"),
    ),
    "ImageStudioIntent": obj(
        {
            "operation": choice("generate", "whole", "local"),
            "has_annotations": BOOL,
            "reference_roles": array(
                choice("reference", "subject", "style", "composition"), maxItems=3
            ),
        },
        ("operation", "has_annotations", "reference_roles"),
        additionalProperties=False,
        description="选区决定 local；没有选区的标注编辑用 whole。generate 不可携带标注或参考图。",
    ),
    "ImageStudioModels": obj({"models": array(ref("ImageStudioModel"))}, ("models",)),
    "ImageStudioParameters": obj(
        {
            "size": text(
                "从 models 返回的 sizes 选择；自定义尺寸为 16 的倍数、最长边 3840、比例不超过 3:1、像素 655360～8294400。",
                default="auto",
            ),
            "quality": text("从所选模型的 qualities 选择。", default="auto"),
            "output_format": {**choice("png", "jpeg", "webp"), "default": "png"},
            "background": text(
                "从所选模型的 backgrounds 选择；JPEG 不允许 transparent。",
                default="auto",
            ),
            "output_compression": integer(
                0, maximum=100, description="仅 JPEG/WebP 可发送；PNG 必须省略。"
            ),
            "input_fidelity": text(
                "仅编辑模式且模型能力允许时发送；从 input_fidelity 选择。"
            ),
        },
        additionalProperties=False,
        description="各字段可省略，空对象使用默认参数；n 由服务端固定为 1，客户端不能指定。",
        allOf=[
            {
                "if": {"properties": {"output_format": {"const": "png"}}},
                "then": {"not": {"required": ["output_compression"]}},
            },
            {
                "not": {
                    "properties": {
                        "background": {"const": "transparent"},
                        "output_format": {"const": "jpeg"},
                    },
                    "required": ["background", "output_format"],
                }
            },
        ],
    ),
    "ImageStudioGenerationParameters": {
        "allOf": [
            ref("ImageStudioParameters"),
            {"not": {"required": ["input_fidelity"]}},
        ],
        "description": "文生图不接受 input_fidelity；其他字段可省略。",
    },
    "ImageStudioRequestId": text(
        "当前账号下的短期去重 ID；回执有效期内同 ID 不再派发，输入改变返回 409。到期后不保证幂等。",
        pattern=r"^[A-Za-z0-9_-]{8,128}$",
        minLength=8,
        maxLength=128,
    ),
    "ImageStudioGenerationRequest": obj(
        {
            "token_id": integer(1, maximum=2147483647),
            "model": text(
                "所选本人 KEY 授权且已配置图片协议的精确模型 ID。",
                minLength=1,
                maxLength=256,
                pattern=r"^[^\x00-\x1f\x7f]+$",
            ),
            "prompt": text(
                "非空提示词，不含 NUL。",
                minLength=1,
                maxLength=32000,
                pattern=r"^[^\x00]*$",
            ),
            "parameters": ref("ImageStudioGenerationParameters"),
            "request_id": ref("ImageStudioRequestId"),
            "contract_revision": ref("ImageStudioContractRevision"),
            "intent": ref("ImageStudioIntent"),
        },
        (
            "token_id",
            "model",
            "prompt",
            "parameters",
            "request_id",
            "contract_revision",
            "intent",
        ),
        additionalProperties=False,
    ),
    "ImageStudioEditRequest": obj(
        {
            "token_id": text(
                "1～2147483647 的令牌 ID；普通表单字段，仅一次。",
                pattern=r"^[1-9][0-9]{0,9}$",
            ),
            "model": text(
                "精确模型 ID；普通表单字段，仅一次。",
                minLength=1,
                maxLength=256,
                pattern=r"^[^\x00-\x1f\x7f]+$",
            ),
            "prompt": text(
                "用户原始提示词，有指导标注时可为空；不含 NUL，仅一次。",
                minLength=0,
                maxLength=32000,
                pattern=r"^[^\x00]*$",
            ),
            "parameters": text(
                "ImageStudioParameters 的 JSON 文本；普通表单字段，仅一次，不是文件。",
                contentMediaType="application/json",
                contentSchema=ref("ImageStudioParameters"),
            ),
            "request_id": {
                **ref("ImageStudioRequestId"),
                "description": "普通表单字段，仅一次；短期去重 ID。",
            },
            "contract_revision": ref("ImageStudioContractRevision"),
            "intent": text(
                "ImageStudioIntent 的 JSON 文本；operation 为 whole 或 local。",
                contentMediaType="application/json",
                contentSchema=ref("ImageStudioIntent"),
            ),
            "image[]": array(
                text("实际 PNG/JPEG/WebP 文件；单图最多 8 MiB。", format="binary"),
                minItems=1,
                maxItems=4,
                description="重复的同名文件 part，保持顺序：主图、可选指导图、其他参考图；指导图也占名额。",
            ),
            "mask": text(
                "仅 native-mask 局部编辑必填；reference-only 或整图编辑禁止发送；小于 4 MB 的带 alpha PNG，尺寸须与方向归一后的第一张工作图一致。alpha=0 可修改，255 保护。",
                format="binary",
            ),
        },
        (
            "token_id",
            "model",
            "prompt",
            "parameters",
            "request_id",
            "contract_revision",
            "intent",
            "image[]",
        ),
        additionalProperties=False,
        description="multipart 总上传最多 24 MiB；单张输入最多 16 MP，输入图合计最多 32 MP。整图编辑省略 mask。",
    ),
    "ImageStudioImage": obj(
        {
            "b64_json": text(
                "验证并解码后的图片；最多 8.5 MP。", contentEncoding="base64"
            ),
            "mime": choice("image/png", "image/jpeg", "image/webp"),
            "width": integer(1),
            "height": integer(1),
        },
        ("b64_json", "mime", "width", "height"),
    ),
    "ImageStudioResult": obj(
        {
            "images": array(ref("ImageStudioImage"), minItems=1, maxItems=1),
            "model": text(),
            "request_id": text(),
            "duration_seconds": {"type": "number", "minimum": 0},
            "usage": obj(description="上游提供时返回；字段取决于模型。"),
            "upstream_request_id": text("上游提供时返回。"),
        },
        ("images", "model", "request_id", "duration_seconds"),
        description="同步响应；不创建任务或持久保存图片、提示词、结果。",
    ),
    "ImageStudioError": obj(
        {
            "error": text(),
            "code": text(),
            "uncertain": BOOL,
            "login_url": text(),
            "details": obj(
                {
                    "category": text(),
                    "http_status": integer(100, maximum=599),
                    "provider_code": text(),
                    "param": text(),
                    "upstream_request_id": text(),
                    "receipt_state": choice(
                        "dispatched", "succeeded", "failed", "unknown"
                    ),
                }
            ),
        },
        ("error", "code"),
        description="uncertain=true 表示可能已计费，不能自动重发；认证错误可附 login_url。",
    ),
}


def action_body(actions):
    return {
        "oneOf": [
            obj(
                {"action": {"type": "string", "const": name}, "changes": schema},
                ("action", "changes"),
                additionalProperties=False,
            )
            for name, schema in actions.items()
        ]
    }


USER_ACTION = action_body(
    {
        "create": obj(
            {
                "username": text(maxLength=20),
                "display_name": text(maxLength=20),
                "password": text(writeOnly=True, format="password"),
            },
            ("username", "password"),
        ),
        "edit": obj(
            {
                "username": text(maxLength=20),
                "display_name": text(maxLength=20),
                "group": text(),
                "remark": text(maxLength=255),
            },
            additionalProperties=False,
        ),
        "group": obj({"group": text()}, ("group",), additionalProperties=False),
        "password": obj(
            {
                "password": text(
                    "8～72 UTF-8 字节。", writeOnly=True, format="password"
                ),
                "password_confirm": text(writeOnly=True, format="password"),
            },
            ("password", "password_confirm"),
            additionalProperties=False,
        ),
        **{
            action: obj(additionalProperties=False)
            for action in ("enable", "disable", "delete")
        },
    }
)
KEY_FIELDS = {
    "name": text("最多 50 UTF-8 字节。"),
    "group": text(maxLength=64),
    "expired_time": {
        "type": "integer",
        "description": "Unix 秒，-1 永不过期。",
        "default": -1,
    },
    "model_limits_enabled": BOOL,
    "model_limits": text(maxLength=10000),
    "allow_ips": text(maxLength=10000),
    "cross_group_retry": BOOL,
    "auto_groups": array(text()),
}
KEY_ACTION = action_body(
    {
        "create": obj(
            {**KEY_FIELDS, **INPUT_MONEY, "quote": QUOTE, "unlimited_quota": BOOL},
            ("name",),
            additionalProperties=False,
        ),
        "edit": obj(KEY_FIELDS, additionalProperties=False),
        "group": obj(
            {"group": text(maxLength=64)}, ("group",), additionalProperties=False
        ),
        "quota": obj(
            {
                "mode": choice("set", "add", "subtract", "unlimited"),
                **INPUT_MONEY,
                "quote": QUOTE,
            },
            ("mode",),
            additionalProperties=False,
        ),
        **{
            action: obj(additionalProperties=False)
            for action in ("reveal", "enable", "disable", "delete")
        },
    }
)
NOTICE_FIELDS = {"channel": CHANNEL, "enabled": BOOL, "version": integer(1)}
NOTIFICATION_BODY = {
    "oneOf": [
        obj(
            {
                **NOTICE_FIELDS,
                "channel": {"const": "feishu_app", "type": "string"},
                "app_id": text(maxLength=512),
                "app_secret": text(
                    "留空保持原值；更改 App ID 后需重填。",
                    writeOnly=True,
                    format="password",
                ),
                "receive_id_type": choice("chat_id", "user_id"),
                "receive_id": text(maxLength=512),
            },
            ("channel", "enabled", "version"),
        ),
        obj(
            {
                **NOTICE_FIELDS,
                "channel": {"const": "dingtalk_webhook", "type": "string"},
                "webhook_url": text(writeOnly=True, maxLength=2048),
                "signing_enabled": BOOL,
                "signing_secret": text(
                    writeOnly=True, format="password", maxLength=512
                ),
            },
            ("channel", "enabled", "version", "signing_enabled"),
        ),
        obj(
            {
                **NOTICE_FIELDS,
                "channel": {"const": "wecom_webhook", "type": "string"},
                "webhook_url": text(
                    "官方群机器人完整地址，留空沿用已保存地址。",
                    writeOnly=True,
                    format="password",
                    maxLength=2048,
                ),
                "mentioned_list": WECOM_MEMBERS,
                "mentioned_mobile_list": WECOM_MOBILES,
            },
            ("channel", "enabled", "version"),
        ),
        obj(
            {
                **NOTICE_FIELDS,
                "channel": {"const": "email", "type": "string"},
                "smtp_host": text(maxLength=253),
                "smtp_port": integer(1, maximum=65535),
                "smtp_security": choice("smtp", "starttls", "smtps"),
                "auth_enabled": BOOL,
                "username": text(maxLength=512),
                "password": text(
                    "留空保留；改变连接目标或用户名后需重新填写。",
                    writeOnly=True,
                    format="password",
                    maxLength=1024,
                ),
                "from_address": text(maxLength=254),
                "from_name": text(maxLength=128),
                "recipients": array(text(maxLength=254), maxItems=100),
            },
            (
                "channel",
                "enabled",
                "version",
                "smtp_port",
                "smtp_security",
                "auth_enabled",
            ),
        ),
    ]
}


def operation(
    method,
    path,
    summary,
    tag,
    response,
    *,
    description="",
    params=(),
    body=None,
    example=None,
    header=None,
    effect="read",
    pat=False,
    status=200,
    testable=True,
):
    parameters = list(params)
    for name in re.findall(r"\{([^}]+)\}", path):
        schema = (
            text(format="uuid")
            if name == "operation_id"
            else choice("management", "schedule")
            if name == "source"
            else text("management 使用 UUID；schedule 使用正整数 ID。")
            if name == "record_id"
            else integer(
                0 if name in {"user_id", "key_id"} and path.endswith("/action") else 1
            )
        )
        parameters.append(
            {
                "name": name,
                "in": "path",
                "required": True,
                "schema": schema,
                "example": "management"
                if name == "source"
                else "00000000-0000-4000-8000-000000000001"
                if name in {"operation_id", "record_id"}
                else 23,
            }
        )
    confirm_headers = {header[0]: header[1]} if header else {}
    for name, value in confirm_headers.items():
        parameters.append(
            {
                "name": name,
                "in": "header",
                "required": True,
                "schema": {"type": "string", "const": value},
                "example": value,
                "description": "调试器自动填写；不表示幂等或已确认实际操作。",
            }
        )
    responses = {
        str(status): {
            "description": "成功；批量接口还须核对逐项结果。",
            "content": {"application/json": {"schema": response}},
        }
    }
    for code, meaning in (
        (400, "参数不合法"),
        (401, "凭据缺失或无效"),
        (403, "权限、来源或确认头不符合要求"),
        (409, "版本/预览/执行状态冲突，先重新核对"),
        (502, "上游结果不明确，可能已生效，不重发"),
        (503, "数据库或上游服务不可用"),
    ):
        responses[str(code)] = {
            "description": meaning,
            "content": {"application/json": {"schema": ref("Error")}},
        }
    result = {
        "operationId": re.sub(
            r"[^a-zA-Z0-9]+", "_", method + "_" + path.removeprefix("/cockpit/api/")
        ),
        "summary": summary,
        "description": description,
        "tags": [tag],
        "parameters": parameters,
        "responses": responses,
        "x-cockpit-effect": effect,
        "x-cockpit-testable": testable,
        "x-cockpit-pat-only": pat,
        "x-cockpit-confirm-headers": confirm_headers,
    }
    if pat:
        result["security"] = [{"adminPAT": []}]
    if body is not None:
        media = {"schema": body}
        if example is not None:
            media["example"] = example
        result["requestBody"] = {
            "required": True,
            "content": {"application/json": media},
        }
    return path, method.lower(), result


def document():
    """Build a fresh, credential-free contract; no source/monitoring queries."""
    stat, manage, quota = (
        ("X-Statistics-Request", "1"),
        ("X-Management-Action", "confirm"),
        ("X-Quota-Action", "schedule"),
    )
    quota_example = {
        "user_ids": [23],
        "mode": "add",
        "amount": "100.00",
        "currency": "CNY",
    }
    settings_example = {
        "enabled": True,
        "budget": {"amount": "6800.00", "currency": "CNY"},
        "threshold": None,
        "quote": {"quota_per_unit": "500000", "usd_cny_rate": "6.8"},
        "start_month": "2026-01",
        "version": 1,
    }
    ops = [
        operation(
            "GET",
            "/cockpit/api/openapi.json",
            "下载 OpenAPI 描述",
            "接口描述",
            obj(
                {"openapi": text(), "info": obj(), "paths": obj(), "components": obj()}
            ),
        ),
        operation(
            "GET",
            "/cockpit/api/statistics/balance",
            "实时查询余额",
            "余额与报警",
            ref("Balance"),
            params=[SCOPE],
            pat=True,
            description="每次实时计算，不发送报警；这是上游账本预算，不是个人用户或 KEY 额度。总预算为零时 usage_percent 为 null。金额以返回的 currency 为准，跟随站点。",
        ),
        operation(
            "GET",
            "/cockpit/api/statistics/alert",
            "检查并发送余额报警",
            "余额与报警",
            ref("Alert"),
            params=[SCOPE],
            pat=True,
            effect="notify",
            description="虽然是 GET，也会执行检查、保存报警并向所有启用渠道发送通知；重复调用可能重复发送。",
        ),
        operation(
            "GET",
            "/cockpit/api/statistics/scopes",
            "列出上游账本",
            "用量统计",
            obj({"rows": array(ref("Scope"))}),
            description="标签来自渠道当前分组，包含全部和未分组；隐藏账本的历史不删除。",
        ),
    ]
    for suffix, title, schema, filters, diagnostics in (
        ("", "查询用户模型用量", ref("Usage"), USER_MODEL, DIAGNOSTICS),
        ("/by-token", "按令牌拆分用量", ref("Usage"), USER_MODEL, DIAGNOSTICS),
        (
            "/tokens",
            "列出区间令牌选项",
            obj(
                {
                    "rows": array(obj({"token_id": NULL_COUNT, "token_name": text()})),
                    "scope": ref("Scope"),
                    "start": text(),
                    "end": text(),
                }
            ),
            USER_MODEL,
            DIAGNOSTICS[:1],
        ),
        (
            "/groups",
            "列出区间日志分组选项",
            obj(
                {
                    "rows": array(obj({"group_name": text()})),
                    "scope": ref("Scope"),
                    "start": text(),
                    "end": text(),
                }
            ),
            USER_MODEL,
            DIAGNOSTICS[:1],
        ),
        (
            "/by-selection",
            "按令牌或日志分组筛选",
            ref("Usage"),
            [*TOKEN_FILTERS, *DETAIL_MODE, *USER_MODEL],
            DIAGNOSTICS,
        ),
    ):
        ops.append(
            operation(
                "GET",
                "/cockpit/api/statistics/usage" + suffix,
                title,
                "用量统计",
                schema,
                params=[*DATES, SCOPE, *filters, *diagnostics],
                description="区间最多 367 天，金额取实际日志。无分页；by-selection 至少选择 token_id/group 一种，两种同时提供取交集。by-token/by-selection 不含 totals/rankings。",
            )
        )
    ops += [
        operation(
            "GET",
            "/cockpit/api/statistics/channel-flow",
            "按用户拆分全部启用渠道消费",
            "用量统计",
            obj(
                {
                    "start": text(),
                    "end": text(),
                    "rows": array(
                        obj(
                            {
                                "channel_id": integer(),
                                "channel_name": text(),
                                "amount": REPORT_MONEY,
                                "request_count": integer(),
                                "user_count": integer(),
                                "users": array(
                                    obj(
                                        {
                                            "user_id": {"type": ["integer", "null"]},
                                            "username": text(),
                                            "display_name": text(),
                                            "amount": REPORT_MONEY,
                                            "request_count": integer(),
                                            "percentage": {
                                                "type": ["string", "null"],
                                                "description": "占所在渠道总消费的百分比；100 表示 100%，渠道总金额为零时为 null。",
                                            },
                                        }
                                    )
                                ),
                            }
                        )
                    ),
                }
            ),
            params=DATES,
            description="仅管理员。按北京时间查询全部 status=1 渠道，不接受账本、用户、模型、令牌或分组筛选。只聚合 type=2 消费日志，USD 金额为 SUM(quota)/QuotaPerUnit，不按当前价格重算。用户按 ID 合并，优先显示当前用户名；已删除用户保留日志名。每个用户 percentage 为其消费占所在渠道全部消费的百分比；渠道金额为零时为 null。保留没有消费的启用渠道，不包含已禁用或删除渠道。最多 367 天、10000 条渠道/用户聚合行（含无消费渠道），超过上限返回 503，不返回部分合计。源库只读单次聚合，无额外 New API 调用。",
        ),
        operation(
            "POST",
            "/cockpit/api/statistics/usage/details",
            "读取查询快照的公式详情",
            "用量统计",
            obj(
                {
                    "rows": array(
                        obj(
                            {
                                "row_id": integer(),
                                "ttl_ms": integer(),
                                "detail": obj({"cost_formula": ref("UsageFormula")}),
                            }
                        )
                    )
                }
            ),
            params=[SCOPE],
            body=obj(
                {
                    "report_id": text(format="uuid"),
                    "row_ids": array(
                        integer(maximum=2147483647), minItems=1, maxItems=500
                    ),
                },
                ("report_id", "row_ids"),
            ),
            example={
                "report_id": "00000000-0000-4000-8000-000000000001",
                "row_ids": [0],
            },
            header=stat,
            description="来自本账号/账本的不可变快照，不重新查日志；15 分钟过期后返回 410。",
        ),
        operation(
            "GET",
            "/cockpit/api/statistics/export",
            "下载消费 Excel",
            "用量统计",
            text(format="binary"),
            params=[
                *DATES,
                SCOPE,
                *USER_MODEL,
                *EXPORT_MODE,
                *TOKEN_FILTERS,
                *DETAIL_MODE,
            ],
            description="返回仅 RMB 的 XLSX 附件；独立实时查询，四类单价和所有金额按本次站点 USDExchangeRate 换算并注明汇率，不跟随网页 USD 切换。无效汇率返回 400。ledger 不带筛选；filtered 可按用户 ID、模型、令牌和分组取交集，同类多选取并集。省略范围保留原单用户/模型查询。均不导出失败记录。",
        ),
        operation(
            "GET",
            "/cockpit/api/statistics/balance/status",
            "读取预算、归档和余额状态",
            "余额与报警",
            ref("BalanceStatus"),
            params=[
                SCOPE,
                query("live", choice("1"), "实时计算而不是最近检查状态，不发通知。"),
            ],
            description="未配置监控库时只有 configured=false；state 可为 null。无效或过旧状态不能当作真实零余额。",
        ),
        operation(
            "GET",
            "/cockpit/api/statistics/balance/usage-channels",
            "读取当前账本渠道库存",
            "余额与报警",
            obj(
                {
                    "rows": array(
                        obj(
                            {
                                "channel_id": integer(),
                                "channel_name": text(),
                                "channel_status": {"type": ["integer", "null"]},
                                "deleted": BOOL,
                            }
                        )
                    ),
                    "scope": ref("Scope"),
                }
            ),
            params=[SCOPE],
        ),
        operation(
            "POST",
            "/cockpit/api/statistics/balance/check",
            "手工检查余额并按配置报警",
            "余额与报警",
            ref("BalanceStatus"),
            params=[SCOPE],
            body=obj(),
            example={},
            header=stat,
            effect="notify",
        ),
        operation(
            "PUT",
            "/cockpit/api/statistics/balance/settings",
            "保存账本预算设置",
            "余额与报警",
            obj({"saved": BOOL}),
            params=[SCOPE],
            body=ref("Settings"),
            example=settings_example,
            header=stat,
            effect="write",
            description="从余额状态复制 version 和两项换算配置作为 quote。未编辑的金额传 null。版本或换算配置冲突返回 409。保存可补齐缺失归档。关闭监控会清除本账本报警，不删除费用。",
        ),
        operation(
            "POST",
            "/cockpit/api/statistics/balance/recalculate-history/preview",
            "核对历史消费",
            "余额与报警",
            obj(
                {
                    "rows": array(ref("HistoryRow")),
                    "ledgers": array(ref("HistoryRow")),
                    "channels": array(ref("HistoryRow")),
                    "read_at": TIME,
                    "review_token": text(
                        "仅可更新时返回；与操作者、归属及完整明细绑定。"
                    ),
                    "expires_at": integer(1, description="过期时间（Unix 秒）"),
                    "reason": text("不允许更新时的原因。"),
                    "version": integer(1),
                    "scope_id": integer(1),
                    "currency_display": CURRENCY_DISPLAY,
                }
            ),
            params=[SCOPE],
            body=ref("Settings"),
            example=settings_example,
            header=stat,
            effect="preview",
            description="只读，不保存设置。按当前账本逐月比较，并列出全部受影响账本和渠道。缺失值为 null；全区间缺日志或版本冲突返回 409。",
        ),
        operation(
            "POST",
            "/cockpit/api/statistics/balance/recalculate-history",
            "确认更新历史归档",
            "余额与报警",
            obj(
                {
                    "revision_id": integer(1),
                    "months": integer(1),
                    "channels": integer(1),
                }
            ),
            body=obj(
                {"settings": ref("Settings"), "review_token": text()},
                ("settings", "review_token"),
            ),
            params=[SCOPE],
            header=stat,
            effect="write",
            testable=False,
            description="15 分钟内提交原设置请求体与本次 review_token。只更新共享渠道归档，不保存设置。预览过期、归属、版本或金额变化时返回 409，必须重新核对。",
        ),
        operation(
            "GET",
            "/cockpit/api/statistics/balance/channel",
            "读取指定通知渠道配置",
            "通知渠道",
            ref("Notification"),
            params=[
                query("channel", CHANNEL, "省略默认为 feishu_app。", example="email")
            ],
        ),
        operation(
            "PUT",
            "/cockpit/api/statistics/balance/channel",
            "保存指定通知渠道",
            "通知渠道",
            ref("Notification"),
            body=NOTIFICATION_BODY,
            example={
                "channel": "email",
                "enabled": False,
                "version": 1,
                "smtp_host": "smtp.example.test",
                "smtp_port": 587,
                "smtp_security": "starttls",
                "auth_enabled": False,
                "from_address": "alerts@example.test",
                "recipients": ["ops@example.test"],
            },
            header=stat,
            effect="write",
            description="只修改所选渠道，各渠道独立启停。版本须来自刚读取的配置；凭据留空保留。修改邮件连接目标或用户名后需重填密码。",
        ),
        operation(
            "POST",
            "/cockpit/api/statistics/balance/channel/test",
            "发送一次真实测试通知",
            "通知渠道",
            obj({"sent": BOOL}),
            body=obj(
                {"channel": CHANNEL, "version": integer(1)}, ("channel", "version")
            ),
            example={"channel": "email", "version": 1},
            header=stat,
            effect="notify",
            description="使用指定渠道已保存配置，即使渠道关闭也会发送；超时可能已投递，不盲目重发。",
        ),
        operation(
            "GET",
            "/cockpit/api/users",
            "列出用户与配额",
            "用户管理",
            obj(
                {
                    "rows": array(ref("UserBalance")),
                    "currency_display": CURRENCY_DISPLAY,
                },
                ("rows", "currency_display"),
            ),
            description="所有未删除用户，无分页或服务端状态筛选；status=1 启用、2 禁用。"
            "账户余额和累计已用额度按站点每美元额度换算，RMB 展示用 USD 原值乘 usd_cny_rate。"
            "返回不含密码/PAT/KEY。",
        ),
        operation(
            "GET",
            "/cockpit/api/users/{user_id}",
            "读取用户资料",
            "用户管理",
            ref("UserDetail"),
            effect="pat",
            description="通过官方接口读取；缺失管理员 PAT 时可能补建并写操作记录。",
        ),
        operation(
            "GET",
            "/cockpit/api/users/{user_id}/groups",
            "读取用户可切换分组",
            "用户管理",
            obj(
                {
                    "id": integer(1),
                    "username": text(),
                    "group": text(),
                    "available_groups": array(text()),
                    "persistence": BOOL,
                }
            ),
            description="只读源库，不补建 PAT；组来自全局 GroupRatio。",
        ),
        operation(
            "POST",
            "/cockpit/api/users/{user_id}/action",
            "创建或修改用户",
            "用户管理",
            ref("ActionResult"),
            body=USER_ACTION,
            example={"action": "group", "changes": {"group": "default"}},
            header=manage,
            effect="write",
            description="create 使用路径 ID 0，仅超级管理员可创建；密码需 8～72 UTF-8 字节并二次一致。权限限制由后端核对。分组改变不覆盖固定分组 KEY。",
        ),
        operation(
            "POST",
            "/cockpit/api/users/quota/preview",
            "预览每人额度增减",
            "用户额度",
            ref("QuotaPreview"),
            body=ref("QuotaRequest"),
            example=quota_example,
            header=("X-Quota-Action", "preview"),
            effect="preview",
            description="按本站每美元额度和汇率计算每人整数额度。不冻结余额，不写入。确认时带回 quote；减少后允许负余额。",
        ),
        operation(
            "POST",
            "/cockpit/api/users/quota/apply",
            "执行每人额度增减",
            "用户额度",
            ref("QuotaResult"),
            body=ref("QuotaConfirmation"),
            example={
                **quota_example,
                "quote": {
                    "quota_per_unit": "500000",
                    "usd_cny_rate": "7.3",
                    "check": "使用本次预览返回的校验值",
                },
            },
            header=("X-Quota-Action", "confirm"),
            effect="write",
            description="按每人金额增减，使用预览原样返回的 quote。换算配置变化时返回 409，已部分执行则列出未发起用户。旧 amount_yuan 仍按固定单位执行。每组最多 5 人，禁止重复提交。",
        ),
        operation(
            "GET",
            "/cockpit/api/users/schedules",
            "读取定时规则与可选用户组",
            "定时额度",
            obj(
                {
                    "configured": BOOL,
                    "currency_display": {
                        **CURRENCY_DISPLAY,
                        "type": ["object", "null"],
                    },
                    "rows": array(
                        obj(
                            {
                                "id": integer(1),
                                **SCHEMAS["Schedule"]["properties"],
                                "amount_units": integer(
                                    1, description="仅旧规则：每次固定执行的额度。"
                                ),
                                "next_run_at": TIME,
                                "can_edit": BOOL,
                                "executor_user_id": integer(1),
                                "executor_username": text(),
                            }
                        )
                    ),
                    "groups": array(text()),
                    "timezone": text(),
                    "current_user_id": integer(1),
                    "current_username": text(),
                }
            ),
        ),
        operation(
            "POST",
            "/cockpit/api/users/schedules",
            "新增定时额度规则",
            "定时额度",
            obj({"id": integer(1), "next_run_at": TIME}),
            body=ref("Schedule"),
            example={
                "enabled": True,
                "period": "monthly",
                "operation": "add",
                "amount": "100.00",
                "currency": "CNY",
                "groups": ["default"],
            },
            header=quota,
            effect="write",
            status=201,
            description="保存后从下周期执行，不立即发额度；每日/周一/月初北京时间 00:00，执行时读取组内启用用户。",
        ),
        operation(
            "PUT",
            "/cockpit/api/users/schedules/{rule_id}",
            "编辑定时规则",
            "定时额度",
            obj({"id": integer(1), "next_run_at": TIME}),
            body={"allOf": [ref("Schedule"), {"required": ["version"]}]},
            example={
                "enabled": True,
                "period": "monthly",
                "operation": "add",
                "amount": "100.00",
                "currency": "CNY",
                "groups": ["default"],
                "version": 1,
            },
            header=quota,
            effect="write",
        ),
        operation(
            "PATCH",
            "/cockpit/api/users/schedules/{rule_id}",
            "启停定时规则",
            "定时额度",
            obj({"id": integer(1), "next_run_at": TIME}),
            body=obj({"enabled": BOOL, "version": integer(1)}, ("enabled", "version")),
            example={"enabled": False, "version": 1},
            header=quota,
            effect="write",
        ),
        operation(
            "DELETE",
            "/cockpit/api/users/schedules/{rule_id}",
            "删除定时规则",
            "定时额度",
            obj({"deleted": BOOL}),
            body=obj({"version": integer(1)}, ("version",)),
            example={"version": 1},
            header=quota,
            effect="write",
            description="软删除，保留执行历史；DELETE 也必须提供 JSON 版本号。",
        ),
        operation(
            "GET",
            "/cockpit/api/keys/options",
            "读取全局 KEY 分组选项",
            "令牌管理",
            obj(
                {
                    "groups": array(text()),
                    "operator": obj(
                        {"id": integer(1), "username": text(), "role": integer()}
                    ),
                    "persistence": BOOL,
                }
            ),
            description="全局组不能当作任意 KEY 的可用目标组；应先读目标 KEY 的 groups。",
        ),
        operation(
            "POST",
            "/cockpit/api/keys/query/grouped",
            "按用户查询 KEY",
            "令牌管理",
            obj(
                {
                    "rows": array(
                        {"allOf": [ref("User"), obj({"tokens": array(ref("Key"))})]}
                    ),
                    "currency_display": {
                        **CURRENCY_DISPLAY,
                        "type": ["object", "null"],
                    },
                    "total": integer(),
                    "total_keys": integer(),
                    "page": integer(1),
                    "page_size": integer(1),
                }
            ),
            body=ref("KeyFilters"),
            example={"user_statuses": [1], "page": 1, "page_size": 50},
            header=manage,
            description="只查询，不补建 PAT。分页单位为用户，同用户下 KEY 不拆页；不返回完整密钥。",
        ),
        operation(
            "GET",
            "/cockpit/api/keys/{key_id}",
            "读取 KEY 配置",
            "令牌管理",
            ref("Key"),
            effect="pat",
            description="以所属用户身份调用官方接口，缺失用户 PAT 时会补建；详情不含明文 KEY。",
        ),
        operation(
            "GET",
            "/cockpit/api/keys/{key_id}/groups",
            "读取 KEY 可切换分组",
            "令牌管理",
            obj(
                {
                    "id": integer(1),
                    "group": text(),
                    "user_status": integer(),
                    "available_groups": array(text()),
                }
            ),
            description="不补 PAT；空字符串表示跟随用户组，auto 表示自动分组。其他组须在所属用户允许范围。",
        ),
        operation(
            "POST",
            "/cockpit/api/keys/{key_id}/action",
            "创建、修改或查看 KEY",
            "令牌管理",
            ref("ActionResult"),
            body=KEY_ACTION,
            example={"action": "group", "changes": {"group": "default"}},
            header=manage,
            effect="write",
            description="create 时路径 ID 是所属用户 ID，其余是 KEY ID。edit 只传修改字段；expired_time 为 Unix 秒，-1 表示永不过期。reveal 会返回明文密钥。改组/编辑/额度更新前先暂停 KEY 并发调用；官方覆盖更新不与推理扣费原子执行。",
        ),
        operation(
            "POST",
            "/cockpit/api/keys/groups/preview",
            "预览并冻结批量改组名单",
            "令牌管理",
            obj(
                {
                    "operation_id": text(format="uuid"),
                    "operator_id": integer(1),
                    "target_group": text("目标分组，空字符串表示跟随用户组"),
                    "all_filtered": BOOL,
                    "count": integer(1),
                    "rows": array(
                        obj(
                            {
                                "id": integer(1),
                                "user_id": integer(1),
                                "username": text(),
                                "before_group": text(),
                                "after_group": text(),
                            }
                        )
                    ),
                    "preview_truncated": BOOL,
                }
            ),
            body={
                "oneOf": [
                    obj(
                        {
                            "target_group": text(maxLength=64),
                            "token_ids": ID_LIST,
                            "all_filtered": {"const": False, "type": "boolean"},
                        },
                        ("target_group", "token_ids"),
                    ),
                    obj(
                        {
                            "target_group": text(maxLength=64),
                            "all_filtered": {"const": True, "type": "boolean"},
                            "filters": ref("KeyFilters"),
                        },
                        ("target_group", "all_filtered", "filters"),
                    ),
                ]
            },
            example={
                "target_group": "default",
                "token_ids": [10],
                "all_filtered": False,
            },
            header=manage,
            effect="preview",
            description="有效期 15 分钟，冻结完整名单；只展示前 100 项。确认前核对操作人、目标分组、选择范围和数量，条件变化后重新预览。不改 KEY、不补 PAT、不进操作记录。",
        ),
        operation(
            "POST",
            "/cockpit/api/keys/operations/{operation_id}/apply",
            "执行下一组 KEY 改组",
            "令牌管理",
            obj(
                {
                    "results": array(
                        obj({"id": integer(1), "state": text(), "message": text()})
                    ),
                    "done": BOOL,
                    "remaining": integer(),
                    "state": text(),
                }
            ),
            body=obj(),
            example={},
            header=manage,
            effect="write",
            description="每次最多 5 个。只在收到完整响应、全部成功且 done=false 时继续下一组；不是重试上一组，失败/断连后先查记录。",
        ),
        operation(
            "GET",
            "/cockpit/api/operations",
            "查询已发起的操作记录",
            "操作记录",
            obj(
                {
                    "rows": array(ref("Record")),
                    "default_currency": choice("USD", "CNY"),
                    "next_before": {"type": ["string", "null"]},
                }
            ),
            params=[
                query("kind", choice("user", "token", "quota", "schedule")),
                query("before", text(), "原样使用上一页 next_before，不自行构造。"),
            ],
            description="每页 50 项；普通管理员仅本人，超级管理员可看全部。未发起/只预览不记录。",
        ),
        operation(
            "GET",
            "/cockpit/api/operations/{source}/{record_id}",
            "查询逐项执行结果",
            "操作记录",
            obj(
                {
                    "counts": ref("OperationCounts"),
                    "message": text("定时任务的中断或停止原因。"),
                    "rows": array(
                        obj(
                            {
                                "target_type": text(),
                                "target_id": integer(),
                                "user_id": integer(),
                                "target_user": obj(),
                                "target_rule": obj(),
                                "before_data": obj(),
                                "after_data": obj(),
                                "state": text(),
                                "message": text(),
                            }
                        )
                    ),
                    "quote": {**QUOTE, "type": ["object", "null"]},
                    "next_after": {"type": ["integer", "null"]},
                }
            ),
            params=[
                query(
                    "after",
                    {"type": "integer", "minimum": -1},
                    "上一页 next_after，默认 -1。",
                )
            ],
            description="每页最多 100 项；不再次执行原操作，不返回密码/PAT/明文 KEY。",
        ),
    ]
    for method, title, body in (
        ("GET", "读取当前浏览器会话", None),
        (
            "POST",
            "承接 New API 浏览器 JWT",
            obj({"access_token": text(writeOnly=True)}, ("access_token",)),
        ),
        ("DELETE", "清除 Cockpit 会话 Cookie", obj()),
    ):
        entry = operation(
            method,
            "/cockpit/api/auth/session",
            title,
            "浏览器会话",
            ref("Session") if method != "DELETE" else obj({"ok": BOOL}),
            body=body,
            header=("X-Cockpit-Auth", "1") if body is not None else None,
            effect="session",
            testable=False,
            description="仅用于网页登录，不接受 PAT 换 Cookie。文档页不执行会话变更；请使用正常登录/退出入口。",
        )
        entry[2]["security"] = [{"browserSession": []}]
        ops.append(entry)
    manual_body = obj(
        {"token_id": integer(1, maximum=2147483647)},
        ("token_id",),
        additionalProperties=False,
    )
    manual_token = obj(
        {
            "id": integer(1),
            "name": text(),
            "key_masked": text(),
            "group": text(),
            "status": integer(),
            "expired_time": {"type": "integer"},
            "remain_quota": {"type": "integer"},
            "remain_quota_usd": text(
                "有限令牌的剩余额度（USD）。不限额或无法换算时不返回。"
            ),
            "unlimited_quota": BOOL,
            "usable": BOOL,
            "unavailable_reason": text(),
        }
    )
    for method, suffix, title, response, description in (
        (
            "GET",
            "tokens",
            "列出本人令牌选项",
            obj(
                {
                    "tokens": array(manual_token),
                    "token_manager_path": text(),
                    "currency_display": {"oneOf": [CURRENCY_DISPLAY, {"type": "null"}]},
                }
            ),
            "普通用户会话可用；仅本人令牌，最多 2000 个，只返回脱敏 KEY。有限令牌按本站配置显示额度；无有限令牌或换算配置不可用时 currency_display 为 null。",
        ),
        (
            "POST",
            "models",
            "查询所选本人令牌的可用模型",
            obj(
                {
                    "models": array(
                        obj(
                            {
                                "id": text(),
                                "protocols": array(
                                    choice("chat", "responses", "anthropic")
                                ),
                            }
                        )
                    )
                }
            ),
            "经官方接口核对归属后，在后台读取 KEY 调用 /v1/models。不生成内容、不返回 KEY，不绕过令牌 IP 限制。protocols 为空表示上游未声明协议，不能视为全部支持。官方可能记录 KEY 读取审计；请求不自动重发。",
        ),
        (
            "POST",
            "key",
            "读取本人令牌用于显式复制",
            obj({"key": text(format="password")}),
            "只用于用户明确点击复制配置（含 KEY）。返回 sk- 前缀模型 KEY；响应敏感且禁止缓存，勿记录或分享。官方再次校验归属并可能记录读取审计。不可从交互式 API 文档执行。",
        ),
    ):
        ops.append(
            operation(
                method,
                "/cockpit/api/manual/" + suffix,
                title,
                "模型使用",
                response,
                body=manual_body if method == "POST" else None,
                header=("X-Cockpit-Manual", "1") if method == "POST" else None,
                example={"token_id": 23} if method == "POST" else None,
                description=description,
                testable=False,
            )
        )
    quality_params = [
        query(
            "start",
            text(),
            "北京时间起点；省略默认近 24 小时。",
            example="2026-10-09T00:00:00",
        ),
        query(
            "end",
            text(),
            "北京时间终点，包含该秒；单次最多 31 天。",
            example="2026-10-09T23:59:59",
        ),
        query(
            "mode",
            choice("channel", "upstream"),
            "渠道明细或按渠道当前标签汇总；默认 channel。",
        ),
        query("stream", choice("all", "stream", "nonstream"), "请求方式，默认 all。"),
        query(
            "channel_status",
            choice("enabled", "all"),
            "默认 enabled，只统计 New API 当前启用且未删除的渠道；all 可查询包含禁用、已删除和未知渠道的历史。",
        ),
        query(
            "latency_scope",
            choice("direct", "all"),
            "总耗时和平均 token/s 的样本范围，默认只采用确认无重试的成功调用；旧日志重试不计算速度。不改变请求/费用总数。",
        ),
        query(
            "tag",
            text(maxLength=256),
            "按渠道当前标签限定上游；tag= 表示未分组。省略时展示全部上游，与余额账本无关。",
        ),
        *[
            query(name, array(text(maxLength=256), maxItems=100), meaning)
            for name, meaning in (
                ("model", "精确匹配模型，可重复。"),
                ("user", "精确匹配用户名，可重复。"),
            )
        ],
        *[
            query(name, array(integer(), maxItems=100), "非负 ID，可重复。")
            for name in ("channel_id", "token_id")
        ],
    ]
    nullable_metric = {"type": ["number", "null"]}
    quality_row = obj(
        {
            "model_name": {"type": ["string", "null"]},
            "target": {"type": ["string", "null"]},
            "channel_id": integer(),
            "channel_name": text(),
            "tag_value": text(),
            "channel_status": NULL_COUNT,
            "is_deleted": BOOL,
            **{
                key: integer()
                for key in (
                    "request_count",
                    "success_count",
                    "failure_count",
                    "ignored_count",
                    "unknown_count",
                    "legacy_count",
                    "retry_or_unknown_count",
                    "unique_requests",
                    "duration_samples",
                    "frt_samples",
                    "tps_samples",
                    "tps_output_tokens",
                    "billed_records",
                    "price_bucket_count",
                )
            },
            **{
                key: nullable_metric
                for key in (
                    "success_rate",
                    "outcome_coverage",
                    "duration_coverage",
                    "duration_total_ms",
                    "frt_coverage",
                    "tps_coverage",
                    "tps_duration_ms",
                    "duration_p50_ms",
                    "duration_p95_ms",
                    "frt_p50_ms",
                    "frt_p95_ms",
                )
            },
            "avg_tokens_per_second": {
                **nullable_metric,
                "description": "tps_output_tokens * 1000 / tps_duration_ms，包含首字等待，不是纯生成速度；无有效成功样本时为 null。汇总重新累计后计算，不平均各行速度。",
            },
            "avg_duration_ms": {
                **nullable_metric,
                "description": "成功调用的有效总耗时之和 / duration_samples；样本范围与总耗时 P50/P95 一致。无有效样本为 null，汇总不平均各行均值。",
            },
            "sample_insufficient": BOOL,
            "sample_request_ids": array(text()),
            "amount": REPORT_MONEY,
            "failure_codes": obj(additionalProperties=integer()),
            "pricing_buckets": array(
                obj(
                    {
                        "group": text(),
                        "group_ratio": {"type": ["string", "null"]},
                        "tier": text(),
                        "request_count": integer(),
                        "amount": REPORT_MONEY,
                        "prices": {
                            "type": ["object", "null"],
                            "properties": {
                                key: {
                                    **REPORT_MONEY,
                                    "type": ["string", "null"],
                                    "description": "历史单价（USD / 百万 Token），无法还原时为 null。",
                                }
                                for key in PRICE_FIELDS
                            },
                        },
                    }
                )
            ),
        }
    )
    quality_schemas = {"QualityRow": quality_row}
    quality_schemas["Quality"] = obj(
        {
            "start": text(),
            "end": text(),
            "start_ts": integer(),
            "end_ts": integer(),
            "mode": choice("channel", "upstream"),
            "latency_scope": choice("direct", "all"),
            "channel_status": choice("enabled", "all"),
            "rows": array(ref("QualityRow")),
            "totals": ref("QualityRow"),
            "currency_display": CURRENCY_DISPLAY,
            "top_models": array(
                obj(
                    {
                        "model_name": {"type": ["string", "null"]},
                        "request_count": integer(),
                        "success_count": integer(),
                        "failure_count": integer(),
                        "success_rate": nullable_metric,
                    }
                ),
                maxItems=6,
                description="按当前时间、筛选和渠道范围合并同模型的全部渠道调用，以请求次数降序列出前六个模型；成功率按成功/失败合计重新计算。",
            ),
            "trends": array(obj({"hour": TIME, **quality_row["properties"]})),
            "source_records": integer(),
            "unsupported_records": integer(),
            "warnings": array(text()),
            "updated_at": TIME,
            "options": obj(
                {
                    "models": array(text()),
                    "users": array(text()),
                    "tokens": array(obj({"id": integer(), "name": text()})),
                    "channels": array(
                        obj(
                            {
                                "channel_id": integer(),
                                "channel_name": text(),
                                "channel_status": NULL_COUNT,
                                "tag_value": text(),
                                "is_deleted": BOOL,
                            }
                        )
                    ),
                }
            ),
        }
    )
    for suffix, title in (
        ("summary", "查询渠道质量"),
        ("trends", "查询质量与小时趋势"),
    ):
        ops.append(
            operation(
                "GET",
                "/cockpit/api/quality/" + suffix,
                title,
                "渠道质量",
                ref("Quality"),
                params=quality_params,
                description="只读文本生成日志，默认统计当前启用渠道的全部上游，不按余额账本、计费分组或档位筛选，不应用余额渠道屏蔽规则。不接受 scope_id/group/tier 参数。按 request_id/attempt 去重路由记录；明确错误（含 400 等业务拒绝）计入失败，客户端取消和未知结果不计入成功率分母。关联同请求、同渠道、同尝试的错误日志读取 HTTP 错误码；没有错误码的流式失败明确标注，不推测成 500。页面不展示排除/未知列，API 保留相应计数。缺失指标 null；非完整可用率。全局 P50/P95 从原始有效样本重算，费用取历史 quota。summary 不加载历史价格组合；trends 才加载。超过 1000 个模型/渠道组合或异常 JSON 回退上限时返回 503，不返回部分合计。",
            )
        )
    drawing_endpoint = choice(*drawing_policy.PATHS)
    drawing_int = {"type": ["integer", "null"], "minimum": 0}
    drawing_text = {"type": ["string", "null"]}
    drawing_profile = obj(
        {
            "efforts": array(
                choice(*drawing_policy.LEVELS),
                description="由低到高；空列表仅使用模型默认。",
            ),
            "limit": {
                **drawing_int,
                "description": "Messages 使用的模型最大输出量。Chat 和 Responses 为 null，不传长度参数。",
            },
            "stream_usage": BOOL,
        }
    )
    intelligence_models = obj(
        {
            "rows": array(
                obj(
                    {
                        "model": text(),
                        "group": text(),
                        "available_groups": array(text()),
                        "channel_id": drawing_int,
                        "channel_type": drawing_int,
                        "endpoint": drawing_endpoint,
                        "protocols": obj(
                            {name: drawing_profile for name in drawing_policy.PATHS},
                            description="仅列当前可选的协议。",
                        ),
                    }
                )
            ),
            "key_name": text(),
            "prompt": text(),
            "limits": obj(
                {
                    "standard": integer(),
                    "deep": integer(),
                    "margin": integer(),
                },
                description="普通生成、长时生成和客户端余量秒数。",
            ),
        }
    )
    drawing_details = {
        "settings": obj(
            {
                "endpoint": drawing_endpoint,
                "effort": drawing_text,
                "max_tokens": drawing_int,
                "timeout_seconds": integer(),
            },
            description="本轮协议、思考档位和生成期限。仅 Messages 使用模型最大输出量；null 表示未发送该参数。",
        ),
        "request_id": drawing_text,
        "first_event_ms": drawing_int,
        "first_text_ms": drawing_int,
        "last_text_ms": drawing_int,
        "generation_ms": drawing_int,
        "elapsed_ms": integer(),
        "wire_bytes": integer(),
        "tokens_per_second": {
            "type": ["number", "null"],
            "description": "输出 Token / 生成用时，含等待和思考。",
        },
        "tail_warning": drawing_text,
        "usage": obj(
            {
                "input_tokens": drawing_int,
                "output_tokens": drawing_int,
                "reasoning_tokens": drawing_int,
                "source": {
                    "type": ["string", "null"],
                    "enum": ["response", "log", None],
                },
            },
            description="推理 Token 包含在输出总量中，兼容 Claude 的 thinking_tokens 和 OpenAI 的 reasoning_tokens。未知为 null。",
        ),
        "cost": obj(
            {
                "status": choice("confirmed", "pending", "unknown"),
                "amount_usd": REPORT_MONEY,
                "currency_display": CURRENCY_DISPLAY,
                "reported_effort": drawing_text,
                "channel_id": drawing_int,
                "stream_error": BOOL,
            },
            description="仅凭匹配的 New API 消费日志确认费用。未确认无金额；普通用户无渠道信息。",
        ),
    }
    ops.extend(
        [
            operation(
                "GET",
                "/cockpit/api/intelligence/models",
                "查询可测试模型与自动分组",
                "智力测试",
                intelligence_models,
                description="仅当前账号。管理员查看管理目录中的文本模型，普通用户查看本人可用模型，均与可用分组及启用渠道交叉核验。endpoint 为默认协议，protocols 为可选配置。优先当前用户组，其次按组名；组内优先高优先级、低 ID 的渠道。普通用户的渠道字段为 null。读取目录不创建 PAT 或 KEY。",
            ),
            operation(
                "POST",
                "/cockpit/api/intelligence/test",
                "鹈鹕骑车 2D 动画测试（真实计费）",
                "智力测试",
                obj(
                    {
                        "model": text(),
                        "group": text(),
                        "endpoint": drawing_endpoint,
                        "channel_id": {
                            "type": ["integer", "null"],
                            "description": "管理员固定渠道的 ID；普通用户为 null。",
                        },
                        "channel_type": {
                            "type": ["integer", "null"],
                            "description": "管理员固定渠道的类型；普通用户为 null。",
                        },
                        "key_name": text(),
                        **drawing_details,
                        "stop_reason": drawing_text,
                        "complete": BOOL,
                        "artifact_status": choice(
                            "oversized", "svg", "html", "unavailable"
                        ),
                        "html": {"type": ["string", "null"]},
                        "svg": {
                            "type": ["string", "null"],
                            "description": "可作为图片预览的完整、带命名空间 SVG 原文；HTML 或无命名空间 SVG 为 null。",
                        },
                        "source": text(
                            "只含 HTML 或独立 SVG 源码，不含文档外的说明和 Markdown 围栏。截断时保留已收到的代码，未找到代码时为空字符串。"
                        ),
                        "warning": text(),
                    }
                ),
                body=obj(
                    {
                        "model": text(minLength=1, maxLength=256),
                        "protocol": {
                            **choice("auto", *drawing_policy.PATHS),
                            "default": "auto",
                        },
                        "effort": {
                            **choice("auto", "default", *drawing_policy.LEVELS),
                            "default": "auto",
                            "description": "auto 使用该协议配置的最高档，default 不传档位。",
                        },
                    },
                    ("model",),
                    additionalProperties=False,
                ),
                example={"model": "gpt-6-astra"},
                header=("X-Intelligence-Request", "1"),
                effect="write",
                description=(
                    f"固定题目：{drawing_policy.PROMPT}。不加系统提示。完整 HTML 在独立沙箱中预览，独立 SVG 按图片兼容展示。"
                    "除 model 外只接受目录支持的 protocol、effort。只用当前账号的专用测试 KEY（没有时创建），"
                    "重核模型和分组。管理员固定所选渠道，普通用户走组内正常路由。默认优先最高已知思考档，可能增加费用。"
                    "Chat 和 Responses 不传长度参数。Messages 按模型最大输出量请求。普通生成 600 秒，深度生成 900 秒。单用户同时一轮，全站两轮，超额不排队。"
                    "Accept: text/event-stream 接收 status、text、heartbeat、artifact_ready、result 或 error。"
                    "artifact_ready 可先预览，仍须等最终事件。complete 为服务端检查结果，不保证浏览器渲染或绘图质量。"
                    "已截断时也可能提供只读 SVG，查看 stop_reason 和 warning。费用仅在 cost.status=confirmed 时有值。"
                    "一次点击只提交一次，失败可能已计费，不能自动重放。结果不保存。"
                ),
            ),
            operation(
                "POST",
                "/cockpit/api/intelligence/preview",
                "沙箱预览当前 HTML",
                "智力测试",
                text(),
                body=obj(
                    {"html": text(maxLength=524288)},
                    ("html",),
                    additionalProperties=False,
                ),
                example={
                    "html": '<html><body><svg viewBox="0 0 100 100"><circle cx="50" cy="50" r="20"/></svg></body></html>'
                },
                header=("X-Intelligence-Request", "1"),
                description="仅在当前请求中返回 HTML，最大 512 KiB，不保存、不调用模型。响应通过 HTTP CSP 强制 sandbox allow-scripts，禁止同源访问、外部资源/连接、表单和顶层跳转。只在预览响应附加回传宽高的尺寸脚本，让页面自适应缩放，不改变测试返回的源码。管理页面脚本策略不放宽。页面 iframe 使用同源会话表单传入 HTML；表单必须有 Origin 和匹配的 session_id，不能以 PAT 表单绕过。这里描述外部调用的 JSON 形式。",
            ),
        ]
    )
    studio_auth = (
        "所有已启用用户可用，不要求管理员；接受本人浏览器会话/访问 JWT 或管理员 PAT。"
        "仅限本人既有 KEY，不限制分组名称，管理员无代用例外。"
        "后端重新核对归属、状态、到期、额度和模型授权；原始模型 KEY 不返回浏览器。"
    )
    studio_paid = (
        studio_auth + "真实计费写操作，须用户明确确认；交互式文档不提供试运行。"
        "固定本站 Images 接口，n=1，同步等待，不排队、不保存结果。"
        "不接受用户、分组、渠道、上游地址或凭据字段；不切换模型、不自动重试。"
        "认证刷新不重放 POST；断连/超时或结束等待不表示取消上游。"
        "request_id 在回执有效期内去重；到期后不保证幂等。同用户至多一笔，全站默认两笔，忙时 429。"
        "总截止 300 秒，未知结果可能已计费，应核对 New API 日志后再人工决定。"
    )
    studio_ops = [
        operation(
            "POST",
            "/cockpit/api/model-settings",
            "本人模型设置",
            "模型使用",
            obj(
                {
                    "models": array({"type": "object"}),
                    "site_editable": BOOL,
                    "saved": BOOL,
                }
            ),
            body=obj(
                {
                    "token_id": integer(1),
                    "feature": choice("image", "chat"),
                    "model": text(),
                    "scope": choice("personal", "site"),
                    "revision": text(),
                    "settings": {"type": "object"},
                },
                ("feature", "token_id"),
                additionalProperties=False,
            ),
            header=("X-Cockpit-Settings", "1"),
            effect="write",
            testable=False,
            description="仅登录会话。只传 feature 和 token_id 读取模型目录与可补充的配置；另传 model、revision、scope、settings 保存。空对象清除补充项。仅管理员可修改 site 范围。不更改 New API 权限。",
        ),
        operation(
            "GET",
            "/cockpit/api/image-studio/tokens",
            "列出本人 KEY",
            "生图工作站",
            ref("ImageStudioTokens"),
            description=studio_auth + "只返回脱敏摘要；不可用的令牌带原因。",
        ),
        operation(
            "POST",
            "/cockpit/api/image-studio/models",
            "查询本人 KEY 的图像模型与能力",
            "生图工作站",
            ref("ImageStudioModels"),
            body=ref("ImageStudioModelRequest"),
            example={"token_id": 23},
            header=("X-Cockpit-Studio", "1"),
            description=studio_auth
            + "JSON 最多 1024 字节，仅接受 token_id。经官方已审计的 /api/token/{id}/key 在后台读取本人 KEY，无 PAT 补建；查询 /v1/models 不生成内容、不计模型调用费用。精确求交该令牌当前路由分组的启用 abilities、启用渠道、本人模型限制、KEY 的 /v1/models 计费准入和文件能力档；所有可能路由取共同操作能力。",
        ),
        operation(
            "POST",
            "/cockpit/api/image-studio/generations",
            "文生图（真实计费）",
            "生图工作站",
            ref("ImageStudioResult"),
            body=ref("ImageStudioGenerationRequest"),
            header=("X-Cockpit-Studio", "1"),
            effect="write",
            testable=False,
            description=studio_paid
            + "JSON 请求最多 192 KiB；parameters 对象内各字段可省略。",
        ),
        operation(
            "POST",
            "/cockpit/api/image-studio/edits",
            "编辑图片（真实计费）",
            "生图工作站",
            ref("ImageStudioResult"),
            body=ref("ImageStudioEditRequest"),
            header=("X-Cockpit-Studio", "1"),
            effect="write",
            testable=False,
            description=studio_paid
            + "使用 multipart/form-data；标量仅一次，image[] 保序。native-mask 局部编辑发送 mask，reference-only 局部编辑发送选区指导图而不发送 mask。有标注时 prompt 可为空。禁止远程 URL 输入、动画、SVG/HTML；URL-only 结果仅允许管理员配置的安全解析器。",
        ),
    ]
    for path, method, spec in studio_ops:
        spec["security"] = [
            {"browserSession": []},
            {"browserJWT": []},
            {"adminPAT": []},
        ]
        spec["x-cockpit-auth"] = "enabled-user"
        spec["x-cockpit-paid"] = spec["x-cockpit-effect"] == "write"
        spec["responses"]["200"]["description"] = (
            "成功；返回当前请求的结果，不创建后台任务。"
        )
        spec["responses"]["409"]["description"] = (
            "令牌/操作不可用、契约变化、请求 ID 已提交或登录会话变化。"
        )
        spec["responses"]["502"]["description"] = (
            "上游响应无效或调用失败；生成/编辑可能已计费，不自动重发。"
        )
        for code, response in spec["responses"].items():
            if code != "200":
                response["content"]["application/json"]["schema"] = ref(
                    "ImageStudioError"
                )
        errors = [
            (413, "上传体积、文件数或解码像素超过限制"),
        ]
        if spec["x-cockpit-paid"]:
            errors.extend(
                [
                    (429, "本人请求进行中、图片容量已满或上游限流；不排队"),
                    (504, "图片请求超过总截止，可能已计费；不自动重发"),
                ]
            )
        for code, meaning in errors:
            spec["responses"][str(code)] = {
                "description": meaning,
                "content": {"application/json": {"schema": ref("ImageStudioError")}},
            }
        if path.endswith("/edits"):
            spec["requestBody"]["content"] = {
                "multipart/form-data": {
                    "schema": ref("ImageStudioEditRequest"),
                    "encoding": {
                        "parameters": {"contentType": "text/plain"},
                        "intent": {"contentType": "text/plain"},
                        "image[]": {
                            "contentType": "image/png, image/jpeg, image/webp",
                            "style": "form",
                            "explode": True,
                        },
                        "mask": {"contentType": "image/png"},
                    },
                }
            }
    for path, title, schema, extra in (
        (
            "usage/by-selection",
            "按令牌或分组筛选（长名单）",
            ref("Usage"),
            [*DIAGNOSTICS, USER_NAME],
        ),
        (
            "export",
            "下载筛选明细 Excel（长名单）",
            text(format="binary"),
            EXPORT_MODE,
        ),
    ):
        ops.append(
            operation(
                "POST",
                "/cockpit/api/statistics/" + path,
                title,
                "用量统计",
                schema,
                params=[*DATES, SCOPE, *DETAIL_MODE, *MISSING_DIMENSIONS, *extra],
                body=obj(
                    {
                        item["name"]: array(text(), minItems=1, maxItems=500)
                        for item in [*TOKEN_FILTERS, *DIMENSION_LISTS]
                    }
                ),
                description="与同路径 GET 含义相同；多选项全部放在 JSON 请求体中，ID 也用字符串。导出需指定 export_scope=filtered。至少传一个非空列表。",
                header=stat,
                testable=False,
            )
        )
    ops.extend(studio_ops)
    from .features.chat.openapi import paths as chat_paths

    paths = chat_paths()
    for path, method, spec in ops:
        paths.setdefault(path, {})[method] = spec
    for spec in paths["/cockpit/api/statistics/export"].values():
        spec["responses"]["200"]["content"] = {
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {
                "schema": text(format="binary")
            }
        }
    paths["/cockpit/api/intelligence/preview"]["post"]["responses"]["200"][
        "content"
    ] = {"text/html": {"schema": text()}}
    drawing = paths["/cockpit/api/intelligence/test"]["post"]
    drawing.setdefault("parameters", []).append(
        {
            "name": "Accept",
            "in": "header",
            "required": False,
            "schema": {
                "type": "string",
                "enum": ["application/json", "text/event-stream"],
                "default": "application/json",
            },
            "description": "选择一次性 JSON 或实时 SSE；两者只调用模型一次。",
        }
    )
    drawing["responses"]["200"]["content"]["text/event-stream"] = {
        "schema": text(),
        "example": 'event: status\ndata: {"type":"status","stage":"waiting"}\n\nevent: text\ndata: {"type":"text","text":"<svg>"}\n\n',
    }
    for code, meaning in [
        ("409", "该账号已有一轮测试或配置发生变化。"),
        ("429", "站点测试已满或上游限频，不排队、不重试。"),
        ("502", "生成响应失败，可能已计费。"),
        ("504", "连接、首事件、空闲或生成期限超时。"),
    ]:
        drawing["responses"][code] = {
            "description": meaning + " SSE 开始后的错误通过 error 事件返回。",
            "content": {
                "application/json": {
                    "schema": obj(
                        {
                            **SCHEMAS["Error"]["properties"],
                            **drawing_details,
                            "upstream_status": drawing_int,
                        },
                        ("error",),
                    )
                }
            },
        }
    paths["/cockpit/api/statistics/balance"]["get"]["responses"]["503"] = {
        "description": "余额不可用时返回 code/message；认证或数据库故障也可能返回通用错误。",
        "content": {
            "application/json": {
                "schema": {
                    "oneOf": [
                        obj(
                            {"code": {"type": "integer"}, "message": text()},
                            ("code", "message"),
                        ),
                        ref("Error"),
                    ]
                }
            }
        },
    }
    paths["/cockpit/api/statistics/usage/details"]["post"]["responses"]["410"] = {
        "description": "快照过期/账号或账本不匹配，重新查询报表。",
        "content": {"application/json": {"schema": ref("Error")}},
    }
    try:
        app_version = version("new-api-cockpit")
    except PackageNotFoundError:
        app_version = "development"
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "New API Cockpit API",
            "version": app_version,
            "description": "管理接口使用 New API 管理员 PAT 或管理员浏览器会话；manual、intelligence 和 image-studio 接口也允许启用的普通用户会话。image-studio 仅使用本人既有 KEY，管理员也不例外。PAT 不是模型调用 KEY，原值不添加 sk-。金额多为十进制字符串；balance/alert 使用 JSON number。写操作与真实计费操作须明确确认；确认头不是幂等键，认证失败不自动重放。结果不明确时查实际数据和 New API 日志，不自动重发。",
        },
        "servers": [{"url": "/", "description": "当前站点（保留协议、域名和端口）"}],
        "security": [{"adminPAT": []}, {"browserSession": []}],
        "tags": [
            {"name": name}
            for name in (
                "余额与报警",
                "用量统计",
                "渠道质量",
                "智力测试",
                "生图工作站",
                "AI助手",
                "模型使用",
                "通知渠道",
                "用户管理",
                "用户额度",
                "定时额度",
                "令牌管理",
                "操作记录",
                "浏览器会话",
                "接口描述",
            )
        ],
        "paths": paths,
        "components": {
            "securitySchemes": {
                "adminPAT": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "New API administrator PAT",
                    "description": "管理员 PAT，每次重新验证账号状态；不是 tokens.key。",
                },
                "browserSession": {
                    "type": "apiKey",
                    "in": "cookie",
                    "name": "cockpit_access",
                    "description": "HttpOnly 登录会话，由浏览器发送，不能从页面读取。",
                },
                "browserJWT": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "New API access JWT",
                    "description": "已启用用户的访问 JWT；不是模型调用 KEY，不要求管理员。显式 Bearer 优先于 Cookie，失败不回退身份。",
                },
            },
            "schemas": {**SCHEMAS, **IMAGE_STUDIO_SCHEMAS, **quality_schemas},
        },
    }


@cache
def serialized_document():
    """Reuse immutable contract JSON; authentication still runs for each request."""
    return json.dumps(document(), ensure_ascii=False, separators=(",", ":"))
