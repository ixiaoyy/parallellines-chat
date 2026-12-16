"""在锁定的 Open WebUI 源码上运行真实转换函数，不启动服务或调用模型。"""
import ast
import copy
import os
from pathlib import Path
import unittest

from apply_responses import patch


def load_converter(source):
    """只编译转换函数，避免导入路由模块时初始化应用。"""
    function = next(node for node in ast.parse(source).body
                    if isinstance(node, ast.FunctionDef) and node.name == 'convert_to_responses_payload')
    scope = {}
    exec(compile(ast.Module(body=[function], type_ignores=[]), 'openai.py', 'exec'), scope)
    return scope[function.name]


class ResponsesCompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source_root = os.environ.get('OPENWEBUI_SOURCE_ROOT')
        if not source_root:
            raise unittest.SkipTest('set OPENWEBUI_SOURCE_ROOT to the pristine pinned backend/open_webui directory')
        cls.native = (Path(source_root) / 'routers/openai.py').read_text(encoding='utf-8')
        cls.patched = patch(cls.native)
        # 还原两个已审定版本；升级入口会校验整个旧函数，防止夹具悄悄偏离。
        cls.v62 = cls.patched.replace(", 'gpt-6.3-astra'):", "):", 1)
        cls.previous = cls.v62.replace(
            "'gpt-6.1-sol', 'gpt-6.2-sol', 'gpt-6.2-astra'):", "'gpt-6.1-sol'):", 1
        ).replace('平台模型保留用户选择的推理级别', '三个模型保留用户选择的推理级别', 1)
        cls.convert = staticmethod(load_converter(cls.patched))

    def test_upgrade_from_previous_converter_changes_only_the_model_condition(self):
        tail = "'gpt-6.1-sol', 'gpt-6.2-sol', 'gpt-6.2-astra', 'gpt-6.3-astra'):"
        for previous, old_tail in ((self.previous, "'gpt-6.1-sol'):"), (self.v62, "'gpt-6.1-sol', 'gpt-6.2-sol', 'gpt-6.2-astra'):")):
            with self.subTest(old_tail=old_tail):
                upgraded = patch(previous)
                self.assertEqual(upgraded, previous.replace(old_tail, tail, 1))
                convert = load_converter(upgraded)
                for model in ('gpt-6.2-sol', 'gpt-6.2-astra', 'gpt-6.3-astra'):
                    payload = {'model': model, 'messages': [], 'reasoning_effort': 'high', 'temperature': 0.3}
                    self.assertEqual(convert(copy.deepcopy(payload)), self.convert(payload))

    def test_paid_models_keep_requested_effort_without_incompatible_sampling(self):
        for model in ('gpt-6-luna', 'gpt-6.1-terra', 'gpt-6.1-sol', 'gpt-6.2-sol', 'gpt-6.2-astra', 'gpt-6.3-astra'):
            with self.subTest(model=model):
                result = self.convert({
                    'model': model, 'messages': [], 'reasoning_effort': 'high',
                    'temperature': 0.3, 'top_p': 0.8, 'logprobs': True, 'top_logprobs': 2,
                    'include': ['message.output_text.logprobs', 'reasoning.encrypted_content'],
                })
                self.assertEqual(result['reasoning'], {'effort': 'high'})
                self.assertEqual(result['include'], ['reasoning.encrypted_content'])
                self.assertTrue(result.keys().isdisjoint(
                    ('reasoning_effort', 'temperature', 'top_p', 'logprobs', 'top_logprobs')
                ))

    def test_native_effort_none_overrides_legacy_effort_and_keeps_sampling(self):
        result = self.convert({
            'model': 'gpt-6.2-astra', 'messages': [], 'reasoning_effort': 'high',
            'reasoning': {'effort': 'none', 'summary': 'auto'}, 'temperature': 0.3, 'top_p': 0.8,
        })
        self.assertEqual(result['reasoning'], {'effort': 'none', 'summary': 'auto'})
        self.assertEqual((result['temperature'], result['top_p']), (0.3, 0.8))
        self.assertNotIn('reasoning_effort', result)

    def test_no_effort_keeps_model_default(self):
        for model in ('gpt-6.2-sol', 'gpt-6.3-astra'):
            with self.subTest(model=model):
                result = self.convert({'model': model, 'messages': [], 'temperature': 0.3})
                self.assertNotIn('reasoning', result)
                self.assertNotIn('temperature', result)

    def test_other_model_ids_keep_native_conversion(self):
        original = load_converter(self.native)
        for model in ('openrouter/free', 'gpt-6.2-sol-preview', 'gpt-6.3-astra-preview', 'unrelated'):
            with self.subTest(model=model):
                payload = {'model': model, 'messages': [], 'temperature': 0.3, 'top_p': 0.8,
                           'max_tokens': 0, 'stream': False}
                self.assertEqual(self.convert(copy.deepcopy(payload)), original(copy.deepcopy(payload)))

    def test_unreviewed_converter_is_rejected(self):
        changed = self.native.replace(
            "responses_payload = {**payload, 'input': input_items}",
            "responses_payload = {**payload, 'input': input_items}  # changed upstream", 1
        )
        self.assertNotEqual(changed, self.native)
        with self.assertRaisesRegex(ValueError, 'converter differs from reviewed'):
            patch(changed)
