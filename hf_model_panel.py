"""Browse and download public Hugging Face GGUF models in the native client."""
import logging
import queue
import threading
import tkinter as tk
from tkinter import ttk
import webbrowser

import hf_models
from capability_manager import PackageError
from desktop_app import size_text
from keyboard_shortcuts import is_ime_event
from ui_kit import COLORS as C, FlatButton, Icon, RoundedFrame, label, ui_font


_RESULT_PAGE = 8
_SORTS = {'relevance': '相关性', 'downloads': '下载量', 'recent': '最近更新'}
_TASK_NAMES = {'text-generation': '文字生成', 'text2text-generation': '文字转换',
               'image-text-to-text': '图文模型', 'feature-extraction': '文本向量',
               'text-classification': '文本分类', 'sentence-similarity': '语义相似度'}


class HuggingFacePanel(tk.Frame):
    def __init__(self, app, parent):
        super().__init__(parent, bg=C['bg'])
        self.app = app
        self.query = tk.StringVar(self)
        self.search_message = tk.StringVar(self)
        self.files_message = tk.StringVar(self)
        self.file_detail = tk.StringVar(self)
        self.download_message = tk.StringVar(self)
        self._pending_add = False
        self._repo_id = None
        self._repositories = {}
        self._files = {}
        self._order = 'relevance'
        self._submitted = None
        self._shown = 0
        self._read_requests, self._running_reads = {}, {}
        self._read_poll = None
        self.result_buttons, self._result_cards = {}, {}

        label(self, '搜索模型', size=24, bold=True, anchor='w').pack(fill='x', pady=(10, 10))
        field = RoundedFrame(self, bg=C['input'], border=C['line'], radius=18, padding=(12, 6))
        field.pack(fill='x')
        search = field.body
        Icon(search, 'search', size=19, color=C['muted']).pack(side='left', padx=(2, 8))
        self.search_button = FlatButton(search, '搜索', self.search, variant='primary',
                                       width=74, height=36, font_size=11, radius=10)
        self.search_button.pack(side='right', padx=(6, 0))
        self.clear_button = FlatButton(search, '', self.clear, icon='close', variant='ghost',
                                      width=28, height=30, font_size=9)
        self.entry = tk.Entry(search, textvariable=self.query, width=10, font=ui_font(self, 13),
                              bg=C['input'], fg=C['text'], insertbackground=C['focus'],
                              selectbackground=C['selection_bg'], selectforeground=C['selection_fg'],
                              bd=0, highlightthickness=0)
        self.entry.pack(side='left', fill='x', expand=True, ipady=5)
        self.entry.bind('<Return>', self.search)
        self.entry.bind('<KP_Enter>', self.search)
        self.entry.bind('<Escape>', self._clear_key)
        self.entry.bind('<FocusIn>', lambda _: self._set_search_border(field, C['focus']))
        self.entry.bind('<FocusOut>', lambda _: self._set_search_border(field, C['line']))

        self.examples = tk.Frame(self, bg=C['bg'])
        for name in ('Qwen', 'DeepSeek', 'Gemma', 'Llama'):
            FlatButton(self.examples, name, lambda term=name: self._example(term),
                       variant='accent', height=30, font_size=10, radius=9).pack(side='left', padx=(0, 7))
        self.examples.pack(fill='x', pady=(10, 3))

        self.search_status = self._wrap(self, textvariable=self.search_message)
        self.search_status.pack(fill='x', pady=(10, 6))
        self.toolbar = tk.Frame(self, bg=C['bg'])
        self.sort_buttons = {}
        for order, caption in _SORTS.items():
            button = FlatButton(self.toolbar, caption, lambda value=order: self._change_order(value),
                                variant='selected' if order == self._order else 'ghost',
                                height=30, font_size=10, radius=9)
            button.pack(side='left', padx=(0, 7))
            self.sort_buttons[order] = button

        self.results = tk.Frame(self, bg=C['bg'])
        self.results.pack(fill='x')
        self.more_results_button = FlatButton(self, '显示更多结果', self._append_results, icon='chevron_down',
                                              icon_side='right', variant='ghost', height=34, font_size=10)
        self._file_shell = RoundedFrame(self.results, bg=C['surface'], border=C['line'], radius=12, padding=(12, 9))
        self.files_area = self._file_shell.body
        file_header = tk.Frame(self.files_area, bg=C['surface'])
        file_header.pack(fill='x', pady=(0, 4))
        label(file_header, '模型文件', size=11, bold=True).pack(side='left')
        self.open_button = FlatButton(file_header, '打开原网页', self._open_repository, icon='external_link',
                                      variant='ghost', height=30, font_size=10)
        self.open_button.pack(side='right')
        self.files_repository = self._wrap(self.files_area, text='')
        self.files_repository.pack(fill='x', pady=(0, 6))
        self.reload_button = FlatButton(self.files_area, '重试', self._load_files, icon='refresh',
                                        variant='ghost', height=28, font_size=10)
        self.file_tree = self._table(self.files_area, height=5, columns=(
            ('file', '文件', 160, True),
            ('size', '文件大小', 112, False),
            ('access', '状态', 100, False),
        ))
        self.file_tree.bind('<<TreeviewSelect>>', self._select_file)
        self._file_status = self._wrap(self.files_area, textvariable=self.files_message)
        self._file_status.pack(fill='x', pady=(5, 0))
        self._file_note = self._wrap(self.files_area, textvariable=self.file_detail)
        self._file_actions = tk.Frame(self.files_area, bg=C['surface'])
        self.download_button = FlatButton(self._file_actions, '下载选中文件', self._download, icon='download',
                                          variant='primary', width=132, height=34, font_size=11)
        self.download_button.pack(side='right')
        self._wrap(self._file_actions, textvariable=self.download_message).pack(side='left', fill='x', expand=True)
        self._initial_message()
        self.query.trace_add('write', self._query_changed)
        self.bind('<Destroy>', self._destroyed, add='+')
        self.sync_busy()

    @staticmethod
    def _set_search_border(field, color):
        field.border = color
        field.draw()

    @staticmethod
    def _wrap(parent, **kwargs):
        widget = label(parent, size=10, color=C['muted'], anchor='w', justify='left', **kwargs)

        def wrap(event):
            width = max(1, event.width - 6)
            if widget.winfo_pixels(widget.cget('wraplength')) != width:
                widget.configure(wraplength=width)
        widget.bind('<Configure>', wrap)
        return widget

    @staticmethod
    def _table(parent, height, columns):
        frame = tk.Frame(parent, bg=C['surface'])
        frame.pack(fill='x')
        tree = ttk.Treeview(frame, columns=[column[0] for column in columns],
                            show='headings', selectmode='browse', height=height)
        scrollbar = ttk.Scrollbar(frame, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        tree.pack(side='left', fill='x', expand=True)
        for key, title, width, stretch in columns:
            tree.heading(key, text=title, anchor='w')
            tree.column(key, width=width, minwidth=48, stretch=stretch, anchor='w')
        return tree

    def _query_changed(self, *_):
        if self.query.get().strip():
            if not self.clear_button.winfo_manager():
                self.clear_button.pack(side='right', before=self.entry)
        else:
            self.clear_button.pack_forget()
        if self._read_requests.pop('search', None) is not None:
            self.search_message.set('关键词已改动，按 Enter 搜索。')
        self.sync_busy()

    def sync_busy(self):
        file = self._selected_file()
        downloadable = (file and file['available'] and not self.app.busy
                        and not self._pending_add and not self.app.downloading)
        for button, enabled in ((self.search_button, self.query.get().strip()), (self.download_button, downloadable)):
            state = 'normal' if enabled else 'disabled'
            if button.cget('state') != state:
                button.configure(state=state)

    @staticmethod
    def _perform(title, work, fallback):
        try:
            return work(), ''
        except PackageError as exc:
            return None, str(exc) or fallback
        except Exception:
            logging.exception('Hugging Face model task failed: %s', title)
            return None, fallback

    def _submit_add(self, title, work, done, fallback):
        self._pending_add = True
        self.sync_busy()

        def finish(result):
            self._pending_add = False
            done(*result)
            self.sync_busy()

        self.app.submit(title, lambda: self._perform(title, work, fallback), finish)

    def _submit_read(self, lane, title, work, done, fallback):
        # Bound each lane to one running request and the latest requested replacement.
        self._read_requests[lane] = (title, work, done, fallback)
        if lane not in self._running_reads:
            self._launch_read(lane)

    @staticmethod
    def _start_read_worker(work):
        threading.Thread(target=work, daemon=True).start()

    def _launch_read(self, lane):
        request = self._read_requests[lane]
        title, work, _, fallback = request
        result = queue.Queue(maxsize=1)
        self._running_reads[lane] = request, result
        perform = self._perform
        self._start_read_worker(lambda: result.put(perform(title, work, fallback)))
        if self._read_poll is None:
            self._read_poll = self.after(40, self._poll_reads)

    def _poll_reads(self):
        self._read_poll = None
        for lane, (request, result) in tuple(self._running_reads.items()):
            try:
                value = result.get_nowait()
            except queue.Empty:
                continue
            del self._running_reads[lane]
            if self._read_requests.get(lane) is request:
                del self._read_requests[lane]
                request[2](*value)
            elif lane in self._read_requests:
                self._launch_read(lane)
        if self._running_reads and self._read_poll is None:
            self._read_poll = self.after(40, self._poll_reads)

    def _destroyed(self, event):
        if event.widget is self and self._read_poll is not None:
            self.after_cancel(self._read_poll)
            self._read_poll = None

    def _initial_message(self):
        self.search_message.set('输入模型名、作者/仓库名，或粘贴 Hugging Face 模型链接。')

    def clear(self):
        self.query.set('')
        self._submitted = None
        self._reset_results()
        self.examples.pack(fill='x', before=self.search_status, pady=(10, 3))
        self._initial_message()
        self.entry.focus_set()

    def _clear_key(self, event):
        if is_ime_event(event) or (not self.query.get() and self._submitted is None):
            return None
        self.clear()
        return 'break'

    def _example(self, term):
        self.query.set(term)
        self.entry.focus_set()
        self.search()

    def _change_order(self, order):
        if order == self._order:
            return
        self.sort_buttons[self._order].configure(variant='ghost')
        self._order = order
        self.sort_buttons[order].configure(variant='selected')
        self.search()

    def _reset_results(self):
        self._read_requests.pop('search', None)
        self._read_requests.pop('files', None)
        self._repo_id = None
        self._repositories.clear()
        self._file_shell.pack_forget()
        self._clear_files()
        for card in self._result_cards.values():
            card.destroy()
        self._result_cards.clear()
        self.result_buttons.clear()
        self._shown = 0
        self.toolbar.pack_forget()
        self.more_results_button.pack_forget()

    def search(self, event=None):
        if event is not None and is_ime_event(event):
            return None
        query = self.query.get().strip()
        order = self._order
        submitted = query, order
        if not query or (self._submitted == submitted and 'search' in self._read_requests):
            return 'break'
        if len(query) > 200:
            self.search_message.set('搜索内容太长，请输入不超过 200 字的模型名称或链接。')
            return 'break'
        self._submitted = submitted
        self._reset_results()
        self.examples.pack_forget()
        self.toolbar.pack(fill='x', before=self.results, pady=(0, 8))
        self.search_message.set(f'正在 Hugging Face 搜索「{query}」…')

        def show(repositories, error):
            if error:
                self.toolbar.pack_forget()
                self.search_message.set(error + ' 可按 Enter 重试。')
                return
            if not repositories:
                self.toolbar.pack_forget()
                self.search_message.set(f'没有找到「{query}」的 GGUF 模型。试试缩短名称，或粘贴模型链接。')
                return
            if len(repositories) == 1:
                self.toolbar.pack_forget()
            self._repositories.update((row['repo_id'], row) for row in repositories)
            self._append_results()

        def lookup():
            if order == 'relevance':
                return hf_models.search_models(query)
            return hf_models.search_models(query, order=order)

        self._submit_read('search', 'model search', lookup, show,
                          '暂时无法搜索 Hugging Face，请检查网络连接。')
        return 'break'

    def _append_results(self):
        for repo_id in list(self._repositories)[self._shown:self._shown + _RESULT_PAGE]:
            repository = self._repositories[repo_id]
            owner, _, name = repo_id.rpartition('/')
            card = tk.Frame(self.results, bg=C['bg'])
            card.pack(fill='x', pady=(0, 6))
            self._result_cards[repo_id] = card
            label(card, 'huggingface.co' + (f'  /  {owner}' if owner else ''),
                  size=9, color=C['muted'], anchor='w').pack(fill='x', padx=12)
            title = FlatButton(card, name, lambda item=repo_id: self._select_repository(item),
                               icon='chevron_down', icon_side='right', variant='link',
                               anchor='w', height=36, font_size=13, radius=7)
            title.pack(fill='x')
            self.result_buttons[repo_id] = title
            parts = [_TASK_NAMES.get(repository.get('pipeline_tag'), 'GGUF 模型')]
            parts.append(f'{repository.get("downloads", 0):,} 次下载')
            if repository.get('updated'):
                parts.append('更新于 ' + repository['updated'][:10])
            if repository.get('license'):
                parts.append(repository['license'])
            if repository.get('gated'):
                parts.append('需登录或申请')
            self._wrap(card, text=' · '.join(parts)).pack(fill='x', padx=12)
            tk.Frame(card, bg=C['card_border'], height=1).pack(fill='x', padx=12, pady=(9, 5))
            if hasattr(self.app, 'cap_area'):
                self.app.cap_area.bind_wheel(card)
            self._shown += 1
        total = len(self._repositories)
        if self._shown < total:
            self.search_message.set(f'显示 {self._shown} / {total} 项结果')
            self.more_results_button.pack(anchor='w', pady=(5, 12))
        else:
            self.search_message.set(f'{total} 项结果')
            self.more_results_button.pack_forget()

    def _select_repository(self, repo_id):
        previous = self._repo_id
        if previous:
            self.result_buttons[previous].configure(icon='chevron_down', variant='link')
        if previous == repo_id:
            self._repo_id = None
            self._read_requests.pop('files', None)
            self._file_shell.pack_forget()
            self._clear_files()
            return
        self._repo_id = repo_id
        self.files_repository.configure(text=repo_id)
        self.result_buttons[repo_id].configure(icon='chevron_up', variant='selected')
        self._file_shell.pack(fill='x', after=self._result_cards[repo_id], padx=(12, 0), pady=(0, 16))
        self._load_files()

    def _clear_files(self):
        self._files.clear()
        self.file_tree.delete(*self.file_tree.get_children())
        self.files_message.set('')
        self.file_detail.set('')
        self.download_message.set('')
        self.file_tree.master.pack_forget()
        self.reload_button.pack_forget()
        self._file_note.pack_forget()
        self._file_actions.pack_forget()
        self.sync_busy()

    def _load_files(self):
        repo_id = self._repo_id
        if not repo_id:
            return
        self._clear_files()
        self.files_message.set('正在读取文件…')

        def show(files, error):
            if repo_id != self._repo_id:
                return
            if error:
                self.files_message.set(error)
                self.reload_button.pack(anchor='w', pady=(5, 0))
                return
            if not files:
                self.files_message.set('这个仓库没有列出 GGUF 文件。')
                return
            for index, file in enumerate(files):
                row = str(index)
                self._files[row] = file
                size = size_text(file['size']) if file['size'] is not None else '未知'
                self.file_tree.insert('', 'end', iid=row,
                    values=(file['filename'], size, '可下载' if file['available'] else '不可下载'))
            self.file_tree.configure(height=min(5, len(files)))
            self.file_tree.master.pack(fill='x', before=self._file_status)
            if any(file['available'] for file in files):
                self.files_message.set('选择文件即可下载。首次使用可能还需下载运行组件。')
                self._file_actions.pack(fill='x', pady=(5, 0))
            else:
                self.files_message.set('这个仓库暂时没有可在 Free AI 中下载的文件。')
            self.sync_busy()

        self._submit_read('files', 'model files', lambda: hf_models.model_files(repo_id), show,
                          '暂时无法读取这个仓库，请检查网络连接后重试。')

    def _open_repository(self):
        repository = self._repositories.get(self._repo_id)
        if repository:
            webbrowser.open(repository['url'])

    def _selected_file(self):
        selection = self.file_tree.selection()
        return self._files.get(selection[0]) if selection else None

    def _select_file(self, event):
        file = self._selected_file()
        self.download_message.set('')
        if file:
            detail = '许可 · ' + (file['license'] or '未标注')
            if file['reason']:
                detail += '\n' + file['reason']
            self.file_detail.set(detail)
            if self._file_actions.winfo_manager():
                self._file_note.pack(fill='x', before=self._file_actions)
            else:
                self._file_note.pack(fill='x')
        else:
            self.file_detail.set('')
            self._file_note.pack_forget()
        self.sync_busy()

    def _download(self):
        file = self._selected_file()
        if (not file or not file['available'] or self.app.busy or self._pending_add
                or self.app.downloading):
            return
        repo_id = self._repo_id
        self.download_message.set('正在添加模型…')

        def add():
            identity = hf_models.add_model(self.app.manager, file)
            return identity, self.app.manager.ready(identity)

        def finish(result, error):
            if error:
                message = error
            else:
                identity, ready = result
                if ready:
                    message = '文件已下载，可在对话的本机模型菜单中选用。'
                elif self.app.downloading:
                    message = '模型已添加。当前下载结束后，可在“聊天模型”中下载它。'
                else:
                    self.app.start_download(identity)
                    message = '已提交下载。完成后可在对话的本机模型菜单中选用。'
            if self._repo_id == repo_id and self._selected_file() == file:
                self.download_message.set(message)
            elif error:
                self.app.status.set(message)

        self._submit_add('正在添加 Hugging Face 模型', add, finish, '暂时无法添加模型，请重试。')
