"""Native Tk reference and assistant-memory panels for the local studio."""
from datetime import datetime
from pathlib import Path
import queue
import sqlite3
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from knowledge_studio_store import DocumentLibrary, TEXT_TYPES, citation, quoted_answer
from ui_kit import COLORS as C, FlatButton, RoundedFrame, label, ui_font

DB_ERRORS = (ValueError, OSError, sqlite3.Error)


def _time(value):
    return datetime.fromisoformat(value).astimezone().strftime('%Y-%m-%d %H:%M') if value else '—'


def _button(parent, text, command, variant='secondary'):
    return FlatButton(parent, text, command, variant=variant, height=32, font_size=10, radius=8)


def _caption(parent, text='', **opts):
    widget = label(parent, text, anchor='w', justify='left', size=10, color=C['muted'], **opts)
    widget.bind('<Configure>', lambda e: widget.configure(wraplength=max(90, e.width - 6)))
    widget.pack(fill='x', pady=(0, 8))
    return widget


def _viewer(parent, rows=6):
    frame = tk.Frame(parent, bg=C['surface'], highlightbackground=C['line'], highlightthickness=1)
    frame.pack(fill='both', expand=True, pady=(3, 0))
    box = tk.Text(frame, wrap='word', height=rows, width=1, font=ui_font(parent, 11),
                  fg=C['text'], bg=C['input'], padx=10, pady=8, bd=0, state='disabled')
    bar = ttk.Scrollbar(frame, orient='vertical', command=box.yview)
    box.configure(yscrollcommand=bar.set)
    bar.pack(side='right', fill='y')
    box.pack(fill='both', expand=True)
    return box


def _write(box, value):
    box.configure(state='normal')
    box.delete('1.0', 'end')
    box.insert('1.0', value)
    box.configure(state='disabled')


def _table(parent, columns, height=4, expand=False):
    host = tk.Frame(parent, bg=C['surface'])
    host.pack(fill='both' if expand else 'x', expand=expand, pady=(5, 6))
    tree = ttk.Treeview(host, columns=[key for key, *_ in columns], show='headings', selectmode='browse', height=height)
    for key, title, width, stretch in columns:
        tree.heading(key, text=title, anchor='w')
        tree.column(key, width=width, minwidth=48, stretch=stretch)
    scroll = ttk.Scrollbar(host, orient='vertical', command=tree.yview)
    scroll.pack(side='right', fill='y')
    tree.configure(yscrollcommand=scroll.set)
    tree.pack(fill='both', expand=True)
    return tree


class _Studio(tk.Frame):
    def __init__(self, parent, app, heading, description, sections):
        super().__init__(parent, bg=C['surface'], padx=12, pady=10)
        self.app = app
        self.section = None
        label(self, heading, size=19, bold=True).pack(anchor='w')
        _caption(self, description)
        bar = tk.Frame(self, bg=C['surface'])
        bar.pack(fill='x', pady=(0, 9))
        self.tabs = {}
        for key, name in sections:
            btn = _button(bar, name, lambda k=key: self.show_section(k), 'ghost')
            btn.pack(side='left', padx=(0, 3))
            self.tabs[key] = btn
        ttk.Separator(self).pack(fill='x')
        self.status = tk.StringVar(self)
        status = label(self, textvariable=self.status, anchor='w', justify='left', size=10, color=C['secondary'])
        status.bind('<Configure>', lambda e: status.configure(wraplength=max(90, e.width-5)))
        status.pack(side='bottom', fill='x', pady=(6, 0))
        self.content = tk.Frame(self, bg=C['surface'])
        self.content.pack(fill='both', expand=True, pady=(10, 0))

    def show_section(self, key):
        if key not in self.tabs:
            raise ValueError('未知页面 ' + str(key))
        self.section = key
        for name, btn in self.tabs.items():
            btn.configure(variant='selected' if name == key else 'ghost')
        self.refresh()

    def refresh(self):
        for item in self.content.winfo_children():
            item.destroy()
        self.status.set('')
        try:
            getattr(self, '_view_' + self.section)()
        except DB_ERRORS as exc:
            self.status.set(f'无法读取本地数据。{exc}')


class KnowledgeStudio(_Studio):
    """Read-only queries across documents explicitly imported into the shared collection."""
    def __init__(self, parent, app, *, store=None):
        super().__init__(parent, app, '知识库', '管理本机参考资料。此库由本机各 AI 共用，资料不会自动加入聊天、记忆或技能。',
                         [('playground', 'Playground'), ('search', '知识检索'), ('qa', '知识问答'), ('import', '数据接入')])
        self.library = store
        self.query = tk.StringVar(self)
        self.importing = False
        self._poll_id = None
        self.import_report = ''
        self.show_section('playground')

    def destroy(self):
        if self._poll_id is not None:
            self.after_cancel(self._poll_id)
            self._poll_id = None
        super().destroy()

    @property
    def store(self):
        if self.library is None:
            self.library = DocumentLibrary()
        return self.library

    def _view_playground(self):
        sources = self.store.sources()
        label(self.content, '试查一条资料', size=14, bold=True).pack(anchor='w')
        _caption(self.content, f'已接入 {len(sources)} 份文件，共 {sum(x["passage_count"] for x in sources)} 个可引用片段。')
        self._search_bar(lambda: self._open_search(), '检索资料')
        actions = tk.Frame(self.content, bg=C['surface'])
        actions.pack(fill='x', pady=(7, 10))
        _button(actions, '导入本地文件', lambda: self.show_section('import')).pack(side='left', padx=(0, 5))
        _button(actions, '用原文回答', lambda: self._open_search('qa')).pack(side='left')
        label(self.content, '最近接入', size=12, bold=True).pack(anchor='w')
        if sources:
            tree = _table(self.content, [('name','文件',190,True), ('chunks','片段',65,False),
                                        ('time','接入时间',150,False)], expand=True)
            for src in sources[:10]:
                tree.insert('', 'end', values=(src['name'], src['passage_count'], _time(src['imported'])))
        else:
            _caption(self.content, '这里还没有资料。点击「导入本地文件」后，选择一份笔记或说明文档开始。')

    def _search_bar(self, command, title):
        bar = tk.Frame(self.content, bg=C['surface'])
        bar.pack(fill='x', pady=(2, 5))
        entry = ttk.Entry(bar, textvariable=self.query, width=1, font=ui_font(self, 11))
        entry.pack(side='left', fill='x', expand=True, padx=(0, 7), ipady=3)
        entry.bind('<Return>', lambda _: command())
        _button(bar, title, command, 'primary').pack(side='right')

    def _open_search(self, section='search'):
        self.show_section(section)
        if self.query.get().strip():
            self.run_query()

    def _view_search(self):
        _caption(self.content, '输入关键词，选择命中片段可核对原文、文件路径和行号。')
        self._search_bar(self.run_query, '检索')
        self.hits = []
        self.results = _table(self.content, [('source','来源',180,True), ('line','行号',85,False),
                                             ('count','命中词数',76,False)])
        self.results.bind('<<TreeviewSelect>>', self._hit_detail)
        self.detail = _viewer(self.content)
        _write(self.detail, '运行检索后，原文会显示在这里。')

    def _view_qa(self):
        _caption(self.content, '输入问题，查看资料中相关的原句和出处。全程在本机按关键词匹配，不调用语言模型。')
        self._search_bar(self.run_query, '查找答案')
        self.detail = _viewer(self.content)
        _write(self.detail, '尚未提问。仅已导入的资料会参与问答。')

    def run_query(self):
        query = self.query.get().strip()
        try:
            rows = self.store.search(query, limit=8)
        except DB_ERRORS as exc:
            if self.section == 'search':
                self.results.delete(*self.results.get_children())
                self.hits = []
            _write(self.detail, '尚无本次查询的结果。')
            self.status.set(str(exc))
            return
        self.status.set(f'本机关键词检索 · 显示 {len(rows)} 个片段' if self.section == 'search' else
                        '本机摘录 · 最多列出 3 段原文，请核对是否直接回答了问题。')
        if self.section == 'qa':
            _write(self.detail, quoted_answer(query, rows))
        else:
            self.hits = rows
            self.results.delete(*self.results.get_children())
            for i, hit in enumerate(rows):
                self.results.insert('', 'end', iid=str(i), values=(hit['name'],
                                    f'{hit["first_line"]}–{hit["last_line"]}', hit['matches']))
            if rows:
                self.results.selection_set('0')
                self._hit_detail()
            else:
                _write(self.detail, '没有找到相关原文。请更换关键词或先导入资料。')

    def _hit_detail(self, event=None):
        select = self.results.selection()
        if select:
            row = self.hits[int(select[0])]
            _write(self.detail, citation(row) + '\n' + row['path'] + '\n\n' + row['body'])

    def _view_import(self):
        _caption(self.content, '支持 TXT、Markdown、CSV、TSV、JSON、JSONL、RST 和 LOG，每个文件最多 512 KiB。重新导入同一路径可更新内容。')
        bar = tk.Frame(self.content, bg=C['surface'])
        bar.pack(fill='x')
        add = _button(bar, '选择文件…', self.choose_files, 'primary')
        add.pack(side='left', padx=(0, 7))
        remove = _button(bar, '移出资料库', self.remove_selected)
        remove.pack(side='left')
        if self.importing:
            add.configure(state='disabled')
            remove.configure(state='disabled')
        self.docs = {str(doc['id']): doc for doc in self.store.sources()}
        self.file_list = _table(self.content, [('name','文件',160,True), ('size','大小',77,False),
                                               ('count','片段',56,False), ('time','接入时间',140,False)], expand=True)
        for key, doc in self.docs.items():
            self.file_list.insert('', 'end', iid=key, values=(doc['name'], f'{doc["byte_size"]/1024:.1f} KiB',
                                                          doc['passage_count'], _time(doc['imported'])))
        self.file_list.bind('<<TreeviewSelect>>', self._source_selected)
        self.status.set(self.import_report or ('选择文件开始接入。' if not self.docs else '选择一项可查看来源路径。'))

    def _source_selected(self, event=None):
        selection = self.file_list.selection()
        if selection:
            self.status.set(self.docs[selection[0]]['path'])

    def choose_files(self):
        if self.importing:
            return
        files = filedialog.askopenfilenames(parent=self, title='导入本地参考资料',
                                           filetypes=[('支持的文本文件', ' '.join('*'+ext for ext in TEXT_TYPES))])
        if files:
            self.import_files(files)

    def import_files(self, files):
        if self.importing:
            return
        store = self.store
        mailbox = queue.Queue()
        self.importing = True
        self.import_report = '正在建立本地索引…'
        self.refresh()
        def worker():
            counts = dict(added=0, updated=0, unchanged=0)
            errors = []
            try:
                for file in files:
                    try:
                        counts[store.import_file(file)] += 1
                    except DB_ERRORS as exc:
                        errors.append(f'{Path(file).name}：{exc}')
            finally:
                mailbox.put((counts, errors))
        def poll():
            self._poll_id = None
            try:
                counts, errors = mailbox.get_nowait()
            except queue.Empty:
                self._poll_id = self.after(90, poll)
                return
            self.importing = False
            self.import_report = '新增 {added} 份，更新 {updated} 份，未变更 {unchanged} 份。'.format(**counts)
            if errors:
                self.import_report += f' 失败 {len(errors)} 份。' + ' / '.join(errors[:2])
            if self.section in ('import','playground'):
                self.refresh()
                self.status.set(self.import_report)
        threading.Thread(target=worker, daemon=True, name='reference-import').start()
        self._poll_id = self.after(60, poll)

    def remove_selected(self):
        selected = self.file_list.selection()
        if not selected:
            self.status.set('请先选择要移出的资料。')
            return
        doc = self.docs[selected[0]]
        if messagebox.askyesno('移出资料库', '移出「' + doc['name'] + '」及其索引？磁盘上的原文件会保留。', parent=self):
            try:
                self.store.remove(doc['id'])
            except DB_ERRORS as exc:
                self.status.set(str(exc))
                return
            self.import_report = '已移出资料库，原文件仍保留。'
            self.refresh()

_ACTIONS = {'created':'新建', 'updated':'修改', 'corrected':'更正', 'correction_undone':'撤销更正',
            'verified':'核实', 'pinned':'置顶', 'unpinned':'取消置顶', 'importance':'调整重要性',
            'restored':'恢复', 'archived':'归档', 'status_active':'启用', 'status_disabled':'停用',
            'status_pending':'待核实'}
_SOURCES = {'user':'用户', 'agent':'AI', 'system':'系统'}
_STATES = {'active':'启用', 'pending':'待确认', 'disabled':'停用'}


def personal_rows(store, owner):
    return [row for row in store.list(agent_id=owner) if row['scope'] == 'agent' and row['agent_id'] == owner]


def audit_rows(store, owner):
    # Deleted records have no recoverable owner. Joining against live, owner-scoped
    # records avoids exposing their old content or another AI's audit history.
    with store._connect() as db:
        rows = db.execute("""SELECT a.id, a.created, a.action, a.source, m.title, m.id AS memory_id
            FROM memory_audit a JOIN memories m ON m.id=a.memory_id
            WHERE m.scope='agent' AND m.agent_id=? AND m.workspace=''
            ORDER BY a.id DESC LIMIT 150""", (owner,))
        return [dict(r) for r in rows]


def correct_personal(store, owner, chosen, content):
    from shared_experience import _has_credentials
    if chosen['agent_id'] != owner or chosen['scope'] != 'agent':
        raise ValueError('当前 AI 已切换，请重新选择记忆。')
    if not content.strip() or content.strip() == chosen['content']:
        raise ValueError('请输入修改后的内容。')
    if _has_credentials(content):
        raise ValueError('请勿在记忆中保存密码、密钥或其他凭据。')
    # Use the same transactional scope, state and revision checks as chat corrections.
    return store._apply_correction(chosen, title=chosen['title'], content=content.strip(),
        evidence='用户在记忆库手动更正。', agent_id=owner)


class MemoryStudio(_Studio):
    def __init__(self, parent, app):
        super().__init__(parent, app, '记忆库', '查看当前 AI 的专属记忆、来源和变更记录。共享记忆及项目记忆仍在聊天侧栏管理。',
                         [('playground','Playground'), ('library','专属记忆'),
                          ('observations','记忆观测'), ('audit','记忆审计')])
        self.filter = tk.StringVar(self)
        self.owner = app.ai_id
        self.question = tk.StringVar(self)
        self.show_section('playground')

    @property
    def store(self):
        return self.app.personal_memory

    def refresh(self):
        if self.owner != self.app.ai_id:
            self.filter.set('')
            self.question.set('')
        self.owner = self.app.ai_id
        super().refresh()

    def _view_playground(self):
        self.intro = tk.Frame(self.content, bg=C['surface'])
        self.intro.pack(fill='x', expand=True, padx=12)
        heading = label(self.intro, f'问问「{self.app.ai_profile["name"]}」记得什么', size=19, bold=True)
        heading.pack(fill='x')
        heading.bind('<Configure>', lambda e: heading.configure(wraplength=max(120, e.width - 12)))
        label(self.intro, '本机预览，不调用模型，也不计入引用次数。',
              size=10, color=C['muted'], wraplength=460).pack(pady=(3, 12))
        self.suggestions = tk.Frame(self.intro, bg=C['surface'])
        self.suggestions.pack(pady=(0, 6))
        for prompt in ('我们上次约定了什么？', '我喜欢怎样的回答？'):
            def use(text=prompt):
                self.question.set(text)
                self.preview_memory()
            _button(self.suggestions, prompt, use, 'ghost').pack(side='left', padx=2)
        bar = RoundedFrame(self.intro, bg=C['input'], padding=(10, 6), radius=11)
        bar.pack(fill='x', padx=4)
        entry = tk.Entry(bar.body, textvariable=self.question, width=1, font=ui_font(self, 12),
                         bd=0, bg=C['input'], fg=C['text'], insertbackground=C['text'])
        entry.pack(side='left', fill='x', expand=True, padx=(2, 7), ipady=3)
        entry.bind('<Return>', lambda _: self.preview_memory())
        _button(bar.body, '预览检索', self.preview_memory, 'primary').pack(side='left')
        self.manage_link = _button(self.intro, '管理专属记忆', lambda: self.show_section('library'), 'ghost')
        self.manage_link.pack(pady=(6, 0))
        self.preview_results = tk.Frame(self.content, bg=C['surface'])
        self.preview_tree = _table(self.preview_results, [('name','检索到的记忆',170,True), ('terms','匹配词',110,True),
                                                  ('reason','入选原因',190,True)])
        self.preview_tree.bind('<<TreeviewSelect>>', self._preview_detail)
        self.preview_tree.bind('<Double-1>', self.open_preview_source)
        self.preview_tree.bind('<Return>', self.open_preview_source)
        actions = tk.Frame(self.preview_results, bg=C['surface'])
        actions.pack(fill='x')
        self.preview_source = _button(actions, '查看来源与更正', self.open_preview_source)
        self.preview_source.pack(side='left', padx=(0, 5))
        self.preview_source.configure(state='disabled')
        _button(actions, '管理专属记忆', lambda: self.show_section('library'), 'ghost').pack(side='left')
        self.preview_box = _viewer(self.preview_results)
        self.preview_items = {}
        _write(self.preview_box, '输入一个与已保存记忆有关的问题。检索结果及实际选入的文本将在这里显示。')

    def preview_memory(self):
        if self.owner != self.app.ai_id:
            self.refresh()
            return
        self.preview_source.configure(state='disabled')
        self.preview_items = {}
        self.preview_tree.delete(*self.preview_tree.get_children())
        query = self.question.get().strip()
        if not query:
            self.status.set('请先输入一个问题。')
            _write(self.preview_box, '等待输入。')
            return
        self.suggestions.pack_forget()
        self.manage_link.pack_forget()
        self.intro.pack_configure(expand=False, pady=(2, 6))
        self.preview_results.pack(fill='both', expand=True)
        try:
            ids = {r['id'] for r in personal_rows(self.store, self.owner)}
            result = self.store.preview_call(query, agent_id=self.owner, allowed_ids=ids)
        except DB_ERRORS as exc:
            self.status.set(f'无法预览记忆。{exc}')
            _write(self.preview_box, '未生成检索预览。')
            return
        self.preview_items = {r['id']:r for r in result['items'] if r['selected']}
        for identity in result['memory_ids']:
            row = self.preview_items[identity]
            self.preview_tree.insert('', 'end', iid=identity,
                values=(row['title'], '、'.join(row['matched_terms']) or '—', row['reason']))
        self.status.set(f'本机模拟检索选入 {len(self.preview_items)} 条，使用 {result["used_bytes"]} / {result["budget"]} 字节。正式聊天还会考虑记忆授权和路由设置。')
        if self.preview_items:
            self.preview_tree.selection_set(result['memory_ids'][0])
            self._preview_detail()
        else:
            note = ('尚无专属记忆。可在「专属记忆」中新建一条，再回来测试。' if not ids else
                    '没有可用于这个问题的专属记忆。请换用记忆中的关键词，或到「专属记忆」核对记录状态。')
            _write(self.preview_box, note)

    def _preview_detail(self, event=None):
        if self.owner != self.app.ai_id:
            self.refresh()
            return
        selected = self.preview_tree.selection()
        if not selected or selected[0] not in self.preview_items:
            return
        row = self.preview_items[selected[0]]
        _write(self.preview_box, row['title'] + '\n\n本次选入的文本\n' + row['fragment'].strip() +
               '\n\n入选原因\n' + row['reason'])
        self.preview_source.configure(state='normal')

    def open_preview_source(self, event=None):
        if self.owner != self.app.ai_id:
            self.refresh()
            return
        selection = self.preview_tree.selection()
        if not selection:
            return
        identity = selection[0]
        self.filter.set('')
        self.show_section('library')
        if self.tree.exists(identity):
            self.tree.selection_set(identity)
            self.tree.see(identity)
            self._selection()
        else:
            self.status.set('这条记忆已经移出当前范围，请重新检索。')

    def _view_library(self):
        self.rows = {r['id']: r for r in personal_rows(self.store, self.owner)}
        name = self.app.ai_profile['name']
        _caption(self.content, f'{name} · {len(self.rows)} 条专属记忆。选择一条记忆可查看来源、更正内容或核对旧版本。')
        bar = tk.Frame(self.content, bg=C['surface'])
        bar.pack(fill='x')
        label(bar, '查找', size=10).pack(side='left', padx=(0, 5))
        entry = ttk.Entry(bar, width=1, textvariable=self.filter)
        entry.pack(side='left', fill='x', expand=True, ipady=3, padx=(0, 5))
        entry.bind('<KeyRelease>', lambda _: self._filter_rows())
        _button(bar, '新建记忆', lambda: self._edit(None), 'primary').pack(side='left')
        self.tree = _table(self.content, [('title','记忆名称',175,True), ('state','状态',70,False),
                                          ('source','记录者',66,False), ('uses','引用次数',78,False)])
        self.tree.bind('<<TreeviewSelect>>', lambda _: self._selection())
        actions = tk.Frame(self.content, bg=C['surface'])
        actions.pack(fill='x')
        _button(actions, '查看来源', self._selection).pack(side='left', padx=(0, 3))
        _button(actions, '修改历史', self._history).pack(side='left', padx=(0, 3))
        self.correct_btn = _button(actions, '更正内容', self._correct_selected)
        self.correct_btn.pack(side='left')
        self.detail = _viewer(self.content)
        self._filter_rows()

    def _filter_rows(self):
        if self.owner != self.app.ai_id:
            self.refresh()
            return
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        needle = self.filter.get().strip().casefold()
        for key, r in self.rows.items():
            if needle in (r['title'] + '\n' + r['content']).casefold():
                self.tree.insert('', 'end', iid=key, values=(r['title'], '归档' if r['archived'] else _STATES.get(r['status'], r['status']),
                                 _SOURCES.get(r['source'], r['source']), r['access_count']))
        visible = self.tree.get_children()
        if visible:
            self.tree.selection_set(selected[0] if selected and selected[0] in visible else visible[0])
        self._selection()

    def _chosen(self):
        if self.owner != self.app.ai_id:
            self.refresh()
            return
        selection = self.tree.selection()
        return self.rows.get(selection[0]) if selection else None

    def _selection(self):
        if self.owner != self.app.ai_id:
            self.refresh()
            return
        row = self._chosen()
        editable = row and row['status']=='active' and not row['archived'] and row['origin']!='training'
        self.correct_btn.configure(state='normal' if editable else 'disabled')
        if not row:
            _write(self.detail, '没有匹配的记忆。' if self.rows else '当前 AI 尚无专属记忆。可以点击「新建记忆」保存一条。')
            return
        origin = row['evidence'] or ('用户手动保存，没有附加来源摘录。' if row['source']=='user' else '没有保存来源摘录。')
        _write(self.detail, f'{row["title"]}\n{row["content"]}\n\n来源记录\n{origin}\n\n'
               f'核实状态　{"已核实" if row["verified"] else "未核实"}\n'
               f'更新时间　{_time(row["updated"])}\n最近引用　{_time(row["last_access"])}')

    def _history(self):
        row = self._chosen()
        if not row:
            return
        try:
            revisions = self.store.revisions(row['id'], agent_id=self.owner)
            _write(self.detail, '\n\n'.join(f'{_time(r["replaced_at"])} 被替换\n{r["title"]}\n{r["content"]}\n'
                          + (r['evidence'] or '没有附加来源摘录。') for r in revisions) or '这条记忆还没有旧版本。')
        except DB_ERRORS as exc:
            self.status.set(str(exc))

    def _correct_selected(self):
        row = self._chosen()
        if row:
            self._edit(row)

    def _edit(self, row):
        owner = self.app.ai_id
        dialog = tk.Toplevel(self)
        dialog.transient(self.winfo_toplevel())
        dialog.title('更正记忆' if row else '新建专属记忆')
        dialog.configure(bg=C['surface'], padx=16, pady=12)
        dialog.columnconfigure(0, weight=1)
        dialog.rowconfigure(3, weight=1)
        label(dialog, '记忆名称', size=10).grid(row=0, column=0, sticky='w')
        title = tk.StringVar(dialog, value=row['title'] if row else '')
        entry = ttk.Entry(dialog, textvariable=title, width=38, state='readonly' if row else 'normal')
        entry.grid(row=1, column=0, sticky='ew', pady=(4, 9))
        label(dialog, '记忆内容', size=10).grid(row=2, column=0, sticky='w')
        editor = tk.Text(dialog, width=40, height=7, wrap='word', bg=C['input'], fg=C['text'],
                         insertbackground=C['text'], font=ui_font(self, 11))
        editor.grid(row=3, column=0, sticky='nsew', pady=(4, 7))
        if row:
            editor.insert('1.0', row['content'])
        error = tk.StringVar(dialog)
        label(dialog, textvariable=error, size=10, wraplength=360, justify='left', color=C['danger']).grid(row=4,column=0,sticky='w')
        actions = tk.Frame(dialog,bg=C['surface'])
        actions.grid(row=5, column=0, sticky='e', pady=(5, 0))
        def save():
            if self.app.ai_id != owner:
                error.set('当前 AI 已切换，请取消并重新打开。')
                return
            try:
                content = editor.get('1.0', 'end-1c').strip()
                if row:
                    identity = correct_personal(self.store, owner, row, content)['after']['id']
                else:
                    from shared_experience import _has_credentials
                    from unicodedata import normalize
                    normalized = lambda s: ' '.join(normalize('NFKC', s).casefold().split())
                    if any(normalized(r['title']) == normalized(title.get()) for r in personal_rows(self.store, owner)):
                        raise ValueError('专属记忆中已有此名称，请选择原记录进行更正。')
                    if _has_credentials(title.get() + '\n' + content):
                        raise ValueError('请勿在记忆中保存密码、密钥或其他凭据。')
                    identity = self.store.save_user(title.get(), content, agent_id=owner)['id']
            except DB_ERRORS as exc:
                error.set(str(exc))
                return
            dialog.destroy()
            self.filter.set('')
            self.show_section('library')
            if self.tree.exists(identity):
                self.tree.selection_set(identity)
                self.tree.see(identity)
                self._selection()
            self.status.set('更正已保存，可在修改历史中查看旧版本。' if row else '专属记忆已保存。')
        _button(actions, '取消', dialog.destroy, 'ghost').pack(side='left', padx=(0, 4))
        _button(actions, '保存', save, 'primary').pack(side='left')
        dialog.bind('<Escape>', lambda _: dialog.destroy())
        dialog.grab_set()
        (editor if row else entry).focus_set()

    def _view_observations(self):
        rows = personal_rows(self.store, self.owner)
        counts = [r for r in rows if r['access_count']]
        _caption(self.content, f'当前保留 {len(rows)} 条专属记忆，其中 {len(counts)} 条曾被引用。')
        label(self.content, '被引用的记忆', size=12, bold=True).pack(anchor='w')
        if not counts:
            _caption(self.content, '还没有引用记录。聊天中实际使用过的记忆会显示在这里。')
            return
        tree = _table(self.content, [('title','记忆',195,True), ('count','引用次数',98,False),
                                     ('last','最近引用',150,True)], expand=True)
        for row in sorted(counts, key=lambda r: (r['access_count'], r['last_access'] or ''), reverse=True):
            tree.insert('', 'end', values=(row['title'], row['access_count'], _time(row['last_access'])))

    def _view_audit(self):
        events = audit_rows(self.store, self.owner)
        _caption(self.content, f'{self.app.ai_profile["name"]} · 当前保留记忆的最近 150 条变更，按时间倒序显示。')
        label(self.content, '近期变更', size=12, bold=True).pack(anchor='w')
        tree = _table(self.content, [('time','时间',143,False), ('action','变更',87,False),
                                     ('source','操作者',68,False), ('title','记忆名称',145,True)], expand=True)
        for r in events:
            tree.insert('', 'end', iid=str(r['id']), values=(_time(r['created']), _ACTIONS.get(r['action'], r['action']),
                        _SOURCES.get(r['source'], r['source']), r['title']))
        targets = {str(r['id']):r['memory_id'] for r in events}
        def inspect(event=None):
            selection = tree.selection()
            if not selection:
                return
            identity = targets[selection[0]]
            self.filter.set('')
            self.show_section('library')
            if self.tree.exists(identity):
                self.tree.selection_set(identity)
                self.tree.see(identity)
                self._selection()
        tree.bind('<Double-1>', inspect)
        tree.bind('<Return>', inspect)
        _button(self.content, '查看选中记忆', inspect).pack(anchor='w')
        self.status.set('仅显示当前 AI 仍保留的专属记忆，最多列出最近 150 次变更。' if events else '暂无可显示的记忆变更。')
