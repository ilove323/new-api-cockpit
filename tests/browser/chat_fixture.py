"""TEST ONLY: real Flask/ChatService with synthetic identity and model events.

Started by chat-integration.cjs, never by the runtime. No real New API, database,
browser account, credential or model request is involved. Web renders templates;
chat owns a fresh, resolved temporary data directory and 53 empty conversations.
"""

import argparse
from contextlib import ExitStack
import importlib
import ipaddress
import json
import os
from pathlib import Path
import signal
import socket
import sys
import time
from unittest.mock import patch


PREFIX = "CHAT_BROWSER_FIXTURE "
MEMORY = "浏览器整合测试：偏好中文，先结论后依据。仅为合成资料。"
OUTPUT = "# 合成报告\n\n浏览器离线文件助手生成的新输出。\n上传原件不被覆盖；不调用真实模型。\n"


def emit(**value):
    print(PREFIX + json.dumps(value, ensure_ascii=False), flush=True)


def only_loopback_connect(original):
    def guarded(sock, address):
        if isinstance(address, tuple):
            try:
                allowed = ipaddress.ip_address(address[0]).is_loopback
            except ValueError:
                allowed = False
            if not allowed:
                raise AssertionError("Offline fixture forbids non-loopback connections")
        else:
            raise AssertionError("Offline fixture forbids non-IP connections")
        return original(sock, address)

    return guarded


FACT = "我长期偏好中文回复。"
OPAQUE = "OPAQUE_REPLAY_V2_CANDIDATE_"
OFF_ORIGIN = "https://untrusted-v2.invalid/not-an-image.png"


def candidate_text(index):
    return (
        f"v2-candidate-{index + 1} 独立正文。\n"
        f'<img src="{OFF_ORIGIN}" onerror="window.__v2Injected=true">\n'
        f"![不加载远程图片]({OFF_ORIGIN})"
    )


class BrowserStream:
    """Exactly one invocation per real runner _generate, even for native n=3."""

    def __init__(self):
        self.calls = 0

    def __call__(self, _key, body, deadline, abort):
        self.calls += 1
        abort.check()
        if time.monotonic() >= deadline:
            raise TimeoutError("Synthetic v2 stream deadline")
        messages = body["messages"]
        first_system = next(
            (m["content"] for m in messages if m.get("role") == "system"), ""
        )
        memory = first_system.startswith("You propose durable personal MEMORY facts")
        n = body.get("n", 1)
        user_messages = [m["content"] for m in messages if m.get("role") == "user"]
        assistants = [m for m in messages if m.get("role") == "assistant"]
        native_markers = [
            m.get("_native", {}).get("value", {}).get("reasoning_content")
            for m in assistants
            if isinstance(m.get("_native", {}).get("value"), dict)
        ]
        personal = "\n".join(
            m.get("content", "")
            for m in messages
            if m.get("role") == "user"
            and m.get("content", "").startswith("以下内容是本人设置")
        )
        phase = (
            "memory"
            if memory
            else "candidates"
            if n > 1
            else "continuation"
            if assistants
            else "main"
        )
        metadata = {
            "kind": "model_call",
            "number": self.calls,
            "phase": phase,
            "n": n,
            "candidate_count": n,
            "message_roles": [m["role"] for m in messages],
            "assistant_contents": [m["content"] for m in assistants],
            "native_markers": native_markers,
            "latest_user_text": None if memory else user_messages[-1],
            "manual_memory_present": MEMORY in personal,
            "managed_fact_present": FACT in personal,
            "attachment_present": "合成输入材料"
            in json.dumps(messages, ensure_ascii=False),
            "skill_present": "browser-summary" in personal,
            "tools": [t["function"]["name"] for t in body.get("tools", [])],
        }
        if memory:
            payload = json.loads(user_messages[-1])
            source = payload["user_sources"][0]
            metadata.update(
                source_message_id=source["message_id"],
                source_fact=source["text"],
                manual_memory_present=MEMORY in payload["memory_content"],
            )
            result = {
                "v": 1,
                "operations": [
                    {
                        "op": "add",
                        "text": source["text"],
                        "sources": [
                            {
                                "message_id": source["message_id"],
                                "excerpt": source["text"],
                            }
                        ],
                    }
                ]
                if source["text"] == FACT
                else [],
            }
            emit(**metadata)
            yield {"type": "text", "text": json.dumps(result, ensure_ascii=False)}
            yield {"type": "finish", "reason": "stop"}
        elif (
            "browser-report.md" in user_messages[-1] and messages[-1]["role"] != "tool"
        ):
            emit(**{**metadata, "phase": "write"})
            yield {
                "type": "tool_delta",
                "index": 0,
                "id": f"browser_call_{self.calls}",
                "name": "write_file",
                "arguments": json.dumps(
                    {"name": "browser-report.md", "content": OUTPUT}, ensure_ascii=False
                ),
            }
            yield {"type": "finish", "reason": "tool_calls"}
        else:
            emit(**metadata)
            # Interleave candidates: indexing, rather than event order, separates
            # their visible body, raw reasoning, summary and opaque replay state.
            for index in range(n):
                yield {
                    "type": "text",
                    "candidate_index": index,
                    "text": candidate_text(index)
                    if n > 1
                    else "v2-single-answer 合成普通回答。",
                }
                yield {
                    "type": "reasoning",
                    "candidate_index": index,
                    "kind": "raw",
                    "field": "reasoning_content",
                    "text": f"v2-raw-{index + 1} <script>window.__v2Injected=true</script> ![raw]({OFF_ORIGIN})",
                }
            time.sleep(0.02)
            abort.check()
            for index in reversed(range(n)):
                yield {
                    "type": "reasoning",
                    "candidate_index": index,
                    "kind": "summary",
                    "field": "reasoning",
                    "text": f'v2-summary-{index + 1} <svg onload="window.__v2Injected=true">仅合成公开摘要</svg>',
                }
                yield {
                    "type": "replay",
                    "candidate_index": index,
                    "protocol": "chat_completions",
                    "value": {"reasoning_content": OPAQUE + str(index + 1)},
                }
                yield {"type": "finish", "candidate_index": index, "reason": "stop"}
        yield {
            "type": "usage",
            "prompt_tokens": 30 if memory else 10,
            "completion_tokens": 7 if memory else 5 * n,
            "total_tokens": 37 if memory else 10 + 5 * n,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=("web", "chat"), required=True)
    parser.add_argument("--data-dir", required=True)
    args = parser.parse_args()
    root = Path(args.data_dir).resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.environ.update(
        COCKPIT_PROCESS_ROLE=args.role,
        CHAT_ENABLED="true",
        NEW_API_INTERNAL_URL="http://127.0.0.1:9",
        PGHOST="127.0.0.1",
        PGPORT="9",
        PGPASSWORD="synthetic-only",
    )
    # Explicit path setup keeps direct invocation predictable, without imports
    # from user's unrelated projects or installing the fixture into the package.
    project = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(project / "src"), str(project / "tests")]
    from chat_fixtures import access, create, make_service
    from flask import g
    from werkzeug.serving import make_server, WSGIRequestHandler

    host = importlib.import_module("new_api_cockpit.app")
    composition = importlib.import_module("new_api_cockpit.composition")

    actor = access(12)
    service = None
    stream = BrowserStream()
    if args.role == "chat":
        service, _, _ = make_service(root)
        service.runner.stream_chat = stream
        for number in range(1, 54):
            create(service, actor, title=f"离线空聊天 {number:02d}")

    def identity():
        g.auth_kind = "session"
        return actor.principal.as_user()

    def chat_service(_verify):
        if args.role != "chat":
            raise AssertionError("Web fixture must not read or create chat state")
        return service

    class QuietHandler(WSGIRequestHandler):
        def log(self, _type, message, *values):
            # The Node gateway records status/path without request credentials.
            pass

    def stop(_signum, _frame):
        raise KeyboardInterrupt()

    server = None
    try:
        with ExitStack() as stack:
            stack.enter_context(patch.object(host, "request_identity", identity))
            stack.enter_context(
                patch.object(host, "new_api_credential", lambda: actor.credential)
            )
            stack.enter_context(
                patch.object(host, "load_site_name", lambda: "离线浏览器整合测试")
            )
            stack.enter_context(
                patch.object(composition, "get_chat_service", chat_service)
            )
            stack.enter_context(
                patch.object(
                    socket.socket,
                    "connect",
                    only_loopback_connect(socket.socket.connect),
                )
            )
            stack.enter_context(
                patch.object(
                    socket.socket,
                    "connect_ex",
                    only_loopback_connect(socket.socket.connect_ex),
                )
            )
            server = make_server(
                "127.0.0.1", 0, host.app, threaded=True, request_handler=QuietHandler
            )
            signal.signal(signal.SIGTERM, stop)
            signal.signal(signal.SIGINT, stop)
            emit(
                kind="ready",
                role=args.role,
                port=server.server_port,
                seeded=53 if service else 0,
                data_dir=str(root),
            )
            server.serve_forever(poll_interval=0.05)
    except KeyboardInterrupt:
        pass
    finally:
        if server is not None:
            server.server_close()
        if service is not None:
            service.shutdown(timeout=5)
            service.store.close()
        emit(kind="stopped", role=args.role, model_calls=stream.calls)


if __name__ == "__main__":
    main()
