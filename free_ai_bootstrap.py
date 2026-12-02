"""Windowed launcher for Free AI and the compatible standalone trainer entry."""
import gc
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def self_test(trainer=False):
    import tkinter as tk
    from unittest.mock import patch
    from types import SimpleNamespace
    with tempfile.TemporaryDirectory(prefix='free-ai-check-', dir=ROOT) as scratch:
        os.environ['AI_TRAINING_DATA'] = scratch
        if trainer:
            from trainer_app import TrainerApp as Application
        else:
            from client_app import ClientApp as Application
        import paths
        window = tk.Tk()
        window.withdraw()
        app = None
        def settle(timeout=8):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                window.update()
                if not app.busy:
                    return
                time.sleep(.02)
            raise AssertionError('Interface task did not settle')

        def check_starter_data(training):
            training.check_data()
            settle()
            panel = training.data_check_panel
            assert not training.busy and not app.busy
            assert training.checked_dataset == training.dataset.get()
            assert panel.summary.cget('text') == '数据检查通过', panel.summary.cget('text')
            expected = {'sft_train.jsonl': '64 道', 'sft_validation.jsonl': '8 道',
                        'sft_test.jsonl': '10 道', 'sft_general_test.jsonl': '6 道'}
            actual = {name: count.cget('text') for name, count in panel.split_counts.items()}
            assert actual == expected, actual

        try:
            with patch('socket.create_connection', side_effect=AssertionError('Unexpected startup network')) as startup_connection:
                app = Application(window)
                settle()
                startup_connection.assert_not_called()
            assert len(app.pages) == (3 if trainer else 4)
            assert paths.ARTIFACTS == Path(scratch)
            assert paths.MODELS_ROOT == Path(scratch) / 'models'
            assert app.manager.root == paths.MODELS_ROOT
            assert not {'torch', 'transformers', 'peft'} & set(sys.modules)
            assert (ROOT / 'assets/free-ai.ico').is_file()
            assert not app.manager.ready('text-default')
            report = {'passed': True, 'mode': 'trainer' if trainer else 'client',
                      'title': window.title(), 'python': sys.executable, 'app': str(ROOT),
                      'pages': len(app.pages), 'daily_database_modified': False, 'no_training_dependency_imported': True}
            report['model_storage_isolated'] = True
            if trainer:
                assert not hasattr(app, 'transcript')
                assert app.trainer_model.get() == ''
                with patch.object(app, 'model_ready', return_value=True), patch('training_desktop.training_command') as train, patch.object(app.manager, 'install') as download:
                    app.finetune()
                    assert not app.busy
                    train.assert_not_called()
                    download.assert_not_called()
                    app.use_training_model()
                    assert app.trainer_model.get() == 'legacy-training-model'
                    train.assert_not_called()
                    download.assert_not_called()
                from training_extension import prepare_starter_data
                prepare_starter_data()
                check_starter_data(app)
                report['starter_data_inspected'] = True
                report.update(starts_without_selected_model=True, explicit_model_choice_required=True,
                              choosing_model_does_not_start_training_or_download=True)
            else:
                assert not hasattr(app, 'learning_tab_view')
                assert app.trainer is None
                assert app.selected_model is None
                assert app.backend == 'local'
                assert not app.api_settings.public()['key_available']
                assert not app.api_settings.path.exists()
                report.update(api_default_unselected=True, api_startup_offline=True)
                app.input.insert('1.0', '缺少模型时保留草稿')
                app.send_chat()
                assert app.current_page == 0
                assert app.model_button.cget('text') == '未选模型 · 设置'
                assert app.send_button.cget('state') == 'disabled'
                assert app.input.get('1.0', 'end').strip() == '缺少模型时保留草稿'
                assert app.project.assistant_enabled.get()
                # Keep the streaming/cancel smoke on the plain generator. The
                # unified tool loop is covered by the native integration suite.
                app.project.assistant_enabled.set(False)
                app.input.delete('1.0', 'end')
                app.input.insert('1.0', '保存对话测试')
                def fake_chat(*args, **kwargs):
                    kwargs['on_token']('测试回答')
                    return {'answer': '测试回答', 'episode_id': None}
                with patch.object(app.manager, 'ready', return_value=True), patch('qwen_chat.chat', side_effect=fake_chat), patch('qwen_chat.runtime', return_value=SimpleNamespace(last_context_notice='')):
                    # Downloaded files alone do not select a model.
                    app.send_chat()
                    assert not app.busy and app.session_id is None
                    app.enable_model()
                    app.send_chat()
                    settle()
                first = app.session_id
                assert app.sessions.messages(first)[-1]['content'] == '测试回答'
                app.new_conversation()
                assert not app.history and app.session_id is None
                app.load_conversation(first)
                assert len(app.history) == 2
                app.input.insert('1.0', '测试停止')
                def interrupted_chat(*args, **kwargs):
                    kwargs['on_token']('已经生成的文字')
                    kwargs['cancel_event'].set()
                    raise RuntimeError('cancelled by test')
                with patch.object(app.manager, 'ready', return_value=True), patch('qwen_chat.chat', side_effect=interrupted_chat), patch('logging.exception'):
                    app.send_chat()
                    settle()
                answer = app.sessions.messages(first)[-1]['content']
                assert '已经生成的文字' in answer and '已停止' in answer
                report.update(fresh_install_without_models=True, conversation_roundtrip=True,
                              cancelled_answer_persisted=True,
                              starts_without_selected_model=True, explicit_model_choice_required=True)
                app.disable_model()
                app.new_conversation()
                app.select_skill('calculator')
                app.input.insert('1.0', '12*3-7')
                with patch('qwen_chat.chat') as inference, patch('qwen_chat.runtime') as runtime:
                    app.send_chat()
                    settle()
                    inference.assert_not_called()
                    runtime.assert_not_called()
                assert '29' in app.last_answer
                assert app.last_tool_result['tool_execution_verified']
                from model_catalog import chat_models
                from app_skills import skill_catalog
                models = chat_models(app.manager.catalog)
                expected_models = {'text-default', 'text-qwen3-0-6b', 'text-deepseek-r1-1-5b',
                                   'text-deepseek-r1-7b', 'text-code-1-5b'}
                assert expected_models <= {spec['id'] for spec in models}
                skills = skill_catalog()
                assert {'office_word', 'office_excel', 'office_ppt'} <= {skill['id'] for skill in skills}
                assert not {'docx', 'openpyxl', 'pptx'} & set(sys.modules)
                for section in ('models', 'skills', 'extensions'):
                    app.show_capabilities(section)
                    window.update()
                report.update(model_options=len(models), skill_options=len(skills), local_skill_without_model=True,
                              office_dependencies_loaded_on_demand=True)
                app.input.insert('1.0', '训练页切换保留的草稿')
                app.open_training()
                embedded = app.trainer
                assert embedded.root is window and app.current_page == 3
                assert embedded.manager is app.manager
                assert not embedded.busy and not app.busy
                assert not {'torch', 'transformers', 'peft'} & set(sys.modules)
                embedded.epochs.set('3')
                app.return_to_chat()
                app.open_training()
                assert app.trainer is embedded and embedded.epochs.get() == '3'
                assert app.input.get('1.0', 'end-1c') == '训练页切换保留的草稿'
                check_starter_data(embedded)
                report.update(embedded_training_same_window=True, training_draft_roundtrip=True,
                              training_opens_without_model_dependencies=True,
                              embedded_starter_data_inspected=True)
                with patch('socket.create_connection', side_effect=AssertionError('Unexpected plugin network')) as connection:
                    app.show_plugins('connectors')
                    assert app.current_page == 2 and app.settings_panel.category == 'plugins'
                    assert app.plugins_panel.active_tab == 'connectors'
                    app.return_to_chat()
                    assert app.input.get('1.0', 'end-1c') == '训练页切换保留的草稿'
                    connection.assert_not_called()
                report.update(integrated_plugin_settings=True, plugin_navigation_preserves_draft=True)
            for index in range(len(app.pages)):
                app.select_page(index)
                window.update()
            filename = 'trainer-self-test.json' if trainer else 'launcher-self-test.json'
            (ROOT / filename).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        finally:
            if app and hasattr(app, 'memory_automation'):
                app.memory_automation.dispose()
            if app and not trainer and app.trainer is not None:
                app.trainer.dispose()
            if app and hasattr(app, 'poll_id'):
                window.after_cancel(app.poll_id)
            window.destroy()
            gc.collect()


if __name__ == '__main__':
    trainer_mode = '--trainer' in sys.argv
    try:
        if '--self-test' in sys.argv:
            self_test(trainer_mode)
        else:
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('FreeAI.Trainer.2' if trainer_mode else 'FreeAI.Client.2')
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except (AttributeError, OSError):
                pass
            if trainer_mode:
                from trainer_app import main
            else:
                from client_app import main
            main()
    except Exception:
        (ROOT / ('trainer-startup-error.log' if trainer_mode else 'startup-error.log')).write_text(traceback.format_exc(), encoding='utf-8')
        raise
