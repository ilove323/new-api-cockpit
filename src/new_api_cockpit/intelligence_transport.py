"""A single request-scoped upstream reader; no detached tasks, retries or result store."""

from contextlib import closing
from http.client import HTTPException, HTTPResponse
from queue import Empty, Full, Queue
import select
from threading import Event, Thread
import time

from . import intelligence_policy as policy
from .intelligence_policy import GenerationError, GenerationTimeout
from .platform.model_http import DeadlineReader, ResponseSocket, connect_stream
from .platform.resolver import resolve_address

MAX_STREAM_BYTES = 16 * 1024 * 1024


def too_large():
    return GenerationError("流式响应超过 16 MiB，请调低输出上限。", code="STREAM_LIMIT")


class Clock:
    def __init__(self, meter, seconds):
        self.meter = meter
        self.cancel = Event()
        self.deadline = meter.started + seconds
        self.tail = None
        deep = seconds >= policy.DEEP_SECONDS
        self.first = (
            policy.DEEP_FIRST_EVENT_SECONDS if deep else policy.FIRST_EVENT_SECONDS
        )
        self.idle = policy.DEEP_IDLE_SECONDS if deep else policy.IDLE_SECONDS

    def check(self):
        if self.cancel.is_set():
            raise GenerationError("已停止测试。", code="CANCELLED")

    def remaining(self):
        self.check()
        now = time.monotonic()
        if self.tail is not None:
            if now >= self.tail:
                raise TimeoutError()
            return self.tail - now
        remaining = self.deadline - now
        if remaining <= 0:
            raise GenerationTimeout("已达到本轮生成时限，收到的源码已保留。")
        if self.meter.progress_at is None:
            idle = self.meter.started + self.first - now
            if idle <= 0:
                raise GenerationTimeout(
                    "等待模型首个有效响应超时。", code="FIRST_EVENT_TIMEOUT"
                )
        else:
            idle = self.meter.progress_at + self.idle - now
            if idle <= 0:
                raise GenerationTimeout(
                    "模型长时间没有新的思考或文本输出。", code="IDLE_TIMEOUT"
                )
        return min(remaining, idle)

    def terminal(self):
        if self.tail is None:
            self.meter.finished_ms = self.meter.elapsed()
            self.tail = time.monotonic() + policy.TAIL_SECONDS

    def connect(self, connection, tls):
        end = min(self.deadline, time.monotonic() + policy.CONNECT_SECONDS)

        def left():
            self.check()
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise TimeoutError()
            return remaining

        def guard(operation, *args):
            left()
            return operation(*args)

        def wait(sock, reading):
            while True:
                r, w, _ = select.select(
                    [sock] if reading else [],
                    [] if reading else [sock],
                    [],
                    min(0.05, left()),
                )
                if r or w:
                    return

        target = resolve_address(connection.host, connection.port, end, self)
        connection.sock = connect_stream(
            target, connection.host if tls else None, guard=guard, wait=wait
        )
        # HTTPConnection only serializes the small, fixed headers and prompt.
        connection.sock.settimeout(left())
        connection.auto_open = False

    def response(self, sock):
        sock.setblocking(False)
        # HTTP chunk sizes, headers and CR/LF are not SSE body bytes. Apply
        # a separate wire guard for unreasonable framing overhead.
        reader = DeadlineReader(sock, self.remaining, MAX_STREAM_BYTES * 2, too_large)
        response = HTTPResponse(ResponseSocket(reader))
        try:
            response.begin()
            return response
        except BaseException:
            response.close()
            raise


def read_stream(chunks, parser, clock):
    """Expose a complete drawing before waiting for accounting / HTTP EOF."""
    terminal = False
    try:
        for chunk in chunks:
            if not parser.done:
                yield from parser.feed(chunk)
            if parser.complete and not terminal:
                terminal = True
                clock.terminal()
                yield dict(type="terminal", reason=parser.reason)
        parser.end()
    except (OSError, HTTPException, ValueError, RecursionError, GenerationError) as exc:
        if not parser.complete:
            raise
        # Transport issues must not destroy a drawing with a valid protocol
        # terminal. Tell the UI that its usage trailer may not be trustworthy.
        clock.meter.tail_warning = clock.meter.tail_warning or (
            exc.code
            if isinstance(exc, GenerationError)
            else "TAIL_TIMEOUT"
            if isinstance(exc, TimeoutError)
            else "TAIL_INTERRUPTED"
        )
    yield dict(type="finish", reason=parser.reason)


def events_with_heartbeat(events, clock):
    """Bounded producer keeps HTTP headers and socket reads interruptible.

    Only this thread has ownership of the upstream response. Closing the WSGI
    generator interrupts it and joins it *before* the caller releases its slot.
    """
    pending = Queue(maxsize=16)
    end = object()

    def push(event):
        while not clock.cancel.is_set():
            try:
                pending.put(event, timeout=0.05)
                return True
            except Full:
                continue
        return False

    def produce():
        try:
            with closing(events):
                for event in events:
                    if not push(event):
                        return
        except Exception as exc:
            push(exc)
        finally:
            push(end)

    thread = Thread(target=produce, name="drawing-response", daemon=True)
    thread.start()
    try:
        while True:
            try:
                event = pending.get(timeout=policy.HEARTBEAT_SECONDS)
            except Empty:
                yield {"type": "heartbeat"}
                continue
            if event is end:
                return
            if isinstance(event, Exception):
                raise event
            yield event
    finally:
        clock.cancel.set()
        thread.join()
