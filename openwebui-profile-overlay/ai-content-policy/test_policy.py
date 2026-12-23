import ast
import importlib.util
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import parallellines_ai_policy as policy
from fastapi import HTTPException
from starlette.responses import JSONResponse, StreamingResponse

HERE = Path(__file__).parent


def text_payload(text):
    return {"model": "allowed_fixture_model", "messages": [{"role": "user", "content": text}]}


async def chunks(*items):
    for item in items:
        yield item


def event(payload, name=None):
    line = f"event: {name}\n" if name else ""
    return f"{line}data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def delta(text="", **extra):
    return {"choices": [{"index": 0, "delta": {"content": text}, **extra}]}


class PolicyTests(unittest.IsolatedAsyncioTestCase):
    def test_language_matching_works_without_translation(self):
        for text in (
            "傻逼",
            "你媽的",
            "这句是ＦＵＣＫ！",
            "中英混写sh\u200bit不应放行",
            "SON of   a bitch",
        ):
            with self.subTest(text=text), self.assertRaises(HTTPException) as error:
                policy.review_input(text_payload(text))
            self.assertEqual(error.exception.detail["code"], "ai_content_blocked")
        for text in (
            "结构刚度怎么算？",
            "我妈比我高",
            "assessment and assistance",
            "A normal translation.",
        ):
            policy.review_input(text_payload(text))

    def test_search_or_tools_never_enabled_by_safe_language(self):
        for change in (
            {"tools": [{"type": "function"}]},
            {"features": {"web_search": True}},
            {"model_item": {"direct": True}},
            {"previous_response_id": "hidden-history"},
            {
                "messages": [
                    {"role": "user", "content": [{"type": "input_image", "image_url": "x"}]}
                ]
            },
        ):
            with self.assertRaises(HTTPException) as error:
                policy.review_input({**text_payload("正常文本"), **change})
            self.assertEqual(error.exception.detail["code"], "ai_action_not_allowed")

    def test_model_context_cannot_enable_direct_or_pipeline(self):
        for model in (
            {"owned_by": "ollama"},
            {"direct": True},
            {"pipe": True},
            {"pipeline": {"type": "filter"}},
            {"info": {"meta": {"knowledge": ["secret"]}}},
        ):
            with self.assertRaises(HTTPException) as error:
                policy.require_reviewed_model(SimpleNamespace(state=SimpleNamespace()), model, None)
            self.assertEqual(error.exception.status_code, 403)

    def test_input_checks_across_parts_and_preserves_normal_text(self):
        mixed = {
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": "SH"},
                        {"type": "input_text", "text": "IT"},
                    ],
                }
            ],
            "instructions": "Answer in two sentences.",
        }
        with self.assertRaises(HTTPException) as error:
            policy.review_input(mixed)
        self.assertEqual(error.exception.status_code, 422)
        checked = text_payload("你好，please summarize.")
        policy.review_input(checked)
        self.assertEqual(checked["messages"][0]["content"], "你好，please summarize.")

    def test_audit_does_not_emit_message_or_matched_word(self):
        request = SimpleNamespace(state=SimpleNamespace())
        private_text = "PRIVATE-SENTINEL 傻逼"
        with self.assertLogs(policy._LOG, level="INFO") as logs:
            with self.assertRaises(HTTPException) as error:
                policy.review_input(text_payload(private_text), request=request)
        entry = logs.output[0]
        self.assertIn(policy.POLICY_VERSION, entry)
        self.assertIn(request.state.pl_ai_request_id, entry)
        self.assertIn("decision=block", entry)
        for value in ("PRIVATE-SENTINEL", "傻逼"):
            self.assertNotIn(value, entry)
            self.assertNotIn(value, error.exception.detail["message"])

    async def test_stream_does_not_release_either_half_of_word(self):
        pieces = (event(delta("傻")), event(delta("逼")), event(delta(finish_reason="stop")))
        with self.assertRaises(HTTPException) as error:
            await policy.review_stream(chunks(*pieces), {}, request=None, user=None)
        self.assertEqual(error.exception.detail["code"], "ai_content_blocked")
        pieces = (
            event(
                {"type": "response.output_text.delta", "delta": "fu"}, "response.output_text.delta"
            ),
            event(
                {"type": "response.output_text.delta", "delta": "ck"}, "response.output_text.delta"
            ),
            event({"type": "response.completed"}, "response.completed"),
        )
        with self.assertRaises(HTTPException) as error:
            await policy.review_stream(chunks(*pieces), {}, request=None, user=None)
        self.assertEqual(error.exception.detail["code"], "ai_content_blocked")

    async def test_stream_keeps_clean_frames_and_omits_internal_reasoning(self):
        wire = (
            ": upstream keepalive\n\n"
            + event(
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": "正常文本", "reasoning_content": "PRIVATE"},
                        }
                    ]
                }
            )
            + event(delta(finish_reason="stop"))
            + "data: [DONE]\n\n"
        ).encode()
        at = wire.index("正".encode()) + 1  # 一个 UTF-8 字符被网络分割。
        response = await policy.review_stream(
            chunks(wire[:at], wire[at:]),
            {"Set-Cookie": "SECRET", "Content-Length": "300"},
            request=None,
            user=None,
        )
        result = "".join([part async for part in response.body_iterator])
        self.assertIn("正常文本", result)
        self.assertIn("[DONE]", result)
        self.assertNotIn("PRIVATE", result)
        self.assertNotIn("Set-Cookie", response.headers)
        self.assertNotIn("Content-Length", response.headers)

    async def test_incomplete_or_unknown_stream_does_not_appear_successful(self):
        frames = chunks(event(delta("正常文本")))
        with self.assertRaises(HTTPException) as error:
            await policy.review_stream(frames, {}, request=None, user=None)
        self.assertEqual(error.exception.detail["code"], "ai_response_unreviewable")
        frames = chunks(event({"type": "response.function_call_arguments.delta", "delta": "x"}))
        with self.assertRaises(HTTPException) as error:
            await policy.review_stream(frames, {}, request=None, user=None)
        self.assertEqual(error.exception.detail["code"], "ai_action_not_allowed")

    async def test_responses_events_keep_native_data_lines_and_reject_custom_client_actions(self):
        source = chunks(
            event(
                {"type": "response.output_text.delta", "delta": "正常文本"},
                "response.output_text.delta",
            ),
            event({"type": "response.completed"}, "response.completed"),
        )
        response = await policy.review_stream(source, {}, request=None, user=None)
        outgoing = [part async for part in response.body_iterator]
        self.assertEqual(outgoing[0], "event: response.output_text.delta\n")
        self.assertEqual(json.loads(outgoing[1].removeprefix("data: "))["delta"], "正常文本")
        source = chunks(event({**delta("正常文本"), "event": {"type": "external_action"}}))
        with self.assertRaises(HTTPException) as error:
            await policy.review_stream(source, {}, request=None, user=None)
        self.assertEqual(error.exception.detail["code"], "ai_action_not_allowed")

    async def test_provider_error_keeps_machine_code_without_raw_body(self):
        fake = SimpleNamespace(
            content=SimpleNamespace(
                read=AsyncMock(
                    return_value=(
                        b'{"error":{"code":"insufficient_user_quota","message":"PRIVATE"}}'
                    )
                )
            )
        )
        payload = await policy.safe_provider_error(fake)
        self.assertEqual(payload["error"]["code"], "insufficient_user_quota")
        self.assertNotIn("PRIVATE", json.dumps(payload))
        fake.content.read.return_value = b'{"error":{"code":"Private-Token-Like-Code"}}'
        self.assertEqual(
            (await policy.safe_provider_error(fake))["error"]["code"], "ai_provider_error"
        )

    async def test_nonstream_text_and_auxiliary_results_are_checked(self):
        fake = SimpleNamespace(
            content=SimpleNamespace(
                iter_chunked=lambda _: chunks(
                    json.dumps(
                        {
                            "choices": [
                                {"message": {"content": "测试标题", "reasoning_content": "PRIVATE"}}
                            ]
                        }
                    ).encode()
                )
            )
        )
        body = await policy.review_json(fake, request=None, user=None)
        self.assertEqual(body["choices"][0]["message"], {"content": "测试标题"})
        fake.content.iter_chunked = lambda _: chunks(
            json.dumps({"choices": [{"message": {"content": "标题FUＣK！"}}]}).encode()
        )
        with self.assertRaises(HTTPException) as error:
            await policy.review_json(fake, request=None, user=None)
        self.assertEqual(error.exception.detail["code"], "ai_content_blocked")


SOURCE_ROOT = os.environ.get("AI_POLICY_CHAT_SOURCE")


@unittest.skipUnless(SOURCE_ROOT, "set AI_POLICY_CHAT_SOURCE to the existing locked checkout")
class AppliedRoutesTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("policy_overlay_apply", HERE / "apply.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        root = Path(SOURCE_ROOT)
        module.apply(root, check=True)
        cls.sources = module.render(root)

    def route(self, relative, name, namespace=None):
        """编译锁定上游上的真实已修改入口，用隔离依赖替代模型和账号存储。"""
        source = self.sources["backend/open_webui/" + relative].decode()
        function = next(
            node for node in ast.parse(source).body if getattr(node, "name", None) == name
        )
        function.decorator_list = []
        globals_ = {
            "pl_ai_policy": policy,
            "Depends": lambda unused: None,
            "get_verified_user": object(),
            "get_async_session": object(),
            **(namespace or {}),
        }
        tree = ast.Module(
            body=[ast.parse("from __future__ import annotations").body[0], function],
            type_ignores=[],
        )
        exec(compile(ast.fix_missing_locations(tree), relative, "exec"), globals_)
        return globals_[name]

    async def test_main_and_auxiliary_dispatch_refuse_before_their_runtime_dependencies(self):
        request = SimpleNamespace(state=SimpleNamespace())
        for relative, function, payload in (
            ("main.py", "chat_completion", text_payload("你好FUCK!")),
            ("utils/chat.py", "generate_chat_completion", text_payload("傻逼")),
            (
                "main.py",
                "chat_completion",
                {**text_payload("safe"), "model_item": {"direct": True}},
            ),
            ("routers/openai.py", "generate_chat_completion", text_payload("有fuck。")),
        ):
            with self.assertRaises(HTTPException):
                await self.route(relative, function)(request, payload, None)
        dangerous = self.route("utils/middleware.py", "execute_tool_call")
        with self.assertRaises(HTTPException) as error:
            await dangerous({}, {}, AsyncMock(), {})
        self.assertEqual(error.exception.detail["code"], "ai_action_not_allowed")

    async def test_chat_discovery_and_file_context_cannot_call_plugins(self):
        request = SimpleNamespace(state=SimpleNamespace())
        discover = self.route("functions.py", "get_function_models")
        self.assertEqual(await discover(request), [])
        files = self.route("utils/middleware.py", "chat_completion_files_handler")
        ordinary = text_payload("普通文本")
        self.assertEqual(await files(request, ordinary, {}, None), (ordinary, {"sources": []}))
        with self.assertRaises(HTTPException) as error:
            await files(request, {"metadata": {"files": [{"type": "file"}]}}, {}, None)
        self.assertEqual(error.exception.detail["code"], "ai_action_not_allowed")
        middleware = self.sources["backend/open_webui/utils/middleware.py"]
        self.assertIn(b"payload_tools = []", middleware)
        self.assertIn(b"use_builtin_tools = False", middleware)

    async def test_native_responses_handler_checks_egress_and_preserves_model_status(self):
        fake_input = SimpleNamespace(
            model="allowed_fixture_model",
            model_dump=lambda **_: {
                "model": "allowed_fixture_model",
                "input": "正常文本",
                "stream": False,
            },
        )
        request = SimpleNamespace(
            state=SimpleNamespace(),
            app=SimpleNamespace(
                state=SimpleNamespace(OPENAI_MODELS={"allowed_fixture_model": {"urlIdx": 0}})
            ),
        )
        request_upstream = AsyncMock()
        publish_error = AsyncMock()
        cleanup = AsyncMock()
        generate = self.route(
            "routers/openai.py",
            "responses",
            {
                "HTTPException": HTTPException,
                "JSONResponse": JSONResponse,
                "JSONCodec": json,
                "check_model_access": AsyncMock(),
                "Models": SimpleNamespace(get_model_by_id=AsyncMock()),
                "BYPASS_MODEL_ACCESS_CONTROL": False,
                "get_openai_connection": AsyncMock(
                    return_value=("https://fixture.invalid", "", {})
                ),
                "strip_provider_model_prefix": lambda model, _: model,
                "get_headers_and_cookies": AsyncMock(return_value=({}, {})),
                "get_session": AsyncMock(return_value=SimpleNamespace(request=request_upstream)),
                "get_client_timeout": lambda **_: None,
                "AIOHTTP_CLIENT_SESSION_SSL": True,
                "cleanup_response": cleanup,
                "publish_model_provider_request_failed": publish_error,
                "_clean_proxy_headers": dict,
            },
        )
        wire = (
            event({"type": "response.output_text.delta", "delta": "正常文本"})
            + event({"type": "response.completed"})
        ).encode()
        request_upstream.return_value = SimpleNamespace(
            status=200,
            headers={"Content-Type": "text/event-stream"},
            content=SimpleNamespace(iter_chunked=lambda _: chunks(wire)),
        )
        result = await generate(request, fake_input)
        self.assertIsInstance(result, StreamingResponse)
        self.assertIn("正常文本", "".join([part async for part in result.body_iterator]))
        cleanup.assert_awaited_once()

        request_upstream.return_value = SimpleNamespace(
            status=403,
            headers={},
            content=SimpleNamespace(
                read=AsyncMock(
                    return_value=(
                        b'{"error":{"code":"insufficient_user_quota","message":"PRIVATE"}}'
                    )
                )
            ),
        )
        result = await generate(request, fake_input)
        self.assertEqual(result.status_code, 403)
        self.assertEqual(json.loads(result.body)["error"]["code"], "insufficient_user_quota")
        self.assertNotIn("PRIVATE", str(publish_error.await_args))

        request_upstream.reset_mock()
        fake_input.model_dump = lambda **_: {
            "model": "allowed_fixture_model",
            "input": "message with FUCK",
        }
        with self.assertRaises(HTTPException) as error:
            await generate(request, fake_input)
        self.assertEqual(error.exception.detail["code"], "ai_content_blocked")
        request_upstream.assert_not_awaited()

    async def test_native_chat_preserves_normal_text_and_blocks_pipeline_model(self):
        models = {"allowed_fixture_model": {"urlIdx": 0}}
        request = SimpleNamespace(
            state=SimpleNamespace(),
            app=SimpleNamespace(state=SimpleNamespace(OPENAI_MODELS=models)),
        )
        posted = AsyncMock(
            return_value=SimpleNamespace(
                status=200,
                headers={},
                content=SimpleNamespace(
                    iter_chunked=lambda _: chunks(
                        json.dumps({"choices": [{"message": {"content": "正常回复"}}]}).encode()
                    )
                ),
            )
        )
        generate = self.route(
            "routers/openai.py",
            "generate_chat_completion",
            {
                "HTTPException": HTTPException,
                "JSONCodec": json,
                "Config": SimpleNamespace(get=AsyncMock(return_value=True)),
                "Models": SimpleNamespace(get_model_by_id=AsyncMock(return_value=None)),
                "check_model_access": AsyncMock(),
                "BYPASS_MODEL_ACCESS_CONTROL": False,
                "get_openai_connection": AsyncMock(
                    return_value=("https://fixture.invalid", "", {})
                ),
                "strip_provider_model_prefix": lambda model, _: model,
                "is_openai_new_model": lambda _: False,
                "get_headers_and_cookies": AsyncMock(return_value=({}, {})),
                "get_session": AsyncMock(return_value=SimpleNamespace(request=posted)),
                "get_client_timeout": lambda **_: None,
                "AIOHTTP_CLIENT_SESSION_SSL": True,
                "cleanup_response": AsyncMock(),
            },
        )
        normal = await generate(request, text_payload("正常提问"))
        self.assertEqual(normal["choices"][0]["message"]["content"], "正常回复")
        self.assertTrue(posted.await_args.kwargs["url"].endswith("/chat/completions"))

        posted.reset_mock()
        models["allowed_fixture_model"]["pipeline"] = {"type": "filter"}
        with self.assertRaises(HTTPException) as error:
            await generate(request, text_payload("正常提问"))
        self.assertEqual(error.exception.detail["code"], "ai_action_not_allowed")
        posted.assert_not_awaited()
