"""Exercise the ComfyUI plugin with a local HTTP fixture and the native client."""

import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from comfy_media import ComfyMedia, MediaError, local_address, read_workflow
from test_project_ui import BUNDLED_PYTHON, ROOT


PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jS6kAAAAASUVORK5CYII=')
VIDEO = b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom'
GRAPH = {'3:1': {'class_type': 'CLIPTextEncode', 'inputs': {'text': 'Old prompt'}},
         '4': {'class_type': 'LoadImage', 'inputs': {'image': 'old.png'}},
         '5': {'class_type': 'SaveVideo', 'inputs': {'video': ['3:1', 0]}}}
VIDEO_MODELS = {
    'UNETLoader': ('unet_name', 'wan/wan2.1_t2v_1.3B_fp16.safetensors'),
    'CLIPLoader': ('clip_name', 'umt5_xxl_fp8_e4m3fn_scaled.safetensors'),
    'VAELoader': ('vae_name', 'wan_2.1_vae.safetensors'),
}


@contextmanager
def local_server(*, missing_video_model=False):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, payload):
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            url = urlsplit(self.path)
            requests.append((url.path, parse_qs(url.query)))
            if url.path == '/system_stats':
                self.reply({'system': {}})
            elif url.path.startswith('/object_info/'):
                node = url.path.split('/')[-1]
                if node in VIDEO_MODELS:
                    field, name = VIDEO_MODELS[node]
                    available = [] if missing_video_model and node == 'UNETLoader' else [name]
                    options = ['COMBO', {'options': available}] if node == 'CLIPLoader' else [available]
                    self.reply({node: {'input': {'required': {field: options}}}})
                else:
                    self.reply({node: {'input': {}}} if node in ('CreateVideo', 'SaveVideo') else {})
            elif url.path == '/history/test-job':
                self.reply({'test-job': {'status': {'status_str': 'success'}, 'outputs': {
                    '1': {'images': [{'type': 'output', 'filename': 'render.png', 'subfolder': ''},
                                     {'type': 'temp', 'filename': 'preview.png'}]},
                    '5': {'images': [{'type': 'output', 'filename': 'render.mp4', 'subfolder': 'video'}]}}}})
            elif url.path == '/view':
                self.reply(VIDEO if 'render.mp4' in url.query else PNG)
            else:
                self.send_error(404)

        def do_POST(self):
            content = self.rfile.read(int(self.headers['Content-Length']))
            if self.path == '/upload/image':
                requests.append((self.path, content))
                self.reply({'name': 'reference.png', 'subfolder': '', 'type': 'input'})
            elif self.path in ('/prompt', '/queue'):
                requests.append((self.path, json.loads(content)))
                self.reply({'prompt_id': 'test-job'} if self.path == '/prompt' else {})
            else:
                self.send_error(404)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}', requests
        finally:
            server.shutdown()
            worker.join(timeout=2)


class ComfyMediaTests(unittest.TestCase):
    def test_builtin_video_checks_models_and_downloads_only_video(self):
        with tempfile.TemporaryDirectory() as scratch, local_server() as (address, requests):
            client = ComfyMedia(address)
            paths = client.generate_video('夕阳下的海浪', scratch, size='竖屏 9:16', seconds=3,
                                          cancel=threading.Event())
            self.assertEqual([path.read_bytes() for path in paths], [VIDEO])
            submitted = next(payload['prompt'] for route, payload in requests if route == '/prompt')
            self.assertEqual(submitted['6']['inputs']['text'], '夕阳下的海浪')
            self.assertEqual(submitted['37']['inputs']['unet_name'], VIDEO_MODELS['UNETLoader'][1])
            self.assertEqual(submitted['40']['inputs'], {'width': 288, 'height': 512, 'length': 49, 'batch_size': 1})
            self.assertEqual(submitted['49']['inputs']['fps'], 16)
            self.assertEqual(submitted['50']['inputs']['format'], 'mp4')
            self.assertEqual([query['filename'] for route, query in requests if route == '/view'], [['render.mp4']])

    def test_missing_video_model_is_reported_before_submission(self):
        with tempfile.TemporaryDirectory() as scratch, local_server(missing_video_model=True) as (address, requests):
            client = ComfyMedia(address)
            with self.assertRaisesRegex(MediaError, 'wan2.1_t2v_1.3B_fp16'):
                client.generate_video('test', scratch, size='横屏 16:9', seconds=2, cancel=threading.Event())
            self.assertFalse(any(route == '/prompt' for route, _ in requests))

    def test_workflow_upload_outputs_and_job_cancel(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'development') as scratch, local_server() as (address, requests):
            root = Path(scratch)
            workflow = root / 'workflow.json'
            workflow.write_text(json.dumps({'prompt': GRAPH}), encoding='utf-8')
            graph = read_workflow(workflow)
            reference = root / 'image.png'
            reference.write_bytes(PNG)
            client = ComfyMedia(address)
            client.probe()
            cancel = threading.Event()
            paths = client.generate(graph, ('3:1', 'text'), '中文提示词', root / 'results', cancel=cancel,
                                    reference=reference, image_slot=('4', 'image'))
            self.assertEqual([path.read_bytes() for path in paths], [PNG, VIDEO])
            self.assertEqual(graph['3:1']['inputs']['text'], 'Old prompt')
            submitted = next(payload for route, payload in requests if route == '/prompt')['prompt']
            self.assertEqual(submitted['3:1']['inputs']['text'], '中文提示词')
            self.assertEqual(submitted['4']['inputs']['image'], 'reference.png')
            self.assertTrue(any(route == '/upload/image' and PNG in body for route, body in requests))
            with self.assertRaises(MediaError):
                client.generate(graph, ('3:1', 'text'), 'Stop', root / 'cancelled',
                                cancel=cancel, queued=lambda _identity: cancel.set())
            self.assertEqual(requests[-1], ('/queue', {'delete': ['test-job']}))
            self.assertFalse((root / 'cancelled').exists())

    def test_endpoint_restricts_connection_to_the_local_server(self):
        self.assertEqual(local_address('http://localhost:8189/'), 'http://127.0.0.1:8189')
        with self.assertRaises(MediaError):
            local_address('http://example.com:8188')
        with self.assertRaises(MediaError):
            local_address('http://127.0.0.1:8188/path')

    def test_native_plugin(self):
        self._run_native('native_plugin')

    def test_native_video_plugin(self):
        self._run_native('native_video_plugin')

    def test_native_media_request_from_chat(self):
        self._run_native('native_media_request_from_chat')

    def _run_native(self, scenario):
        script = ('import sys; from pathlib import Path; '
                  'sys.path.insert(0, str(Path("development/tests").resolve())); '
                  f'from test_comfy_media import {scenario}; {scenario}()')
        with tempfile.TemporaryDirectory(dir=ROOT / 'development') as data:
            result = subprocess.run([str(BUNDLED_PYTHON), '-E', '-s', '-B', '-X', 'utf8', '-c', script],
                                    cwd=ROOT, env=dict(os.environ, AI_TRAINING_DATA=data),
                                    capture_output=True, text=True, encoding='utf-8', timeout=45,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def native_plugin():
    import tkinter as tk
    from types import SimpleNamespace

    from conversation_popovers import attachment_options
    from local_runtime import LocalRuntime
    from media_panel import _FOLDER
    from paths import ARTIFACTS
    from test_ai_identity_ui import NativeAIIdentityScenario

    scenario = NativeAIIdentityScenario()
    scenario.setUp()
    try:
        app = scenario.app
        draft = 'A blue lake under the stars'
        app.input.insert('1.0', draft)
        action = next(row for _, choices in attachment_options(app) for row in choices if row.key == 'generate-image')
        panel = action.command()
        assert panel.local_prompt.get('1.0', 'end-1c') == draft
        assert panel.local_start.cget('text').startswith('下载画图模型')
        panel.geometry('440x430')
        scenario.update()
        assert panel.local_prompt.winfo_viewable()
        assert not panel.prompt.winfo_viewable()
        right = panel.winfo_rootx() + panel.winfo_width()
        for button in (*panel.tab_buttons.values(), panel.local_start):
            assert button.winfo_viewable()
            assert button.winfo_rootx() + button.winfo_width() <= right

        def begin_download(identity, *, show_progress):
            assert not show_progress
            app.downloading = identity
            app.download_status.set('正在下载 · 12 MB')

        with patch.object(app, 'start_download', side_effect=begin_download) as download:
            panel.local_start.invoke()
            download.assert_called_once_with('image-model', show_progress=False)
        assert app.current_page == 0
        assert '12 MB' in panel.local_notice.get()
        panel.local_stop.invoke()
        assert app.download_cancel.is_set()
        app.download_cancel.clear()

        path = ARTIFACTS / 'local-image.png'
        picture = tk.PhotoImage(master=panel, width=512, height=512)
        picture.put('#2a75b8', to=(0, 0, 512, 512))
        picture.write(str(path), format='png')
        expected = LocalRuntime._validated_png(path)
        seen = []

        def generate(prompt, *, cancel_event):
            seen.append(prompt)
            assert not cancel_event.is_set()
            return path

        app.downloading = None
        ready = app.manager.ready
        with (patch.object(app.manager, 'ready', side_effect=lambda key, **kw: key == 'image-model' or ready(key, **kw)),
              patch('qwen_chat.runtime', return_value=SimpleNamespace(generate_image=generate))):
            app.download_status.set('下载完成。')
            assert panel.local_start.cget('text') == '生成图片'
            panel.local_start.invoke()
            scenario.wait_for(lambda: not app.busy)
        assert seen == [draft]
        assert '图片已保存' in panel.local_notice.get()
        assert any(isinstance(child, tk.Label) and child.cget('image')
                   for child in panel.local_results.winfo_children())
        saved = ARTIFACTS / 'copy.png'
        with patch('media_panel.filedialog.asksaveasfilename', return_value=str(saved)):
            panel.save_local_image(path)
        assert saved.read_bytes() == expected
        assert app.input.get('1.0', 'end-1c') == draft
        scenario.update()
        assert panel._result_card.grid_info()['row'] == 1
        assert panel.tab_pages['local'].canvas.yview()[0] > 0

        panel.geometry('1120x720')
        scenario.update()
        assert panel._result_card.grid_info()['column'] == 1
        assert panel._result_card.winfo_rootx() > panel.local_prompt.winfo_rootx()
        panel.tab_buttons['workflow'].invoke()
        scenario.update()
        assert panel.prompt.winfo_viewable()
        assert not panel.local_prompt.winfo_viewable()
        panel.prompt.insert('1.0', '工作流草稿')
        panel.tab_buttons['local'].invoke()
        scenario.update()
        assert panel.local_prompt.get('1.0', 'end-1c') == draft
        assert panel._result_card.winfo_viewable()
        panel.tab_buttons['workflow'].invoke()
        scenario.update()
        assert panel.prompt.get('1.0', 'end-1c') == '工作流草稿'
        panel.prompt.delete('1.0', 'end')

        app.show_plugins('discover')
        assert app.open_plugin_action('comfy-media') is panel
        workflow = ARTIFACTS / 'media-example.json'
        workflow.write_text(json.dumps(GRAPH), encoding='utf-8')
        with patch('media_panel.filedialog.askopenfilename', return_value=str(workflow)):
            panel.pick_workflow.invoke()
        with local_server() as (address, requests):
            panel.address.set(address)
            panel.check.invoke()
            scenario.wait_for(lambda: not app.busy)
            assert '已连接' in panel.notice.get()
            panel.prompt.insert('1.0', '发光风景')
            panel.start.invoke()
            scenario.wait_for(lambda: not app.busy)
        assert '已保存 2 个' in panel.notice.get(), panel.notice.get()
        assert sorted(item.suffix for item in _FOLDER.iterdir()) == ['.mp4', '.png']
        assert any(route == '/prompt' for route, _ in requests)
    finally:
        scenario.doCleanups()


def native_video_plugin():
    from conversation_popovers import attachment_options
    from media_panel import _FOLDER
    from test_ai_identity_ui import NativeAIIdentityScenario

    scenario = NativeAIIdentityScenario()
    scenario.setUp()
    try:
        app = scenario.app
        draft = 'A blue lake under the stars'
        app.input.insert('1.0', draft)
        action = next(row for _, choices in attachment_options(app) for row in choices if row.key == 'generate-video')
        panel = action.command()
        panel.geometry('440x430')
        scenario.update()
        assert panel.mode == 'video' and panel.video_fields.winfo_viewable()
        assert not panel.local_prompt.winfo_viewable()
        assert panel.prompt.get('1.0', 'end-1c') == draft
        right = panel.winfo_rootx() + panel.winfo_width()
        for button in (panel.video_tab, panel.workflow_tab, panel.start, panel.check):
            assert button.winfo_rootx() + button.winfo_width() <= right
        panel.video_size.set('竖屏 9:16')
        panel.video_seconds.set('4')
        with local_server() as (address, requests):
            panel.address.set(address)
            panel.check.invoke()
            scenario.wait_for(lambda: not app.busy)
            assert '视频模型已就绪' in panel.notice.get(), panel.notice.get()
            panel.start.invoke()
            scenario.wait_for(lambda: not app.busy)
        assert '已保存 1 个' in panel.notice.get(), panel.notice.get()
        play = next(button for button in panel.results.winfo_children() if button.cget('text').startswith('播放视频'))
        with patch('media_panel.os.startfile') as open_file:
            play.invoke()
            assert open_file.call_args.args[0].read_bytes() == VIDEO
        assert app.input.get('1.0', 'end-1c') == draft
        assert [item.suffix for item in _FOLDER.iterdir()] == ['.mp4']
    finally:
        scenario.doCleanups()


def native_media_request_from_chat():
    from media_panel import _SETTING
    from paths import ARTIFACTS
    from test_ai_identity_ui import NativeAIIdentityScenario

    scenario = NativeAIIdentityScenario()
    scenario.setUp()
    try:
        app = scenario.app
        app.project.set_mode(True)
        app._model_available = False

        def send(draft):
            scenario.put(app.input, draft)
            scenario.update()
            assert app.send_button.cget('state') == 'normal', draft
            app.send_button.invoke()
            scenario.update()
            assert scenario.draft() == draft
            panel = app._image_plugin_panel
            assert panel.winfo_viewable()
            return panel

        ready = app.manager.ready
        image_ready = False
        image_path = ARTIFACTS / 'local-image.png'
        image_path.write_bytes(PNG)
        with (local_server() as (address, requests),
              patch.object(app.project, 'send') as project_send,
              patch('qwen_chat.chat') as chat,
              patch.object(app.manager, 'ready',
                           side_effect=lambda key, **kwargs: image_ready if key == 'image-model' else ready(key, **kwargs)),
              patch.object(app, 'start_download') as download,
              patch('qwen_chat.runtime') as runtime):
            render = runtime.return_value.generate_image
            render.return_value = image_path
            app.sessions.set(_SETTING, {'address': address})

            panel = send('/视频')
            assert panel.mode == 'video' and panel.video_fields.winfo_viewable()
            assert not panel.prompt.get('1.0', 'end-1c').strip()
            assert not app.busy and not requests

            assert send('生成一段5秒的苹果滚动视频') is panel
            assert '秒' in panel.notice.get(), panel.notice.get()
            assert not app.busy
            assert not any(route == '/prompt' for route, _ in requests)

            video_draft = '生成一段3秒的苹果滚动视频'
            assert send(video_draft) is panel
            scenario.wait_for(lambda: not app.busy and '已保存 1 个' in panel.notice.get())
            submitted, = [payload['prompt'] for route, payload in requests if route == '/prompt']
            assert '苹果' in submitted['6']['inputs']['text']
            assert submitted['40']['inputs']['length'] == 49
            assert submitted['49']['inputs']['fps'] == 16
            assert scenario.draft() == video_draft
            runtime.assert_not_called()

            scenario.put(app.input, '/')
            palette = app.open_quick_actions(draft_marker=(app.ai_id, app.session_id))
            assert palette.opened
            palette.query.set('视频 4秒 小猫追球')
            scenario.update()
            assert set(palette.rows) == {'media-command'}
            palette.rows['media-command'].invoke()
            scenario.wait_for(lambda: not app.busy and '已保存 1 个' in panel.notice.get())
            submitted = [payload['prompt'] for route, payload in requests if route == '/prompt']
            assert len(submitted) == 2 and submitted[1]['6']['inputs']['text'] == '小猫追球'
            assert submitted[1]['40']['inputs']['length'] == 65
            assert scenario.draft() == '/视频 4秒 小猫追球'

            app.project.set_mode(False)
            image_draft = '生成一张有夕阳的湖景图片'
            assert send(image_draft) is panel
            assert panel.local_prompt.winfo_viewable()
            assert panel.local_start.cget('text').startswith('下载画图模型')
            assert not app.busy
            render.assert_not_called()
            download.assert_not_called()

            image_ready = True
            assert send(image_draft) is panel
            scenario.wait_for(lambda: not app.busy and '图片已保存' in panel.local_notice.get())
            render.assert_called_once()
            assert '夕阳' in render.call_args.args[0]
            assert scenario.draft() == image_draft
            assert not app.history
            project_send.assert_not_called()
            chat.assert_not_called()
            download.assert_not_called()
    finally:
        scenario.doCleanups()
