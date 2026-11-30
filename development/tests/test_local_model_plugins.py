import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from api_panel import APISettingsPanel
from api_settings import DEFAULTS, LM_STUDIO_LOCAL_KEY, LM_STUDIO_URL
from local_model_plugins import open_local_model_plugins


OLLAMA_URL = 'http://127.0.0.1:11434/v1'
JAN_URL = 'http://127.0.0.1:1337/v1'


class LocalModelPluginTests(unittest.TestCase):
    def test_menu_prepares_each_service_only_after_selection(self):
        app = Mock(busy=False)
        anchor = object()
        open_local_model_plugins(app, anchor)
        target, _, build_options = app._show_conversation_popover.call_args.args
        self.assertIs(target, anchor)
        app.show_api_settings.assert_not_called()
        [(_, options)] = build_options(app)
        self.assertEqual([option.title for option in options], ['LM Studio', 'Ollama', 'Jan'])
        self.assertTrue(all(option.enabled for option in options))
        for option in options:
            option.command()
        app.api_panel.select_lmstudio.assert_called_once_with(LM_STUDIO_URL)
        options = [call.args for call in app.api_panel.configure_local_service.call_args_list]
        self.assertEqual(options, [('Ollama', OLLAMA_URL), ('Jan', JAN_URL)])
        self.assertEqual(app.show_api_settings.call_count, 3)
        app.submit.assert_not_called()
        app.enable_api.assert_not_called()
        app.api_settings.save.assert_not_called()

        app.busy = True
        [(_, options)] = build_options(app)
        self.assertFalse(any(option.enabled for option in options))
        options[0].command()
        self.assertEqual(app.show_api_settings.call_count, 3)


class LocalModelAPIPanelTests(unittest.TestCase):
    def setUp(self):
        interpreter = tk.Tcl()
        self.saved = {**DEFAULTS, 'include_memory': True, 'key_available': True}
        self.app = Mock(busy=False)
        self.app.api_settings.public.return_value = self.saved
        self.app.api_settings.connection.return_value = self.saved, 'saved-original-key'
        self.panel = panel = APISettingsPanel.__new__(APISettingsPanel)
        panel.app = self.app
        panel._form_url = self.saved['base_url']
        panel._endpoint_version = 0
        panel.model_picker = Mock()
        panel.thinking_check = None
        panel.compact = False
        for attribute, value in {'provider': 'DeepSeek', 'base_url': self.saved['base_url'],
                                 'model': 'original-draft-model', 'key': 'original-draft-key',
                                 'notice': '', 'max_tokens': '1024'}.items():
            setattr(panel, attribute, tk.StringVar(master=interpreter, value=value))
        panel.remember = tk.BooleanVar(master=interpreter, value=True)
        panel.include_memory = tk.BooleanVar(master=interpreter, value=True)
        panel.thinking = tk.BooleanVar(master=interpreter, value=False)
        trace = panel.base_url.trace_add('write', panel._address_changed)
        self.addCleanup(panel.base_url.trace_remove, 'write', trace)

    def test_new_preset_discards_other_endpoint_form_values_without_saving(self):
        panel = self.panel
        panel.configure_local_service('Ollama', OLLAMA_URL, placeholder_key='ollama')
        self.assertEqual(panel.form()['provider'], 'custom')
        self.assertEqual(panel.form()['base_url'], OLLAMA_URL)
        self.assertEqual(panel.model.get(), '')
        self.assertEqual(panel.key.get(), 'ollama')
        self.assertFalse(panel.include_memory.get())
        self.assertIn('测试连接', panel.notice.get())
        panel.configure_local_service('Jan', JAN_URL)
        self.assertEqual(panel.key.get(), '')
        self.assertTrue(self.saved['include_memory'])
        self.app.api_settings.save.assert_not_called()
        self.app.submit.assert_not_called()
        panel.clear_key()
        self.app.api_settings.clear_key.assert_not_called()

    def test_same_canonical_address_keeps_model_and_credential(self):
        panel = self.panel
        panel.base_url.set(self.saved['base_url'] + '/')
        self.assertEqual(panel.model.get(), 'original-draft-model')
        self.assertEqual(panel.key.get(), 'original-draft-key')
        self.assertTrue(panel.include_memory.get())

        self.saved.update(provider='custom', base_url=OLLAMA_URL, model='saved-ollama-model')
        panel.configure_local_service('Ollama', OLLAMA_URL, placeholder_key='ollama')
        self.assertEqual(panel.model.get(), 'saved-ollama-model')
        self.assertEqual(panel.key.get(), '')

    def test_model_list_probe_does_not_need_a_model_and_keeps_multiple_choices(self):
        panel = self.panel
        panel.configure_local_service('Ollama', OLLAMA_URL, placeholder_key='ollama')
        with patch('api_panel.APIClient') as make_client:
            panel.test_connection()
            args = make_client.call_args.args
            self.assertEqual((args[0], args[2]), (OLLAMA_URL, 'ollama'))
            self.assertTrue(args[1])
            _, work, done = self.app.submit.call_args.args
            self.assertIs(work, make_client.return_value.test_connection)
            done({'connected': True, 'models': ['model-one', 'model-two']})
        self.assertEqual(panel.model.get(), '')
        panel.model_picker.configure.assert_called_with(values=['model-one', 'model-two'])
        self.assertIn('请选择模型', panel.notice.get())
        panel.model.set('model-two')
        self.assertTrue(panel.save())
        self.assertEqual(self.app.api_settings.save.call_args.kwargs['model'], 'model-two')

    def test_lm_studio_uses_only_its_own_token_and_ignores_stale_results(self):
        panel = self.panel
        panel.select_lmstudio(LM_STUDIO_URL)
        self.assertEqual(panel.form()['provider'], 'lmstudio')
        self.assertEqual(panel.model.get(), '')
        with patch('api_panel.APIClient') as make_client:
            panel.test_connection()
            self.assertEqual(make_client.call_args.args[2], LM_STUDIO_LOCAL_KEY)
            _, _, done = self.app.submit.call_args.args
            done({'connected': True, 'models': ['single-model']})
            self.assertEqual(panel.model.get(), 'single-model')
            panel.test_connection()
            _, _, stale = self.app.submit.call_args.args
            panel.configure_local_service('Jan', JAN_URL)
            panel.select_lmstudio(LM_STUDIO_URL)
            stale({'connected': True, 'models': ['old-result']})
        self.assertEqual(panel.model.get(), '')
        self.assertIn('测试连接', panel.notice.get())
