"""Exercise optional connector persistence and protocol negotiation."""
from pathlib import Path
import tempfile
import unittest

from app_state import Sessions
from harness_connectors import (active_connectors, load_connectors, remove_connector,
                                require_connector_support, save_connector)


class HarnessConnectorTest(unittest.TestCase):
    def test_only_enabled_connections_survive_reopen_and_match_acp_schema(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            sessions = Sessions(root)
            row = save_connector(sessions, '资料查询', 'https://example.org/mcp')
            self.assertFalse(row['enabled'])
            self.assertEqual(active_connectors(sessions), [])
            save_connector(sessions, '资料服务', row['url'], enabled=True, identity=row['id'])
            reopened = Sessions(root)
            self.assertEqual(active_connectors(reopened), [
                {'type': 'http', 'name': 'freeai-' + row['id'][:16], 'url': row['url'], 'headers': []}])
            remove_connector(reopened, row['id'])
            self.assertEqual(load_connectors(Sessions(root)), [])

    def test_http_is_local_and_secrets_do_not_go_in_settings(self):
        with tempfile.TemporaryDirectory() as scratch:
            sessions = Sessions(Path(scratch))
            for url in ('https://user:token@example.org/mcp', 'https://example.org/mcp?secret=1',
                        'file:///tmp/mcp', 'http://example.org/mcp', 'http://127.0.0.1:0/mcp',
                        'https://example.org/mcp#fragment'):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    save_connector(sessions, '资料服务', url)
            first = save_connector(sessions, 'Lookup', 'http://127.0.0.1:8765/mcp')
            with self.assertRaises(ValueError):
                save_connector(sessions, ' lookup ', 'https://example.org/mcp')
            self.assertEqual(load_connectors(sessions), [first])

    def test_requires_advertised_http_support_only_when_attaching(self):
        configure = {'agentCapabilities': {'mcpCapabilities': {'http': True}}}
        require_connector_support({}, [])
        require_connector_support(configure, [{}])
        with self.assertRaisesRegex(ValueError, '不支持 HTTP'):
            require_connector_support({'agentCapabilities': {'mcpCapabilities': {'sse': True}}}, [{}])
