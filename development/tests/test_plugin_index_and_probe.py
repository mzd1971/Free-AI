"""Verify plugin discovery metadata and a real localhost MCP handshake."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest
from unittest.mock import patch

from mcp_probe import probe_connector
from plugin_index import discover_index, index_url


class PluginIndexTest(unittest.TestCase):
    def test_only_format_one_display_metadata_and_public_links_are_used(self):
        with patch('plugin_index.fetch_public_json', return_value={
            'format': 1, 'title': {'zh': '本地测试索引'}, 'plugins': [
                {'name': '@example/tool', 'title': {'zh': '资料工具'}, 'description': '示例',
                 'versions': [{'version': '1.0.0', 'engines': {'dsh': '>=0.3.0'},
                               'source': {'type': 'npm'}}],
                 'homepage': 'https://example.org/tool', 'command': 'ignored'},
                {'name': 'second', 'homepage': 'file:///C:/Windows'},
                {'name': '@example/tool'}, {'name': '../invalid'}],
        }):
            report = discover_index('https://example.org/index.json')
        self.assertEqual(report['title'], '本地测试索引')
        first, second = report['rows']
        self.assertEqual(first, {'name': '@example/tool', 'title': '资料工具', 'description': '示例',
                                 'version': '1.0.0', 'requires': '>=0.3.0', 'link': 'https://example.org/tool'})
        self.assertEqual(second['link'], '')
        for bad in ('http://example.org/index.json', 'https://127.0.0.1/private', 'https://a:b@example.org/'):
            with self.assertRaises(ValueError):
                index_url(bad)


class MCPConnectionTest(unittest.TestCase):
    def test_real_mcp_discovery_with_session_header_and_sse(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                method = data['method']
                received.append((method, self.headers.get('Mcp-Session-Id'), self.headers.get('Authorization')))
                if method == 'initialize':
                    value = {'protocolVersion': '2025-03-26', 'capabilities': {'tools': {}}}
                elif method == 'notifications/initialized':
                    self.send_response(202)
                    self.end_headers()
                    return
                elif method == 'tools/list':
                    value = {'tools': [{'name': 'lookup'}, {'name': 'compare'}]}
                else:
                    self.send_error(400)
                    return
                body = json.dumps({'jsonrpc': '2.0', 'id': data['id'], 'result': value}).encode()
                stream = method == 'tools/list'
                if stream:
                    body = b'event: message\ndata: ' + body + b'\n\n'
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream' if stream else 'application/json')
                self.send_header('Mcp-Session-Id', 'sample-session')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_DELETE(self):
                received.append(('close', self.headers.get('Mcp-Session-Id'), self.headers.get('Authorization')))
                self.send_response(204)
                self.end_headers()

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
            worker.start()
            try:
                row = {'id': 'a' * 32, 'name': '测试', 'enabled': False,
                       'url': f'http://127.0.0.1:{server.server_port}/mcp'}
                result = probe_connector(row)
            finally:
                server.shutdown()
                worker.join(timeout=2)
        self.assertEqual(result['count'], 2)
        self.assertEqual(result['protocol'], '2025-03-26')
        self.assertEqual(received, [('initialize', None, None), *(
            (method, 'sample-session', None) for method in ('notifications/initialized', 'tools/list', 'close'))])
