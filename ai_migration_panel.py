"""Preview, export, and import a single AI from a native client dialog."""

import os
from pathlib import Path
import sqlite3
import tkinter as tk
from tkinter import filedialog, scrolledtext

import ai_migration
from ui_controls import SwitchRow
from ui_kit import COLORS as C, FlatButton, Icon, RoundedFrame, ScrollArea, display_scale, label
from ui_motion import dismiss_dialog, show_dialog
from ui_popover import _absolute_geometry, _monitor_work_area


EXTENSION = '.freeai.json'
FILETYPES = [('Free AI 迁移包', '*' + EXTENSION), ('JSON 文件', '*.json')]
STORAGE_ERRORS = (OSError, ValueError, sqlite3.Error)


class AIMigrationDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root, bg=C['surface'])
        self.withdraw()
        self.title('迁移 AI')
        self.transient(app.root)
        self.protocol('WM_DELETE_WINDOW', self.dismiss)
        self.bind('<Escape>', self.dismiss)
        self.app = app
        self.export_ai = app.ai_id
        self.export_name = ''
        self.bundle = None
        self.imported = None
        self.project_folders = {}
        self.scale = display_scale(self)
        self.notice = tk.StringVar(self)
        self.include_checks = tk.BooleanVar(self, False)

        content = tk.Frame(self, bg=C['surface'])
        content.pack(fill='both', expand=True, padx=self.px(22), pady=self.px(16))
        label(content, '迁移一个 AI', size=16, bold=True).pack(anchor='w')
        modes = tk.Frame(content, bg=C['surface'])
        modes.pack(fill='x', pady=(self.px(12), self.px(10)))
        self.export_mode = FlatButton(modes, '导出当前 AI', lambda: self.switch_mode(self.show_export), height=34, font_size=11)
        self.export_mode.pack(side='left', padx=(0, self.px(6)))
        self.import_mode = FlatButton(modes, '从文件导入', lambda: self.switch_mode(self.show_import), height=34, font_size=11)
        self.import_mode.pack(side='left')

        footer = tk.Frame(content, bg=C['surface'])
        footer.pack(side='bottom', fill='x', pady=(self.px(10), 0))
        self.wrap(footer, textvariable=self.notice, color=C['accent']).pack(fill='x', pady=(0, self.px(6)))
        self.action = FlatButton(footer, '保存迁移包', variant='primary', height=36, font_size=11)
        self.action.pack(side='right')
        self.close_button = FlatButton(footer, '关闭', self.dismiss, variant='ghost', height=36, font_size=11)
        self.close_button.pack(side='right', padx=(0, self.px(6)))

        self.scroll = ScrollArea(content, bg=C['surface'], scrollbar=True)
        self.scroll.pack(fill='both', expand=True)
        self.body = self.scroll.body

        root = app.root
        left, top, right, bottom = _monitor_work_area(root)
        width = min(self.px(560), right - left)
        height = min(self.px(530), bottom - top)
        x = min(max(left, root.winfo_rootx() + (root.winfo_width() - width) // 2), right - width)
        y = min(max(top, root.winfo_rooty() + (root.winfo_height() - height) // 2), bottom - height)
        self.geometry(_absolute_geometry(width, height, x, y))
        self.minsize(min(width, self.px(380)), min(height, self.px(300)))
        self.show_export()
        show_dialog(self)
        self.grab_set()
        self.export_mode.focus_set()

    def px(self, value):
        return round(self.scale * value)

    def wrap(self, parent, text='', *, color=None, size=10, bold=False, **options):
        item = label(parent, text, size=size, color=color or C['muted'], anchor='w', justify='left',
                     bold=bold, wraplength=self.px(320), **options)
        item.bind('<Configure>', lambda event: item.configure(wraplength=max(self.px(48), event.width)))
        return item

    def clear_body(self):
        for child in self.body.winfo_children():
            child.destroy()
        self.scroll.canvas.yview_moveto(0)

    def switch_mode(self, show):
        show()
        self.scroll.settle()

    def show_export(self):
        self.bundle = None
        self.clear_body()
        self.notice.set('')
        self.export_mode.configure(variant='secondary')
        self.import_mode.configure(variant='ghost')
        self.action.configure(text='保存迁移包…', command=self.save_export, state='disabled')
        try:
            bundle = ai_migration.collect_bundle(self.app.sessions, self.app.personal_memory, self.export_ai,
                                                 include_checks=self.include_checks.get())
            summary = ai_migration.bundle_summary(bundle)
        except STORAGE_ERRORS as error:
            self.notice.set(f'无法预览导出内容。{error}')
            return
        self.bundle = bundle
        self.export_name = summary['name']
        self.show_summary(self.body, summary)
        if summary['projects']:
            self.wrap(self.body, f'含 {len(summary["projects"])} 个原项目路径。首次导入时，为每个项目选择本机文件夹。').pack(
                fill='x', pady=(self.px(5), 0))
        self.wrap(self.body, '迁移包是明文 JSON，聊天和记忆中可能有私密内容。请将文件保存在可信位置。',
                  color=C['text'], bold=True).pack(fill='x', pady=(self.px(14), self.px(5)))
        self.wrap(self.body, '导出范围为当前 AI 的身份、已保存的文字对话、专属记忆、共同经历及记忆修订历史。'
                  '所有助手共享的记忆、训练记录、模型、API 配置和密钥、附件及项目文件留在本机。').pack(fill='x')
        SwitchRow(self.body, '附带项目验收证据', self.include_checks, self.show_export,
                  description='只带走已记为经验的验收命令、退出码和部分输出。', bg=C['surface']).pack(
                      fill='x', pady=(self.px(8), 0))
        if self.include_checks.get():
            self.show_checks(self.body, bundle)
        self.scroll.bind_wheel(self.body)
        self.action.configure(state='normal')

    def show_checks(self, parent, bundle):
        checks = bundle.get('project_checks', ())
        if not checks:
            self.wrap(parent, '没有找到可导出的验收证据。').pack(fill='x')
            return
        self.wrap(parent, f'{len(checks)} 条历史验收证据', color=C['text'], bold=True).pack(fill='x', pady=(7, 4))
        preview = scrolledtext.ScrolledText(parent, height=6, wrap='char', borderwidth=0,
                                           bg=C['input'], fg=C['text'])
        preview.insert('1.0', '\n\n'.join(
            f'命令 {check["command"]}\n退出码 {check["returncode"]}' +
            (f'\n{check["output"]}' if check['output'] else '') for check in checks))
        preview.configure(state='disabled')
        preview.pack(fill='x')

    def show_summary(self, parent, summary):
        self.wrap(parent, summary['name'], size=14, color=C['text'], bold=True).pack(fill='x')
        self.wrap(parent, '身份创建时间 · ' + summary['created']).pack(fill='x', pady=(self.px(3), self.px(9)))
        stats = tk.Frame(parent, bg=C['surface'])
        stats.pack(fill='x')
        stats.columnconfigure((0, 1), weight=1, uniform='migration_stats')
        entries = (
            ('file', '文字对话', f'{summary["chats"]} 段', f'{summary["messages"]} 条消息'),
            ('memory', '记忆', f'{summary["memories"]} 条', ''),
            ('book', '共同经历', f'{summary["experiences"]} 条', ''),
            ('clock', '修订历史', f'{summary["revisions"]} 条', ''),
        )
        for index, (icon, title, count, detail) in enumerate(entries):
            row, column = divmod(index, 2)
            card = RoundedFrame(stats, bg=C['side'], radius=10, padding=(10, 7))
            card.grid(row=row, column=column, sticky='nsew', pady=(0, self.px(6)),
                      padx=((0, self.px(4)) if column == 0 else (self.px(4), 0)))
            heading = tk.Frame(card.body, bg=C['side'])
            heading.pack(fill='x')
            Icon(heading, icon, size=16).pack(side='left', padx=(0, self.px(5)))
            label(heading, title, size=10, color=C['muted']).pack(side='left')
            self.wrap(card.body, count, size=15, color=C['accent'], bold=True).pack(fill='x')
            if detail:
                self.wrap(card.body, detail, size=9).pack(fill='x')

    def can_migrate(self):
        if self.app.can_change_ai():
            return True
        self.notice.set(self.app.status.get())
        return False

    def save_export(self):
        if self.bundle is None or not self.can_migrate():
            return
        filename = ''.join(char if char.isalnum() or char in ' -_' else '_' for char in self.export_name[:60]).strip()
        path = filedialog.asksaveasfilename(parent=self, title='保存 Free AI 迁移包', filetypes=FILETYPES,
                                            defaultextension=EXTENSION, initialfile=f'FreeAI-{filename}{EXTENSION}')
        if not path or not self.can_migrate():
            return
        try:
            ai_migration.write_bundle(path, self.bundle)
        except STORAGE_ERRORS as error:
            self.notice.set(f'导出失败。{error}')
        else:
            self.notice.set(f'已导出 {Path(path).name}。')

    def show_import(self):
        self.bundle = None
        self.imported = None
        self.project_folders.clear()
        self.clear_body()
        self.notice.set('')
        self.export_mode.configure(variant='ghost')
        self.import_mode.configure(variant='secondary')
        self.action.configure(text='确认导入', command=self.confirm_import, state='disabled')
        self.import_file = FlatButton(self.body, '选择迁移包…', self.choose_import_file, icon='file', height=34, font_size=11)
        self.import_file.pack(anchor='w')
        self.preview = tk.Frame(self.body, bg=C['surface'])
        self.preview.pack(fill='x', pady=(self.px(10), 0))
        self.wrap(self.preview, '选择本机的 .freeai.json 文件，预览 AI 身份和将要导入的数据。').pack(fill='x')
        self.scroll.bind_wheel(self.body)

    def choose_import_file(self):
        path = filedialog.askopenfilename(parent=self, title='选择 Free AI 迁移包', filetypes=FILETYPES)
        if not path:
            return
        self.bundle = None
        self.imported = None
        self.project_folders.clear()
        self.action.configure(text='确认导入', command=self.confirm_import, state='disabled')
        for child in self.preview.winfo_children():
            child.destroy()
        self.wrap(self.preview, Path(path).name).pack(fill='x', pady=(0, self.px(6)))
        self.notice.set('')
        try:
            bundle = ai_migration.read_bundle(path)
            summary = ai_migration.bundle_summary(bundle)
            existing = ai_migration.existing_import(self.app.sessions, bundle)
        except STORAGE_ERRORS as error:
            self.notice.set(f'无法读取迁移包。{error}')
            return
        self.bundle = bundle
        self.show_summary(self.preview, summary)
        if bundle.get('project_checks'):
            self.show_checks(self.preview, bundle)
        if existing is not None:
            self.wrap(self.preview, '这份迁移包已导入，可打开本机的 AI。').pack(fill='x', pady=(self.px(10), 0))
            self.action.configure(text='打开已导入的 AI', state='normal')
        else:
            self.wrap(self.preview, '导入会在本机添加一位 AI，原有 AI 的数据会保留。').pack(fill='x', pady=(self.px(10), 0))
            if summary['projects']:
                self.show_project_folders(summary['projects'])
            else:
                self.action.configure(state='normal')
        for child in self.preview.winfo_children():
            self.scroll.bind_wheel(child)

    def show_project_folders(self, projects):
        self.wrap(self.preview, '关联本机项目文件夹', size=11, color=C['text'], bold=True).pack(
            fill='x', pady=(self.px(14), self.px(3)))
        self.wrap(self.preview, '原路径仅供辨认。请为每个原项目选择一个不同的本机文件夹。').pack(fill='x')
        for source in projects:
            self.project_folders[source] = folder = tk.StringVar(self)
            box = tk.Frame(self.preview, bg=C['surface'], highlightbackground=C['line'], highlightthickness=1)
            box.pack(fill='x', pady=(self.px(6), 0))
            self.wrap(box, '原项目 · ' + source, color=C['text']).pack(fill='x', padx=self.px(8), pady=(self.px(6), 0))
            destination = tk.StringVar(self, '尚未选择本机文件夹')
            self.wrap(box, textvariable=destination).pack(fill='x', padx=self.px(8))
            button = FlatButton(box, '选择本机文件夹…', lambda f=folder, d=destination: self.choose_project_folder(f, d),
                                icon='folder', height=30, font_size=10)
            button.pack(anchor='e', padx=self.px(8), pady=self.px(4))
            button.bind('<FocusIn>', self.reveal_control, add='+')

    def reveal_control(self, event):
        canvas = self.scroll.canvas
        region_height = max(1, self.body.winfo_reqheight())
        top = event.widget.winfo_rooty() - canvas.winfo_rooty()
        bottom = top + event.widget.winfo_height()
        adjustment = min(0, top) + max(0, bottom - canvas.winfo_height())
        if adjustment:
            canvas.yview_moveto(canvas.yview()[0] + adjustment / region_height)

    def choose_project_folder(self, folder, destination):
        path = filedialog.askdirectory(parent=self, title='选择项目在本机的文件夹', mustexist=True)
        if not path:
            return
        path = os.path.realpath(path)
        if any(other is not folder and os.path.normcase(other.get()) == os.path.normcase(path)
               for other in self.project_folders.values()):
            self.notice.set('这个本机文件夹已分配给另一个项目，请选择不同的文件夹。')
            return
        folder.set(path)
        destination.set('本机文件夹 · ' + path)
        self.notice.set('')
        self.action.configure(state='normal' if all(value.get() for value in self.project_folders.values()) else 'disabled')

    def confirm_import(self):
        if self.bundle is None or not self.can_migrate():
            return
        folders = {source: target.get() for source, target in self.project_folders.items()}
        try:
            result = ai_migration.import_bundle(self.app.sessions, self.app.personal_memory, self.bundle,
                                                project_folders=folders)
        except STORAGE_ERRORS as error:
            self.notice.set(f'导入失败。{error}')
            return
        self.imported = result
        self.action.configure(text='打开已导入的 AI', command=self.open_imported)
        self.open_imported()

    def open_imported(self):
        if not self.app.select_ai(self.imported['ai_id']):
            self.notice.set('迁移包已导入。' + self.app.status.get())
            return
        verb = '已打开' if self.imported['already_imported'] else '已导入'
        self.app.status.set(f'{verb} {self.app.ai_profile["name"]}。')
        self.close()

    def dismiss(self, event=None):
        return dismiss_dialog(self, self.close)

    def close(self, event=None):
        self.grab_release()
        self.destroy()
        focus = self.app.ai_button if self.app.current_page == 2 else self.app.input
        focus.focus_set()
        return 'break'
