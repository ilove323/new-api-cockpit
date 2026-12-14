"""Model transport primitives. No business policy or credential storage."""

import base64
import errno
import socket
import io
import re
import select
import ssl
from urllib.parse import quote, unquote_plus


def contains_secret(value, secrets, *, identifiers=True):
    lowered = value.casefold()
    if not identifiers:
        # Catch partially percent-escaped secrets in provider URLs as well as
        # whole-string URL/base64 encodings; never pass the model key in a GET.
        lowered += "\n" + unquote_plus(value).casefold()
    if identifiers and (
        re.search(r"(?:^|[^a-z0-9])sk[-_]", lowered)
        or "bearer" in lowered
        or "://" in lowered
    ):
        return True
    for secret in secrets:
        if not isinstance(secret, str) or not secret:
            continue
        raw = secret.encode("utf-8", errors="replace")
        variants = (
            secret,
            quote(secret, safe=""),
            base64.b64encode(raw).decode().rstrip("="),
            base64.urlsafe_b64encode(raw).decode().rstrip("="),
        )
        if any(item.casefold() in lowered for item in variants):
            return True
    return False


def safe_request_id(value, secrets=()):
    if (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value)
        and not contains_secret(value, secrets)
    ):
        return value
    return None


def token_usage(input_tokens, output_tokens, total=None):
    values = (input_tokens, output_tokens)
    if any(type(v) is not int or not 0 <= v <= 9007199254740991 for v in values):
        return None
    total = sum(values) if total is None else total
    if type(total) is not int or not 0 <= total <= 9007199254740991:
        return None
    return {
        "type": "usage",
        "prompt_tokens": input_tokens,
        "completion_tokens": output_tokens,
        "total_tokens": total,
    }


def connect_stream(target, tls_host, *, guard, wait, tracker=None):
    """Connect once to a resolved origin, interruptible through TCP and TLS.

    guard runs nonblocking calls. wait polls the owner's cancellation/deadline.
    Chat also registers sockets for immediate external shutdown.
    """
    family, kind, protocol, address = target
    sock = socket.socket(family, kind, protocol)
    try:
        if tracker:
            tracker.register(sock)
        sock.setblocking(False)
        result = guard(sock.connect_ex, address)
        if result not in (0, errno.EISCONN):
            if result not in (errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY):
                raise OSError("connect failed")
            wait(sock, False)
            if sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR):
                raise OSError("connect failed")
        if tls_host:
            wrapped = ssl.create_default_context().wrap_socket(
                sock, server_hostname=tls_host, do_handshake_on_connect=False
            )
            if tracker:
                tracker.unregister(sock)
            sock = wrapped
            if tracker:
                tracker.register(sock)
            sock.setblocking(False)
            while True:
                try:
                    guard(sock.do_handshake)
                    break
                except ssl.SSLWantReadError:
                    wait(sock, True)
                except ssl.SSLWantWriteError:
                    wait(sock, False)
        return sock
    except BaseException:
        if tracker:
            tracker.unregister(sock)
        sock.close()
        raise


class DeadlineReader(io.RawIOBase):
    """Re-evaluate the deadline even inside HTTP headers and chunk-size lines.

    The caller supplies a nonblocking socket and a remaining-time function
    that raises on cancellation, idle or deadline, including during TLS reads.
    """

    def __init__(self, sock, remaining, limit, too_large):
        self.sock = sock
        self.remaining = remaining
        self.limit = limit
        self.too_large = too_large
        self.total = 0

    def readable(self):
        return True

    def readinto(self, buffer):
        while True:
            remaining = self.remaining()
            try:
                count = self.sock.recv_into(buffer)
                self.total += count
                if self.total > self.limit:
                    raise self.too_large()
                return count
            except (BlockingIOError, ssl.SSLWantReadError):
                select.select([self.sock], [], [], min(0.05, remaining))
            except ssl.SSLWantWriteError:
                select.select([], [self.sock], [], min(0.05, remaining))


class ResponseSocket:
    def __init__(self, reader):
        self.reader = reader

    def makefile(self, mode):
        return io.BufferedReader(self.reader, buffer_size=8192)


UPSTREAM_CODES = {
    "moderation": {
        "content_policy_violation",
        "moderation_blocked",
        "moderation",
        "safety_violations",
        "safety_violation",
        "content_filter",
        "content_filter_error",
    },
    "quota": {
        "insufficient_quota",
        "quota_exceeded",
        "billing_hard_limit_reached",
        "billing_not_active",
        "insufficient_balance",
        "insufficient_user_quota",
        "insufficient_token_quota",
    },
    "auth": {
        "invalid_api_key",
        "authentication_error",
        "permission_denied",
        "unauthorized",
        "access_denied",
        "ip_not_allowed",
    },
    "rate": {"rate_limit_exceeded", "rate_limit_error", "too_many_requests"},
}
