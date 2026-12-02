"""Export a single task's saved delivery evidence without loading the project."""
from collections.abc import Mapping
import os
from pathlib import Path, PureWindowsPath
import re

from agent_task_state import _clean
from conversation_export import _atomic_markdown_writer, _plain_heading


_TASK_STATES = {'completed': '本轮已结束', 'review': '本轮结束，待验收', 'stopped': '已停止', 'limit': '达到本轮上限',
                'failed': '未完成', 'unfinished': '仍需处理', 'needs_work': '仍需处理', 'interrupted': '上次任务中断',
                'running': '正在执行项目任务', 'executing': '正在执行项目任务', 'checking': '正在验证任务结果'}
_CHECK_STATES = {'passed': '当时已通过', 'failed': '当时未通过', 'stale': '历史结果待核对', 'error': '当时未能完成检查',
                 'timeout': '当时超时', 'stopped': '当时已停止', 'cancelled': '当时已停止',
                 'blocked': '检查未执行', 'denied': '检查未获授权', 'not_run': '尚未检查'}
_SHA256 = re.compile(r'[0-9a-fA-F]{64}')
_BIDI = str.maketrans('', '', '\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069')


def _record(value):
    return value if isinstance(value, Mapping) else {}


def _items(value):
    return value if isinstance(value, (list, tuple)) else ()


def _display(value, limit=500):
    return _plain_heading(_clean(value, limit).translate(_BIDI)).replace('|', '\\|').replace('://', '\\://')


def _leaf(value):
    if not isinstance(value, (str, Path, PureWindowsPath)):
        return ''
    name = PureWindowsPath(value).name
    return name if name not in ('.', '..') else ''


def _relative_path(value):
    if not isinstance(value, str) or len(value) > 1024 or ':' in value or any(ord(char) < 32 for char in value):
        return ''
    parts = value.replace('\\', '/').split('/')
    if any(not part.strip() or part in ('.', '..') for part in parts):
        return ''
    return '/'.join(parts)


def _number(value):
    return value if type(value) is int and -(2 ** 63) <= value < 2 ** 63 else None


def _changes(result):
    snapshot = _record(result.get('snapshot'))
    paths = snapshot.get('files')
    counts = _items(snapshot.get('line_counts'))
    use_snapshot = isinstance(paths, (list, tuple)) and (snapshot.get('status') in ('ready', 'partial') or
                                                         bool(paths) and snapshot.get('status') is None)
    if not use_snapshot:
        paths = (row if isinstance(row, str) else _record(row).get('path') for row in _items(result.get('changes'))
                 if _record(row).get('applied') is not False)
        counts = ()
    seen = set()
    for index, value in enumerate(paths):
        path = _relative_path(value)
        if not path:
            continue
        key = os.path.normcase(path)
        if key in seen:
            continue
        seen.add(key)
        measure = counts[index] if index < len(counts) else None
        if not (isinstance(measure, (tuple, list)) and len(measure) == 2
                and all(_number(number) is not None and number >= 0 for number in measure)):
            measure = None
        yield path, measure


def _deliverables(result):
    for value in _items(result.get('deliverables')):
        row = _record(value)
        stored_path = row.get('path')
        path = _relative_path(stored_path)
        name = _leaf(row.get('name'))
        if not name and isinstance(stored_path, str) and (path or stored_path.startswith('/')
                                                          or PureWindowsPath(stored_path).is_absolute()):
            name = _leaf(stored_path)
        if not _display(name) and not _display(path):
            continue
        size = _number(row.get('size'))
        digest = row.get('sha256')
        yield (name, path, size if size is not None and size >= 0 else None,
               digest.lower() if isinstance(digest, str) and _SHA256.fullmatch(digest) else '')


def _check_detail(record):
    status = record.get('status')
    code = _number(record.get('returncode'))
    if not isinstance(status, str) or status not in _CHECK_STATES or status == 'not_run':
        if code is None:
            return None
        status = 'passed' if code == 0 and record.get('current') is True else 'failed' if code != 0 else ''
    freshness = ('记录已过期，需重新运行' if record.get('stale') or status == 'stale' else
                 '历史结果，对应检查时的文件' if record.get('current') is True else '历史结果，当前项目状态未核实')
    return ' · '.join(filter(None, (_CHECK_STATES.get(status, '检查状态未记录'), freshness,
                                   f'退出码 {code}' if code is not None else '')))


def _checks(result):
    manual, fixed = (_record(result.get(key)) for key in ('acceptance', 'fixed_check'))
    entries = [(label, detail) for label, row in (('手动检查', manual), ('项目固定检查', fixed))
               if (detail := _check_detail(row))]
    if len(entries) == 2:
        fields = set(manual) | set(fixed)
        if all(manual.get(field) == fixed.get(field) for field in fields - {'source', 'repair_attempt', 'stale'}):
            merged = {**manual, 'stale': bool(manual.get('stale') or fixed.get('stale'))}
            return (('手动检查与固定检查（同一次运行）', _check_detail(merged)),)
    if entries:
        return tuple(entries)
    verification = _record(_record(result.get('task_state')).get('verification'))
    recorded = next((row for row in reversed(_items(verification.get('checks'))) if isinstance(row, Mapping)), {})
    fallback = {**recorded, 'status': verification.get('status') or recorded.get('status')}
    detail = _check_detail(fallback)
    return (('任务核验记录', detail),) if detail else ()


def has_delivery_evidence(result) -> bool:
    result = _record(result)
    return bool(next(_changes(result), None) or next(_deliverables(result), None) or _checks(result))


def export_project_delivery_markdown(path, *, workspace, conversation_title, ai_name, status, result, reverted=False) -> Path:
    """Write a plain Markdown receipt for the saved task to the selected path."""
    destination = Path(path)
    result = _record(result)
    status = status if isinstance(status, str) and status.strip() else result.get('status')
    status = _TASK_STATES.get(status, status) if isinstance(status, str) else ''
    engine = result.get('engine')
    engine_label = 'DeepSeek Harness' if engine == 'harness' else 'Free AI 内置' if engine in ('builtin', '', None) else '未记录'
    lines = ['# 项目交付报告', '', f'- 项目 · {_display(_leaf(workspace)) or "未记录"}',
             f'- 对话 · {_display(conversation_title) or "未命名对话"}', f'- AI · {_display(ai_name) or "Free AI"}',
             f'- 任务状态 · {_display(status) or "未记录"}', f'- 执行引擎 · {engine_label}']
    if reverted:
        lines.extend(('', '本轮已撤回部分或全部文件改动。下文保留历史文件记录，当前文件状态需另行核对。'))
    snapshot_status = _record(result.get('snapshot')).get('status')
    if snapshot_status == 'partial':
        lines.extend(('', '项目快照只覆盖部分文件，文件变更清单仅收录可核实的记录。'))
    elif snapshot_status in ('pending', 'unavailable'):
        lines.extend(('', '本轮结束快照未确认，文件变更清单使用已保存的任务记录。'))

    changes = tuple(_changes(result))
    if changes:
        lines.extend(('', '## 文件变更', ''))
        for relative, count in changes:
            measure = f' · +{count[0]} / -{count[1]}' if count is not None else ''
            lines.append(f'- {_display(relative, 1024)}{measure}')

    delivered = tuple(_deliverables(result))
    if delivered:
        lines.extend(('', '## 交付文件', ''))
        for name, relative, size, digest in delivered:
            summary = [_display(name) or _display(relative, 1024)]
            if relative and relative != name:
                summary.append(_display(relative, 1024))
            if size is not None:
                summary.append(f'{size:,} 字节')
            if digest:
                summary.append(f'SHA-256 {digest}')
            lines.append('- ' + ' · '.join(summary))

    checks = _checks(result)
    if checks:
        lines.extend(('', '## 核验记录', ''))
        lines.extend(f'- {label} · {detail}' for label, detail in checks)
    with _atomic_markdown_writer(destination, prefix='.freeai-delivery-') as stream:
        stream.write('\n'.join(lines) + '\n')
    return destination
