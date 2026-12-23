"""Apply the opt-in, backend-only policy to the verified Chat v0.12.5 baseline."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = Path("backend/open_webui")
RUNTIME_FILES = ("parallellines_ai_policy.py", "parallellines_ai_lexicon.json")
IMPORT = "from open_webui.utils import parallellines_ai_policy as pl_ai_policy\n"


def _function(source, name):
    match = [
        node
        for node in ast.parse(source).body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == name
    ]
    if len(match) != 1:
        raise ValueError(f"ai_policy_function_changed:{name}")
    return match[0]


def _splice(source, start, end, replacement):
    lines = source.splitlines(keepends=True)
    return "".join(lines[:start] + [replacement] + lines[end:])


def _guard(source, name, statement, *, deny=False):
    """在实际入口的首条语句加门禁；禁用入口保留原签名与路由。"""
    node = _function(source, name)
    first = node.body[1 if ast.get_docstring(node) is not None else 0].lineno - 1
    return _splice(source, first, node.end_lineno if deny else first, f"    {statement}\n")


def _once(source, before, after):
    if source.count(before) != 1:
        raise ValueError("ai_policy_anchor_changed")
    return source.replace(before, after, 1)


def _module_import(source):
    tree = ast.parse(source)
    start = 1 if ast.get_docstring(tree) is not None else 0
    while isinstance(tree.body[start], ast.ImportFrom) and tree.body[start].module == "__future__":
        start += 1
    line = tree.body[start].lineno - 1
    return _splice(source, line, line, IMPORT)


def patch_main(source):
    entry = "pl_ai_policy.review_input(form_data, request=request, user=user)"
    source = _guard(source, "chat_completion", entry)
    source = _guard(source, "chat_completed", entry)
    for name in (
        "chat_action",
        "resolve_chat_message_tool_call",
        "count_message_tokens",
        "generate_messages",
        "passthrough_anthropic_messages",
    ):
        source = _guard(
            source,
            name,
            f"pl_ai_policy.deny_action('{name}', request=request, user=user)",
            deny=True,
        )
    return source


def patch_chat(source):
    source = _guard(
        source,
        "generate_direct_chat_completion",
        "pl_ai_policy.deny_action('browser_direct', request=request, user=user)",
        deny=True,
    )
    source = _guard(
        source,
        "generate_chat_completion",
        "pl_ai_policy.review_input(form_data, request=request, user=user)",
    )
    source = _once(
        source,
        "    log.debug('generate_chat_completion: %s', form_data)\n",
        "",
    )
    return _once(
        source,
        "    # 免费入口只允许原生可信网关路由",
        "    pl_ai_policy.require_reviewed_model(request, model, user)\n\n"
        "    # 免费入口只允许原生可信网关路由",
    )


def patch_middleware(source):
    source = _guard(
        source,
        "process_chat_payload",
        "pl_ai_policy.review_input(form_data, request=request, user=user)\n"
        "    pl_ai_policy.require_reviewed_model(request, model, user)",
    )
    source = _guard(
        source, "execute_tool_call", "pl_ai_policy.deny_action('native_tool')", deny=True
    )
    source = _once(source, "    log.debug('form_data: %s', form_data)\n", "")
    # 原生只在 payload_tools 为 None 时解析工具；普通文本不应被默认注入的工具拦下。
    source = _once(
        source,
        "    payload_tools = form_data.get('tools', None)  # snapshot before filters\n",
        "    payload_tools = []  # Strict text-only policy: skip native tool resolution.\n",
    )
    source = _once(
        source,
        "    use_builtin_tools = is_note_chat or (\n"
        "        bool(metadata.get('session_id'))\n"
        "        and metadata.get('params', {}).get('function_calling') != 'legacy'\n"
        "        and (model.get('info', {}).get('meta', {}).get('capabilities') or {}).get('builtin_tools', True)\n"
        "    )\n",
        "    use_builtin_tools = False\n",
    )
    source = _guard(
        source,
        "chat_completion_files_handler",
        "if (body.get('metadata') or {}).get('files'):\n"
        "        pl_ai_policy.deny_action('file_context', request=request, user=user)\n"
        "    return body, {'sources': []}",
        deny=True,
    )
    for name in (
        "chat_completion_tools_handler",
        "chat_web_search_handler",
        "chat_image_generation_handler",
    ):
        source = _guard(
            source,
            name,
            f"pl_ai_policy.deny_action('{name}', request=request, user=user)",
            deny=True,
        )
    return source


def patch_functions(source):
    # 原生发现 Pipe 模型名称时就会加载 Python；不能只在用户选中后拦截。
    source = _guard(source, "get_function_models", "return []", deny=True)
    return _guard(
        source,
        "generate_function_chat_completion",
        "pl_ai_policy.deny_action('function_pipe', request=request, user=user)",
        deny=True,
    )


def patch_filters(source):
    return _guard(
        source,
        "process_filter_functions",
        "if filter_functions:\n"
        "        pl_ai_policy.deny_action('function_filter', request=request)",
    )


def patch_pipelines(source):
    anchor = "    sorted_filters = get_sorted_filters(model_id, models)\n"
    if source.count(anchor) != 2:
        raise ValueError("ai_policy_pipeline_anchors_changed")
    return source.replace(
        anchor,
        anchor + "    if sorted_filters:\n"
        "        pl_ai_policy.deny_action('external_pipeline', request=request, user=user)\n",
    )


def patch_audit(source):
    return _once(
        source,
        "        capture_body = not (\n            request.url.path.startswith",
        "        capture_body = not (\n"
        "            pl_ai_policy.private_dialogue_path(request.url.path)\n"
        "            or request.url.path.startswith",
    )


def patch_ollama(source):
    for name in (
        "generate_completion",
        "generate_chat_completion",
        "generate_openai_completion",
        "generate_openai_chat_completion",
        "generate_anthropic_messages",
        "generate_responses",
    ):
        source = _guard(
            source,
            name,
            "pl_ai_policy.deny_action('unreviewed_ollama', request=request)",
            deny=True,
        )
    return source


def _proxy_response(requested_model, *, convert):
    # 保留原生账户、用量和上游失败事件，只替换发给客户端或日志的原始返回正文。
    return f"""        if r.status >= 400:
            error = await pl_ai_policy.safe_provider_error(r)
            retry_headers = pl_ai_policy.retry_headers(r)
            await publish_model_provider_request_failed(
                request, actor=user, provider='openai-compatible', base_url=url, api_key=key,
                status=r.status, requested_model={requested_model}, upstream_error=error,
            )
            return JSONResponse(status_code=r.status, content=error, headers=retry_headers)

        if 'text/event-stream' in r.headers.get('Content-Type', ''):
            return await pl_ai_policy.review_stream(
                r.content.iter_chunked(16384), _clean_proxy_headers(r.headers), request=request, user=user,
            )
        result = await pl_ai_policy.review_json(r, request=request, user=user)
        return {"convert_responses_result(result) if is_responses else result" if convert else "result"}
    except HTTPException:
        raise
    except Exception as exc:
        log.warning('Audited model transport failed: %s', type(exc).__name__)
        raise HTTPException(status_code=502, detail=ERROR_MESSAGES.SERVER_CONNECTION_ERROR) from None
    finally:
        await cleanup_response(r)
"""


def patch_provider(source, name, *, chat):
    node = _function(source, name)
    lines = source.splitlines(keepends=True)
    body = "".join(lines[node.lineno - 1 : node.end_lineno])
    if chat:
        body = _once(
            body,
            "    if model:\n        idx = model['urlIdx']\n",
            "    if model:\n"
            "        pl_ai_policy.require_reviewed_model(request, model, user)\n"
            "        idx = model['urlIdx']\n",
        )
    else:
        body = _once(
            body,
            "        if model_id in models:\n            idx = models[model_id]['urlIdx']\n",
            "        if model_id not in models:\n"
            "            raise HTTPException(status_code=404, detail='Model not found')\n"
            "        model = models[model_id]\n"
            "        pl_ai_policy.require_reviewed_model(request, model, user)\n"
            "        idx = model['urlIdx']\n"
            "    else:\n"
            "        raise HTTPException(status_code=404, detail='Model not found')\n",
        )
    anchor = (
        "    payload = JSONCodec.dumps(payload)\n"
        if chat
        else "    body = JSONCodec.dumps(payload)\n"
    )
    body = _once(
        body,
        anchor,
        "    pl_ai_policy.review_input(payload, request=request, user=user, dispatch=True)\n"
        + anchor,
    )
    body = body.replace("    streaming = False\n", "", 1)
    if chat:
        body = _once(body, "    response = None\n", "")
    head, separator, _ = body.partition("        # Check if response is SSE\n")
    if not separator or "r = await session.request(" not in head:
        raise ValueError("ai_policy_provider_response_changed")
    body = head + _proxy_response(
        "requested_model" if chat else "payload.get('model')", convert=chat
    )
    return _splice(source, node.lineno - 1, node.end_lineno, body)


def patch_openai(source):
    source = _guard(
        source,
        "generate_chat_completion",
        "pl_ai_policy.review_input(form_data, request=request, user=user)",
    )
    source = _guard(
        source,
        "responses",
        "pl_ai_policy.review_input(form_data.model_dump(exclude_none=True), request=request, user=user)",
    )
    source = patch_provider(source, "generate_chat_completion", chat=True)
    source = patch_provider(source, "responses", chat=False)
    return _guard(
        source,
        "proxy",
        "pl_ai_policy.deny_action('unreviewed_openai_proxy', request=request, user=user)",
        deny=True,
    )


PATCHES = {
    "functions.py": patch_functions,
    "main.py": patch_main,
    "routers/ollama.py": patch_ollama,
    "routers/openai.py": patch_openai,
    "routers/pipelines.py": patch_pipelines,
    "utils/audit.py": patch_audit,
    "utils/chat.py": patch_chat,
    "utils/filter.py": patch_filters,
    "utils/middleware.py": patch_middleware,
}


def render(root):
    """生成内存中的完整补丁，并校验 Python 语法；不修改输入源。"""
    result = {}
    for relative, transform in PATCHES.items():
        target = BASE / relative
        source = (root / target).read_bytes().decode("utf-8").replace("\r\n", "\n")
        updated = _module_import(transform(source))
        ast.parse(updated, filename=target.as_posix())
        result[target.as_posix()] = updated.encode("utf-8")
    for filename in RUNTIME_FILES:
        result[(BASE / "utils" / filename).as_posix()] = (HERE / filename).read_bytes()
    return result


def apply(root, *, check=False):
    """拒绝底座和输出漂移；所有校验通过后才写入正式候选。"""
    manifest = json.loads((HERE / "manifest.json").read_text("utf-8"))
    for relative, expected in manifest["files"].items():
        path = root / relative
        before = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        if before != expected["before_sha256"]:
            raise ValueError(f"ai_policy_before_changed:{relative}")
    files = render(root)
    if files.keys() != manifest["files"].keys():
        raise ValueError("ai_policy_manifest_paths_changed")
    for relative, data in files.items():
        if hashlib.sha256(data).hexdigest() != manifest["files"][relative]["after_sha256"]:
            raise ValueError(f"ai_policy_after_changed:{relative}")
    if not check:
        for relative, data in files.items():
            (root / relative).write_bytes(data)
    return len(files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps({"checked_files": apply(args.root, check=args.check), "check_only": args.check})
    )
