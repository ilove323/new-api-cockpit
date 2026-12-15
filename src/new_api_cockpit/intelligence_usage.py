"""Request-local counters. A charge must come from one matching New API consumption log."""

from dataclasses import dataclass, field
import json
import time

import psycopg

from . import currency_display, quota
from .intelligence_policy import KEY_NAME, LEVELS
from .platform.model_http import safe_request_id, token_usage


def count(value):
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def _reasoning_count(data):
    """One cumulative breakdown, never an extra charge or a text estimate."""
    if isinstance(data, dict):
        for details in (
            data.get("output_tokens_details"),
            data.get("completion_tokens_details"),
            data,
        ):
            if isinstance(details, dict):
                for name in ("thinking_tokens", "reasoning_tokens"):
                    value = count(details.get(name))
                    if value is not None:
                        return value
    return None


def _details(raw):
    if isinstance(raw, str) and len(raw) <= 65536:
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            return {}
    return raw if isinstance(raw, dict) else {}


def _receipt(conn, request_id, owner, token_id, model):
    # An upstream id, HTTP status, model+time or an estimated price is not
    # evidence of what this user's specific request was charged.
    rows = conn.execute(
        """SELECT quota,prompt_tokens,completion_tokens,channel_id,
                  CASE WHEN octet_length(other::text)<=65536 THEN other END AS other
             FROM logs
            WHERE request_id=%s AND user_id=%s AND token_id=%s AND token_name=%s
              AND model_name=%s AND type=2 LIMIT 2""",
        (request_id, owner, token_id, KEY_NAME, model),
    ).fetchall()
    if len(rows) > 1:
        raise ValueError("ambiguous receipt")
    return rows[0] if rows else None


@dataclass
class Meter:
    started: float = field(default_factory=time.monotonic)
    token_id: int | None = None
    request_id: str | None = None
    http_status: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    progress_at: float | None = None
    first_event_ms: int | None = None
    first_text_ms: int | None = None
    last_text_ms: int | None = None
    finished_ms: int | None = None
    wire_bytes: int = 0
    tail_warning: str | None = None
    usage_source: str | None = None

    def headers(self, response, key):
        self.http_status = response.status
        values = response.headers.get_all("X-Oneapi-Request-Id", [])
        if len(values) == 1:
            base = key.removeprefix("sk-").split("-")[0]
            self.request_id = safe_request_id(values[0], (key, base))

    def elapsed(self):
        return max(0, round(1000 * (time.monotonic() - self.started)))

    def progress(self, text=False):
        self.progress_at = time.monotonic()
        now = self.elapsed()
        if self.first_event_ms is None:
            self.first_event_ms = now
        if text:
            if self.first_text_ms is None:
                self.first_text_ms = now
            self.last_text_ms = now

    def usage(self, data, *, initial=False):
        if not isinstance(data, dict):
            return
        inp = count(data.get("prompt_tokens", data.get("input_tokens")))
        out = count(data.get("completion_tokens", data.get("output_tokens")))
        if inp is not None:
            # Claude's cache hits and writes aren't included in input_tokens.
            self.input_tokens = inp + sum(
                count(data.get(k)) or 0
                for k in ("cache_creation_input_tokens", "cache_read_input_tokens")
            )
        # message_start may contain an initial placeholder (often 1). It
        # is not the total, even if the connection closes immediately.
        if initial:
            out = None
        if out is not None:
            self.output_tokens = out
        # Messages reports thinking_tokens on the final message_delta. Ignore
        # placeholders in message_start and keep a real zero distinct from null.
        if not initial:
            reasoning = _reasoning_count(data)
            if reasoning is not None:
                self.reasoning_tokens = reasoning
        if inp is not None or out is not None:
            self.usage_source = "response"

    def _charge(self, identity, model):
        if not self.request_id or not self.token_id:
            return {"status": "unknown"}
        try:
            with quota.connect() as conn:
                conn.execute("SET LOCAL statement_timeout=1600")
                row = _receipt(
                    conn, self.request_id, identity["id"], self.token_id, model
                )
                if row is None and self.http_status == 200:
                    # A usage line may be committed just after the last frame.
                    time.sleep(0.25)
                    row = _receipt(
                        conn, self.request_id, identity["id"], self.token_id, model
                    )
                if row is None:
                    return {
                        "status": "pending" if self.http_status == 200 else "unknown"
                    }
                logged = token_usage(row["prompt_tokens"], row["completion_tokens"])
                if logged:
                    self.input_tokens = logged["prompt_tokens"]
                    self.output_tokens = logged["completion_tokens"]
                    self.usage_source = "log"
                site, settings = currency_display.read_site(conn)
                other = _details(row["other"])
                if self.reasoning_tokens is None:
                    self.reasoning_tokens = _reasoning_count(other.get("usage"))
                if self.reasoning_tokens is None:
                    self.reasoning_tokens = _reasoning_count(other)
                stream = other.get("stream_status")
                effort = other.get("reasoning_effort")
                result = {
                    "status": "confirmed",
                    "amount_usd": str(site.from_quota(row["quota"], "USD")),
                    "currency_display": settings,
                    "reported_effort": effort if effort in LEVELS else None,
                    "stream_error": isinstance(stream, dict)
                    and stream.get("status") == "error",
                }
                if identity.get("role", 0) >= 10:
                    result["channel_id"] = row.get("channel_id")
                return result
        except (psycopg.Error, ValueError, ArithmeticError):
            # Missing columns/invalid quote must never discard a paid drawing.
            return {"status": "unknown"}

    def details(self, identity, model, elapsed):
        cost = self._charge(identity, model)
        reasoning = self.reasoning_tokens
        if (
            self.output_tokens is not None
            and reasoning is not None
            and reasoning > self.output_tokens
        ):
            reasoning = None
        duration = self.finished_ms if self.finished_ms is not None else elapsed
        speed = None
        if self.output_tokens is not None and duration > 0:
            speed = round(self.output_tokens * 1000 / duration, 2)
        return dict(
            request_id=self.request_id,
            usage=dict(
                input_tokens=self.input_tokens,
                output_tokens=self.output_tokens,
                reasoning_tokens=reasoning,
                source=self.usage_source,
            ),
            cost=cost,
            first_event_ms=self.first_event_ms,
            first_text_ms=self.first_text_ms,
            last_text_ms=self.last_text_ms,
            generation_ms=duration,
            tokens_per_second=speed,
            wire_bytes=self.wire_bytes,
            tail_warning=self.tail_warning
            or ("GATEWAY_STREAM_ERROR" if cost.get("stream_error") else None),
        )
