"""Verify local files in the native conversation sidebar."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from project_deliverables import inspect_file
from sidebar_file_preview import read_preview
from test_project_ui import BUNDLED_PYTHON, ROOT


class FilePreviewTests(unittest.TestCase):
    def test_reads_text_and_requires_the_saved_delivery_version(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '核对.csv'
            path.write_text('商品,价格\n模型,16', encoding='utf-8-sig')
            receipt = {**inspect_file(path.name, workspace=directory), 'workspace': directory}
            self.assertEqual(read_preview(path.name, receipt).content, '商品,价格\n模型,16')
            path.write_text('其他版本', encoding='utf-8')
            self.assertIn('已修改', read_preview(path.name, receipt).content)
            self.assertEqual(read_preview(path.name).kind, 'notice')
            self.assertEqual(read_preview(str(path)).kind, 'text')
            path.write_bytes('报价,数量\r\n照片,2'.encode('gb18030'))
            self.assertEqual(read_preview(str(path)).content, '报价,数量\n照片,2')
            path.unlink()
            self.assertIsNone(read_preview(str(path)).folder)

    def test_native_sidebar_switching_and_preview(self):
        with tempfile.TemporaryDirectory(prefix='sidebar-file-') as directory:
            python = str(BUNDLED_PYTHON) if BUNDLED_PYTHON.is_file() else sys.executable
            command = ('import sys; sys.path.insert(0, "development/tests"); '
                       'from test_sidebar_file_preview import native_scenario; native_scenario()')
            result = subprocess.run([python, '-E', '-s', '-B', '-X', 'utf8', '-c', command], cwd=ROOT,
                                    env=dict(os.environ, AI_TRAINING_DATA=directory), timeout=25,
                                    capture_output=True, encoding='utf-8', text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def native_scenario():
    import time
    import tkinter as tk

    from test_client_composer import NativeComposerScenario
    from ui_kit import FlatButton

    scenario = NativeComposerScenario()
    scenario.setUp()
    try:
        app, root = scenario.app, scenario.app.root
        first, second = app.sessions.create(), app.sessions.create()
        app.choose_session(first)
        folder = scenario.data
        table, picture = folder / '报价.csv', folder / '照片.png'
        table.write_text('项目,数量\n照片,2', encoding='utf-8')
        sample = tk.PhotoImage(master=root, width=640, height=480)
        sample.put('#91b6e8', to=(0, 0, 640, 480))
        sample.write(picture, format='png')
        root.geometry(f'{app.px(1440)}x{app.px(900)}+9000+9000')
        root.deiconify()
        root.update()

        def wait(predicate):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                root.update()
                if predicate():
                    return
                time.sleep(.01)
            raise AssertionError((app._sidebar_preview.title.cget('text'), scenario.errors))

        def preview_text(widget):
            return next((child for frame in widget.content.winfo_children() for child in frame.winfo_children()
                         if child.winfo_class() == 'Text'), None)

        with patch('client_app.filedialog.askopenfilenames', return_value=(str(picture), str(table))):
            app.add_sidebar_files()
        wait(lambda: app._sidebar_preview._image is not None)
        preview = app._sidebar_preview
        assert preview.winfo_viewable() and not app._project_drawer
        assert app.input.get('1.0', 'end-1c') == ''
        assert 100 < preview._image.width() < 640
        preview.back_button.invoke()
        root.update()
        buttons = app._detail_sections.item_buttons['files']
        assert len(buttons) == 2 and buttons[1].winfo_viewable()
        buttons[1].invoke()
        wait(lambda: preview_text(preview) is not None)
        assert preview_text(preview).get('1.0', 'end-1c') == '项目,数量\n照片,2'

        width, height = root.minsize()
        root.geometry(f'{width}x{height}+9000+9000')
        wait(lambda: app._project_drawer)
        assert app.project_summary.winfo_rooty() + app.project_summary.winfo_height() <= app.composer.winfo_rooty()
        app.choose_session(second)
        root.update()
        assert preview.active is None and not app.details_button.winfo_viewable()
        app.choose_session(first)
        root.update()
        assert len(app._session_detail_groups()['files']) == 2

        receipt = inspect_file(table.name, workspace=str(folder))
        app.sessions.append(second, 'user', '生成报价')
        app.sessions.append_project_reply(second, {'answer': '已生成。', 'deliverables': [receipt]}, str(folder), '')
        app.choose_session(second)
        root.update()
        if not app.project_summary.winfo_viewable():
            app.details_button.invoke()
        wait(lambda: app._detail_sections.item_buttons['deliverables'][0].winfo_viewable())
        delivery = app._detail_sections.item_buttons['deliverables'][0]
        with patch('ui_popover._monitor_work_area', return_value=(0, 0, 16000, 16000)):
            panel = delivery.invoke()
            root.update()
        actions = panel.body.winfo_children()[0].winfo_children()[-1]
        action = next(child for child in actions.winfo_children()
                      if isinstance(child, FlatButton) and child.cget('text') == '侧栏预览')
        action.invoke()
        wait(lambda: preview_text(preview) is not None)
        assert preview_text(preview).get('1.0', 'end-1c') == '项目,数量\n照片,2'

        app.new_conversation()
        with patch('client_app.filedialog.askopenfilenames', return_value=(str(table),)):
            app.add_sidebar_files()
        wait(lambda: preview_text(preview) is not None)
        app.select_skill('calculator')
        app.input.insert('1.0', '1 + 1')
        with patch.object(app, 'submit'):
            app.send_chat()
        assert app.session_id and app._sidebar_paths(app.session_id) == (str(table),)
        assert not app._sidebar_paths(None)
        assert not scenario.errors, scenario.errors
    finally:
        scenario.doCleanups()
