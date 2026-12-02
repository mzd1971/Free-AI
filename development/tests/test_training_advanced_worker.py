import unittest
from pathlib import Path
import tempfile
from unittest.mock import MagicMock, Mock, patch

from development.tests.test_training_memory import load_worker
import training_extension
from training_desktop import training_command
from training_options import normalize_training_options


class TrainingAdvancedWorkerTests(unittest.TestCase):
    def test_qlora_install_probes_only_the_pinned_optional_package(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            python = root / 'training-tools/Scripts/python.exe'
            site = python.parent.parent / 'Lib/site-packages'
            package = site / 'bitsandbytes'
            package.mkdir(parents=True)
            (package / '__init__.py').touch()
            distribution = site / f'bitsandbytes-{training_extension.QLORA_VERSION}.dist-info'
            distribution.mkdir()
            (distribution / 'METADATA').touch()
            with (patch.object(training_extension, 'ARTIFACTS', root),
                  patch.object(training_extension, 'training_python', return_value=python),
                  patch.object(training_extension, '_run_command') as command):
                self.assertFalse(training_extension.qlora_ready(python))
                command.side_effect = [None, None, RuntimeError('CUDA missing')]
                with self.assertRaisesRegex(RuntimeError, 'QLoRA 组件未通过检查'):
                    training_extension.install_qlora(Mock())
                self.assertFalse(training_extension.qlora_ready(python))
                install = command.call_args_list[1].args[0]
                self.assertIn('--no-deps', install)
                self.assertIn('#sha256=', install[-1])
                command.reset_mock(side_effect=True)
                self.assertEqual(training_extension.install_qlora(Mock()), str(python))
                self.assertTrue(training_extension.qlora_ready(python))
                training_extension.install_qlora(Mock())
                self.assertEqual(command.call_count, 3)

    def test_qlora_flag_is_opt_in(self):
        args = ('samples', 1, 0.0001, '', False, 'stop.flag')
        with patch('training_desktop.inspect_data'):
            original = training_command(*args)
            self.assertNotIn('--method', original)
            self.assertEqual(training_command(*args, method='qlora'), [*original, '--method', 'qlora'])

    def test_structured_prepare_adds_only_optional_tools_to_existing_environment(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as scratch:
            root = Path(scratch)
            python = root / 'training-tools/Scripts/python.exe'
            site = python.parent.parent / 'Lib/site-packages'
            for name in ('lmformatenforcer', 'jsonschema'):
                directory = site / name
                directory.mkdir(parents=True)
                (directory / '__init__.py').touch()
            with (patch.object(training_extension, 'ARTIFACTS', root),
                  patch.object(training_extension, 'training_python', return_value=python),
                  patch.object(training_extension, '_run_command') as command):
                self.assertFalse(training_extension.structured_output_ready(python))
                self.assertEqual(training_extension.install_training(Mock()), str(python))
                command.assert_not_called()
                self.assertEqual(training_extension.install_training(Mock(), structured_output=True), str(python))
                self.assertTrue(training_extension.structured_output_ready(python))
                boot, install, probe = [call.args[0] for call in command.call_args_list]
                self.assertIn('ensurepip.bootstrap()', boot[-1])
                self.assertEqual(install[-2:], list(training_extension.STRUCTURED_REQUIREMENTS))
                self.assertIn('Draft202012Validator', probe[-1])
                training_extension.install_training(Mock(), structured_output=True)
                self.assertEqual(command.call_count, 3)

    def test_answer_uses_selected_prompt_sampling_limit_and_json_constraint(self):
        worker = load_worker()
        worker.torch.ones_like = Mock()
        tokenizer, model, structure = Mock(), Mock(), Mock()
        tokenizer.apply_chat_template.return_value.to.return_value.shape = (1, 4)
        tokenizer.eos_token_id, tokenizer.pad_token_id = 2, 0
        tokenizer.decode.return_value = '{"ok":true}'
        model.generate.return_value = MagicMock()
        model.generate.return_value.__getitem__.return_value = [Mock(item=Mock(return_value=2))]
        structure.valid.return_value = True
        selected = normalize_training_options({'system_prompt': '只回答事实', 'temperature': .3,
                                               'top_k': 5, 'top_p': None, 'min_p': .1,
                                               'repetition_penalty': 1.2, 'max_new_tokens': 24})
        answer = worker.answer(model, tokenizer, '检查？', options=selected, structure=structure)
        self.assertEqual(tokenizer.apply_chat_template.call_args.args[0], [
            {'role': 'system', 'content': '只回答事实'}, {'role': 'user', 'content': '检查？'}])
        self.assertEqual(worker.GenerationConfig.call_args.kwargs, {
            'do_sample': True, 'max_new_tokens': 24, 'pad_token_id': 0, 'eos_token_id': 2,
            'temperature': .3, 'top_k': 5, 'top_p': 1.0, 'min_p': .1, 'repetition_penalty': 1.2})
        self.assertIs(model.generate.call_args.kwargs['prefix_allowed_tokens_fn'], structure.constraint.return_value)
        self.assertIs(answer['structured_output_valid'], True)

        with patch.object(worker, 'StructuredGeneration') as load_optional:
            worker.answer(model, tokenizer, '检查？', options=normalize_training_options({'system_prompt': '', 'temperature': 0}))
        load_optional.assert_not_called()
        self.assertEqual(tokenizer.apply_chat_template.call_args.args[0], [{'role': 'user', 'content': '检查？'}])
        self.assertEqual(worker.GenerationConfig.call_args.kwargs, {
            'do_sample': False, 'max_new_tokens': 192, 'pad_token_id': 0, 'eos_token_id': 2})
        self.assertNotIn('prefix_allowed_tokens_fn', model.generate.call_args.kwargs)
        self.assertFalse(model.generate.call_args.kwargs['use_model_defaults'])
