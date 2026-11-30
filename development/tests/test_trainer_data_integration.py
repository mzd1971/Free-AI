"""Verify trainer branding, live themes and importing a ready dataset without training."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCENARIO = r'''
import json
from pathlib import Path
from time import monotonic, sleep
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch
from paths import ARTIFACTS
from trainer_app import TrainerApp
from ui_kit import COLORS, ui_font
from training_desktop import FILES

root = tk.Tk()
root.withdraw()
root.tk.call('tk', 'scaling', 2)
with patch('urllib.request.urlopen', side_effect=AssertionError('Startup network')), patch('socket.create_connection', side_effect=AssertionError('Startup network')):
    app = TrainerApp(root)
errors=[]
root.report_callback_exception=lambda kind,error,trace: errors.append(str(error))
root.geometry('1536x900+2500+1400')
root.deiconify()
root.update()
assert app.theme == 'light'
assert app.brand_label.cget('text') == 'Free AI'
for name in ('标准','特大'):
    app.text_size.set(name)
    app.change_text_size()
    root.update()
    assert app.text_size_picker.get() == name
    assert app.brand_label.winfo_width() >= ui_font(root,25,bold=True).measure('Free AI')
    assert app.brand_label.winfo_x()+app.brand_label.winfo_width() <= app.sidebar.winfo_width()
    glyph=app.text_size_picker.bbox(0)
    assert glyph and glyph[2]>0 and glyph[3]>0, glyph
assert app.dataset_panel.winfo_manager()
assert not app.local_data.winfo_manager()
app.data_source_buttons['local'].invoke()
root.update()
assert not app.dataset_panel.winfo_manager()
assert app.local_data.winfo_manager()
app.data_source_buttons['online'].invoke()
root.update()
assert app.dataset_panel.winfo_manager()
app.epochs.set('3')
body = app.body
original_fields = ttk.Style(root).lookup('Studio.TEntry', 'fieldbackground')
app.theme_choice.set('经典深色')
app.change_theme()
root.update()
assert app.settings.get('trainer_theme') == 'dark'
assert app.epochs.get() == '3'
assert app.theme == 'dark' and app.body is body
assert app.body.cget('bg') == COLORS['bg']
assert ttk.Style(root).lookup('Studio.TEntry', 'fieldbackground') == COLORS['input']
assert original_fields != COLORS['input']
with patch.object(app.settings, 'set', side_effect=OSError('fixture')):
    app.theme_choice.set('白蓝')
    app.change_theme()
    assert app.theme_choice.get() == '经典深色' and app.theme == 'dark'

os_mode = 'light'
with patch('system_theme.system_theme', side_effect=lambda: os_mode), patch('system_theme._POLL_INTERVAL_MS', 12):
    app.theme_choice.set('跟随系统')
    app.change_theme()
    assert app.settings.get('trainer_theme') == 'system' and app.theme == 'light'
    watcher = app._theme_watcher
    assert watcher is not None and watcher._job is not None
    os_mode = 'dark'
    deadline = monotonic() + 2
    while app.theme != 'dark' and monotonic() < deadline:
        root.update()
        sleep(.01)
    assert app.theme == 'dark' and app.body is body and app.epochs.get() == '3'
    app.settings.set('client_theme', 'system')
    app.theme_choice.set('跟随客户端')
    app.change_theme()
    assert app._theme_watcher is watcher and watcher._job is not None
    app.theme_choice.set('经典深色')
    app.change_theme()
    assert watcher._job is None
target=ARTIFACTS/'datasets'/'fixture'
target.mkdir(parents=True)
for index,name in enumerate(FILES):
    (target/name).write_text(json.dumps({'id':str(index),'prompt':f'问题{index}','response':'回答'},ensure_ascii=False)+'\n',encoding='utf-8')
with patch.object(app,'finetune',side_effect=AssertionError('Import started training')):
    app.imported_dataset({'path':target,'report':target/'source.json'})
assert Path(app.dataset.get())==target
assert '已导入并检查' in app.data_notice.get()
assert len(app.pages)==3
assert not errors, errors
app.close()
second=tk.Tk()
again=TrainerApp(second)
assert again.theme=='dark'
assert again.text_size_picker.get()=='特大'
assert Path(again.dataset.get()) == target
again.close()
'''


class TrainerDataIntegrationTests(unittest.TestCase):
    def test_native_brand_theme_and_data_handoff(self):
        with tempfile.TemporaryDirectory(prefix='trainer-data-', dir=ROOT/'development') as scratch:
            bundled_python = ROOT/'runtime/python/python.exe'
            executable = str(bundled_python) if bundled_python.is_file() else sys.executable
            result=subprocess.run([executable,'-E','-s','-B','-X','utf8','-c',SCENARIO],
                cwd=ROOT,env=dict(os.environ,AI_TRAINING_DATA=scratch),capture_output=True,text=True,encoding='utf-8',
                timeout=40,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
