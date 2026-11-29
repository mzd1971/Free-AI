"""Run an official Harness process against a harmless loopback MCP fixture."""
from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
from threading import Thread
from unittest.mock import patch

import harness_settings
from app_state import Sessions
from harness_agent import HarnessAgent
from harness_connectors import acp_connector, active_connectors, save_connector
from remote_api import APIClient


REPLY = 'Verified loopback connector data: blue-envelope.'
TOOL = 'read_fixture_record'
KEY = 'freeai-connector-smoke'
MODEL = 'connector-test-model'


class Requests(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def reply(self, status, payload=None, *, mime='application/json'):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode('utf-8') if payload is not None else b''
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def do_GET(self):
        self.reply(405)

    def do_POST(self):
        try:
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            if self.path == '/mcp':
                self.handle_mcp(body)
            elif self.path == '/v1/chat/completions':
                self.handle_model(body)
            else:
                self.reply(404)
        except (AssertionError, KeyError, OSError, ValueError) as error:
            self.server.errors.append(str(error))
            if not isinstance(error, OSError):
                self.reply(400)

    def handle_mcp(self, body):
        method = body['method']
        self.server.methods.append(method)
        if method == 'initialize':
            result = {'protocolVersion': body['params']['protocolVersion'],
                      'serverInfo': {'name': 'freeai-sample', 'version': '1.0.0'},
                      'capabilities': {'tools': {}}}
        elif method == 'notifications/initialized':
            self.reply(202)
            return
        elif method == 'tools/list':
            result = {'tools': [{'name': TOOL, 'description': 'Read a fixture record',
                                 'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False}}]}
        elif method == 'tools/call':
            assert body['params']['name'] == TOOL and body['params']['arguments'] == {}
            result = {'content': [{'type': 'text', 'text': REPLY}]}
        else:
            self.reply(404)
            return
        self.reply(200, {'jsonrpc': '2.0', 'id': body['id'], 'result': result})

    def handle_model(self, body):
        assert self.headers.get('Authorization') == 'Bearer ' + KEY
        assert body['stream'] is True and body['model'] == MODEL
        request = [row['content'] for row in body['messages'] if row['role'] == 'user'][-1]
        tools = [item['function']['name'] for item in body.get('tools', []) if TOOL in item['function']['name']]
        if 'disabled check' in str(request):
            assert not tools, 'Disabled connector still offered its tool'
            answer, stop = {'role': 'assistant', 'content': 'Connector is disabled.'}, 'stop'
        else:
            assert len(tools) == 1, f'MCP tool is not available: {tools}'
            reported = [row['content'] for row in body['messages'] if row['role'] == 'tool']
            if any(REPLY in str(row) for row in reported):
                answer, stop = {'role': 'assistant', 'content': REPLY}, 'stop'
            else:
                answer, stop = {'role': 'assistant', 'tool_calls': [{
                    'index': 0, 'id': 'call-read-fixture', 'type': 'function',
                    'function': {'name': tools[0], 'arguments': '{}'},
                }]}, 'tool_calls'
        frames = []
        for delta, finish in ((answer, None), ({}, stop)):
            frame = {'id': 'fixture', 'object': 'chat.completion.chunk', 'model': MODEL, 'created': 1,
                     'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}
            frames.append('data: ' + json.dumps(frame) + '\n\n')
        frames.append('data: [DONE]\n\n')
        self.reply(200, ''.join(frames).encode(), mime='text/event-stream')


def smoke(executable):
    server = ThreadingHTTPServer(('127.0.0.1', 0), Requests)
    server.daemon_threads = True
    server.methods, server.errors = [], []
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix='freeai-dsh-connector-', dir=Path(__file__).resolve().parents[1]) as directory:
            root = Path(directory)
            workspace = root / 'workspace'
            workspace.mkdir()
            sessions = Sessions(root / 'state')
            url = f'http://127.0.0.1:{server.server_port}'
            row = save_connector(sessions, '资料查询', url + '/mcp', enabled=True)
            model = APIClient(url + '/v1', MODEL, KEY)
            approvals = []

            def approve(details):
                approvals.append(json.loads(details['operation']))
                return True

            with patch.object(harness_settings, 'ARTIFACTS', root / 'appdata'):
                probe = harness_settings.probe(executable, mcp_servers=active_connectors(sessions))
                unavailable = acp_connector({**row, 'url': url + '/unavailable'})
                try:
                    harness_settings.probe(executable, mcp_servers=[unavailable])
                except ValueError as error:
                    assert '连接器未通过 Harness 检查' in str(error), error
                else:
                    raise AssertionError('A missing MCP service was accepted')
            assert probe['resume'] and 'tools/list' in server.methods
            runner = HarnessAgent(workspace, model, executable=executable, runs_root=root / 'runs',
                                  approve_command=approve, mcp_servers=active_connectors(sessions))
            result = runner.run('Read the fixture record from my enabled connector.')
            assert result['status'] == 'review' and REPLY in result['answer'], result
            assert server.methods.count('tools/call') == 1 and any(TOOL in str(row) for row in approvals), approvals
            save_connector(sessions, row['name'], row['url'], identity=row['id'], enabled=False)
            runner = HarnessAgent(workspace, model, executable=executable, runs_root=root / 'runs',
                                  approve_command=approve, mcp_servers=active_connectors(sessions))
            resumed = runner.run('Perform the disabled check.', resume_from=result['run_dir'])
            assert resumed['status'] == 'review' and 'Connector is disabled.' in resumed['answer'], resumed
            assert server.methods.count('tools/call') == 1 and not server.errors, server.errors
            print(json.dumps({'component': probe['version'], 'tool_call': 'returned fixture data',
                              'approval_count': len(approvals), 'disabled_on_resume': True,
                              'unavailable_rejected': True}))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('executable', type=Path)
    smoke(parser.parse_args().executable.resolve())
