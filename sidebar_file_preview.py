"""Bounded, local previews for the conversation details sidebar."""

import base64
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import threading
import tkinter as tk
from tkinter import ttk

from delimited_preview import DelimitedPreview, DelimitedTable, read_table
from paths import ARTIFACTS
from project_agent import _checked_stat, _path_parts, _pinned, _read_bytes, _target, _workspace
from project_deliverables import TEXT_PREVIEW_LIMIT
from ui_kit import COLORS as C, FlatButton, Icon, label, text_scale, ui_font


IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.bmp', '.gif', '.tif', '.tiff'}
TEXT_SUFFIXES = {'.txt', '.md', '.csv', '.tsv', '.log', '.json', '.jsonl', '.yaml', '.yml', '.toml',
                 '.ini', '.py', '.js', '.ts', '.html', '.css', '.xml', '.sql', '.rst'}
MAX_FILES = 32
_IMAGE_LIMIT = 24 * 1024 * 1024
_THUMBNAIL = r'''
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$inputBytes = [IO.MemoryStream]::new()
[Console]::OpenStandardInput().CopyTo($inputBytes)
$inputBytes.Position = 0
$image = [Drawing.Image]::FromStream($inputBytes, $true)
try {
    if ([long]$image.Width * $image.Height -gt 64000000) { exit 2 }
    $scale = [Math]::Min(1.0, $previewSize / [double][Math]::Max($image.Width, $image.Height))
    $width = [Math]::Max(1, [int]($image.Width * $scale))
    $height = [Math]::Max(1, [int]($image.Height * $scale))
    $thumb = [Drawing.Bitmap]::new($width, $height)
    $canvas = [Drawing.Graphics]::FromImage($thumb)
    try {
        $canvas.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $canvas.DrawImage($image, 0, 0, $width, $height)
        $outputBytes = [IO.MemoryStream]::new()
        $thumb.Save($outputBytes, [Drawing.Imaging.ImageFormat]::Png)
        [Console]::Write([Convert]::ToBase64String($outputBytes.ToArray()))
    } finally { $canvas.Dispose(); $thumb.Dispose() }
} finally { $image.Dispose(); $inputBytes.Dispose() }
'''


def local_path(value):
    if not isinstance(value, str) or not value or '\x00' in value:
        raise ValueError('需要一个本机文件路径。')
    path = Path(value)
    if not path.is_absolute() or path.drive.startswith('\\') or '..' in path.parts or ':' in path.name or not path.name:
        raise ValueError('需要一个本机文件路径。')
    return path


def merge_paths(*paths):
    result = {}
    for value in paths:
        try:
            path = local_path(value)
        except ValueError:
            continue
        result.setdefault(os.path.normcase(str(path)), str(path))
        if len(result) >= MAX_FILES:
            break
    return tuple(result.values())


def preview_file_icon(path):
    suffix = Path(path).suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return 'image'
    if suffix in ('.csv', '.tsv', '.xlsx'):
        return 'grid'
    return 'file'


def reference_rows(paths, draft_paths):
    drafts = {os.path.normcase(path) for path in merge_paths(*draft_paths)}
    rows = []
    for value in merge_paths(*draft_paths, *paths):
        path = Path(value)
        suffix = path.suffix.lower()
        kind = '图片' if suffix in IMAGE_SUFFIXES else '文本' if suffix in TEXT_SUFFIXES else '文件'
        rows.append({'title': ' '.join(path.name.split()), 'path': value,
                     'icon': preview_file_icon(path),
                     'description': kind + (' · 草稿附件' if os.path.normcase(value) in drafts else '')})
    return rows


@dataclass(frozen=True)
class FilePreview:
    kind: str
    content: str
    folder: Path | None = None
    notice: str = ''
    table: DelimitedTable | None = None


def _thumbnail(data, size):
    system = Path(os.environ.get('SystemRoot', r'C:\Windows'))
    executable = system / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    script = f'$previewSize = {int(size)}\n' + _THUMBNAIL
    command = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
    result = subprocess.run([str(executable), '-NoProfile', '-NonInteractive', '-EncodedCommand', command],
                            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8,
                            check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return result.stdout.decode('ascii').strip()


def read_preview(path, receipt=None, *, workspace=None, thumbnail_size=240):
    """Load bytes off the UI thread and honor the saved version of a delivery."""
    folder = None
    try:
        if receipt:
            workspace = receipt.get('workspace')
        selected = Path(path) if workspace else local_path(path)
        root = _workspace(workspace or selected.parent)
        parts = _path_parts(path) if workspace else (selected.name,)
        suffix = selected.suffix.lower()
        limit = _IMAGE_LIMIT if suffix in IMAGE_SUFFIXES else TEXT_PREVIEW_LIMIT if suffix in TEXT_SUFFIXES else 0
        with _pinned(root, parts):
            target = _target(root, parts)
            info = _checked_stat(target)
            if info is None or not stat.S_ISREG(info.st_mode):
                return FilePreview('notice', '文件已移动或无法读取。')
            folder = target.parent
            if not limit:
                return FilePreview('notice', f'{info.st_size / 1024:,.1f} KiB · 可在文件夹中查看', folder)
            if info.st_size > limit:
                return FilePreview('notice', '文件较大，请在文件夹中打开。', folder)
            data = _read_bytes(target, limit)
        if data is None:
            return FilePreview('notice', '文件已移动或无法读取。')
        if receipt and hashlib.sha256(data).hexdigest() != receipt['sha256']:
            return FilePreview('notice', '文件已修改，无法预览交付时的版本。', folder)
        if suffix in IMAGE_SUFFIXES:
            return FilePreview('image', _thumbnail(data, thumbnail_size), folder)
        if data.startswith((b'\xff\xfe', b'\xfe\xff')):
            content = data.decode('utf-16')
        else:
            try:
                content = data.decode('utf-8-sig')
            except UnicodeDecodeError:
                content = data.decode('gb18030')
        if '\x00' in content:
            return FilePreview('notice', '无法按文本读取，请在文件夹中打开。', folder)
        content = content.replace('\r\n', '\n').replace('\r', '\n')
        return FilePreview('text', content, folder, table=read_table(content, suffix))
    except (KeyError, OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return FilePreview('notice', '无法预览此文件。', folder)


def read_change_preview(path, workspace, snapshot_dir):
    """Read the selected file's recorded difference from its project snapshot."""
    if not workspace or not snapshot_dir:
        return FilePreview('notice', '这次改动缺少项目快照。')
    from project_snapshot import review_snapshot

    unavailable = FilePreview('notice', '无法读取这次改动的快照差异。')
    try:
        report = review_snapshot(ARTIFACTS / 'project_snapshots', snapshot_dir, workspace, paths=(path,))
    except (OSError, RuntimeError, TypeError, ValueError):
        return unavailable
    files = report.get('files') if isinstance(report, dict) else None
    if not isinstance(files, list):
        return unavailable
    selected = next((entry for entry in files if isinstance(entry, dict) and entry.get('path') == path), None)
    if selected is None or not isinstance(selected.get('diff'), str):
        return unavailable
    clipped = report.get('truncated') is True or selected.get('status') == 'truncated'
    notice = '部分改动超出差异预览上限。' if clipped else ''
    if not selected['diff']:
        return FilePreview('notice', notice or '快照中没有可显示的文本差异。')
    return FilePreview('diff', selected['diff'].replace('\r\n', '\n'), notice=notice)


class SidebarFilePreview(tk.Frame):
    def __init__(self, parent, app, back):
        super().__init__(parent, bg=C['surface'])
        self._app = app
        self.active = None
        self._pending = None
        self._reading = False
        self._image = None
        self._forget = self._on_reference = None
        px = app.px
        self.back_button = FlatButton(self, '返回列表', back, icon='arrow_left', variant='ghost',
                                      height=28, font_size=10)
        self.back_button.pack(anchor='w', pady=(0, px(10)))
        heading = tk.Frame(self, bg=C['surface'])
        heading.pack(fill='x', pady=(0, px(12)))
        tile = tk.Frame(heading, bg=C['tint'])
        tile.pack(side='left', anchor='n', padx=(0, px(9)))
        self.heading_icon = Icon(tile, 'file', size=16)
        self.heading_icon.pack(padx=px(7), pady=px(7))
        words = tk.Frame(heading, bg=C['surface'])
        words.pack(side='left', fill='x', expand=True)
        self.title = label(words, size=12, bold=True, justify='left', anchor='w')
        self.title.pack(fill='x')
        self.location = label(words, size=9, color=C['muted'], justify='left', anchor='w')
        words.bind('<Configure>', lambda event: self._wrap_heading(event.width))
        self.content = tk.Frame(self, bg=C['surface'])
        self.content.pack(fill='x')

    def _wrap_heading(self, width):
        width = max(1, width)
        for widget in (self.title, self.location):
            if widget.winfo_pixels(widget.cget('wraplength')) != width:
                widget.configure(wraplength=width)

    def _set_heading(self, name, icon, *, project_path=None):
        folder = ''
        if project_path is not None:
            name = Path(project_path).name
            parent = Path(project_path).parent.as_posix()
            folder = parent if parent != '.' else ''
        self.heading_icon.configure(icon=icon)
        self.title.configure(text=name)
        self.location.configure(text=folder)
        if folder:
            self.location.pack(fill='x', pady=(self._app.px(3), 0))
        else:
            self.location.pack_forget()

    def open(self, path, name, receipt=None, *, forget=None, workspace=None, action=None):
        size = min(480, round(208 * text_scale(self)))
        self._set_heading(name, preview_file_icon(path),
                          project_path=path if workspace or (receipt and receipt.get('workspace')) else None)
        self._start_read('正在读取文件…',
                         lambda: read_preview(path, receipt, workspace=workspace, thumbnail_size=size),
                         forget=forget, action=action)

    def open_change(self, path, name, *, workspace, snapshot_dir, on_reference=None):
        self._set_heading(name, 'code', project_path=path)
        self._start_read('正在读取快照差异…', lambda: read_change_preview(path, workspace, snapshot_dir),
                         on_reference=on_reference)

    def open_record(self, name, content, *, action=None):
        self.active = object()
        self._pending = self._forget = self._on_reference = None
        self._set_heading(name, 'checklist')
        self._render(FilePreview('record', content), action=action)

    def _start_read(self, notice, read, *, forget=None, on_reference=None, action=None):
        self._forget, self._on_reference = forget, on_reference
        self.active = object()
        self._render(FilePreview('notice', notice))
        self._pending = self.active, read, action
        self._read_next()

    def clear(self):
        self.active = self._pending = None
        self._forget = self._on_reference = None
        for widget in self.content.winfo_children():
            widget.destroy()
        self._image = None

    def _read_next(self):
        if self._reading or self._pending is None:
            return
        marker, read, action = self._pending
        self._pending = None
        self._reading = True

        def work():
            try:
                result = read()
            except Exception:
                result = FilePreview('notice', '暂时无法读取此预览。')
            self._app.events.put(('update', self._read_finished, (marker, result, action)))

        threading.Thread(target=work, daemon=True).start()

    def _read_finished(self, payload):
        marker, result, action = payload
        self._reading = False
        if self.winfo_exists() and marker is self.active:
            self._render(result, action=action if result.folder is not None else None)
        self._read_next()

    def _copy_record(self, content):
        try:
            self.clipboard_clear()
            self.clipboard_append(content)
        except tk.TclError:
            self._app.status.set('无法复制，请选中文本后复制。')
        else:
            self._app.status.set('记录已复制。')

    def _add_diff_reference(self, body, content, start_line):
        marker, reference = self.active, self._on_reference
        lines = content.split('\n')

        def selection():
            ranges = body.tag_ranges('sel')
            if not ranges:
                return None
            first = max(2, int(str(ranges[0]).split('.')[0]) - start_line)
            last, column = map(int, str(ranges[-1]).split('.'))
            stop = last - start_line + bool(column)
            if first < stop and any(line.startswith((' ', '+', '-')) for line in lines[first:stop]):
                return first, stop
            return None

        def insert():
            if marker is self.active and (chosen := selection()) is not None:
                reference(content, *chosen)

        button = FlatButton(self.content, '引用所选行', insert, icon='edit', variant='secondary',
                            height=28, font_size=10, state='disabled')
        button.pack(anchor='e', before=body.master, pady=(0, 6))

        def sync(_event):
            state = 'normal' if selection() is not None else 'disabled'
            if button.cget('state') != state:
                button.configure(state=state)

        body.bind('<<Selection>>', sync, add='+')

    def _render(self, result, *, action=None):
        for child in self.content.winfo_children():
            child.destroy()
        self._image = None
        is_record = result.kind == 'record'
        if action is not None and not is_record:
            caption, icon, command = action
            FlatButton(self.content, caption, command, icon=icon, variant='accent',
                       height=32, font_size=10).pack(fill='x', pady=(0, self._app.px(8)))
        if result.kind == 'image':
            try:
                self._image = tk.PhotoImage(master=self, data=result.content, format='png')
                label(self.content, image=self._image, pady=self._app.px(4)).pack(fill='x')
            except tk.TclError:
                result = FilePreview('notice', '图片无法显示。', result.folder)
        if result.table is not None:
            DelimitedPreview(self.content, result.table,
                             lambda body: self._render_text(body, result)).pack(fill='x')
        elif result.kind in ('text', 'diff', 'record'):
            self._render_text(self.content, result)
        elif result.kind == 'notice':
            notice = label(self.content, result.content, size=10, color=C['muted'], anchor='w', justify='left',
                           wraplength=max(self._app.px(100), self.winfo_width()))
            notice.pack(fill='x', pady=self._app.px(5))
            notice.bind('<Configure>', lambda event: notice.configure(wraplength=max(1, event.width)))
        if result.folder is not None or self._forget is not None or is_record:
            footer = tk.Frame(self.content, bg=C['surface'])
            footer.pack(fill='x', pady=(8, 0))
            if is_record and action is not None:
                caption, icon, command = action
                FlatButton(footer, caption, command, icon=icon, variant='secondary',
                           height=28, font_size=10).pack(anchor='w', pady=(0, 2))
            if result.folder is not None:
                FlatButton(footer, '打开目录', lambda: self._app.open_project_folder(result.folder), icon='folder',
                           variant='ghost', height=28, font_size=9).pack(side='left')
            if self._forget is not None:
                FlatButton(footer, '移除记录', self._forget, variant='ghost', height=28, font_size=9).pack(side='right')
            if is_record:
                FlatButton(footer, '复制记录', lambda: self._copy_record(result.content), icon='copy',
                           variant='ghost', height=28, font_size=9).pack(anchor='w')
        self._app.summary_scroll.bind_wheel(self.content)

    def _render_text(self, parent, result):
        if result.kind in ('text', 'diff', 'record'):
            is_record = result.kind == 'record'
            fixed_width = is_record or result.kind == 'diff'
            pane = tk.Frame(parent, bg=C['surface'])
            pane.pack(fill='x')
            scroll = ttk.Scrollbar(pane, orient='vertical')
            body = tk.Text(pane, width=1, height=10, wrap='char' if fixed_width else 'word',
                           font=ui_font(self, 10, family='Consolas') if fixed_width else ui_font(self, 10),
                           bg=C['side'], fg=C['text'], relief='flat', bd=0, padx=6, pady=6,
                           yscrollcommand=scroll.set, exportselection=result.kind != 'diff')
            if result.kind == 'diff':
                body.tag_configure('metadata', foreground=C['muted'])
                body.tag_configure('added', foreground=C['success'])
                body.tag_configure('removed', foreground=C['danger'])
                if result.notice:
                    body.insert('end', result.notice + '\n\n', 'metadata')
                start_line = int(body.index('end-1c').split('.')[0])
                for index, line in enumerate(result.content.splitlines(keepends=True)):
                    tag = ('metadata' if index < 2 or line.startswith(('@@', '\\ '))
                           else {'+': 'added', '-': 'removed'}.get(line[:1], ''))
                    body.insert('end', line, tag)
            else:
                body.insert('1.0', result.content if is_record else result.content or '空文件')
            body.configure(state='disabled')
            scroll.configure(command=body.yview)
            scroll.pack(side='right', fill='y')
            body.pack(side='left', fill='both', expand=True)
            if result.kind == 'diff' and self._on_reference is not None:
                self._add_diff_reference(body, result.content, start_line)
