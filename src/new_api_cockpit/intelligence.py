"""Request-scoped HTML animation challenge using the current user's test KEY.

Only KEY creation/configuration uses the existing management audit. Results and
HTML are never persisted or handed to a detached background job.
"""

from contextlib import closing, contextmanager
from functools import cache
from html.parser import HTMLParser
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from importlib.resources import files
import json
import logging
import os
import re
import time
import traceback
from urllib.parse import urlsplit
from xml.etree import ElementTree

from . import balance, quota, user_management as management, user_pat
from .locks import INTELLIGENCE_NAMESPACE, INTELLIGENCE_SLOT_NAMESPACE
from . import intelligence_policy as policy
from .intelligence_policy import (
    PROMPT as PROMPT,
    KEY_NAME,
    GenerationTimeout,
    GenerationError,
    IntelligenceError,
    Unavailable,
    generation_request,
)
from .intelligence_stream import (
    NORMAL,
    WARNINGS,
    DrawingStream,
    generated_text,
    upstream_failure,
)
from .intelligence_usage import Meter
from .intelligence_transport import (
    Clock,
    MAX_STREAM_BYTES,
    events_with_heartbeat,
    read_stream,
    too_large,
)

MAX_HTML_BYTES = 512 * 1024
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
GENERATION_TIMEOUT = policy.DEEP_SECONDS
TEXT_ENDPOINTS = set(policy.CATALOG)
PREVIEW_CSP = (
    "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
    "style-src 'unsafe-inline'; img-src data: blob:; connect-src 'none'; "
    "object-src 'none'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'self'"
)


def _invalid_constant(_value):
    raise ValueError("Non-finite JSON")


@contextmanager
def _response(
    path,
    credential,
    user_id,
    *,
    body=None,
    generation=False,
    headers=None,
    clock=None,
    prepare_by=None,
):
    """One fixed internal origin. Never follow redirects or retry submissions."""
    base = urlsplit(os.environ.get("NEW_API_INTERNAL_URL", "http://new-api:3000"))
    if (
        base.scheme not in {"http", "https"}
        or not base.hostname
        or base.username is not None
        or base.query
        or base.fragment
        or not path.startswith("/")
        or path.startswith("//")
    ):
        raise Unavailable("New API 内部地址配置无效。")
    if (
        not isinstance(credential, str)
        or not credential
        or any(
            char.isspace() or ord(char) < 32 or ord(char) == 127 for char in credential
        )
    ):
        raise Unavailable("New API 调用凭据不可用。")
    timeout = GENERATION_TIMEOUT if generation else 10
    deadline = time.monotonic() + timeout
    if prepare_by is not None:
        deadline = min(prepare_by, deadline)
        timeout = deadline - time.monotonic()
        if timeout <= 0:
            raise Unavailable("准备模型超时，尚未发起生成。", code="PREPARE_TIMEOUT")
    error = GenerationError if generation else Unavailable
    connection = None
    connecting = False
    try:
        connection_type = HTTPSConnection if base.scheme == "https" else HTTPConnection
        connection = connection_type(base.hostname, base.port, timeout=timeout)
        if clock:
            connecting = True
            clock.connect(connection, base.scheme == "https")
            connecting = False
            clock.remaining()  # A stop during connect cannot start a paid request.
        connection.request(
            "POST" if body is not None else "GET",
            base.path.rstrip("/") + path,
            body=json.dumps(body, ensure_ascii=False).encode()
            if body is not None
            else None,
            headers={
                "Authorization": "Bearer " + credential,
                "New-Api-User": str(user_id),
                "Content-Type": "application/json",
                "Accept": "application/json",
                **(headers or {}),
            },
        )
        sock = connection.sock
        if not clock:
            sock.settimeout(max(0.01, deadline - time.monotonic()))
        with clock.response(sock) if clock else connection.getresponse() as response:
            if clock:
                clock.meter.headers(response, credential)
            if response.status != 200:
                detail = {}
                # Limit both diagnostic bytes and the time spent on an error body.
                try:
                    if clock:
                        clock.deadline = min(clock.deadline, time.monotonic() + 2)
                    else:
                        sock.settimeout(min(2, timeout))
                    detail = json.loads(response.read(16384))
                except (
                    HTTPException,
                    ValueError,
                    TypeError,
                    RecursionError,
                    OSError,
                    GenerationTimeout,
                ):
                    pass
                failure = upstream_failure(detail, response.status)
                if not generation:
                    raise Unavailable(
                        "New API 查询失败：" + str(failure),
                        code=failure.code,
                        status=429 if failure.status == 429 else 503,
                        upstream_status=response.status,
                    )
                raise failure
            stream = (
                clock and response.headers.get_content_type() == "text/event-stream"
            )
            limit = MAX_STREAM_BYTES if stream else MAX_RESPONSE_BYTES

            def chunks():
                size = 0
                expected_size = response.length
                while not response.isclosed():
                    if clock:
                        clock.remaining()
                    else:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError()
                        sock.settimeout(remaining)
                    chunk = response.read1(min(65536, limit + 1 - size))
                    if clock:
                        clock.remaining()
                    elif time.monotonic() >= deadline:
                        raise TimeoutError()
                    if not chunk:
                        break
                    size += len(chunk)
                    if clock:
                        clock.meter.wire_bytes = size
                    if size > limit:
                        if stream:
                            raise too_large()
                        raise error(
                            "New API 响应过大，未自动重试。", code="RESPONSE_LIMIT"
                        )
                    yield chunk
                if expected_size is not None and size != expected_size:
                    raise error("New API 响应不完整，未自动重试。")

            yield response, chunks()
    except TimeoutError:
        if connecting:
            raise Unavailable(
                "连接 New API 超时，尚未发起生成。", code="CONNECT_TIMEOUT", status=504
            ) from None
        raise (
            GenerationTimeout("模型生成超时，可能已产生费用；未自动重试。")
            if generation
            else Unavailable("New API 查询超时，请稍后重新选择模型。")
        ) from None
    except (OSError, HTTPException, ValueError, RecursionError, TypeError) as exc:
        if connecting:
            raise Unavailable(
                "无法连接 New API，尚未发起生成。", code="CONNECT_FAILED"
            ) from None
        if generation:
            origin = traceback.extract_tb(exc.__traceback__)[-1]
            logging.getLogger(__name__).warning(
                "Intelligence upstream failure: type=%s errno=%s location=%s:%s:%s",
                type(exc).__name__,
                getattr(exc, "errno", None),
                os.path.basename(origin.filename),
                origin.name,
                origin.lineno,
            )
        raise error(
            "New API 连接或响应异常，未自动重试。",
            code="INVALID_RESPONSE"
            if isinstance(exc, (ValueError, TypeError, RecursionError))
            else "STREAM_INTERRUPTED",
        ) from None
    finally:
        if connection is not None:
            connection.close()


def _json_result(chunks, error):
    result = json.loads(b"".join(chunks), parse_constant=_invalid_constant)
    if (
        not isinstance(result, dict)
        or result.get("error")
        or result.get("success") is False
    ):
        if error is GenerationError:
            raise upstream_failure(result)
        raise error("New API 拒绝请求，请检查模型、分组和账户余额；未自动重试。")
    return result


def upstream(
    path,
    credential,
    user_id,
    *,
    body=None,
    generation=False,
    headers=None,
    prepare_by=None,
):
    with _response(
        path,
        credential,
        user_id,
        body=body,
        generation=generation,
        headers=headers,
        prepare_by=prepare_by,
    ) as (_, chunks):
        return _json_result(chunks, GenerationError if generation else Unavailable)


def stream_upstream(
    path, credential, user_id, *, body, endpoint, headers, meter=None, seconds=None
):
    """SSE and JSON fallbacks share one paid call, never a retry."""
    meter = meter or Meter()
    clock = Clock(meter, seconds or GENERATION_TIMEOUT)

    def receive():
        with _response(
            path,
            credential,
            user_id,
            body=body,
            generation=True,
            clock=clock,
            headers={
                **headers,
                "Accept": "text/event-stream",
                "Accept-Encoding": "identity",
            },
        ) as (response, chunks):
            typ = response.headers.get_content_type()
            if typ == "text/event-stream":
                yield from read_stream(chunks, DrawingStream(endpoint, meter), clock)
            elif typ == "application/json" or typ.endswith("+json"):
                result = _json_result(chunks, GenerationError)
                meter.usage(result.get("usage"))
                text, reason = generated_text(result, endpoint)
                if text:
                    if text.strip():
                        meter.progress(text=True)
                    yield {"type": "text", "text": text}
                clock.terminal()
                yield {"type": "finish", "reason": reason}
            else:
                raise GenerationError(
                    "New API 返回的生成响应格式无效。", code="INVALID_RESPONSE"
                )

    yield from events_with_heartbeat(receive(), clock)


def model_catalog(credential, user_id, *, selected=None, prepare_by=None):
    """Use the authenticated catalog, independent of public pricing navigation."""
    entries = []
    for page in range(1, 21):
        result = upstream(
            f"/api/models/?include_channel_models=true&page={page}&page_size=100",
            credential,
            user_id,
            prepare_by=prepare_by,
        )
        data = result.get("data")
        if (
            result.get("success") is not True
            or not isinstance(data, dict)
            or not isinstance(data.get("items"), list)
            or len(data["items"]) > 100
            or type(data.get("total")) is not int
            or not 0 <= data["total"] <= 2000
            or data.get("page") != page
        ):
            raise Unavailable("New API 管理员模型目录响应无效。")
        # A test only needs its own exact entry, not all following pages.
        # Pattern entries can overlap, so keep paginating until an exact match.
        if selected:
            for row in data["items"]:
                if (
                    isinstance(row, dict)
                    and row.get("name_rule") not in (1, 2, 3)
                    and row.get("model_name") == selected
                ):
                    return [row]
        entries.extend(data["items"])
        if len(entries) >= data["total"]:
            return entries
        if not data["items"]:
            break
    raise Unavailable("New API 模型目录过大或分页不完整，没有返回部分模型。")


def _operator(identity):
    operator = (
        management.actor(identity["username"])
        if identity["role"] >= 10
        else management.self_actor(identity)
    )
    if operator["id"] != identity["id"]:
        raise management.Forbidden("当前用户身份已变化，请重新登录。")
    return operator


def user_model_catalog(credential, user_id):
    """UserAuth endpoint includes models from the owner's usable groups."""
    result = upstream("/api/user/models", credential, user_id)
    names = result.get("data")
    if (
        result.get("success") is not True
        or not isinstance(names, list)
        or len(names) > 10000
        or any(not isinstance(name, str) for name in names)
    ):
        raise Unavailable("New API 本人模型列表响应无效。")
    # This endpoint supplies names, not endpoint metadata. Do not fabricate
    # declared protocols or borrow an administrator's catalog credential.
    return [{"model_name": name} for name in sorted(set(names))]


def model_options(identity, credential, *, selected=None, prepare_by=None):
    """Read-only discovery: opening this page must never provision a PAT/KEY."""
    operator = _operator(identity)
    settings = policy.overrides()
    is_admin = operator["role"] >= 10
    user = management.target(operator, operator["id"], enabled=True)
    allowed = set(management.selectable_groups(operator, user))
    with quota.connect() as conn:
        live = {}
        for channel in conn.execute(
            'SELECT id,type,models,"group" FROM channels WHERE status=1 '
            "ORDER BY COALESCE(priority,0) DESC,id"
        ):
            groups = {v.strip() for v in (channel["group"] or "").split(",")} & allowed
            for model in (channel["models"] or "").split(","):
                model = model.strip()
                if selected and model != selected:
                    continue
                if model and len(model) <= 256 and not any(ord(c) < 32 for c in model):
                    routes = live.setdefault(model, {})
                    for group in groups:
                        # Stable protocol reference; only admins pin it at inference.
                        routes.setdefault(group, channel)
    rows = {}
    catalog = (
        model_catalog(
            credential, operator["id"], selected=selected, prepare_by=prepare_by
        )
        if is_admin
        else user_model_catalog(credential, operator["id"])
    )
    for entry in catalog:
        if not isinstance(entry, dict):
            continue
        names = (
            entry.get("matched_models")
            if entry.get("name_rule") in (1, 2, 3)
            else [entry.get("model_name")]
        )
        types = entry.get("supported_endpoints")
        if not isinstance(names, list):
            continue
        if is_admin and (
            not isinstance(types, list)
            or not any(isinstance(v, str) and v in TEXT_ENDPOINTS for v in types)
        ):
            continue
        for name in names:
            if not isinstance(name, str) or (
                name not in settings and policy.NON_TEXT.match(name)
            ):
                continue
            if name in rows and entry.get("name_rule") in (1, 2, 3):
                continue  # A wildcard must never replace an exact protocol match.
            routes = live.get(name, {})
            if routes:
                ordered = sorted(
                    routes, key=lambda value: (value != user["group"], value)
                )
                channel = routes[ordered[0]]
                endpoint, protocols = policy.capabilities(
                    name, channel["type"], types or (), settings
                )
                rows[name] = dict(
                    model=name,
                    group=ordered[0],
                    available_groups=ordered,
                    channel_id=channel["id"] if is_admin else None,
                    channel_type=channel["type"] if is_admin else None,
                    endpoint=endpoint,
                    protocols=protocols,
                )
    return {
        "rows": [rows[name] for name in sorted(rows)],
        "key_name": KEY_NAME,
        "prompt": PROMPT,
        "limits": dict(
            standard=policy.STANDARD_SECONDS,
            deep=policy.DEEP_SECONDS,
            margin=policy.CLIENT_MARGIN,
        ),
    }


@contextmanager
def exclusive_test(user_id):
    """Session lock spans inference across Gunicorn processes, without a new table."""
    management._audit_ready()
    with balance.connect() as conn:
        conn.autocommit = True
        lock = (INTELLIGENCE_NAMESPACE, str(user_id))
        if not conn.execute(
            "SELECT pg_try_advisory_lock(%s,hashtext(%s)) AS acquired", lock
        ).fetchone()["acquired"]:
            raise management.Conflict("当前用户已有测试正在执行，请等它结束后再测试。")
        # The connection is dedicated and closed on every exit. Session locks,
        # including the slot, are released even after client cancellation.
        for slot in range(2):
            if conn.execute(
                "SELECT pg_try_advisory_lock(%s,%s) AS acquired",
                (INTELLIGENCE_SLOT_NAMESPACE, slot),
            ).fetchone()["acquired"]:
                yield
                return
        raise Unavailable(
            "当前有两轮测试正在进行，请稍后再试。", code="TEST_BUSY", status=429
        )


def _find_token(user_id):
    with quota.connect() as conn:
        rows = conn.execute(
            "SELECT id FROM tokens WHERE user_id=%s AND name=%s AND deleted_at IS NULL ORDER BY id LIMIT 2",
            (user_id, KEY_NAME),
        ).fetchall()
    if len(rows) > 1:
        raise management.Conflict(
            "存在多个同名测试 KEY，请在 New API 令牌页面保留一个后再测试。"
        )
    return rows[0]["id"] if rows else None


def _usable_token(token):
    if (
        not isinstance(token, dict)
        or type(token.get("status")) is not int
        or token["status"] != 1
    ):
        raise management.Conflict(
            "测试 KEY 已禁用，请在 New API 令牌页面启用后再测试。"
        )
    expiry = token.get("expired_time")
    if type(expiry) is not int or (expiry != -1 and expiry <= time.time()):
        raise management.Conflict(
            "测试 KEY 已过期，请在 New API 令牌页面调整后再测试。"
        )
    if type(token.get("unlimited_quota")) is not bool or (
        not token["unlimited_quota"]
        and (type(token.get("remain_quota")) is not int or token["remain_quota"] <= 0)
    ):
        raise management.Conflict(
            "测试 KEY 额度不足，请在 New API 令牌页面调整后再测试。"
        )


def test_key(operator, choice, *, credential=None, pat_credential=None, meter=None):
    """Keep the dedicated KEY; preserve existing quota/expiry/status/IP settings."""
    token_id = _find_token(operator["id"])
    changes = dict(
        group=choice["group"],
        model_limits_enabled=True,
        model_limits=choice["model"],
        cross_group_retry=False,
        auto_groups=[],
    )

    def write(object_id, body):
        if operator["role"] >= 10:
            return management.single_action(
                operator["username"],
                "token",
                object_id,
                body,
                **(
                    {"pat_credential": pat_credential}
                    if pat_credential is not None
                    else {}
                ),
            )
        return management.self_token_action(operator, object_id, body, credential)

    def read(path, scope, **kwargs):
        if operator["role"] < 10:
            if not credential:
                raise management.Forbidden("缺少当前用户登录会话。")
            kwargs["credential"] = credential
        elif pat_credential is not None:
            kwargs["pat_credential"] = pat_credential
        return management.call_api(
            operator, operator["id"], path, required_scope=scope, **kwargs
        )

    def owned(token):
        if (
            not isinstance(token, dict)
            or type(token.get("id")) is not int
            or type(token.get("user_id")) is not int
            or token.get("id") != token_id
            or token.get("user_id") != operator["id"]
        ):
            raise management.Forbidden("测试 KEY 不属于当前用户。")
        _usable_token(token)
        if token.get("name") != KEY_NAME:
            raise management.Conflict(
                "测试 KEY 已被重命名，请重新核对；尚未发起模型请求。"
            )
        return token

    def configured(token):
        return (
            token.get("model_limits_enabled") is True
            and token.get("cross_group_retry") is False
            and token.get("model_limits") == choice["model"]
            and token.get("group") == choice["group"]
            and token.get("auto_groups") in (None, [])
        )

    created = token_id is None
    if created:
        write(
            operator["id"],
            {
                "action": "create",
                "changes": {
                    **changes,
                    "name": KEY_NAME,
                    "expired_time": -1,
                    "unlimited_quota": True,
                },
            },
        )
        token_id = _find_token(operator["id"])
        if token_id is None:
            raise management.Uncertain(
                "测试 KEY 创建结果无法确认，请在 New API 令牌页面核对；未自动重试。"
            )
    token = owned(read(f"/api/token/{token_id}", "api_key:read"))
    # The first read is also the creation readback. An unchanged KEY has
    # no intervening write to verify; editing still requires a fresh read.
    if not created and not configured(token):
        write(token_id, {"action": "edit", "changes": changes})
        token = owned(read(f"/api/token/{token_id}", "api_key:read"))
    if not configured(token):
        raise management.Conflict("测试 KEY 配置已变化，请重新核对；尚未发起模型请求。")
    data = read(f"/api/token/{token_id}/key", "api_key:reveal", method="POST", body={})
    key = data.get("key") if isinstance(data, dict) else None
    # Official /key returns the stored key without sk-. Accept either form,
    # but never a masked key or a caller-supplied channel suffix.
    raw = key.removeprefix("sk-") if isinstance(key, str) else ""
    if not re.fullmatch(r"[A-Za-z0-9]{1,128}", raw):
        raise Unavailable("测试 KEY 响应无效。")
    if meter is not None:
        meter.token_id = token_id
    return "sk-" + raw


_ROOT = re.compile(
    r"(?<!`)(?:<!doctype\s+html(?=[\s>])|<html(?=[\s>])|<svg(?=[\s/>]))", re.I
)
_FENCE = re.compile(r"\r?\n[ \t]{0,3}(?:`{3,}|~{3,})[ \t]*(?=\r?$)", re.M)
_PENDING_FENCE = re.compile(r"(?:\r|\r?\n[ \t]{0,3}[`~]{0,2})\Z")


class DocumentCheck(HTMLParser):
    def __init__(self):
        super().__init__()
        self.html = self.closed = self.svg = self.invalid = False
        self.depth = 0
        self.in_script = False
        self.end = None

    def handle_starttag(self, tag, attrs):
        if self.end:
            return
        if tag == "script":
            self.in_script = True
        if tag == "html":
            self.invalid |= self.html or self.closed
            self.html = True
        if tag == "svg":
            self.invalid |= self.closed
            self.svg = True
            self.depth += 1

    def handle_endtag(self, tag):
        if self.end:
            return
        if tag == "script":
            self.in_script = False
        if tag == "html":
            self.invalid |= not self.html or self.closed or bool(self.depth)
            self.closed = True
        if tag == "svg":
            self.depth -= 1
            self.invalid |= self.depth < 0
        if tag == "html" or (tag == "svg" and not self.html and self.depth == 0):
            # getpos points at the actual closing tag, not a literal "</html>"
            # inside a script, style or comment. Keep original whitespace/case.
            self.end = self.getpos()

    def handle_data(self, data):
        # Some models create the SVG root at runtime. This is only a preview
        # eligibility check, never a reason to relax the isolated frame's CSP.
        if self.in_script and self.html and not self.closed:
            self.svg |= bool(
                re.search(
                    r"""createElementNS\s*\(\s*(?:['"]http://www\.w3\.org/2000/svg['"]|[\w$.]+)\s*,\s*['"]svg['"]""",
                    data,
                )
            )


def _document(text):
    """Separate source from commentary even when the drawing cannot run."""
    start = _ROOT.search(text)
    check = DocumentCheck()
    if not start:
        return "", check
    before, body = text[: start.start()], text[start.start() :]
    try:
        check.feed(body)
        check.close()
    except (ValueError, AssertionError):
        check.invalid = True
    if check.end is None:
        # Preserve an interrupted document, never promote its inner SVG.
        return _FENCE.split(body, 1)[0], check
    line, column = check.end
    offset = len(body) - len(body.split("\n", line - 1)[-1]) + column
    # A self-closing SVG can have a quoted ">" in its opening tag.
    end = (
        len(check.get_starttag_text())
        if offset == 0 and not check.html
        else body.find(">", offset) + 1
    )
    source, after = body[:end], body[end:]
    if check.html:
        check.invalid |= bool(_ROOT.search(after))
    else:
        # Keep the standalone XML path strict: no DTD, extra roots or scripts
        # outside the SVG. A fenced SVG must still be a single closed block.
        check.invalid |= (
            "<" in re.sub(r"<\?xml\s[^>]*\?>\s*$", "", before, flags=re.I)
            or "<" in after
            or ("```" in before and "```" not in after)
        )
    return source, check


def _preview_drawing(html, check):
    if not html:
        raise IntelligenceError("模型没有返回可预览的 HTML 动画或 SVG。")
    if (
        check.html
        and check.closed
        and check.svg
        and not check.invalid
        and check.depth == 0
        and re.match(r"(?:<!doctype\s+html[^>]*>\s*)?<html[\s>]", html, re.I)
        and re.search(r"</html\s*>$", html, re.I)
    ):
        return html, None
    if (
        not check.html
        and not check.invalid
        and not re.search(r"<!\s*(?:DOCTYPE|ENTITY)", html, re.I)
    ):
        try:
            root = ElementTree.fromstring(html)
            if root.tag in {"svg", "{http://www.w3.org/2000/svg}svg"}:
                document = (
                    '<!doctype html><html><head><meta charset="utf-8">'
                    "<style>body{margin:0;min-height:100vh;display:grid;place-items:center}"
                    "svg{max-width:100%;max-height:100vh}</style></head><body>"
                    + html
                    + "</body></html>"
                )
                if root.tag == "svg" and len(document.encode()) > MAX_HTML_BYTES:
                    raise IntelligenceError("生成内容超过预览大小限制。")
                return document, html if root.tag != "svg" else None
        except ElementTree.ParseError:
            pass
    raise IntelligenceError("未找到完整的 HTML 动画文档或 SVG，请查看源码。")


def extract_drawing(text):
    if not isinstance(text, str) or not text.strip():
        raise IntelligenceError("模型没有返回可预览的 HTML 动画或 SVG。")
    if len(text.encode()) > MAX_HTML_BYTES:
        raise IntelligenceError("生成内容超过预览大小限制。")
    return _preview_drawing(*_document(text))


def _response_suffix(prefix, snapshot):
    """Accept a completed Responses message once, never stitch unrelated SVGs.

    Some relays send a whitespace delta before the first reasoning item and
    omit it from the terminal snapshot. Preserve the original streamed text.
    """
    if snapshot.startswith(prefix):
        return snapshot[len(prefix) :]
    visible, final = prefix.lstrip(), snapshot.lstrip()
    if final.startswith(visible):
        return final[len(visible) :]
    if final.rstrip() == visible.rstrip():
        return ""
    # Commentary, code fences or the line ending convention can differ.
    # Both versions must independently contain the very same drawing.
    try:
        a, _ = extract_drawing(prefix)
        b, _ = extract_drawing(snapshot)
        if a.replace("\r\n", "\n") == b.replace("\r\n", "\n"):
            return ""
    except IntelligenceError:
        pass
    return None


class _SourceDeltas:
    """Send code as it arrives. Defer ambiguous endings to the document parser."""

    def __init__(self):
        self.sent = 0
        self.tail = ""
        self.overlap = 0
        self.stop = None
        self.paused = False

    def feed(self, chunk):
        if self.paused:
            return ""
        text = self.tail + chunk
        if self.stop is None:
            start = _ROOT.search(text)
            if not start:
                # Keep enough overlap for a split doctype or root tag.
                self.tail = text[-32:]
                return ""
            text = text[start.start() :]
            closing = r"</svg\s*>|/>" if start[0].lower() == "<svg" else r"</html\s*>"
            self.stop = re.compile(f"({closing})|" + _FENCE.pattern, re.I | re.M)
        # A closing tag can be a literal inside a string or a nested SVG.
        # Send the exact remainder once, after parsing, not the afterword.
        stop = self.stop.search(text)
        if stop:
            self.paused = True
            end = stop.end() if stop[1] else stop.start()
        elif pending := _PENDING_FENCE.search(text):
            # A line break and one or two backticks may be a split fence.
            end = pending.start()
        else:
            end = len(text)
        delta = text[self.overlap : end]
        self.overlap = min(8, end)
        self.tail = text[end - self.overlap :]
        self.sent += len(delta)
        return delta


def _artifact(text, reason, oversized):
    source, check = _document(text)
    html = svg = None
    warning = ""
    if oversized:
        warning = "生成内容过大，只显示部分源码，不预览。"
    elif reason not in NORMAL:
        reason = reason if reason in WARNINGS else "unknown"
        warning = WARNINGS[reason] + "。"
        # A truncated reply is never a passed test. A *complete* independent
        # SVG inside it may still be inspected as a passive image, not HTML.
        if reason in {"length", "max_tokens", "max_output_tokens"}:
            if not text.strip():
                warning = "已达到本次输出上限，尚未收到正文。"
            try:
                document, image = _preview_drawing(source, check)
                if image:
                    html, svg = document, image
                    warning += "仅预览其中的完整 SVG。"
            except IntelligenceError:
                pass
    else:
        try:
            html, svg = _preview_drawing(source, check)
        except IntelligenceError as exc:
            warning = str(exc)
    return source, dict(
        html=html,
        svg=svg,
        warning=warning,
        artifact_status=(
            "oversized"
            if oversized
            else "svg"
            if svg
            else "html"
            if html
            else "unavailable"
        ),
        stop_reason=reason,
        complete=bool(html) and reason in NORMAL and not oversized,
    )


def extract_html(text):
    return extract_drawing(text)[0]


@cache
def _preview_script():
    """Process-local packaged asset, never generated HTML or other user data."""
    return files(__package__).joinpath("static/intelligence-preview.js").read_text()


def preview_document(text):
    """Measure only inside the opaque sandbox; never expose its DOM to the parent."""
    return extract_html(text) + "\n<script>" + _preview_script() + "</script>"


def _check_time(deadline):
    if time.monotonic() >= deadline:
        raise Unavailable(
            "模型或测试 KEY 准备超时，尚未发起生成。", code="PREPARE_TIMEOUT"
        )


def run_events(identity, credential, body):
    model = policy.validate(body)
    prepare_by = time.monotonic() + policy.PREPARE_SECONDS
    with exclusive_test(identity["id"]):
        yield {"type": "status", "stage": "checking"}
        choices = model_options(
            identity, credential, selected=model, prepare_by=prepare_by
        )["rows"]
        choice = next((row for row in choices if row["model"] == model), None)
        if choice is None:
            raise IntelligenceError("该模型没有当前用户可用的启用渠道或文本生成接口。")
        selected = policy.select(choice, body)
        path, payload, headers = generation_request(choice, selected)
        operator = _operator(identity)
        is_admin = operator["role"] >= 10
        _check_time(prepare_by)
        yield {"type": "status", "stage": "key"}
        meter = Meter()
        pat = user_pat.for_request(identity, credential) if is_admin else None
        owner_auth = {"pat_credential": pat} if is_admin else {"credential": credential}
        key = test_key(operator, choice, meter=meter, **owner_auth)
        _check_time(prepare_by)
        available = upstream("/v1/models", key, operator["id"], prepare_by=prepare_by)
        if not isinstance(available.get("data"), list) or not any(
            isinstance(row, dict) and row.get("id") == model
            for row in available["data"]
        ):
            raise IntelligenceError(
                "测试 KEY 当前不能调用该模型，请核对计费配置和分组；尚未发起生成。"
            )
        channel_key = f"{key}-{choice['channel_id']}" if is_admin else key
        endpoint = selected["endpoint"]
        if endpoint == "anthropic":
            headers["x-api-key"] = channel_key
        _check_time(prepare_by)
        yield {"type": "status", "stage": "waiting", "settings": selected}
        _check_time(prepare_by)
        meter.started = time.monotonic()
        parts, size, oversized, stop_reason = [], 0, False, None
        deltas = _SourceDeltas()
        artifact = None
        conflicting_snapshot = False
        events = stream_upstream(
            path,
            channel_key,
            operator["id"],
            body=payload,
            headers=headers,
            endpoint=endpoint,
            meter=meter,
            seconds=selected["timeout_seconds"],
        )
        try:
            with closing(events):
                for event in events:
                    if event["type"] in ("text", "snapshot"):
                        if oversized:
                            continue
                        value = event["text"]
                        if event["type"] == "snapshot":
                            value = _response_suffix("".join(parts), value)
                            if value is None:
                                conflicting_snapshot = True
                                continue
                            if not value:
                                continue
                            meter.last_text_ms = meter.finished_ms or meter.elapsed()
                        encoded = value.encode()
                        room = MAX_HTML_BYTES - size
                        oversized = len(encoded) > room
                        text = encoded[:room].decode("utf-8", errors="ignore")
                        if text:
                            parts.append(text)
                            size += len(text.encode())
                            if delta := deltas.feed(text):
                                yield {"type": "text", "text": delta}
                    elif event["type"] in ("terminal", "finish"):
                        stop_reason = event["reason"]
                        if conflicting_snapshot:
                            if event["type"] == "finish":
                                raise GenerationError(
                                    "流式正文和最终回复不一致，已保留收到的源码。",
                                    code="RESPONSE_MISMATCH",
                                )
                            continue
                        if artifact is None:
                            source, artifact = _artifact(
                                "".join(parts), stop_reason, oversized
                            )
                            if delta := source[deltas.sent :]:
                                yield {"type": "text", "text": delta}
                            if event["type"] == "terminal" and artifact["html"]:
                                # Continue draining the HTTP/accounting tail.
                                yield {"type": "artifact_ready", **artifact}
                    else:
                        yield event
        except IntelligenceError as exc:
            elapsed = meter.elapsed()
            if exc.upstream_status is None:
                exc.upstream_status = meter.http_status
            exc.details = dict(
                settings=selected,
                elapsed_ms=elapsed,
                **meter.details(identity, model, elapsed),
            )
            raise
        elapsed = meter.elapsed()
        if artifact is None:
            source, artifact = _artifact("".join(parts), stop_reason, oversized)
        details = meter.details(identity, model, elapsed)
        if meter.tail_warning or details["cost"].get("stream_error"):
            artifact["warning"] += (
                "上游流收尾异常。"
                if details["cost"]["status"] == "confirmed"
                else "上游流收尾异常，费用尚未确认。"
            )
            artifact["complete"] = False
        result = dict(
            model=model,
            group=choice["group"],
            endpoint=endpoint,
            channel_id=choice["channel_id"] if is_admin else None,
            channel_type=choice["channel_type"] if is_admin else None,
            key_name=KEY_NAME,
            elapsed_ms=elapsed,
            settings=selected,
            source=source,
            **artifact,
            **details,
        )
    yield {"type": "result", "result": result}


def run(identity, credential, body):
    """JSON clients use exactly the same streaming model call, collected once."""
    with closing(run_events(identity, credential, body)) as events:
        for event in events:
            if event["type"] == "result":
                return event["result"]
