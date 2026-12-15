"""Test a single real HTTP exchange against a local gateway, never a paid endpoint."""

from contextlib import contextmanager, nullcontext
import json
import os
import threading
import time
import unittest
from unittest.mock import patch

from new_api_cockpit import intelligence as intel, intelligence_policy as policy
from new_api_cockpit import intelligence_stream as stream
from new_api_cockpit.intelligence_usage import Meter
from test_intelligence import ACTOR, CHOICE, HTML, KEY
from test_intelligence_stream import SVG, anthropic_wire, openai_wire, sse
from test_intelligence_transport import respond, upstream

PROMPT = "创建一个 HTML，内容是 SVG 绘制一个鹈鹕骑自行车的 2D 动画"
FABLE = "claude-fable-5-2"
LUNA = "gpt-6-luna"


@contextmanager
def gateway(reply, model=LUNA, *, channel=1, advertised=("openai",), settings=None):
    """Only isolate the owner credential and directory, not the actual POST/stream."""
    default, profiles = policy.capabilities(model, channel, advertised, settings or {})
    choice = dict(
        CHOICE, model=model, endpoint=default, channel_type=channel, protocols=profiles
    )

    def key(*args, meter, **kwargs):
        meter.token_id = 11
        return KEY

    with (
        upstream(reply) as calls,
        patch.object(intel, "exclusive_test", return_value=nullcontext()),
        patch.object(intel, "model_options", return_value={"rows": [choice]}),
        patch.object(intel.management, "actor", return_value=ACTOR),
        patch.object(intel, "test_key", side_effect=key) as issue,
        patch.object(intel, "upstream", return_value={"data": [{"id": model}]}),
    ):
        yield calls, issue


def draw(model=LUNA, **options):
    return intel.run(ACTOR, "fixture-pat", dict(model=model, **options))


def responses(status="completed", *, reason=None, contents=SVG):
    response = {
        "status": status,
        "output": [
            {"type": "reasoning", "summary": [{"text": "private-reasoning"}]},
            {"type": "message", "content": [{"type": "output_text", "text": contents}]},
        ],
        "usage": {
            "input_tokens": 41,
            "output_tokens": 277,
            "output_tokens_details": {"reasoning_tokens": 150},
        },
    }
    if reason:
        response["incomplete_details"] = {"reason": reason}
    return response


def streamed(data):
    return respond(data, content_type="text/event-stream")


class RequestProfiles(unittest.TestCase):
    def test_protocols_dispatch_once_at_highest_known_effort_without_changing_the_question(
        self,
    ):
        document = '<!doctype html><html><body><svg><circle r="15"><animate attributeName="cx" from="0" to="120" dur="3s" repeatCount="indefinite"/></circle></svg></body></html>'
        answer = f"示例：\n```html\n{document}\n```"
        for model, channel, endpoints, options, path, wire, fields in (
            (
                LUNA,
                1,
                ["openai"],
                {},
                "/v1/chat/completions",
                openai_wire(content=answer),
                {
                    "reasoning_effort": "max",
                    "stream_options": {"include_usage": True},
                },
            ),
            (
                "gpt-5.4",
                1,
                ["openai"],
                {"protocol": "responses"},
                "/v1/responses",
                sse({"type": "response.output_text.delta", "delta": answer})
                + sse(
                    {
                        "type": "response.completed",
                        "response": responses(contents=answer),
                    }
                ),
                {
                    "reasoning": {"effort": "xhigh"},
                    "store": False,
                },
            ),
            (
                "gpt-6.3-astra",
                1,
                ["openai"],
                {"protocol": "responses"},
                "/v1/responses",
                sse(
                    {
                        "type": "response.completed",
                        "response": responses(contents=answer),
                    }
                ),
                {"reasoning": {"effort": "max"}, "store": False},
            ),
            (
                "claude-fable-5",
                14,
                ["anthropic", "openai"],
                {},
                "/v1/messages",
                anthropic_wire(content=answer),
                {"output_config": {"effort": "max"}, "max_tokens": 128000},
            ),
            (
                "claude-opus-4-6",
                14,
                ["anthropic"],
                {},
                "/v1/messages",
                anthropic_wire(content=answer),
                {
                    "output_config": {"effort": "max"},
                    "thinking": {"type": "adaptive"},
                    "max_tokens": 128000,
                },
            ),
            (
                "gemini-4-neon",
                24,
                ["gemini"],
                {},
                "/v1/chat/completions",
                openai_wire(content=answer),
                {"reasoning_effort": "xhigh"},
            ),
            (
                "gemini-4-carbon",
                24,
                ["openai"],
                {},
                "/v1/chat/completions",
                openai_wire(content=answer),
                {"reasoning_effort": "high"},
            ),
            (
                "company-claude-fable-5-2-test",
                1,
                ["openai-response"],
                {},
                "/v1/responses",
                sse(
                    {
                        "type": "response.completed",
                        "response": responses(contents=answer),
                    }
                ),
                {"store": False},
            ),
        ):
            sent = []

            def observe(handler):
                sent.append(json.loads(handler.request_body))
                streamed(wire)(handler)

            with (
                self.subTest(model=model),
                gateway(observe, model, channel=channel, advertised=endpoints) as (
                    calls,
                    issue,
                ),
            ):
                result = draw(model, **options)
            self.assertEqual(calls, [("POST", path)])
            issue.assert_called_once()
            message = "input" if path.endswith("/responses") else "messages"
            self.assertEqual(
                sent,
                [
                    {
                        "model": model,
                        "stream": True,
                        message: [{"role": "user", "content": PROMPT}],
                        **fields,
                    }
                ],
            )
            self.assertEqual(result["source"], document)
            self.assertEqual(result["html"], document)
            self.assertEqual(result["artifact_status"], "html")
            self.assertIsNone(result["svg"])
            self.assertTrue(result["complete"])
            self.assertNotIn("private-reasoning", json.dumps(result))
            self.assertEqual(
                result["settings"]["timeout_seconds"],
                900
                if fields.get("output_config")
                or fields.get("reasoning")
                or fields.get("reasoning_effort")
                else 600,
            )
            self.assertEqual(result["settings"]["max_tokens"], fields.get("max_tokens"))

    def test_messages_uses_the_model_maximum_independent_of_effort(self):
        for model, expected, highest in [
            ("claude-fable-5", 128000, "max"),
            ("claude-fable-5-1", 128000, "max"),
            (FABLE, 128000, "max"),
            ("claude-opus-5-5", 128000, "max"),
            ("claude-sonnet-4-6", 128000, "max"),
            ("claude-haiku-5-5", 128000, "max"),
            ("claude-opus-4-5-20251101", 64000, "high"),
            ("claude-sonnet-4-5", 64000, None),
            ("claude-haiku-4-5", 64000, None),
            ("claude-opus-4-1-20250805", 32000, None),
            ("company-claude-fable-5-test", None, None),
        ]:
            with self.subTest(model=model):
                choice = {"model": model, "endpoint": "anthropic"}
                for effort, requested in [("auto", highest), ("default", None)]:
                    settings = policy.select(choice, {"effort": effort})
                    _, body, _ = intel.generation_request(choice, settings)
                    self.assertEqual(body.get("max_tokens"), expected)
                    self.assertEqual(
                        body.get("output_config", {}).get("effort"), requested
                    )
                if highest:
                    settings = policy.select(choice, {"effort": "low"})
                    _, body, _ = intel.generation_request(choice, settings)
                    self.assertEqual(body["max_tokens"], expected)
                    self.assertEqual(body["output_config"]["effort"], "low")

    def test_messages_route_maximum_and_alias_are_not_openai_caps(self):
        raw = {
            "alias": {"anthropic": {"limit": 96000, "efforts": ["max", "low"]}},
            FABLE: {"anthropic": {"efforts": ["max"]}, "openai": {"efforts": ["high"]}},
            "claude-sonnet-4-5": {"anthropic": {"limit": 128000}},
            "claude-opus-4-6": {"anthropic": {"limit": 48000}},
        }
        with patch.dict(os.environ, {"COCKPIT_INTELLIGENCE_PROFILES": json.dumps(raw)}):
            settings = policy.overrides()
        for model, expected in [
            ("alias", 96000),
            (FABLE, 128000),
            ("claude-sonnet-4-5", 64000),
            ("claude-opus-4-6", 48000),
        ]:
            choice = dict(model=model, endpoint="anthropic", protocols=settings[model])
            with self.subTest(model=model):
                self.assertEqual(
                    intel.generation_request(choice)[1]["max_tokens"], expected
                )
        choice = dict(model=FABLE, endpoint="anthropic", protocols=settings[FABLE])
        selection = policy.select(choice, {"protocol": "openai"})
        _, body, _ = intel.generation_request(choice, selection)
        self.assertEqual(body["reasoning_effort"], "high")
        self.assertFalse(
            {"max_tokens", "max_completion_tokens", "max_output_tokens"} & body.keys()
        )

    def test_legacy_gateway_profiles_cannot_reintroduce_openai_caps(self):
        name = "company-alias"
        raw = {
            name: {
                "openai": {
                    "limit": 16384,
                    "parameter": "max_tokens",
                    "efforts": ["high", "low"],
                    "stream_usage": True,
                },
                "responses": {"limit": 32768, "efforts": ["medium", "max"]},
            }
        }
        with patch.dict(os.environ, {"COCKPIT_INTELLIGENCE_PROFILES": json.dumps(raw)}):
            config = policy.overrides()
        captured = []

        def observe(handler):
            captured.append(json.loads(handler.request_body))
            wire = (
                sse({"type": "response.completed", "response": responses()})
                if "input" in captured[-1]
                else openai_wire()
            )
            streamed(wire)(handler)

        for opts, effort in [
            ({}, "high"),
            ({"effort": "default"}, None),
            ({"effort": "low"}, "low"),
            ({"protocol": "responses"}, "max"),
        ]:
            with (
                self.subTest(opts=opts),
                gateway(observe, name, settings=config) as (calls, _),
            ):
                result = draw(name, **opts)
            self.assertEqual(len(calls), 1)
            request = captured[-1]
            self.assertFalse(
                {"max_tokens", "max_completion_tokens", "max_output_tokens"}
                & request.keys()
            )
            if opts.get("protocol") == "responses":
                self.assertEqual(request["reasoning"], {"effort": effort})
            else:
                self.assertEqual(request.get("reasoning_effort"), effort)
                self.assertEqual(request["stream_options"], {"include_usage": True})
            self.assertIsNone(result["settings"]["max_tokens"])
            self.assertEqual(result["settings"]["effort"], effort)
        with gateway(observe, name, settings=config) as (calls, issue):
            for rejected in (
                {"protocol": "anthropic"},
                {"effort": "max"},
                {"max_tokens": 32768},
                {"max_completion_tokens": 32768},
                {"protocol": "responses", "max_output_tokens": 32768},
            ):
                with self.assertRaises(intel.IntelligenceError):
                    draw(name, **rejected)
            self.assertEqual(calls, [])
            issue.assert_not_called()

    def test_no_dispatch_or_key_change_when_parameters_are_forged(self):
        with gateway(streamed(openai_wire()), "unknown") as (calls, issue):
            for unexpected in (
                {"prompt": PROMPT},
                {"model_id": 1},
                {"channel_id": 25},
                {"headers": {}},
                {"url": "https://invalid.test/"},
                {"effort": "max"},
                {"effort": []},
                {"max_tokens": True},
                {"max_tokens": 8192},
                {"max_tokens": -1},
                {"max_tokens": "16384"},
                {"protocol": "anthropic"},
            ):
                with (
                    self.subTest(body=unexpected),
                    self.assertRaises(intel.IntelligenceError),
                ):
                    draw("unknown", **unexpected)
            issue.assert_not_called()
            self.assertEqual(calls, [])

    def test_key_preparation_over_deadline_does_not_dispatch(self):
        ready = threading.Event()

        def prepare(*args, **kwargs):
            ready.set()
            time.sleep(0.05)
            return KEY

        with (
            gateway(streamed(openai_wire())) as (calls, issue),
            patch.object(policy, "PREPARE_SECONDS", 0.025),
        ):
            issue.side_effect = prepare
            with self.assertRaises(intel.Unavailable) as caught:
                draw()
            self.assertTrue(ready.is_set())
            self.assertEqual(caught.exception.code, "PREPARE_TIMEOUT")
            self.assertFalse(calls)


class ResponseAccounting(unittest.TestCase):
    def test_messages_final_thinking_tokens_in_stream_and_json_even_without_body(self):
        usage = {
            "output_tokens": 32768,
            "output_tokens_details": {"thinking_tokens": 32768},
        }
        frames = [
            {
                "type": "message_start",
                "message": {
                    "role": "assistant",
                    "usage": {"input_tokens": 46, "output_tokens": 1},
                },
            },
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "thinking"},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "thinking_delta", "thinking": "hidden-draft"},
            },
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {}, "usage": {"output_tokens": 120}},
            {
                "type": "message_delta",
                "delta": {"stop_reason": "max_tokens"},
                "usage": usage,
            },
            {"type": "message_stop"},
        ]
        for reply in (
            streamed(b"".join(sse(f) for f in frames)),
            respond(
                json.dumps(
                    {
                        "stop_reason": "max_tokens",
                        "content": [{"type": "thinking", "thinking": "hidden-draft"}],
                        "usage": {"input_tokens": 46, **usage},
                    }
                ).encode()
            ),
        ):
            with gateway(reply, FABLE, channel=14, advertised=["anthropic"]) as (
                calls,
                _,
            ):
                result = draw(FABLE)
            self.assertEqual(len(calls), 1)
            self.assertEqual(
                result["usage"],
                dict(
                    input_tokens=46,
                    output_tokens=32768,
                    reasoning_tokens=32768,
                    source="response",
                ),
            )
            self.assertEqual(result["source"], "")
            self.assertIsNone(result["first_text_ms"])
            self.assertEqual(result["stop_reason"], "max_tokens")
            self.assertIn("尚未收到正文", result["warning"])
            self.assertNotIn("hidden-draft", str(result))

    def test_reasoning_usage_preserves_zero_and_rejects_invalid_breakdowns(self):
        for value, expected in [
            (0, 0),
            (110, 110),
            (None, None),
            (-1, None),
            (True, None),
            ("81", None),
            (113, None),
        ]:
            with self.subTest(value=value):
                meter = Meter()
                meter.usage(
                    {
                        "output_tokens": 1,
                        "output_tokens_details": {"thinking_tokens": 0},
                    },
                    initial=True,
                )
                self.assertIsNone(meter.reasoning_tokens)
                meter.usage(
                    {
                        "output_tokens": 112,
                        "output_tokens_details": {"thinking_tokens": value},
                    }
                )
                totals = meter.details(ACTOR, FABLE, 1200)["usage"]
                self.assertEqual(totals["reasoning_tokens"], expected)
                self.assertEqual(totals["output_tokens"], 112)

    def test_chat_usage_after_finish_uses_completion_details_once(self):
        usage = {
            "prompt_tokens": 46,
            "completion_tokens": 87,
            "completion_tokens_details": {"reasoning_tokens": 40},
        }
        wire = (
            openai_wire().rsplit(b"data: [DONE]", 1)[0]
            + sse({"choices": [], "usage": usage})
            + sse("[DONE]")
        )
        with gateway(streamed(wire)) as (calls, _):
            result = draw()
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            result["usage"],
            dict(
                input_tokens=46,
                output_tokens=87,
                reasoning_tokens=40,
                source="response",
            ),
        )

    def test_responses_json_and_sse_agree_about_truncation_and_unknown_status(self):
        for status, reason, expected, preview in [
            ("completed", None, "completed", True),
            ("incomplete", "max_output_tokens", "max_output_tokens", True),
            ("incomplete", "content_filter", "content_filter", False),
            ("incomplete", "untrusted", "unknown", False),
        ]:
            data = responses(status, reason=reason)
            wire = (
                sse(
                    {
                        "type": "response.reasoning_text.delta",
                        "delta": "private-reasoning",
                    }
                )
                + sse({"type": "response.output_text.delta", "delta": SVG})
                + sse({"type": "response." + status, "response": data})
            )
            for reply in [respond(json.dumps(data).encode()), streamed(wire)]:
                with (
                    self.subTest(status=status, reason=reason),
                    gateway(reply) as (calls, _),
                ):
                    result = draw(protocol="responses")
                self.assertEqual(len(calls), 1)
                self.assertEqual(result["stop_reason"], expected)
                self.assertEqual(result["complete"], expected == "completed")
                self.assertEqual(bool(result["svg"]), preview)
                self.assertEqual(result["source"], SVG)
                self.assertEqual(
                    result["usage"],
                    {
                        "input_tokens": 41,
                        "output_tokens": 277,
                        "reasoning_tokens": 150,
                        "source": "response",
                    },
                )
                self.assertEqual(result["cost"], {"status": "unknown"})

    def test_responses_recognizes_reasoning_items_and_recovers_only_the_missing_suffix(
        self,
    ):
        for prefix in ("\n", SVG[:8], SVG, "\n" + SVG, "\n" + SVG[:8], SVG + "\r\n"):
            wire = (
                sse({"type": "response.output_text.delta", "delta": prefix})
                + sse(
                    {
                        "type": "response.output_item.added",
                        "item": {"type": "reasoning"},
                    }
                )
                + sse(
                    {
                        "type": "response.output_item.done",
                        "item": {
                            "type": "reasoning",
                            "encrypted_content": "fixture-never-visible",
                        },
                    }
                )
                + sse({"type": "response.completed", "response": responses()})
            )
            with self.subTest(prefix=prefix), gateway(streamed(wire)) as (calls, _):
                events = list(
                    intel.run_events(
                        ACTOR, "fixture-pat", {"model": LUNA, "protocol": "responses"}
                    )
                )
            self.assertIn({"type": "status", "stage": "thinking"}, events)
            result = events[-1]["result"]
            self.assertNotIn("fixture-never-visible", str(events))
            self.assertEqual(result["source"], SVG)
            self.assertEqual(result["svg"], SVG)
            self.assertEqual(len(calls), 1)
        # A real compatibility pattern: one blank delta, private reasoning,
        # then the drawing. The completed response has no blank placeholder.
        wire = (
            sse({"type": "response.output_text.delta", "delta": "\n"})
            + sse({"type": "response.output_item.added", "item": {"type": "reasoning"}})
            + sse({"type": "response.output_text.delta", "delta": SVG})
            + sse({"type": "response.completed", "response": responses()})
        )
        with gateway(streamed(wire)):
            events = list(
                intel.run_events(
                    ACTOR, "fixture-pat", {"model": LUNA, "protocol": "responses"}
                )
            )
            self.assertNotIn("snapshot", [e["type"] for e in events])
            self.assertEqual(events[-1]["result"]["source"], SVG)
            self.assertTrue(events[-1]["result"]["complete"])
        mismatch = sse(
            {"type": "response.output_text.delta", "delta": "<svg>unrelated"}
        ) + sse({"type": "response.completed", "response": responses()})
        with (
            gateway(streamed(mismatch)),
            self.assertRaises(intel.GenerationError) as changed,
        ):
            draw(protocol="responses")
        self.assertEqual(changed.exception.code, "RESPONSE_MISMATCH")

    def test_claude_cache_and_cumulative_output_do_not_double_count(self):
        parser = stream.DrawingStream("anthropic")
        initial = {
            "input_tokens": 23,
            "cache_read_input_tokens": 50,
            "cache_creation_input_tokens": 16,
            "output_tokens": 1,
        }
        list(
            parser.feed(
                sse(
                    {
                        "type": "message_start",
                        "message": {"role": "assistant", "usage": initial},
                    }
                )
            )
        )
        self.assertIsNone(parser.meter.output_tokens)
        wire = b"".join(
            sse(
                {"type": "message_delta", "usage": {"output_tokens": n}, "delta": delta}
            )
            for n, delta in [(17, {}), (37, {"stop_reason": "end_turn"})]
        )
        list(parser.feed(wire + sse({"type": "message_stop"})))
        parser.end()
        self.assertEqual(
            (parser.meter.input_tokens, parser.meter.output_tokens), (89, 37)
        )
        self.assertIsNone(parser.meter.reasoning_tokens)

    def test_binary_boundaries_and_truncated_output_never_manufacture_a_complete_answer(
        self,
    ):
        for source in [
            SVG,
            "Here you go:\n" + SVG + "\nThat's all.",
            "See below:\n  " + chr(96) * 3 + "svg\n" + SVG + "\n" + chr(96) * 3,
        ]:
            self.assertEqual(intel.extract_drawing(source)[1], SVG)
        for source in [
            HTML.replace("</svg>", ""),
            HTML + SVG,
            SVG + SVG,
            HTML + HTML,
            SVG + "\n" + chr(96) * 3 + "svg\n" + SVG + "\n" + chr(96) * 3,
        ]:
            with (
                self.subTest(source=source),
                self.assertRaises(intel.IntelligenceError),
            ):
                intel.extract_drawing(source)
        for text, possible in [(SVG, True), (SVG[:-2], False), (HTML, False)]:
            for stop in ["max_tokens", None, "future_code"]:
                body = json.dumps(
                    {"content": [{"type": "text", "text": text}], "stop_reason": stop}
                ).encode()
                with (
                    self.subTest(stop=stop),
                    gateway(respond(body), FABLE, channel=14, advertised=["anthropic"]),
                ):
                    result = draw(FABLE)
                self.assertFalse(result["complete"])
                self.assertEqual(bool(result["svg"]), possible and stop == "max_tokens")
                self.assertTrue(result["warning"])
                self.assertEqual(result["source"], text)

    def test_classify_errors_without_raw_diagnostics_or_retries(self):
        for status, body, expected in [
            (400, {"code": "context_length_exceeded"}, "CONTEXT_LIMIT"),
            (400, {"param": "max_output_tokens"}, "OUTPUT_PARAMETER"),
            (400, {"param": "reasoning_effort"}, "EFFORT_PARAMETER"),
            (429, {}, "RATE_LIMIT"),
            (429, {"code": "insufficient_quota"}, "QUOTA"),
            (504, {}, "UPSTREAM_TIMEOUT"),
        ]:
            diagnostic = {
                "error": {**body, "message": "Bearer " + KEY + " internal.host"}
            }
            with (
                self.subTest(status=status, body=body),
                gateway(respond(json.dumps(diagnostic).encode(), status=status)) as (
                    calls,
                    _,
                ),
            ):
                with self.assertRaises(intel.GenerationError) as raised:
                    draw()
                self.assertEqual(len(calls), 1)
                exc = raised.exception
                self.assertEqual(exc.code, expected)
                self.assertEqual(exc.upstream_status, status)
                self.assertNotIn(KEY, str(exc) + repr(exc.details))
                self.assertNotIn("internal.host", str(exc) + repr(exc.details))
        error = {"error": {"code": "context_length_exceeded", "message": KEY}}
        for protocol, wire in [
            ("openai", b"event: error\n" + sse(error)),
            ("responses", sse({"type": "response.failed", "response": error})),
        ]:
            with (
                gateway(streamed(wire)) as (calls, _),
                self.assertRaises(intel.GenerationError) as raised,
            ):
                draw(protocol=protocol)
            self.assertEqual(raised.exception.code, "CONTEXT_LIMIT")
            self.assertEqual(raised.exception.upstream_status, 200)
            self.assertEqual(len(calls), 1)
        late = openai_wire().split(b"data: [DONE]")[0] + sse(error)
        with gateway(streamed(late)) as (calls, _):
            result = draw()
        self.assertEqual(result["svg"], SVG)
        self.assertEqual(result["tail_warning"], "CONTEXT_LIMIT")
        self.assertFalse(result["complete"])
        self.assertNotIn(KEY, json.dumps(result))
        self.assertEqual(len(calls), 1)


class WireBudget(unittest.TestCase):
    def test_same_artifact_as_a_long_delta_or_over_two_mib_of_tiny_deltas(self):
        source = (
            '<svg xmlns="http://www.w3.org/2000/svg"><path d="M1 1 '
            + "L2 2 " * 9000
            + '"/></svg>'
        )

        def frame(part):
            return sse(
                {
                    "id": "chatcmpl-local-00000001",
                    "object": "chat.completion.chunk",
                    "created": 12345000,
                    "model": LUNA,
                    "choices": [
                        {"index": 0, "delta": {"content": part}, "finish_reason": None}
                    ],
                    "usage": None,
                }
            )

        for n in [len(source), 4]:
            wire = (
                b"".join(frame(source[i : i + n]) for i in range(0, len(source), n))
                + sse({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
                + sse("[DONE]")
            )
            if n == 4:
                self.assertGreater(len(wire), 2 * 1024 * 1024)
            with self.subTest(n=n), gateway(streamed(wire)) as (calls, _):
                result = draw()
            self.assertEqual(len(calls), 1)
            self.assertTrue(result["complete"])
            self.assertEqual(result["wire_bytes"], len(wire))
            self.assertEqual(result["svg"], source)

    def test_stream_reasoning_frame_wire_and_artifact_limits_are_independent(self):
        reasoning = sse(
            {
                "choices": [
                    {"index": 0, "delta": {"reasoning_content": "private" * 30000}}
                ]
            }
        )
        with gateway(streamed(reasoning * 12 + openai_wire())):
            result = draw()
            self.assertNotIn("private", str(result))
            self.assertEqual(result["source"], SVG)
        with (
            patch.object(intel, "MAX_STREAM_BYTES", len(reasoning) * 2),
            gateway(streamed(reasoning * 3)),
        ):
            with self.assertRaises(intel.GenerationError) as too_big:
                draw()
            self.assertEqual(too_big.exception.code, "STREAM_LIMIT")
        with gateway(streamed(b"data: " + b"x" * stream.MAX_EVENT_BYTES + b"\n\n")):
            with self.assertRaises(intel.GenerationError) as too_big:
                draw()
            self.assertEqual(too_big.exception.code, "FRAME_LIMIT")
        for extra in (0, 1):
            text = SVG.replace(
                "鹈鹕", "a" * (intel.MAX_HTML_BYTES - len(SVG.encode()) + 6 + extra)
            )
            wire = sse(
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": text},
                            "finish_reason": "stop",
                        }
                    ]
                }
            ) + sse("[DONE]")
            with gateway(streamed(wire)):
                result = draw()
            self.assertEqual(len(result["source"].encode()), intel.MAX_HTML_BYTES)
            self.assertEqual(result["complete"], not extra)
            self.assertEqual(result["artifact_status"], "oversized" if extra else "svg")

    def test_split_frames_count_bytes_once_even_over_many_reads(self):
        wire = sse(
            {
                "choices": [
                    {"index": 0, "delta": {"content": SVG}, "finish_reason": "stop"}
                ]
            }
        )
        parser = stream.DrawingStream("openai")
        with patch.object(stream, "MAX_EVENT_BYTES", len(wire)):
            for b in wire:
                list(parser.feed(bytes([b])))
            parser.end()
        self.assertEqual(parser.reason, "stop")
        with (
            patch.object(stream, "MAX_EVENTS", 4),
            gateway(streamed(b": ping\n\n" * 5)),
        ):
            with self.assertRaises(intel.GenerationError) as flood:
                draw()
            self.assertEqual(flood.exception.code, "EVENT_LIMIT")


class TimeAndCancellation(unittest.TestCase):
    def test_silent_reasoning_after_first_character_uses_a_deep_budget_without_resetting_absolute_deadline(
        self,
    ):
        meter = Meter(started=0)
        clock = intel.Clock(meter, policy.DEEP_SECONDS)
        with patch("time.monotonic", return_value=0):
            decoder = stream.DrawingStream("responses", meter)
        with patch("time.monotonic", return_value=4.11):
            list(
                decoder.feed(sse({"type": "response.output_text.delta", "delta": "\n"}))
            )
            self.assertIsNone(meter.first_text_ms)
            list(
                decoder.feed(sse({"type": "response.output_text.delta", "delta": "<"}))
            )
        with patch("time.monotonic", return_value=124.12):
            self.assertGreater(clock.remaining(), 0)
        with patch("time.monotonic", return_value=235):
            list(
                decoder.feed(
                    sse(
                        {
                            "type": "response.output_item.done",
                            "item": {"type": "reasoning"},
                        }
                    )
                )
            )
        with patch("time.monotonic", return_value=400):
            self.assertGreater(clock.remaining(), 0)
            list(
                decoder.feed(
                    b": heartbeat\n\n"
                    + sse({"type": "response.output_text.delta", "delta": " "})
                )
            )
        with (
            patch("time.monotonic", return_value=536),
            self.assertRaises(intel.GenerationTimeout) as raised,
        ):
            clock.remaining()
        self.assertEqual(raised.exception.code, "IDLE_TIMEOUT")
        with (
            patch("time.monotonic", return_value=901),
            self.assertRaises(intel.GenerationTimeout) as raised,
        ):
            clock.remaining()
        self.assertEqual(raised.exception.code, "GENERATION_TIMEOUT")

    def test_idle_between_http_chunk_sizes_is_not_misreported_as_a_broken_socket(self):
        release = threading.Event()

        def hold(handler):
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            chunk = sse({"type": "response.output_text.delta", "delta": "<"})
            handler.wfile.write(b"%x\r\n" % len(chunk) + chunk + b"\r\n")
            handler.wfile.flush()
            release.wait(2)

        try:
            with (
                gateway(hold) as (calls, _),
                patch.object(policy, "DEEP_IDLE_SECONDS", 0.15),
            ):
                with self.assertRaises(intel.GenerationTimeout) as raised:
                    draw(protocol="responses")
                self.assertEqual(raised.exception.code, "IDLE_TIMEOUT")
                self.assertEqual(raised.exception.status, 504)
                self.assertEqual(raised.exception.upstream_status, 200)
                self.assertEqual(len(calls), 1)
        finally:
            release.set()

    def test_heartbeats_and_close_while_waiting_for_response_headers(self):
        closed = threading.Event()

        def silent(handler):
            handler.connection.settimeout(2)
            if not handler.connection.recv(1):
                closed.set()

        with (
            gateway(silent) as (calls, _),
            patch.object(policy, "HEARTBEAT_SECONDS", 0.08),
        ):
            events = intel.run_events(ACTOR, "fixture-pat", {"model": LUNA})
            for event in events:
                if event["type"] == "heartbeat":
                    break
            events.close()
            self.assertTrue(closed.wait(1))
            self.assertFalse(
                any(t.name == "drawing-response" for t in threading.enumerate())
            )
            self.assertEqual(len(calls), 1)

    def test_first_event_and_idle_ignore_ping_but_activity_does_not_extend_total(self):
        visible = sse({"choices": [{"index": 0, "delta": {"content": "<svg>"}}]})
        thought = sse(
            {"choices": [{"index": 0, "delta": {"reasoning_content": "hidden"}}]}
        )
        for first, delta, code in [
            (b"", b": keepalive\n\n", "FIRST_EVENT_TIMEOUT"),
            (visible, b": ping\n\n", "IDLE_TIMEOUT"),
            (visible, thought, "GENERATION_TIMEOUT"),
        ]:

            def drip(handler):
                handler.send_response(200)
                handler.send_header("Content-Type", "text/event-stream")
                handler.send_header("Connection", "close")
                handler.end_headers()
                handler.wfile.write(first)
                for _ in range(100):
                    handler.wfile.write(delta)
                    handler.wfile.flush()
                    time.sleep(0.01)

            meter = Meter()
            with (
                self.subTest(code=code),
                upstream(drip) as calls,
                patch.object(policy, "FIRST_EVENT_SECONDS", 0.20),
                patch.object(policy, "IDLE_SECONDS", 0.20),
            ):
                with self.assertRaises(intel.GenerationTimeout) as caught:
                    list(
                        intel.stream_upstream(
                            "/v1/chat/completions",
                            KEY,
                            1,
                            body={},
                            endpoint="openai",
                            headers={},
                            meter=meter,
                            seconds=0.55,
                        )
                    )
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(len(calls), 1)

    def test_preview_available_while_gateway_still_writes_accounting_tail(self):
        released = threading.Event()
        drained = threading.Event()

        def hold(handler):
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            wire = openai_wire().split(b"data: [DONE]")[0]
            handler.wfile.write(b"%x\r\n" % len(wire) + wire + b"\r\n")
            handler.wfile.flush()
            if released.wait(2):
                tail = sse(
                    {
                        "choices": [],
                        "usage": {"prompt_tokens": 37, "completion_tokens": 201},
                    }
                ) + sse("[DONE]")
                handler.wfile.write(b"%x\r\n" % len(tail) + tail + b"\r\n0\r\n\r\n")
                handler.wfile.flush()
                drained.set()

        with gateway(hold) as (calls, _):
            events = intel.run_events(ACTOR, "fixture-pat", {"model": LUNA})
            artifact = next(e for e in events if e["type"] == "artifact_ready")
            self.assertEqual(artifact["svg"], SVG)
            self.assertFalse(drained.is_set())
            released.set()
            result = list(events)[-1]["result"]
            self.assertTrue(drained.wait(0.5))
            self.assertTrue(result["complete"])
            self.assertEqual(result["usage"]["output_tokens"], 201)
            self.assertIsNone(result["tail_warning"])
            self.assertEqual(len(calls), 1)
