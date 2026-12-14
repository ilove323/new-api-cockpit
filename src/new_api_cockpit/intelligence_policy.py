"""Operator- and catalog-bounded parameters for the one-turn drawing test."""

import json
import os
import re

PROMPT = "Generate an SVG of a pelican riding a bicycle"
KEY_NAME = "cockpit-智力测试专用"
PATHS = {
    "openai": "/v1/chat/completions",
    "responses": "/v1/responses",
    "anthropic": "/v1/messages",
}
CATALOG = {
    "openai": "openai",
    "openai-response": "responses",
    "anthropic": "anthropic",
    "gemini": "openai",
}
# New API can add a generic Chat endpoint to a dedicated image model.
# It can't answer this text-only benchmark. Avoid matching arbitrary aliases.
NON_TEXT = re.compile(
    r"^(?:gpt-image-|dall-e-|qwen-image(?:-|$)|text-embedding-|whisper-|"
    r"tts-\d|sora-\d|doubao-seedance-|seedance-\d)",
    re.I,
)
LEVELS = ("low", "medium", "high", "xhigh", "max")
LIMITS = (8192, 16384, 32768, 65536)
PREPARE_SECONDS = 45
STANDARD_SECONDS = 600
DEEP_SECONDS = 900
CONNECT_SECONDS = 15
FIRST_EVENT_SECONDS = 180
DEEP_FIRST_EVENT_SECONDS = 420
IDLE_SECONDS = 120
DEEP_IDLE_SECONDS = 300
TAIL_SECONDS = 4
HEARTBEAT_SECONDS = 5
# Leave time for KEY preparation, the accounting tail, session and proxy overhead.
CLIENT_MARGIN = PREPARE_SECONDS + TAIL_SECONDS + 45


# http.client treats *any* ValueError inside _read_next_chunk_size as a
# malformed chunk and replaces it with IncompleteRead. Keep our timeouts and
# cancellation outside that hierarchy, including when stalled between chunks.
class IntelligenceError(Exception):
    status = 400
    uncertain = False
    code = "INVALID_TEST"

    def __init__(self, message, *, code=None, status=None, upstream_status=None):
        super().__init__(message)
        self.code = code or self.code
        self.status = status or self.status
        self.upstream_status = upstream_status
        self.details = {}


class Unavailable(IntelligenceError):
    status = 503
    code = "TEST_UNAVAILABLE"


class GenerationError(IntelligenceError):
    status = 502
    uncertain = True
    code = "STREAM_INTERRUPTED"


class GenerationTimeout(GenerationError):
    status = 504
    code = "GENERATION_TIMEOUT"


def _profile(efforts=(), limit=None, parameter=None, stream_usage=False):
    return dict(
        efforts=list(efforts),
        limit=limit,
        parameter=parameter,
        stream_usage=stream_usage,
    )


def overrides():
    """Exact model IDs only. Treat the server setting as a replacement, not an extension."""
    raw = os.getenv("COCKPIT_INTELLIGENCE_PROFILES", "{}")
    try:
        if len(raw) > 65536:
            raise ValueError
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError
        out = {}
        for name, choices in data.items():
            if (
                not name
                or len(name) > 256
                or not isinstance(choices, dict)
                or not choices
            ):
                raise ValueError
            out[name] = {}
            for protocol, options in choices.items():
                if (
                    protocol not in PATHS
                    or not isinstance(options, dict)
                    or set(options) - {"efforts", "limit", "parameter", "stream_usage"}
                ):
                    raise ValueError
                efforts = options.get("efforts", [])
                limit = options.get("limit")
                param = options.get("parameter")
                stream_usage = options.get("stream_usage", False)
                if not isinstance(efforts, list) or any(
                    x not in LEVELS for x in efforts
                ):
                    raise ValueError
                if limit is not None and (
                    type(limit) is not int or not 1 <= limit <= LIMITS[-1]
                ):
                    raise ValueError
                if param is not None and (
                    protocol != "openai"
                    or param not in ("max_tokens", "max_completion_tokens")
                ):
                    raise ValueError
                if type(stream_usage) is not bool or (
                    stream_usage and protocol != "openai"
                ):
                    raise ValueError
                if protocol == "openai" and limit and not param:
                    raise ValueError
                out[name][protocol] = _profile(
                    [x for x in LEVELS if x in efforts], limit, param, stream_usage
                )
        return out
    except (ValueError, TypeError, RecursionError):
        raise Unavailable(
            "智力测试模型配置无效，请检查 COCKPIT_INTELLIGENCE_PROFILES。"
        ) from None


def _builtin(model, protocol):
    # Match documented IDs and dated snapshots, never substring-match an alias
    # or set a second, conflicting effort on a gateway's suffixed model.
    name = re.sub(r"-(?:20\d\d-\d\d-\d\d|20\d{6})$", "", model)
    if protocol == "anthropic":
        if re.fullmatch(
            r"claude-(?:(?:fable|mythos)-5(?:-[12])?|mythos-preview|(?:sonnet|opus)-5(?:-5)?|haiku-5-5|opus-4-[78])",
            name,
        ):
            return _profile(LEVELS, 65536)
        if name in ("claude-opus-4-6", "claude-sonnet-4-6"):
            return _profile((*LEVELS[:3], "max"), 65536)
        if name == "claude-opus-4-5":
            return _profile(LEVELS[:3], 65536)
        return _profile()
    if re.fullmatch(
        r"gpt-(?:5\.6(?:-sol|-terra|-luna)?|6-(?:astra|sol|luna)|6\.1-(?:terra|sol)|6\.2-(?:astra|sol)|6\.3-astra)",
        name,
    ):
        levels = LEVELS
    elif re.fullmatch(r"gpt-5\.(?:2|4|5)(?:-mini|-nano|-codex)?", name):
        levels = LEVELS[:4]
    elif re.fullmatch(r"gpt-5(?:\.1)?(?:-mini|-nano)?|o[134](?:-mini)?", name):
        levels = LEVELS[:3]
    elif protocol == "openai" and re.fullmatch(
        r"gemini-(?:3(?:\.\d+)?-(?:flash|pro)(?:-preview)?|4-(?:hydrogen|neon|carbon|argon))",
        name,
    ):
        levels = (
            LEVELS[:4] if name in ("gemini-4-hydrogen", "gemini-4-neon") else LEVELS[:3]
        )
        return _profile(levels, 32768, "max_tokens")
    else:
        return _profile()
    return _profile(
        levels,
        65536,
        "max_completion_tokens" if protocol == "openai" else None,
        protocol == "openai",
    )


def capabilities(model, channel_type, advertised, settings):
    """The endpoint is Cockpit → New API, not an assertion about the final upstream."""
    native = "anthropic" if channel_type == 14 else "openai"
    if model in settings:
        profiles = settings[model]
    else:
        allowed = {
            CATALOG[x] for x in advertised if isinstance(x, str) and x in CATALOG
        }
        if not allowed:
            allowed = {native}
        # New API's OpenAI channel list advertises *preferred* endpoints,
        # usually just Chat. Also offer Responses for known GPT IDs on that
        # channel, never for an arbitrary alias or a provider plugin.
        if (
            channel_type == 1
            and "openai" in allowed
            and _builtin(model, "responses")["efforts"]
        ):
            allowed.add("responses")
        profiles = {p: _builtin(model, p) for p in PATHS if p in allowed}
    default = native if native in profiles else next(p for p in PATHS if p in profiles)
    return default, profiles


def validate(body):
    if not isinstance(body, dict) or set(body) - {
        "model",
        "protocol",
        "effort",
        "max_tokens",
    }:
        raise IntelligenceError("仅允许选择模型、协议、思考等级和输出上限。")
    model = body.get("model")
    if (
        not isinstance(model, str)
        or not model
        or len(model) > 256
        or "," in model
        or any(ord(x) < 32 for x in model)
    ):
        raise IntelligenceError("请选择有效的模型。")
    if body.get("protocol", "auto") not in ("auto", *PATHS) or body.get(
        "effort", "auto"
    ) not in ("auto", "default", *LEVELS):
        raise IntelligenceError("调用协议或思考等级无效。")
    if "max_tokens" in body and (
        type(body["max_tokens"]) is not int or body["max_tokens"] not in LIMITS
    ):
        raise IntelligenceError("请选择有效的输出上限。")
    return model


def select(choice, body):
    model = choice["model"]
    protocol = body.get("protocol", "auto")
    if protocol == "auto":
        protocol = choice["endpoint"]
    profiles = choice.get("protocols")
    if profiles is None:
        profiles = {choice["endpoint"]: _builtin(model, choice["endpoint"])}
    if protocol not in profiles or protocol not in PATHS:
        raise IntelligenceError("该模型当前不可使用所选协议，请刷新模型目录。")
    policy = profiles[protocol]
    effort = body.get("effort", "auto")
    if effort == "auto":
        effort = policy["efforts"][-1] if policy["efforts"] else None
    elif effort == "default":
        effort = None
    elif effort not in policy["efforts"]:
        raise IntelligenceError("该模型当前不支持所选思考等级。")
    deep = effort in ("high", "xhigh", "max")
    cap = policy["limit"]
    budget = body.get("max_tokens")
    if budget is not None and (cap is None or budget > cap):
        raise IntelligenceError("所选输出上限未获当前模型支持。")
    if budget is None and cap:
        budget = min(cap, 32768 if deep else 16384)
    return dict(
        endpoint=protocol,
        effort=effort,
        max_tokens=budget,
        timeout_seconds=DEEP_SECONDS
        if deep or (budget or 0) > 16384
        else STANDARD_SECONDS,
    )


def generation_request(choice, selected=None):
    model = choice["model"]
    if choice["endpoint"] not in PATHS:
        raise Unavailable("测试协议配置无效；尚未发起生成。")
    settings = selected or select(choice, {})
    protocol = settings["endpoint"]
    profile = choice.get("protocols", {}).get(protocol) or _builtin(model, protocol)
    payload = dict(model=model, stream=True)
    effort = settings["effort"]
    budget = settings["max_tokens"]
    headers = {}
    messages = [{"role": "user", "content": PROMPT}]
    if protocol == "responses":
        payload.update(input=messages, store=False)
        if budget:
            payload["max_output_tokens"] = budget
        if effort:
            payload["reasoning"] = {"effort": effort}
    elif protocol == "anthropic":
        payload.update(messages=messages)
        headers["anthropic-version"] = "2023-06-01"
        if budget:
            payload["max_tokens"] = budget
        if effort:
            payload["output_config"] = {"effort": effort}
            if re.fullmatch(r"claude-(opus|sonnet)-4-[678](?:-\d{8})?", model):
                payload["thinking"] = {"type": "adaptive"}
    else:
        payload.update(messages=messages)
        if budget:
            payload[profile["parameter"]] = budget
        if effort:
            payload["reasoning_effort"] = effort
        if profile["stream_usage"]:
            payload["stream_options"] = {"include_usage": True}
    return PATHS[protocol], payload, headers
