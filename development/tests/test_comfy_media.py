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


@contextmanager
def local_server():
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
        script = ('import sys; from pathlib import Path; '
                  'sys.path.insert(0, str(Path("development/tests").resolve())); '
                  'from test_comfy_media import native_plugin; native_plugin()')
        with tempfile.TemporaryDirectory(dir=ROOT / 'development') as data:
            result = subprocess.run([str(BUNDLED_PYTHON), '-E', '-s', '-B', '-X', 'utf8', '-c', script],
                                    cwd=ROOT, env=dict(os.environ, AI_TRAINING_DATA=data),
                                    capture_output=True, text=True, encoding='utf-8', timeout=45,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def native_plugin():
    from conversation_popovers import attachment_options
    from media_panel import _FOLDER
    from paths import ARTIFACTS
    from test_ai_identity_ui import NativeAIIdentityScenario

    scenario = NativeAIIdentityScenario()
    scenario.setUp()
    try:
        app = scenario.app
        app.show_plugins('discover')
        panel = app.open_plugin_action('comfy-media')
        action = next(row for _, choices in attachment_options(app) for row in choices if row.key == 'generate-image')
        assert action.command() is panel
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
