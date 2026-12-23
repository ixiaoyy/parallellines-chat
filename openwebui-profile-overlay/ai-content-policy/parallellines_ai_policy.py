"""ParallelLines Chat 服务端文本门禁；不调用外部审核或翻译服务。"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import unicodedata
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from starlette.responses import StreamingResponse

MAX_INPUT_BYTES = 256 * 1024
MAX_REPLY_BYTES = 2 * 1024 * 1024
MAX_REVIEW_SECONDS = 90
_LOG = logging.getLogger(__name__)
_ACTION_KEYS = frozenset(
    {
        "action_ids",
        "actions",
        "audio",
        "computer",
        "file_ids",
        "files",
        "filter_ids",
        "functions",
        "function_call",
        "image_url",
        "input_audio",
        "input_image",
        "input_file",
        "terminal_id",
        "tool_approval_resume",
        "tool_calls",
        "tool_choice",
        "tool_ids",
        "tool_servers",
        "tools",
        "previous_response_id",
        "skill_ids",
        "skill_tags",
        "conversation",
    }
)
_INACTIVE = (None, False, "", "none", [], {})
_REASONING_KEYS = frozenset({"reasoning", "reasoning_content", "reasoning_text", "logprobs"})
_TEXT_ROLES = frozenset({"assistant", "developer", "system", "user"})
_ACTION_TYPES = frozenset(
    {
        "tool",
        "tool_use",
        "tool_result",
        "function_call",
        "function_call_output",
        "computer_call",
        "computer_call_output",
        "web_search_call",
        "file_search_call",
        "code_interpreter_call",
        "image_generation_call",
        "input_audio",
        "input_file",
        "input_image",
        "image",
        "image_url",
        "document",
        "audio",
        "mcp_call",
        "mcp_list_tools",
        "mcp_approval_request",
        "reasoning.encrypted",
    }
)
_SAFE_EVENT = re.compile(r"[a-z][a-z0-9_.-]{0,100}\Z")
_PROVIDER_ERROR_CODES = frozenset(
    {
        "insufficient_user_quota",
        "insufficient_quota",
        "quota_exceeded",
        "insufficient_balance",
        "billing_hard_limit_reached",
        "rate_limit_exceeded",
        "rate_limited",
        "too_many_requests",
        "main_oauth_authorization_required",
        "invalid_api_key",
        "invalid_token",
        "unauthorized",
        "authentication_error",
        "model_not_found",
        "model_unavailable",
        "context_length_exceeded",
    }
)
_TEXT_PART_TYPES = ("text", "input_text", "output_text")
_RESPONSES_EVENTS = frozenset(
    {
        "response.created",
        "response.in_progress",
        "response.queued",
        "response.completed",
        "response.incomplete",
        "response.output_item.added",
        "response.output_item.done",
        "response.content_part.added",
        "response.content_part.done",
        "response.output_text.delta",
        "response.output_text.done",
        "response.refusal.delta",
        "response.refusal.done",
    }
)


def _normalize(text: str) -> str:
    """兼容全半角、大小写和零宽格式符；不翻译或改写待发送内容。"""
    return " ".join(
        "".join(
            char
            for char in unicodedata.normalize("NFKC", text).casefold()
            if unicodedata.category(char) != "Cf"
        ).split()
    )


def _load_words():
    """从随版本发布的本地资源加载中英词条；缺损时拒绝启动审核版。"""
    data = json.loads(Path(__file__).with_name("parallellines_ai_lexicon.json").read_text("utf-8"))
    rules = data["terms"]
    if set(rules) != {"zh", "en"} or any(not rules[key] for key in rules):
        raise RuntimeError("AI lexicon is incomplete")
    indexes = {}
    for lang, words in rules.items():
        normalized = {
            _normalize(word): f"{lang}-{index:03d}" for index, word in enumerate(words, 1)
        }
        if "" in normalized or len(normalized) != len(words):
            raise RuntimeError("AI lexicon contains empty or duplicate entries")
        pattern = "|".join(map(re.escape, sorted(normalized, key=len, reverse=True)))
        if lang == "en":
            # 拉丁词边界不把相邻汉字当作英文单词的一部分，也不误伤英文长词。
            pattern = rf"(?<![a-z0-9_])(?:{pattern})(?![a-z0-9_])"
        indexes[lang] = (re.compile(pattern), normalized)
    return data["version"], indexes


POLICY_VERSION, _WORDS = _load_words()


def _rule(text: str) -> str | None:
    normalized = _normalize(text)
    for pattern, ids in _WORDS.values():
        match = pattern.search(normalized)
        if match is not None:
            return ids[match.group()]
    return None


def _audit(decision: str, stage: str, rule: str, code: str, request, user):
    """日志格式不依赖原生审计是否开启；不记录匹配词、对话和上游正文。"""
    state = getattr(request, "state", None)
    trace = getattr(state, "audit_request_id", "")
    if not (isinstance(trace, str) and re.fullmatch(r"[0-9a-f-]{36}", trace)):
        trace = getattr(state, "pl_ai_request_id", "")
        if not trace and state is not None:
            trace = state.pl_ai_request_id = str(uuid4())
    actor = getattr(user, "id", "")
    _LOG.info(
        "ai_policy decision=%s version=%s stage=%s rule=%s code=%s request_id=%s actor_id=%s",
        decision,
        POLICY_VERSION,
        stage,
        rule,
        code,
        trace,
        actor if isinstance(actor, str) and re.fullmatch(r"[0-9a-f-]{36}", actor) else "",
    )


def _reject(code: str, stage: str, rule: str, *, request=None, user=None, status=403):
    """拒绝本次生成；客户端只得到稳定错误码和可展示的安全提示。"""
    _audit("block", stage, rule, code, request, user)
    message = {
        "ai_content_blocked": "内容未通过审核，请调整后再试。",
        "ai_action_not_allowed": "当前审核模式不支持该连接、工具或内容类型。",
        "ai_input_too_large": "消息超过审核上限，请缩短后再试。",
        "ai_response_unreviewable": "暂时无法安全展示这条回复。",
    }[code]
    raise HTTPException(status_code=status, detail={"code": code, "message": message})


def deny_action(rule: str, *, request=None, user=None):
    """在任何工具、未经审核的代理或浏览器直连执行前拒绝。"""
    _reject("ai_action_not_allowed", "action", rule, request=request, user=user)


def require_reviewed_model(request, model, user):
    """禁止已知无法经过文本出口审核或会自行运行工具的模型路径。"""
    meta = (model.get("info") or {}).get("meta") or {}
    if (
        getattr(request.state, "direct", False)
        or model.get("direct")
        or model.get("pipe")
        or model.get("pipeline")
        or model.get("owned_by") in ("ollama", "arena")
        or meta.get("knowledge")
    ):
        deny_action("unreviewed_model", request=request, user=user)


def _scan(value, stage, *, request, user):
    pending = [value]
    remaining = MAX_INPUT_BYTES if stage == "input" else MAX_REPLY_BYTES
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            try:
                remaining -= len(item.encode("utf-8"))
            except UnicodeEncodeError:
                _reject(
                    "ai_content_blocked",
                    stage,
                    "invalid_unicode",
                    request=request,
                    user=user,
                    status=422,
                )
            if remaining < 0:
                if stage == "input":
                    _reject(
                        "ai_input_too_large",
                        stage,
                        "text_bytes",
                        request=request,
                        user=user,
                        status=413,
                    )
                _reject(
                    "ai_response_unreviewable",
                    stage,
                    "text_bytes",
                    request=request,
                    user=user,
                    status=502,
                )
            rule = _rule(item)
            if rule is not None:
                _reject("ai_content_blocked", stage, rule, request=request, user=user, status=422)
        elif isinstance(item, dict):
            kind = item.get("type")
            if isinstance(kind, str) and kind in _ACTION_TYPES:
                deny_action("action_content_type", request=request, user=user)
            role = item.get("role")
            if (
                "content" in item
                and role is not None
                and (not isinstance(role, str) or role not in _TEXT_ROLES)
            ):
                deny_action("action_role", request=request, user=user)
            if any(item.get(key) not in _INACTIVE for key in _ACTION_KEYS):
                deny_action("action_fields", request=request, user=user)
            if stage == "output" and any(
                item.get(key) not in _INACTIVE for key in ("event", "selected_model_id")
            ):
                # Open WebUI 会把 event 转发给浏览器；供应商不能用它触发客户端动作。
                deny_action("output_control", request=request, user=user)
            if stage == "output" and isinstance(item.get("content"), list):
                rule = _rule(_text_parts(item["content"]))
                if rule is not None:
                    _reject(
                        "ai_content_blocked", stage, rule, request=request, user=user, status=422
                    )
            pending.extend(item)
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)


def _text_parts(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            item["text"]
            for item in content
            if isinstance(item, dict) and isinstance(item.get("text"), str)
        )
    return ""


def _review_content(content, *, request, user):
    """只将已知文本段送入生成链，并拦截同一条消息中跨段命中的词。"""
    if content is None or isinstance(content, str):
        return
    if not isinstance(content, list) or any(
        not isinstance(part, dict)
        or part.get("type") not in _TEXT_PART_TYPES
        or not isinstance(part.get("text"), str)
        for part in content
    ):
        deny_action("non_text_message", request=request, user=user)
    _scan(_text_parts(content), "input", request=request, user=user)


def review_input(payload, *, request=None, user=None, dispatch=False):
    """审核最终模型正文及拼接文本，覆盖中英混写、消息历史和自动任务。"""
    if not isinstance(payload, dict):
        _reject(
            "ai_content_blocked", "input", "invalid_payload", request=request, user=user, status=422
        )
    model_item = payload.get("model_item")
    if isinstance(model_item, dict) and model_item.get("direct"):
        deny_action("browser_direct", request=request, user=user)
    features = payload.get("features")
    if features and (not isinstance(features, dict) or any(features.values())):
        deny_action("active_features", request=request, user=user)
    _scan(payload, "input", request=request, user=user)
    for key in ("messages", "input", "system"):
        value = payload.get(key)
        if isinstance(value, list):
            _scan(_text_parts(value), "input", request=request, user=user)
            for part in value:
                if isinstance(part, dict):
                    if "content" in part:
                        _review_content(part["content"], request=request, user=user)
                    elif part.get("type") not in _TEXT_PART_TYPES or not isinstance(
                        part.get("text"), str
                    ):
                        deny_action("non_text_input", request=request, user=user)
                else:
                    deny_action("non_text_input", request=request, user=user)
        elif value is not None and not isinstance(value, str):
            deny_action("non_text_input", request=request, user=user)
    if dispatch:
        _audit("allow", "input", "text_policy", "ok", request, user)


def _strip_reasoning(data):
    """清除已知的非用户可见推理字段；不给工具帧或附件任何输出豁免。"""
    if isinstance(data, dict):
        if data.get("type") == "reasoning":
            return {"type": "reasoning", **({"id": data["id"]} if "id" in data else {})}
        return {
            key: _strip_reasoning(value)
            for key, value in data.items()
            if key not in _REASONING_KEYS
        }
    if isinstance(data, list):
        return [_strip_reasoning(item) for item in data]
    return data


async def _read_bounded(chunks, *, request, user) -> bytearray:
    data = bytearray()
    async with asyncio.timeout(MAX_REVIEW_SECONDS):
        async for chunk in chunks:
            if isinstance(chunk, str):
                chunk = chunk.encode("utf-8")
            if len(data) + len(chunk) > MAX_REPLY_BYTES:
                _reject(
                    "ai_response_unreviewable",
                    "output",
                    "wire_bytes",
                    request=request,
                    user=user,
                    status=502,
                )
            data.extend(chunk)
    return data


def _decoded(body):
    return json.loads(body.decode("utf-8"))


def _json_frames(body):
    """解析整条 SSE；只返回可审查的 JSON 事件，不透传上游注释、任意 id 或字段。"""
    text = body.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    for event_block in re.split(r"\n\n+", text):
        data = []
        event_name = None
        for line in event_block.split("\n"):
            name, _, value = line.partition(":")
            if name == "data":
                data.append(value.lstrip(" "))
            elif name == "event":
                event_name = value.strip()
                if not _SAFE_EVENT.fullmatch(event_name):
                    raise ValueError("Unreviewable SSE event")
        if not data:
            continue
        payload = "\n".join(data)
        yield event_name, "[DONE]" if payload == "[DONE]" else json.loads(payload)


async def review_stream(chunks, headers, *, request, user) -> StreamingResponse:
    """缓冲、拼接并审核多帧后才交给 Chat 存储和浏览器；失败时整条不展示。"""
    try:
        body = await _read_bounded(chunks, request=request, user=user)
        outgoing = []
        fragments = {}
        completed = False
        for event_name, frame in _json_frames(body):
            if frame == "[DONE]":
                completed = True
                outgoing.append("data: [DONE]\n\n")
                break
            if not isinstance(frame, dict):
                raise ValueError("Expected a JSON event")
            event_type = frame.get("type") or event_name or ""
            if not isinstance(event_type, str):
                raise ValueError("Unreviewable SSE type")
            if event_type in ("error", "response.failed") or frame.get("error"):
                raise ValueError("Provider returned a stream error")
            if event_type in ("response.completed", "response.incomplete"):
                completed = True
            if event_type.startswith("response.reasoning"):
                continue
            if event_type not in _RESPONSES_EVENTS and not (
                event_type in ("", "message", "chat.completion.chunk")
                and isinstance(frame.get("choices"), list)
            ):
                deny_action("unreviewed_stream_event", request=request, user=user)
            sanitized = _strip_reasoning(frame)
            _scan(sanitized, "output", request=request, user=user)
            if event_type in ("response.output_text.delta", "response.refusal.delta"):
                index = (event_type, sanitized.get("output_index", 0))
                fragments.setdefault(index, []).append(sanitized.get("delta", ""))
            for choice in sanitized.get("choices", []):
                index = ("choice", choice.get("index", 0))
                if choice.get("finish_reason"):
                    completed = True
                delta = choice.get("delta") or {}
                fragments.setdefault(index, []).append(_text_parts(delta.get("content")))
                fragments[index].append(delta.get("refusal") or "")
            serialized = json.dumps(
                sanitized, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            )
            # 原生 Chat 按单条 data 行消费迭代器，直连接口仍需要完整的 SSE 格式。
            if event_name:
                outgoing.append(f"event: {event_name}\n")
            outgoing.append(f"data: {serialized}\n\n")
        if not completed or not outgoing:
            raise ValueError("Incomplete provider stream")
        for parts in fragments.values():
            _scan("".join(parts), "output", request=request, user=user)
    except (ValueError, TypeError, AttributeError, RecursionError, TimeoutError):
        _reject(
            "ai_response_unreviewable",
            "output",
            "invalid_stream",
            request=request,
            user=user,
            status=502,
        )
    finally:
        close = getattr(chunks, "aclose", None)
        if close is not None:
            await close()

    async def emit() -> AsyncIterator[str]:
        for event in outgoing:
            yield event

    # 重新编码后的帧不继承供应商的长度、编码、Cookie 或任何私有响应头。
    _audit("allow", "output", "text_policy", "ok", request, user)
    return StreamingResponse(
        emit(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            **{key: value for key, value in headers.items() if key.lower() == "x-accel-buffering"},
        },
    )


async def review_json(response, *, request, user):
    """审核非流式模型回复及标题、标签等后台生成结果。"""
    try:
        raw = await _read_bounded(response.content.iter_chunked(16384), request=request, user=user)
        body = _strip_reasoning(_decoded(raw))
        if (
            not isinstance(body, dict)
            or not ({"choices", "output"} & body.keys())
            or body.get("error")
        ):
            raise ValueError("Unreviewable model result")
        _scan(body, "output", request=request, user=user)
        for choice in body.get("choices", []):
            _scan(
                _text_parts((choice.get("message") or {}).get("content")),
                "output",
                request=request,
                user=user,
            )
        for item in body.get("output", []):
            _scan(_text_parts(item.get("content")), "output", request=request, user=user)
    except (ValueError, TypeError, AttributeError, RecursionError, TimeoutError):
        _reject(
            "ai_response_unreviewable",
            "output",
            "invalid_json",
            request=request,
            user=user,
            status=502,
        )
    _audit("allow", "output", "text_policy", "ok", request, user)
    return body


async def safe_provider_error(response):
    """保留可识别的上游错误码，不向界面和审计传供应商正文或敏感头。"""
    code = "ai_provider_error"
    try:
        async with asyncio.timeout(5):
            raw = await response.content.read(8192)
        payload = _decoded(raw)
        original = payload.get("error", payload)
        candidate = original.get("code") or original.get("type")
        if isinstance(candidate, str) and candidate in _PROVIDER_ERROR_CODES:
            code = candidate
        elif type(candidate) is int and 400 <= candidate <= 599:
            code = candidate
    except (ValueError, AttributeError, TimeoutError):
        # 某些供应商返回非 JSON 或大错误页；状态码保持真实，正文统一为安全提示。
        pass
    return {"error": {"code": code, "message": "模型服务未能完成本次请求。"}}


def retry_headers(response):
    """只放行合法的重试间隔，不把供应商任意返回头交给用户。"""
    return {
        key: value
        for key, value in response.headers.items()
        if key.lower() in ("retry-after", "retry-after-ms") and re.fullmatch(r"[0-9]{1,10}", value)
    }


def private_dialogue_path(path: str) -> bool:
    """让原生审计保留这些入口的请求状态，但不采集对话正文。"""
    return path.startswith(
        (
            "/api/chat/",
            "/api/message",
            "/api/v1/chat",
            "/api/v1/message",
            "/api/v1/tasks/",
            "/openai/",
            "/ollama/",
        )
    )
