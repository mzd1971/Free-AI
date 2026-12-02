"""Show verified project experiences recorded in a task's model context."""
import logging
import sqlite3
from collections.abc import Mapping

from agent_memory import PROJECT_EXPERIENCE_MODE, _agent, _public, _snippet, _text, _workspace
from app_state import CONVERSATION_QUERY_LIMIT
from conversation_popovers import ActionOption, _AsyncSearchPopover
from shared_experience import _has_credentials, experience_source


_PROOF = '当时验收通过 · 退出码 0 · '
_METHOD = '\n做法：'
_REFERENCE_LIMIT = 16


def _reference_parts(row, agent_id, workspace):
    if (not isinstance(row, Mapping) or not workspace or row.get('agent_id') != agent_id
            or row.get('workspace') != workspace or row.get('scope') != 'project'
            or row.get('source') != 'user' or row.get('verified') is not True or row.get('status') != 'active'
            or row.get('archived') or row.get('stale')):
        return None
    identity = row.get('id')
    if not isinstance(identity, str) or not 0 < len(identity) <= 64:
        return None
    source = experience_source(row)
    if source is None or source['mode'] != PROJECT_EXPERIENCE_MODE:
        return None
    try:
        title = _text(row.get('title'), '经验标题', 100)
        content = _text(row.get('content'), '经验内容', 2000)
    except ValueError:
        return None
    if _has_credentials(title) or _has_credentials(content):
        return None
    proof, separator, method = content.partition(_METHOD)
    if (not separator or not proof.startswith(_PROOF) or not proof[len(_PROOF):].strip()
            or proof.splitlines() != [proof] or not method.strip()):
        return None
    return ' '.join(title.split()), proof, method.strip()


def project_experience_reference(row, *, agent_id, workspace) -> str:
    """Build an editable quote of the approved method and its historical check."""
    try:
        parts = _reference_parts(row, _agent(agent_id), _workspace(workspace))
    except ValueError:
        return ''
    if parts is None:
        return ''
    title, proof, method = parts
    quoted = '\n'.join(f'> {line}' if line else '>' for line in _snippet(method, 1800).splitlines())
    return '\n'.join((f'> 项目经验引用 · {title}', f'> 历史核验 · {_snippet(proof, 600)}', '>', '> 已确认做法',
                      quoted))


def _search_project_experiences(store, agent_id, workspace, query, cancel_event):
    if cancel_event.is_set():
        return []
    try:
        agent_id, workspace = _agent(agent_id), _workspace(workspace)
    except ValueError:
        return []
    if not workspace:
        return []
    needle = query.casefold()
    matches = []
    try:
        with store._connect() as db:
            db.set_progress_handler(cancel_event.is_set, 1000)
            candidates = db.execute("""SELECT * FROM memories WHERE scope='project' AND agent_id=?
                AND workspace=? AND kind='experience' AND source='user' AND verified=1 AND status='active'
                AND archived=0 ORDER BY updated DESC, id""", (agent_id, workspace))
            for candidate in candidates:
                if cancel_event.is_set():
                    return []
                row = _public(candidate)
                parts = _reference_parts(row, agent_id, workspace)
                if parts is None:
                    continue
                title, _, method = parts
                if needle and needle not in title.casefold() and needle not in method.casefold():
                    continue
                matches.append((row, title, method))
                if len(matches) == _REFERENCE_LIMIT:
                    break
    except sqlite3.OperationalError as error:
        if getattr(error, 'sqlite_errorcode', None) != sqlite3.SQLITE_INTERRUPT or not cancel_event.is_set():
            raise
    return [] if cancel_event.is_set() else matches


class ProjectExperiencePicker(_AsyncSearchPopover):
    def __init__(self, owner, store, agent_id, workspace, choose):
        def lookup(query, cancelled):
            return _search_project_experiences(store, agent_id, workspace, query, cancelled)

        def options(items, _query):
            return (('', [ActionOption(row['id'], title, _snippet(' '.join(method.split()), 220), 'memory',
                                       lambda selected=row: choose(selected), status='历史核验')
                          for row, title, method in items]),)

        super().__init__(owner, '引用项目经验', lookup=lookup, build_results=options, icon='memory', width=520,
                         compact=True, search='搜索标题或做法', subtitle='当前 AI 在此项目中保存的已核验经验',
                         pending='正在查找经验…', unavailable='暂时无法读取项目经验',
                         empty_message='没有找到可引用的项目经验', confirm_first=True)
        self.search_entry.configure(validate='key', validatecommand=(self.register(
            lambda value: len(value) <= CONVERSATION_QUERY_LIMIT), '%P'))


def cited_project_experiences(store, result, agent_id, workspace):
    ids = (result or {}).get('memory_ids')
    if not workspace or not isinstance(ids, (list, tuple)) or not ids:
        return ()
    try:
        workspace = _workspace(workspace)
    except ValueError:
        return ()
    rows = []
    for memory_id in dict.fromkeys(value for value in ids[:100] if isinstance(value, str) and 0 < len(value) <= 64):
        try:
            row = store.get(memory_id)
        except ValueError:
            continue
        except (OSError, sqlite3.Error):
            logging.exception('Unable to read cited project experience')
            break
        source = experience_source(row)
        if (row['agent_id'] == agent_id and row['workspace'] == workspace and row['scope'] == 'project'
                and row['verified'] and row['source'] == 'user' and source
                and source['mode'] == PROJECT_EXPERIENCE_MODE):
            rows.append(row)
    return tuple(rows)


def experience_options(app, rows):
    options = []
    for row in rows:
        source = experience_source(row)
        proof, _, _ = row['content'].partition('\n做法：')
        proof = proof if proof.startswith('当时验收通过 · 退出码 0 · ') and '\n' not in proof else ''
        options.append(ActionOption(
            row['id'], row['title'], proof, 'memory',
            lambda session=source['session'], reply=int(source['reply']): app.memories.open_source_reference(
                session, reply, notice=app.status),
            status='原任务', enabled=not app.busy))
    return (('', options),)


def open_cited_experiences(app, anchor, rows):
    return app._show_conversation_popover(anchor, '本轮参考经验', experience_options, build_args=(rows,),
                                          subtitle='已随这轮任务发送给模型的项目经验', icon='memory', width=430)
