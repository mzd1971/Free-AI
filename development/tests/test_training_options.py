"""Advanced training settings survive round trips and reject ambiguous rules."""

import json
from pathlib import Path
import tempfile
import unittest

from app_state import Sessions
from training_options import (DEFAULT_OPTIONS, load_active_training_options, load_training_presets,
                              normalize_training_options, parse_response_schema, save_active_training_options,
                              save_training_preset)


class TrainingOptionsTests(unittest.TestCase):
    def test_saved_presets_and_active_experiment_have_independent_notes(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = Sessions(directory)
            config = save_active_training_options(settings, {'temperature': 0, 'system_prompt': '',
                                                               'notes': '这一轮只换验收格式。'})
            self.assertEqual(save_training_preset(settings, '  确定模式  ', config), '确定模式')
            reopened = Sessions(directory)
            self.assertEqual(load_active_training_options(reopened), config)
            preset = load_training_presets(reopened)['确定模式']
            self.assertEqual(preset, {**config, 'notes': ''})
            with self.assertRaises(ValueError):
                save_training_preset(reopened, '确定模式', DEFAULT_OPTIONS)
            self.assertEqual(load_training_presets(reopened)['确定模式'], preset)

    def test_schema_accepts_nested_json_and_rejects_out_of_scope_rules(self):
        raw = ('{"type":"object","properties":{"标签":{"type":"array","items":'
               '{"type":"string","enum":["接受","拒绝"]}}},'
               '"required":["标签"],"additionalProperties":false}')
        schema = parse_response_schema(raw)
        self.assertEqual(normalize_training_options({'response_schema': schema})['response_schema'], schema)
        for raw in ('{"type":"object","type":"string"}', '{"type":"object","$ref":"https://example.com/x"}',
                    '{"type":"object","required":["missing"]}', '{"type":"array","items":{"type":"string"},"minItems":-1}',
                    '{"type":"string","enum":["相同","相同"]}', '["object"]'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_response_schema(raw)

    def test_numeric_config_rejects_booleans_nonfinite_and_out_of_range(self):
        for bad in ({'temperature': float('nan')}, {'max_new_tokens': True}, {'top_k': 201}, {'top_p': 0},
                    {'min_p': -0.1}, {'repetition_penalty': 3}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize_training_options(bad)
        self.assertEqual(normalize_training_options({}), DEFAULT_OPTIONS)

    def test_run_settings_show_token_count_and_notes(self):
        from trainer_app import generation_settings_text, training_run_options

        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(training_run_options(directory), {})
            path = Path(directory) / 'run_config.json'
            path.write_text(json.dumps({'advanced_options': {'temperature': .9, 'notes': '验证引用样本。'},
                                        'system_prompt_tokens': 17, 'generation_max_tokens': 192}), encoding='utf-8')
            result = generation_settings_text(training_run_options(directory))
            self.assertIn('温度 0.9', result)
            self.assertIn('17 Token', result)
            self.assertIn('验证引用样本。', result)
