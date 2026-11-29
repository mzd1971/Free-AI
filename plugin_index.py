"""Read user-selected DSH format-1 indexes as discovery metadata."""

from datetime import datetime, timezone
import re
from urllib.parse import urlsplit

from agent_web import _parse_url, fetch_public_json


INDEX_KEY = 'freeai_plugin_index_urls'
MAX_INDEXES = 6
_PACKAGE = re.compile(r'(?:@[a-z0-9._-]+/)?[a-z0-9][a-z0-9._-]{0,199}', re.I | re.ASCII)


def index_url(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError('请输入索引的 HTTPS 地址。')
    value = value.strip()
    address, _, port = _parse_url(value)
    if not address.startswith('https://') or port != 443 or urlsplit(value).fragment:
        raise ValueError('索引地址须为公开 HTTPS 地址，且不能带片段。')
    return address


def index_urls(sessions):
    saved = sessions.get(INDEX_KEY, [])
    urls = []
    for value in saved[:MAX_INDEXES] if isinstance(saved, list) else ():
        try:
            address = index_url(value)
        except ValueError:
            continue
        if address not in urls:
            urls.append(address)
    return urls


def _text(value, limit):
    if isinstance(value, dict):
        value = next((value[locale] for locale in ('zh-CN', 'zh', 'en') if isinstance(value.get(locale), str)), '')
    if not isinstance(value, str):
        return ''
    return ' '.join(re.sub(r'[\x00-\x1f\x7f]', ' ', value).split())[:limit]


def discover_index(value, cancel_event=None):
    address = index_url(value)
    data = fetch_public_json(address, cancel_event)
    if not isinstance(data, dict) or type(data.get('format')) is not int or data['format'] != 1:
        raise ValueError('请使用 DSH format 1 插件索引。')
    plugins = data.get('plugins')
    if not isinstance(plugins, list) or len(plugins) > 500:
        raise ValueError('该索引应包含插件清单，最多 500 个条目。')
    known = set()
    rows = []
    for plugin in plugins:
        if cancel_event is not None and cancel_event.is_set():
            from remote_api import APICancelled

            raise APICancelled('已停止读取插件索引。')
        name = plugin.get('name') if isinstance(plugin, dict) else ''
        if not isinstance(name, str) or not _PACKAGE.fullmatch(name) or len(name) > 214 or name.casefold() in known:
            continue
        known.add(name.casefold())
        versions = plugin.get('versions')
        tags = plugin.get('dist-tags')
        latest = tags.get('latest') if isinstance(tags, dict) else None
        versions = [item for item in versions[:100] if isinstance(item, dict)
                    and isinstance(item.get('version'), str)] if isinstance(versions, list) else []
        release = next((item for item in versions if item['version'] == latest), versions[0] if versions else {})
        spec = release.get('engines', {})
        repository = plugin.get('repository')
        repository = repository.get('url') if isinstance(repository, dict) else repository
        link = plugin.get('homepage') or repository
        source = release.get('source')
        if not link and isinstance(source, dict) and source.get('type') == 'npm':
            link = 'https://www.npmjs.com/package/' + name
        try:
            link = index_url(link)
        except ValueError:
            link = ''
        rows.append({'name': name, 'title': _text(plugin.get('title'), 100) or name,
                     'description': _text(plugin.get('description'), 360),
                     'version': _text(release.get('version'), 60),
                     'requires': _text(spec.get('dsh'), 100) if isinstance(spec, dict) else '',
                     'link': link})
    return {'title': _text(data.get('title'), 120) or urlsplit(address).hostname,
            'checked_at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'rows': rows}
