"""Small owner-scoped overrides for capabilities absent from New API.

This module is the composition adapter. Feature modules never receive raw source
settings, private channel addresses or a credential for another service.
"""

import hashlib
import http.client
import json
import os
import secrets

from psycopg.types.json import Jsonb

from . import balance
from .features.chat.capabilities import Capabilities, canonical
from .features.chat.errors import ChatError
from .features.image_studio import catalog, contracts, service as studio
from .integrations.new_api.token_provider import TokenProvider
from .integrations.new_api.personal_tokens import TokenError


def scope_for(groups):
    return hashlib.sha256(canonical(groups)).hexdigest()


def _get(conn, feature, owner_id, scope):
    base = {}
    site, mine = {}, {}
    rows = conn.execute(
        """
        SELECT owner_id,model,settings FROM cockpit_model_preferences
        WHERE feature=%s AND ((owner_id=0 AND scope='') OR (owner_id IN (0,%s) AND scope=%s))
        LIMIT 2002""",
        (feature, owner_id, scope),
    ).fetchall()
    if len(rows) > 2001:
        raise ValueError("模型补充配置过多。")
    for row in rows:
        if not row["model"]:
            base = row["settings"]
        else:
            (mine if row["owner_id"] else site)[row["model"]] = row["settings"]
    return base, site, mine


def import_legacy(conn, feature, raw):
    """Fail the migration rather than overwrite an existing per-channel contract."""
    if feature == "image":
        document = catalog.legacy(raw)
        if not document["models"]:
            return 0
    elif feature == "chat":
        document = Capabilities.legacy(raw)
        if not document:
            return 0
    else:
        raise ValueError("无效的模型配置类别。")
    conn.execute(
        """INSERT INTO cockpit_model_preferences(feature,owner_id,scope,model,settings)
        VALUES(%s,0,'','',%s) ON CONFLICT DO NOTHING""",
        (feature, Jsonb(document)),
    )
    if (
        conn.execute(
            """SELECT settings FROM cockpit_model_preferences WHERE
        feature=%s AND owner_id=0 AND scope='' AND model=''""",
            (feature,),
        ).fetchone()["settings"]
        != document
    ):
        raise ValueError("现有模型能力与旧站配置不一致，请先核对。")
    return len(document["models"] if feature == "image" else document)


def read_image(access, groups):
    with balance.connect() as conn:
        base, site, mine = _get(
            conn, "image", access.principal.user_id, scope_for(groups)
        )
    return base or contracts.EMPTY_CONFIG, {
        name: [site.get(name, {}), mine.get(name, {})]
        for name in site.keys() | mine.keys()
    }


def private_read(owner, scope):
    if (
        type(owner) is not int
        or not 0 < owner <= 2147483647
        or not isinstance(scope, str)
        or len(scope) != 64
    ):
        raise ValueError("无效的模型设置范围。")
    with balance.connect() as conn:
        return _get(conn, "chat", owner, scope)


def _chat_settings(owner, scope):
    # Same container, loopback only. No cookies, user tokens, KEYs or DB
    # credentials sent across the boundary. One bounded read per catalogue.
    if os.environ.get("COCKPIT_PROCESS_ROLE") != "chat":
        return private_read(owner, scope)
    conn = http.client.HTTPConnection("127.0.0.1", 8091, timeout=4)
    try:
        conn.request(
            "POST",
            "/cockpit/_chat-preferences",
            body=json.dumps({"owner": owner, "scope": scope}),
            headers={
                "Content-Type": "application/json",
                "X-Cockpit-Internal": os.environ["COCKPIT_LOCAL_BRIDGE"],
            },
        )
        with conn.getresponse() as response:
            if response.status != 200:
                raise ValueError()
            raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise ValueError()
            data = json.loads(raw)
            if (
                not isinstance(data, list)
                or len(data) != 3
                or not all(isinstance(d, dict) for d in data)
            ):
                raise ValueError()
            return data
    except (KeyError, ValueError, RecursionError, OSError, http.client.HTTPException):
        raise ChatError(
            "读取模型设置失败，请重新载入模型。", 503, "CHAT_CONFIG_INVALID"
        ) from None
    finally:
        conn.close()


def internal_allowed(address, provided):
    expected = os.environ.get("COCKPIT_LOCAL_BRIDGE", "")
    return (
        os.environ.get("COCKPIT_PROCESS_ROLE") == "web"
        and address == "127.0.0.1"
        and len(expected) >= 32
        and isinstance(provided, str)
        and provided.isascii()
        and secrets.compare_digest(expected, provided)
    )


def protocols(row):
    return [
        name
        for label, name in (
            ("responses", "responses"),
            ("anthropic", "anthropic"),
            ("chat", "chat_completions"),
        )
        if label in row.get("protocols", [])
    ]


def _chat_policy(row, base, site, mine):
    """New API controls endpoint membership. An override can select, not add."""
    available = protocols(row)
    policy = {**base, **site, **mine}
    if base.get("chat") is False or row.get("non_chat"):
        return {"chat": False}
    if available and policy.get("protocol") not in available:
        policy["protocol"] = available[0]
    protocol = policy.get("protocol", "chat_completions")
    if base.get("tools") is False or site.get("tools") is False:
        policy["tools"] = False
    for limit in ("max_input_bytes", "max_output_tokens"):
        if limit in policy:
            policy[limit] = min(r[limit] for r in (base, site, mine) if limit in r)
    for k, kind in (
        ("stream_usage", "chat_completions"),
        ("reasoning_effort", "chat_completions"),
        ("reasoning", "responses"),
        ("thinking", "anthropic"),
    ):
        if protocol != kind:
            policy.pop(k, None)
    if protocol != "responses" and policy.get("compaction") == "native":
        policy.pop("compaction")
    effort = policy.pop("effort", None)
    if effort is not None:
        if protocol == "responses" and effort != "adaptive":
            policy["reasoning"] = {"effort": effort}
        elif protocol == "chat_completions" and effort != "adaptive":
            policy["reasoning_effort"] = effort
        elif protocol == "anthropic" and effort == "adaptive":
            policy["thinking"] = {"type": "adaptive"}
    return policy


class ChatDirectory(TokenProvider):
    def list_models(self, access, token_id, *, group=None):
        rows, groups = self.chat_directory(access, token_id)
        if not rows:
            return rows
        scope = scope_for(groups)
        base, site, mine = _chat_settings(access.principal.user_id, scope)
        for row in rows:
            name = row["id"]
            row["chat_policy"] = _chat_policy(
                row, base.get(name, {}), site.get(name, {}), mine.get(name, {})
            )
            row["policy_scope"] = scope
        return rows


class PreferenceError(ValueError):
    """Operator-safe validation messages, never echoed input."""


def _validate_chat(row, settings):
    if row.get("non_chat") or set(settings) - {
        "protocol",
        "tools",
        "effort",
        "max_output_tokens",
        "max_input_bytes",
        "output_token_parameter",
        "stream_usage",
        "compaction",
    }:
        raise PreferenceError("请核对对话模型参数。")
    allowed = protocols(row)
    if allowed and settings.get("protocol", allowed[0]) not in allowed:
        raise PreferenceError("该 KEY 未提供所选协议。")
    protocol = settings.get("protocol", allowed[0] if allowed else None)
    if settings and not protocol:
        raise PreferenceError("请先选择模型调用协议。")
    if "effort" in settings:
        accepted = (
            ("adaptive",)
            if protocol == "anthropic"
            else ("none", "minimal", "low", "medium", "high", "xhigh")
        )
        if settings["effort"] not in accepted:
            raise PreferenceError("请核对协议和思考参数。")
    if protocol != "chat_completions" and (
        "stream_usage" in settings or "output_token_parameter" in settings
    ):
        raise PreferenceError("只有 Chat 支持此输出参数。")
    try:
        Capabilities.validate(
            {
                "schema_version": 2,
                "models": {row["id"]: _chat_policy(row, {}, {}, settings)},
            }
        )
    except ChatError:
        raise PreferenceError("模型参数或输出上限无效。") from None


def _edit(feature, access, rows, groups, body):
    owner = access.principal.user_id
    admin = access.principal.role >= 10
    scope = scope_for(groups)
    model = body.get("model")
    apply = "settings" in body
    if apply:
        row = next((r for r in rows if r["id"] == model), None)
        if not row:
            raise TokenError("当前 KEY 不可用此模型。", 403)
        if body["scope"] == "site" and not admin:
            raise TokenError("仅管理员可修改站点默认值。", 403)
        settings = body["settings"]
        if body["scope"] not in ("site", "personal") or not isinstance(settings, dict):
            raise PreferenceError("模型配置无效。")
        if settings and feature == "image":
            catalog.profile(settings)
            routes = studio._routes(groups, [model])
            if not routes or any(r["type"] != 1 for r in routes):
                raise PreferenceError("未发现兼容 Images 的可用渠道。")
            setting = {"options": settings, "route": catalog.route_revision(routes)}
            compiled = catalog.dynamic_config(
                model, routes, row.get("image_generation"), [setting]
            )
            contract = contracts.model_contract(model, routes, compiled)
            if (not contract["generation"] and not contract["edit"]) or (
                settings.get("edit", "none") != "none" and not contract["edit"]
            ):
                raise PreferenceError("当前路由不支持这组图片参数。")
        else:
            if settings:
                _validate_chat(row, settings)
            setting = settings
    with balance.connect() as conn:
        if apply:
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                ("cockpit:settings:" + feature + scope + model,),
            )
        base, site, mine = _get(conn, feature, owner, scope)

        def present(r):
            name = r["id"]
            trusted = (
                name in base.get("models", {})
                if feature == "image"
                else base.get(name, {}).get("chat") is False
            )
            detected = (
                protocols(r)
                if feature == "chat"
                else (["image-generation"] if r.get("image_generation") else [])
            )
            personal = mine.get(name, {})
            defaults = site.get(name, {})
            return {
                "id": name,
                "detected": detected,
                "locked": trusted,
                "personal": personal.get("options", {})
                if feature == "image"
                else personal,
                "site": defaults.get("options", {}) if feature == "image" else defaults,
                "revision": scope_for(
                    [scope, feature, name, detected, trusted, personal, defaults]
                ),
            }

        if apply:
            current = present(row)
            if current["revision"] != body["revision"]:
                raise TokenError("目录或配置已变化，请重新打开模型设置。", 409)
            if current["locked"] and settings:
                raise PreferenceError("该模型已有站点协议限制，不能以个人参数覆盖。")
            target = 0 if body["scope"] == "site" else owner
            args = (feature, target, scope, model)
            if settings:
                if (
                    not (site if not target else mine).get(model)
                    and len(site if not target else mine) >= 1000
                ):
                    raise PreferenceError("已达到本站模型配置上限。")
                conn.execute(
                    """INSERT INTO cockpit_model_preferences(feature,owner_id,scope,model,settings)
                    VALUES(%s,%s,%s,%s,%s) ON CONFLICT (feature,owner_id,scope,model)
                    DO UPDATE SET settings=excluded.settings,updated_at=now()""",
                    (*args, Jsonb(setting)),
                )
            else:
                conn.execute(
                    """DELETE FROM cockpit_model_preferences WHERE feature=%s AND
                   owner_id=%s AND scope=%s AND model=%s""",
                    args,
                )
            return {"saved": True}
        return {
            "site_editable": admin,
            "models": [
                present(r) for r in rows if feature != "chat" or not r.get("non_chat")
            ],
        }


def preferences(access, body):
    if not isinstance(body, dict) or set(body) not in (
        {"token_id", "feature"},
        {"token_id", "feature", "scope", "model", "revision", "settings"},
    ):
        raise PreferenceError("请核对模型设置字段。")
    token = body["token_id"]
    if (
        type(token) is not int
        or not 0 < token <= 2147483647
        or body["feature"] not in ("image", "chat")
    ):
        raise PreferenceError("请选择本人 KEY 和功能。")
    provider = studio._providers()[0]
    if body["feature"] == "image":
        rows, groups, _ = provider.routed_models(access, token)
    else:
        rows, groups = provider.chat_directory(access, token)
    return _edit(body["feature"], access, rows, groups, body)
