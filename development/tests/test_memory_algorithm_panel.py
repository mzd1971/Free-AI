"""Exercise native experience scoring with isolated data and a simulated model."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SCENARIO = r'''
from contextlib import ExitStack
import json
from threading import Event
from time import monotonic, sleep
import tkinter as tk
from unittest.mock import Mock, patch

from client_app import ClientApp
from experience_judge import JudgeStore, evaluate_pending
import memory_algorithm_runtime as runtime
from ui_controls import SwitchRow

models = [
    {'id': runtime.DEFAULT_MODEL_ID, 'title': 'DeepSeek R1 1.5B', 'ready': True},
    {'id': 'trained-fixture', 'title': '本地训练成果', 'ready': True},
    {'id': 'text-not-downloaded', 'title': '未下载的模型', 'ready': False},
]
report = json.dumps(dict(rationality=80, correctness=90, objectivity=78, confidence=82,
                         recommendation='retain', reasons=['可以复查的推理步骤'], evidence_gaps=[]))
force_started = Event()
errors = []

def evaluate(trainer, model_id, *, cancel_event, on_progress, force):
    assert model_id == 'trained-fixture', model_id
    if force:
        force_started.set()
        assert cancel_event.wait(4), 'The stop button did not signal the scoring worker'
    return evaluate_pending(JudgeStore(trainer.knowledge), lambda prompt: report, model_id,
                            cancel_event=cancel_event, on_progress=on_progress, force=force)

def wait_for(condition):
    deadline = monotonic() + 6
    while not condition() and monotonic() < deadline:
        root.update()
        assert not errors, errors
        sleep(.01)
    assert condition(), 'Timed out waiting for the native scoring controls'

def select_model(index):
    panel.model_picker.current(index)
    panel.model_picker.event_generate('<<ComboboxSelected>>')
    root.update()

with ExitStack() as patches:
    for target in ('subprocess.Popen', 'urllib.request.urlopen', 'capability_manager.PackageManager.install'):
        patches.enter_context(patch(target, side_effect=AssertionError(f'Unexpected call to {target}')))
    patches.enter_context(patch('memory_algorithm_auto.MemoryAlgorithmAutomation._schedule'))
    patches.enter_context(patch.object(runtime, 'available_models', return_value=models))
    patches.enter_context(patch.object(runtime, 'evaluate', side_effect=evaluate))
    download = patches.enter_context(patch.object(runtime, 'request_model_download'))

    root = tk.Tk()
    root.withdraw()
    app = ClientApp(root)
    try:
        root.report_callback_exception = lambda kind, error, trace: errors.append(error)
        root.geometry('1480x860+9000+9000')
        root.deiconify()
        episode = app.knowledge.record('检查经验评分', '原始回答')
        app.open_training()
        trainer = app.trainer
        trainer.select_page(2)
        wait_for(lambda: not trainer.busy)
        panel = trainer.memory_algorithm
        notebook = trainer.knowledge_panel.notebook
        notebook.select(panel.frame)
        root.update()
        assert notebook.tab(panel.frame, 'text') == '记忆算法'
        assert panel.model_id == runtime.DEFAULT_MODEL_ID
        assert isinstance(panel.auto_switch, SwitchRow) and panel.auto.get()
        assert panel.metrics['total'].get() == '1'

        select_model(2)
        assert panel.download_button.cget('state') == 'normal'
        assert panel.evaluate_button.cget('state') == 'disabled'
        panel.download_button.invoke()
        download.assert_called_once_with(trainer, 'text-not-downloaded')
        select_model(1)
        assert app.sessions.get('memory_judge_model') == 'trained-fixture'
        assert panel.download_button.cget('state') == 'disabled'
        assert panel.evaluate_button.cget('state') == 'normal'

        panel.evaluate_button.invoke()
        assert trainer.busy and app.busy
        assert panel.model_picker.instate(('disabled',))
        assert panel.stop_button.cget('state') == 'normal'
        cannot_start = Mock()
        app.submit('被评分任务锁定', cannot_start, Mock())
        cannot_start.assert_not_called()
        panel.auto_switch.invoke()
        assert app.sessions.get('memory_judge_auto') == '0'
        wait_for(lambda: not trainer.busy and panel.metrics['scored'].get() == '1')
        assert not app.busy
        assert panel.model_picker.instate(('readonly',))
        assert panel.model_id == 'trained-fixture' and not panel.auto.get()
        assert panel.metrics['needs_review'].get() == '1'
        row, = panel.tree.get_children()
        assert panel.tree.item(row, 'values') == ('检查经验评分', '待核实', '80 / 待核实 / 78')
        panel.tree.selection_set(row)
        root.update()
        assert '正确性 待核实' in panel.detail_scores.get()
        assert '模型自评把握 82/100' in panel.detail_scores.get()
        assert '本地训练成果' in panel.detail_origin.get()
        notes = panel.detail_notes.get('1.0', 'end-1c')
        assert '评分理由' in notes and '证据缺口' in notes, notes
        assert app.knowledge.episode(episode)['verification'] == 'unverified'

        panel.recheck_button.invoke()
        assert force_started.wait(2)
        panel.stop_button.invoke()
        assert trainer.cancel_event.is_set() and not app.generation_cancel.is_set()
        wait_for(lambda: not trainer.busy and '评价已停止' in panel.progress.get())
        assert panel.stop_button.cget('state') == 'disabled'
        assert panel.metrics['scored'].get() == '1'
        assert panel.tree.selection() == (row,)

        app.knowledge.feedback(episode, correction='更新了经验依据')
        panel.on_show()
        assert panel.tree.item(row, 'values')[1] == '评分已过期'
        assert panel.metrics['scored'].get() == '0'
        assert panel.evaluate_button.cget('state') == 'normal'
        root.geometry('820x640+9000+9000')
        root.update()
        assert panel.list_body.grid_info()['row'] != panel.detail_body.grid_info()['row']
        assert panel.tree.selection() == (row,)
        assert panel.model_id == 'trained-fixture' and not panel.auto.get()
        assert not errors, errors
    finally:
        app.close()
'''


class MemoryAlgorithmPanelTests(unittest.TestCase):
    def test_local_evaluation_controls_and_host_lock(self):
        bundled = ROOT / 'runtime/python/python.exe'
        executable = str(bundled) if bundled.is_file() else sys.executable
        with tempfile.TemporaryDirectory(prefix='memory-algorithm-', dir=ROOT / 'development') as directory:
            result = subprocess.run(
                [executable, '-E', '-s', '-B', '-X', 'utf8', '-c', SCENARIO], cwd=ROOT,
                env={**os.environ, 'AI_TRAINING_DATA': directory}, capture_output=True,
                text=True, encoding='utf-8', timeout=35,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
