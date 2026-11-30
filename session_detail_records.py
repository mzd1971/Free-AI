"""Build the sidebar records for the active conversation from loaded data."""
import os

from agent_task_state import _clean
from agent_web import WebError, _parse_url
from project_deliverables import task_check
from project_team import _STATUSES as _REVIEW_STATUSES


def _text(value, limit=180):
    return ' '.join(_clean(value, limit).split())


def _turn(value):
    return value if type(value) is int and value >= 0 else None


def _rows(values):
    if isinstance(values, (list, tuple)):
        yield from (row for row in values if isinstance(row, dict))


def _deliverables(receipts):
    def recency(row):
        time = row.get('recorded_at')
        turn = _turn(row.get('assistant_index'))
        return (time if isinstance(time, str) else '', turn if turn is not None else -1)

    unique = {}
    for receipt in sorted(receipts, key=recency, reverse=True):
        path = receipt.get('path')
        if not isinstance(path, str) or not path:
            continue
        workspace = receipt.get('workspace')
        location = os.path.join(workspace, path) if isinstance(workspace, str) else path
        key = os.path.normcase(os.path.normpath(location))
        if key in unique:
            continue
        kind = 'Office 导出' if receipt.get('origin') == 'office' else '项目交付'
        title = _text(receipt.get('name')) or _text(os.path.basename(path)) or '交付文件'
        # The display is bounded. Open/validation actions still receive the untouched receipt.
        description = ' · '.join(filter(None, (kind, _text(path, 240))))
        unique[key] = {'title': title, 'description': description, 'icon': 'file',
                       'turn': _turn(receipt.get('assistant_index')), 'receipt': receipt}
    return list(unique.values())


def collect_details(cards, office_records, session_id, *, active=None):
    """Return current-session outputs, subagents, and web sources without reading storage."""
    details = {'deliverables': [], 'subagents': [], 'sources': []}
    if not isinstance(session_id, str) or not session_id:
        return details

    receipts = [dict(record, workspace=None, project_result=None) for record in _rows(office_records)
                if record.get('session_id') == session_id]
    sources = {}
    for card in reversed(tuple(cards)):
        if getattr(card, 'identity', None) != session_id or not isinstance(card.result, dict):
            continue
        result = card.result
        turn = _turn(getattr(card, 'assistant_index', None))
        outputs = list(_rows(result.get('deliverables')))
        if outputs:
            check = task_check(result)
            receipts.extend(dict(row, workspace=card.workspace, session_id=session_id,
                                 assistant_index=turn, project_result=check) for row in outputs)

        for row in _rows(result.get('team_reviews')):
            status = _text(row.get('status'), 40)
            if card is not active and status in ('queued', 'running'):
                state = '结果尚未记录'
            else:
                state = _REVIEW_STATUSES.get(status, '状态未知')
            title = _text(row.get('title')) or '只读复核'
            model = _text(row.get('model'), 80)
            description = ' · '.join(filter(None, ('只读复核', state, model)))
            details['subagents'].append({'title': title, 'description': description,
                                         'icon': 'sparkle', 'turn': turn})
        for row in _rows(result.get('native_delegations')):
            name = _text(row.get('name'))
            if name and row.get('status') == 'started':
                details['subagents'].append({'title': name, 'description': 'DeepSeek Harness · 已启动',
                                             'icon': 'sparkle', 'turn': turn})

        for row in reversed(list(_rows(result.get('web_sources')))):
            kind = row.get('kind')
            if kind not in ('search', 'page'):
                continue
            try:
                url, host, _ = _parse_url(row.get('url'))
            except (WebError, UnicodeError):
                continue
            previous = sources.get(url)
            if previous and (kind == 'search' or previous['kind'] == 'page'):
                continue
            state = '已读取网页' if kind == 'page' else '搜索结果'
            description = ' · '.join(filter(None, (state, _text(host, 100), _text(row.get('provider'), 60))))
            sources[url] = {'title': _text(row.get('title')) or _text(host, 100),
                            'description': description, 'icon': 'globe', 'turn': turn,
                            'url': url, 'kind': kind}

    details['deliverables'] = _deliverables(receipts)
    details['sources'] = list(sources.values())
    return details
