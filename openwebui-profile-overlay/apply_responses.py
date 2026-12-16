"""为固定版本的原生 Responses 转换补齐平台模型的推理参数。"""
import ast
import hashlib
from pathlib import Path
import sys


CONVERTER_SHA256 = '387ee56a1a25050ee2570def60a0deb57d51a310bec930105381c83cfe3e4ceb'
MARKER = "    responses_payload = {**payload, 'input': input_items}\n"
PLATFORM_MODELS = ('gpt-6-luna', 'gpt-6.1-terra', 'gpt-6.1-sol', 'gpt-6.2-sol', 'gpt-6.2-astra', 'gpt-6.3-astra')
PREVIOUS_MODELS = {
    '54d2186bca615baefb52ecbecce46b39152a7779aa1043d9f194df358c3e559e': PLATFORM_MODELS[:3],
    'ef343df3dc29eb865fa63c19b12912287f2008f634354d0f43162b59cb277da6': PLATFORM_MODELS[:5],
    # Gemini 叠加镜像中的 6.2 转换入口使用同一型号条件；其余转换逻辑保持原样。
    'd98cfd676b1299ba22ced38875e286a5d39170ae684506e1d0a20ef40856ef61': PLATFORM_MODELS[:5],
}
NORMALIZE = '''
        # 平台模型保留用户选择的推理级别；原生 reasoning.effort 优先于旧参数。
        if 'reasoning_effort' in responses_payload:
            effort = responses_payload.pop('reasoning_effort')
            if 'reasoning' not in responses_payload:
                responses_payload['reasoning'] = {'effort': effort}
            elif isinstance(responses_payload['reasoning'], dict):
                responses_payload['reasoning'] = {'effort': effort, **responses_payload['reasoning']}

        # 未指定 effort 时仍使用模型的推理默认值，不关闭推理来迁就采样参数。
        reasoning = responses_payload.get('reasoning')
        effort = reasoning.get('effort') if isinstance(reasoning, dict) else None
        responses_payload.pop('logprobs', None)
        if effort != 'none':
            for key in ('temperature', 'top_p', 'top_logprobs'):
                responses_payload.pop(key, None)
            if isinstance(responses_payload.get('include'), list):
                responses_payload['include'] = [
                    item for item in responses_payload['include']
                    if item != 'message.output_text.logprobs'
                ]
'''


def patch(source):
    """仅修改已核对的原生转换函数，允许同镜像中保留独立的登录/授权补丁。"""
    nodes = [node for node in ast.parse(source).body
             if isinstance(node, ast.FunctionDef) and node.name == 'convert_to_responses_payload']
    if len(nodes) != 1:
        raise ValueError('native Responses converter missing or duplicated')
    original = ast.get_source_segment(source, nodes[0])
    digest = hashlib.sha256(original.encode('utf-8')).hexdigest()
    # 已发布镜像带有旧版转换逻辑；只在完整函数匹配时扩展模型，不重复插入转换段。
    condition = f"    if responses_payload.get('model') in {PLATFORM_MODELS}:"
    if digest in PREVIOUS_MODELS:
        previous_condition = f"    if responses_payload.get('model') in {PREVIOUS_MODELS[digest]}:"
        if original.count(previous_condition) != 1:
            raise ValueError('reviewed converter model condition changed')
        replacement = original.replace(previous_condition, condition, 1)
    elif digest != CONVERTER_SHA256:
        raise ValueError('native Responses converter differs from reviewed v0.12.5 source')
    elif original.count(MARKER) != 1:
        raise ValueError('native Responses payload marker changed')
    else:
        replacement = original.replace(MARKER, MARKER + '\n' + condition + NORMALIZE, 1)
    start = sum(len(line) for line in source.splitlines(keepends=True)[:nodes[0].lineno - 1])
    return source[:start] + replacement + source[start + len(original):]


if __name__ == '__main__':
    source_path = Path(sys.argv[1]) / 'routers/openai.py'
    result = patch(source_path.read_text(encoding='utf-8'))
    source_path.write_text(result, encoding='utf-8', newline='\n')
    # 供部署回执核对实际运行文件；不执行语法检查或模型调用。
    print('PL_RESPONSES_SOURCE_SHA256=' + hashlib.sha256(result.encode('utf-8')).hexdigest())
