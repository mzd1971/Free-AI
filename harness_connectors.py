"""Streamable HTTP MCP connectors passed to the official Harness ACP runtime."""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit
from uuid import uuid4


SETTINGS_KEY = 'harness_connectors'
MAX_CONNECTORS = 12
_ID = re.compile(r'[a-f0-9]{32}')


def _loopback(host):
    if host and host.lower() == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def checked_connector(entry):
    if not isinstance(entry, dict):
        raise ValueError('连接器记录无效。')
    identity, name, url, enabled = (entry.get(key) for key in ('id', 'name', 'url', 'enabled'))
    if not isinstance(identity, str) or not _ID.fullmatch(identity) or type(enabled) is not bool:
        raise ValueError('连接器记录无效。')
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 50 or any(
            ord(char) < 32 or ord(char) == 127 for char in name):
        raise ValueError('请填写 1 到 50 字的连接器名称。')
    if not isinstance(url, str) or not url.strip() or len(url) > 2000 or any(
            char.isspace() or ord(char) < 32 or char in r'\?#' for char in url.strip()):
        raise ValueError('请填写不含空格、查询参数或片段的 MCP 地址。')
    url = url.strip()
    try:
        parsed = urlsplit(url)
        port = parsed.port
        host = parsed.hostname
    except ValueError:
        raise ValueError('MCP 地址或端口无效。') from None
    if (not host or parsed.username is not None or parsed.password is not None or port == 0
            or parsed.scheme not in ('http', 'https')):
        raise ValueError('请填写完整的 MCP 地址，地址里不要包含凭据。')
    if parsed.scheme == 'http' and not _loopback(host):
        raise ValueError('远程服务器请使用 HTTPS。本机服务可以使用 HTTP。')
    return {'id': identity, 'name': name.strip(), 'url': url, 'enabled': enabled}


def load_connectors(sessions):
    configured = sessions.get(SETTINGS_KEY, [])
    rows = []
    if not isinstance(configured, list):
        return rows
    seen = set()
    for item in configured[:MAX_CONNECTORS]:
        try:
            row = checked_connector(item)
        except ValueError:
            continue
        if row['id'] not in seen:
            rows.append(row)
            seen.add(row['id'])
    return rows


def save_connector(sessions, name, url, *, identity=None, enabled=False):
    rows = load_connectors(sessions)
    row = checked_connector({'id': identity or uuid4().hex, 'name': name, 'url': url, 'enabled': enabled})
    if any(item['id'] != row['id'] and item['name'].casefold() == row['name'].casefold() for item in rows):
        raise ValueError('已有同名连接器，请填写另一个名称。')
    for index, item in enumerate(rows):
        if item['id'] == row['id']:
            rows[index] = row
            break
    else:
        if len(rows) == MAX_CONNECTORS:
            raise ValueError(f'最多保存 {MAX_CONNECTORS} 个连接器。')
        rows.append(row)
    sessions.set(SETTINGS_KEY, rows)
    return row


def remove_connector(sessions, identity):
    rows = load_connectors(sessions)
    sessions.set(SETTINGS_KEY, [row for row in rows if row['id'] != identity])


def acp_connector(entry):
    row = checked_connector(entry)
    # ACP tools use a stable short namespace. The label can be edited independently.
    return {'type': 'http', 'name': 'freeai-' + row['id'][:16], 'url': row['url'], 'headers': []}


def active_connectors(sessions):
    return [acp_connector(row) for row in load_connectors(sessions) if row['enabled']]


def require_connector_support(initialized, connectors):
    if not connectors:
        return
    agent = initialized.get('agentCapabilities')
    mcp = agent.get('mcpCapabilities') if isinstance(agent, dict) else None
    if not isinstance(mcp, dict) or mcp.get('http') is not True:
        raise ValueError('这个 Harness 版本不支持 HTTP 连接器，请在设置中安装兼容组件。')
