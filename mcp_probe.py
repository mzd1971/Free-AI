"""Check a configured Streamable HTTP MCP endpoint without invoking tools."""

from datetime import datetime, timezone
import json
from urllib.error import HTTPError
from urllib.request import Request

from agent_web import _Request, WebError
from harness_connectors import checked_connector
from remote_api import APIClient, APIError, APICancelled, _is_event_stream, _opener, _stream_events


_VERSIONS = ('2025-03-26', '2025-06-18', '2025-11-25')


class _ProbeRequest(_Request):
    read_timeout = 5


def probe_connector(entry, cancel_event=None):
    endpoint = checked_connector(entry)['url']

    def discover(state):
        opener = _opener(state)
        headers = {'Accept': 'application/json, text/event-stream', 'Content-Type': 'application/json'}

        def exchange(rpc_method=None, identity=None, params=None, *, delete=False):
            payload = {'jsonrpc': '2.0', 'method': rpc_method}
            if identity is not None:
                payload['id'] = identity
            if params is not None:
                payload['params'] = params
            request = Request(endpoint, None if delete else json.dumps(payload).encode('utf-8'), headers,
                              method='DELETE' if delete else 'POST')
            with opener.open(request, timeout=5) as response:
                state.check()
                if identity is None:
                    return None
                if sent := response.headers.get('Mcp-Session-Id'):
                    if len(sent) > 256 or not all(33 <= ord(char) <= 126 for char in sent):
                        raise WebError('连接器返回了无效的会话标识。')
                    headers['Mcp-Session-Id'] = sent
                if _is_event_stream(response):
                    candidates = _stream_events(response, state.check)
                else:
                    candidates = (APIClient._json(response, state),)
                for packet in candidates:
                    if type(packet.get('id')) is int and packet['id'] == identity:
                        if packet.get('jsonrpc') != '2.0' or not isinstance(result := packet.get('result'), dict):
                            raise WebError('连接器未完成 MCP 握手或工具查询。')
                        return result
                raise WebError('连接器没有返回对应的 MCP 响应。')

        try:
            session = exchange('initialize', 1, {'protocolVersion': _VERSIONS[-1], 'capabilities': {},
                                  'clientInfo': {'name': 'Free AI', 'version': '2.8.0'}})
            version = session.get('protocolVersion')
            capabilities = session.get('capabilities')
            if version not in _VERSIONS or not isinstance(capabilities, dict):
                raise WebError('连接器返回了不兼容的 MCP 协议。')
            headers['MCP-Protocol-Version'] = version
            exchange('notifications/initialized')
            tools = exchange('tools/list', 2, {}) if isinstance(capabilities.get('tools'), dict) else {'tools': []}
            entries = tools.get('tools')
            if not isinstance(entries, list):
                raise WebError('连接器返回的工具列表无效。')
            count = sum(isinstance(row, dict) and isinstance(row.get('name'), str) and bool(row['name'])
                        for row in entries)
            return {'count': count, 'more': bool(tools.get('nextCursor')),
                    'protocol': version, 'checked_at': datetime.now(timezone.utc).isoformat(timespec='seconds')}
        except HTTPError as error:
            code = error.code
            error.close()
            if code in (401, 403):
                raise WebError('连接器要求身份验证或拒绝访问。') from None
            raise WebError(f'连接器握手失败（HTTP {code}）。') from None
        except APICancelled:
            raise
        except APIError:
            raise WebError('连接器返回的 MCP 数据无法读取。') from None
        finally:
            if 'Mcp-Session-Id' in headers:
                try:
                    exchange(delete=True)
                except APICancelled:
                    raise
                except HTTPError as error:
                    error.close()
                except (ValueError, OSError):
                    pass

    return _ProbeRequest(cancel_event).run(discover)
