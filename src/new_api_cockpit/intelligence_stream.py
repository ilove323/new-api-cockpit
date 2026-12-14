"""Strict incremental drawing decoder. Never retain reasoning or arbitrary errors."""

import hashlib
import json
import re
import time

from .intelligence_policy import GenerationError
from .intelligence_usage import Meter
from .platform.model_http import UPSTREAM_CODES

MAX_EVENT_BYTES = 1024 * 1024
# Full-budget responses can arrive in bursts after upstream buffering. Bound
# the work for tiny events as well as their bytes; never forward a ping flood.
BURST_EVENTS = 65536
EVENTS_PER_SECOND = 8192
MAX_EVENTS = 131072


# Project only allowlisted categories. HTTP errors can contain credentials,
# request bodies, upstream names or HTML; never forward the original text.
def upstream_failure(payload, status=None):
    error = payload.get("error", payload) if isinstance(payload, dict) else {}
    if not isinstance(error, dict):
        error = {}
    codes = {s for s in (error.get("type"), error.get("code")) if isinstance(s, str)}
    text = error.get("message")
    message = text[:4096].lower() if isinstance(text, str) else ""
    if codes & {
        "context_length_exceeded",
        "context_window_exceeded",
        "model_context_window_exceeded",
    } or re.search(r"context (?:length|window)|上下文.{0,10}(?:超过|上限)", message):
        code, hint = "CONTEXT_LIMIT", "超出模型上下文窗口，请检查模型和渠道配置。"
    elif codes & UPSTREAM_CODES["quota"] or re.search(
        r"insufficient (?:quota|balance)|额度不足|余额不足", message
    ):
        code, hint = "QUOTA", "账户或令牌额度不足。"
    elif status == 429 or codes & UPSTREAM_CODES["rate"]:
        code, hint = "RATE_LIMIT", "请求过于频繁，请稍后再试。"
    elif status in (401, 403) or codes & UPSTREAM_CODES["auth"]:
        code, hint = "UPSTREAM_AUTH", "测试 KEY 或上游渠道鉴权失败。"
    elif status in (408, 504, 524) or codes & {
        "timeout",
        "upstream_timeout",
        "gateway_timeout",
    }:
        code, hint = "UPSTREAM_TIMEOUT", "网关或模型响应超时。"
    elif codes & {"overloaded_error", "server_overloaded"} or status == 503:
        code, hint = "UPSTREAM_BUSY", "上游繁忙，暂时无法生成。"
    elif codes & UPSTREAM_CODES["moderation"]:
        code, hint = "FILTERED", "上游内容规则拦截了本次请求。"
    elif status in (400, 422) or codes & {
        "invalid_request_error",
        "unsupported_parameter",
        "invalid_parameter",
        "invalid_value",
    }:
        if re.search(
            r"max[_ ](?:output_|completion_)?tokens|输出.{0,6}上限", message
        ) or error.get("param") in (
            "max_tokens",
            "max_completion_tokens",
            "max_output_tokens",
        ):
            code, hint = (
                "OUTPUT_PARAMETER",
                "上游拒绝了输出上限参数，请调低上限或检查协议。",
            )
        elif re.search(r"thinking|reasoning|effort", message) or error.get("param") in (
            "thinking",
            "reasoning_effort",
            "reasoning",
            "output_config",
        ):
            code, hint = "EFFORT_PARAMETER", "上游不接受该思考设置，可选择模型默认。"
        else:
            code, hint = (
                "UPSTREAM_PARAMETER",
                "上游不接受此次请求，请检查模型、协议和参数。",
            )
    else:
        code, hint = "UPSTREAM_ERROR", "模型请求失败。"
    public_status = (
        429 if code == "RATE_LIMIT" else 504 if code == "UPSTREAM_TIMEOUT" else 502
    )
    return GenerationError(
        (f"HTTP {status} · " if status else "") + hint,
        code=code,
        status=public_status,
        upstream_status=status,
    )


NORMAL = {"stop", "end_turn", "stop_sequence", "completed"}
WARNINGS = {
    "length": "模型达到 New API 或上游的输出上限",
    "max_tokens": "模型达到 New API 或上游的输出上限",
    "max_output_tokens": "模型达到 New API 或上游的输出上限",
    "model_context_window_exceeded": "模型达到上下文窗口上限",
    "content_filter": "输出被上游内容规则拦截",
    "refusal": "模型拒绝了本次生成",
    "pause_turn": "上游暂停了本次生成",
    "tool_calls": "模型返回了工具调用，而不是 SVG",
    "function_call": "模型返回了工具调用，而不是 SVG",
    "tool_use": "模型返回了工具调用，而不是 SVG",
    "incomplete": "模型未完整输出",
    "unknown": "上游未确认正常结束",
}


def reason_for(reason, protocol):
    allowed = {
        "openai": ("stop", "length", "content_filter", "tool_calls", "function_call"),
        "anthropic": (
            "end_turn",
            "stop_sequence",
            "max_tokens",
            "model_context_window_exceeded",
            "refusal",
            "pause_turn",
            "tool_use",
        ),
        "responses": (
            "completed",
            "tool_calls",
            "incomplete",
            "max_output_tokens",
            "content_filter",
            "refusal",
        ),
    }
    return reason if reason in allowed[protocol] else "unknown"


def _blocks(items):
    if not isinstance(items, list):
        return ""
    return "".join(
        x["text"]
        for x in items
        if isinstance(x, dict)
        and x.get("type") in ("text", "output_text")
        and isinstance(x.get("text"), str)
    )


def generated_text(result, endpoint):
    """Parse the same request's non-streamed fallback, never synthesize success."""
    if not isinstance(result, dict) or result.get("error"):
        raise upstream_failure(result)
    if endpoint == "openai":
        choices = result.get("choices")
        choice = choices[0] if isinstance(choices, list) and len(choices) == 1 else None
        if not isinstance(choice, dict):
            raise GenerationError("模型没有返回唯一回答。", code="INVALID_RESPONSE")
        msg = choice.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(msg, dict) and msg.get("refusal"):
            return "", "refusal"
        return content if isinstance(content, str) else _blocks(content), reason_for(
            choice.get("finish_reason"), endpoint
        )
    if endpoint == "anthropic":
        return _blocks(result.get("content")), reason_for(
            result.get("stop_reason"), endpoint
        )
    if endpoint != "responses":
        raise GenerationError("模型响应的测试协议无效。")
    status = result.get("status")
    if status in ("failed", "cancelled"):
        raise upstream_failure(result)
    if status == "incomplete":
        detail = result.get("incomplete_details")
        status = (
            detail.get("reason") if isinstance(detail, dict) else None
        ) or "incomplete"
        if status == "completed":
            status = "incomplete"
    parts = []
    items = result.get("output") or []
    if not isinstance(items, list):
        raise GenerationError("模型返回的输出结构无效。", code="INVALID_RESPONSE")
    for item in items:
        if isinstance(item, dict) and item.get("type") == "function_call":
            status = "tool_calls"
        if (
            not isinstance(item, dict)
            or item.get("type") != "message"
            or item.get("role", "assistant") != "assistant"
        ):
            continue
        content = item.get("content")
        if isinstance(content, list) and any(
            isinstance(x, dict) and x.get("type") == "refusal" for x in content
        ):
            status = "refusal"
        parts.append(_blocks(content))
    text = "".join(parts) or result.get("output_text", "")
    return text if isinstance(text, str) else "", reason_for(status, endpoint)


class DrawingStream:
    """One SSE event at a time. A model terminal and HTTP EOF are separate."""

    def __init__(self, endpoint, meter=None):
        if endpoint not in ("openai", "anthropic", "responses"):
            raise ValueError("Unsupported drawing protocol")
        self.endpoint = endpoint
        self.meter = meter or Meter()
        self.line = bytearray()
        self.first_line = True
        self.frames = 0
        self.credits = BURST_EVENTS
        self.refill_at = time.monotonic()
        self.refused = False
        self.size = 0
        self.data = []
        self.skip_lf = False
        self.done = False
        self.reason = None
        self.started = False
        self.active = None
        self.blocks = 0
        self.has_text = False
        self.text_digest = hashlib.sha256() if endpoint == "responses" else None
        self.text_length = 0
        self.thinking = False
        self.event_name = ""

    @property
    def complete(self):
        return self.done or (self.endpoint == "openai" and self.reason is not None)

    def feed(self, raw):
        if self.done:
            return
        start = 0
        # Line boundaries are ASCII bytes. Charge a fragmented line exactly
        # once, decode it only when complete, and keep split CRLF intact.
        for sep in re.finditer(rb"[\r\n]", raw):
            part = raw[start : sep.start()]
            start = sep.end()
            if not part and self.skip_lf and sep[0] == b"\n":
                self.skip_lf = False
                continue
            self.skip_lf = sep[0] == b"\r"
            self._append(part)
            value = self.line.decode("utf-8-sig" if self.first_line else "utf-8")
            self.first_line = False
            self.line.clear()
            if value:
                self.size += 1
                if value == "data" or value.startswith("data:"):
                    self.data.append(value[5:].removeprefix(" "))
                elif value.startswith("event:"):
                    self.event_name = value[6:].strip()
                continue
            if self.size:
                self._charge_frame()
            data, self.data = "\n".join(self.data), []
            self.size = 0
            if self.event_name == "error":
                try:
                    failure = upstream_failure(json.loads(data))
                except (ValueError, RecursionError):
                    failure = upstream_failure({})
                if not self.complete:
                    raise failure
                self.meter.tail_warning = failure.code
            elif data:
                yield from self._frame(data)
                if self.done:
                    return
            self.event_name = ""
        if start < len(raw):
            self.skip_lf = False
            self._append(raw[start:])

    def _charge_frame(self):
        now = time.monotonic()
        self.credits = (
            min(BURST_EVENTS, self.credits + (now - self.refill_at) * EVENTS_PER_SECOND)
            - 1
        )
        self.refill_at = now
        self.frames += 1
        if self.credits < 0 or self.frames > MAX_EVENTS:
            raise GenerationError("流式消息过于密集。", code="EVENT_LIMIT")

    def _append(self, part):
        self.size += len(part)
        if self.size > MAX_EVENT_BYTES:
            raise GenerationError("单条流消息超过大小限制。", code="FRAME_LIMIT")
        self.line.extend(part)

    def end(self):
        if not self.complete:
            raise GenerationError(
                "生成流中断，未收到完整的结束标记。", code="INCOMPLETE_STREAM"
            )
        if not self.done and (self.data or self.line or self.event_name):
            self.meter.tail_warning = self.meter.tail_warning or "INVALID_TRAILER"
        self.done = True

    def _frame(self, data):
        if self.endpoint == "openai" and self.reason is not None:
            if data == "[DONE]":
                self.done = True
                return
            try:
                value = json.loads(data)
                if (
                    not isinstance(value, dict)
                    or value.get("error")
                    or value.get("type") == "error"
                ):
                    self.meter.tail_warning = upstream_failure(value).code
                else:
                    self.meter.usage(value.get("usage"))
            except (ValueError, RecursionError):
                self.meter.tail_warning = "INVALID_TRAILER"
            return
        if data == "[DONE]":
            raise GenerationError("生成流未给出停止原因。", code="INCOMPLETE_STREAM")
        value = json.loads(data)
        if (
            not isinstance(value, dict)
            or value.get("error")
            or value.get("type") == "error"
        ):
            raise upstream_failure(value)
        if self.endpoint == "openai":
            yield from self._openai(value)
        elif self.endpoint == "responses":
            yield from self._responses(value)
        else:
            yield from self._anthropic(value)

    def _text(self, value):
        if not isinstance(value, str):
            raise ValueError("Invalid text delta")
        if value:
            raw = value.encode("utf-8")
            if self.text_digest is not None:
                self.text_digest.update(raw)
                self.text_length += len(value)
            # A gateway may open the assistant message with a newline before
            # silent reasoning. Keep source fidelity without starting the
            # shorter post-output timer or counting blank pings as progress.
            if value.strip():
                self.meter.progress(text=True)
                self.has_text = True
                self.thinking = False
            yield {"type": "text", "text": value}

    def _thinking(self):
        self.meter.progress()
        if not self.thinking:
            self.thinking = True
            yield {"type": "status", "stage": "thinking"}

    def _openai(self, value):
        self.meter.usage(value.get("usage"))
        choices = value.get("choices")
        if not isinstance(choices, list) or len(choices) > 1:
            raise ValueError("Invalid choices")
        if not choices:
            return
        choice = choices[0]
        if (
            not isinstance(choice, dict)
            or type(choice.get("index")) is not int
            or choice["index"] != 0
        ):
            raise ValueError("Invalid index")
        delta = choice.get("delta")
        if not isinstance(delta, dict):
            raise ValueError("Invalid delta")
        if delta.get("refusal"):
            self.refused = True
        if delta.get("reasoning_content") or delta.get("reasoning"):
            yield from self._thinking()
        if delta.get("content") is not None:
            yield from self._text(delta["content"])
        if choice.get("finish_reason") is not None:
            self.reason = (
                "refusal"
                if self.refused
                else reason_for(choice["finish_reason"], self.endpoint)
            )

    def _responses(self, value):
        kind = value.get("type")
        if kind in ("response.failed", "response.cancelled"):
            raise upstream_failure(value.get("response"))
        if kind in ("response.refusal.delta", "response.refusal.done"):
            self.refused = True
        elif kind == "response.output_text.delta":
            yield from self._text(value.get("delta"))
        elif kind in ("response.output_item.added", "response.output_item.done"):
            item = value.get("item")
            if isinstance(item, dict) and item.get("type") == "reasoning":
                # Some routes only emit encrypted reasoning items, no text.
                # The lifecycle event is enough; do not keep item contents.
                yield from self._thinking()
        elif kind in (
            "response.reasoning_summary_text.delta",
            "response.reasoning_text.delta",
            "response.reasoning_summary_part.added",
            "response.reasoning_summary_part.done",
            "response.reasoning_summary_text.done",
            "response.reasoning_text.done",
        ):
            yield from self._thinking()
        elif kind in ("response.completed", "response.incomplete"):
            response = value.get("response")
            if not isinstance(response, dict):
                raise ValueError("Missing response")
            status = kind.split(".")[-1]
            if response.get("status", status) != status:
                raise ValueError("Contradictory response")
            text, self.reason = generated_text(
                dict(response, status=status), self.endpoint
            )
            if self.refused:
                self.reason = "refusal"
            self.meter.usage(response.get("usage"))
            if text:
                # A few compatible gateways only stream a prefix. As in chat,
                # append the missing suffix once, never a second full drawing.
                # Compare a digest instead of retaining an unbounded transcript.
                prefix = text[: self.text_length]
                if (
                    hashlib.sha256(prefix.encode()).digest()
                    == self.text_digest.digest()
                ):
                    yield from self._text(text[self.text_length :])
                elif not self.has_text:
                    yield from self._text(text)
                else:
                    raise GenerationError(
                        "流式正文和最终回复不一致，已保留收到的源码。",
                        code="RESPONSE_MISMATCH",
                    )
            self.done = True

    def _anthropic(self, value):
        kind = value.get("type")
        if kind == "ping":
            return  # Only the bounded reader emits browser heartbeats.
        if kind == "message_start":
            message = value.get("message")
            if (
                self.started
                or not isinstance(message, dict)
                or message.get("role") != "assistant"
            ):
                raise ValueError("Invalid message start")
            self.meter.usage(message.get("usage"), initial=True)
            self.started = True
            return
        if not self.started:
            raise ValueError("Missing message start")
        if kind == "content_block_start":
            block, index = value.get("content_block"), value.get("index")
            if (
                self.active is not None
                or type(index) is not int
                or index != self.blocks
                or not isinstance(block, dict)
            ):
                raise ValueError("Invalid content block")
            self.active = block.get("type")
            if not isinstance(self.active, str):
                raise ValueError("Missing block type")
            self.blocks += 1
            if self.active == "text":
                yield from self._text(block.get("text", ""))
            elif self.active in {"thinking", "redacted_thinking"}:
                yield from self._thinking()
        elif kind in {"content_block_delta", "content_block_stop"}:
            if (
                self.active is None
                or type(value.get("index")) is not int
                or value.get("index") != self.blocks - 1
            ):
                raise ValueError("Invalid block index")
            if kind == "content_block_stop":
                self.active = None
                return
            delta = value.get("delta")
            if not isinstance(delta, dict):
                raise ValueError("Invalid block delta")
            if delta.get("type") == "text_delta":
                if self.active != "text":
                    raise ValueError("Text outside text block")
                yield from self._text(delta.get("text"))
            elif delta.get("type") == "thinking_delta":
                if self.active != "thinking":
                    raise ValueError("Thinking outside thinking block")
                yield from self._thinking()
        elif kind == "message_delta":
            self.meter.usage(value.get("usage"))
            delta = value.get("delta")
            if not isinstance(delta, dict):
                raise ValueError("Invalid message delta")
            reason = delta.get("stop_reason")
            if reason is not None:
                if self.reason is not None:
                    raise ValueError("Duplicate stop reason")
                self.reason = reason_for(reason, self.endpoint)
        elif kind == "message_stop":
            if self.active is not None or self.reason is None:
                raise ValueError("Incomplete message")
            self.done = True
