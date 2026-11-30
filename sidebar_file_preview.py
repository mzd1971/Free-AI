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

from project_agent import _checked_stat, _path_parts, _pinned, _read_bytes, _target, _workspace
from project_deliverables import TEXT_PREVIEW_LIMIT
from ui_kit import COLORS as C, FlatButton, label, text_scale, ui_font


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


def reference_rows(paths, draft_paths):
    drafts = {os.path.normcase(path) for path in merge_paths(*draft_paths)}
    rows = []
    for value in merge_paths(*draft_paths, *paths):
        path = Path(value)
        suffix = path.suffix.lower()
        kind = '图片' if suffix in IMAGE_SUFFIXES else '文本' if suffix in TEXT_SUFFIXES else '文件'
        rows.append({'title': ' '.join(path.name.split()), 'path': value,
                     'icon': 'image' if kind == '图片' else 'file',
                     'description': kind + (' · 草稿附件' if os.path.normcase(value) in drafts else '')})
    return rows


@dataclass(frozen=True)
class FilePreview:
    kind: str
    content: str
    folder: Path | None = None


def _thumbnail(data, size):
    system = Path(os.environ.get('SystemRoot', r'C:\Windows'))
    executable = system / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    script = f'$previewSize = {int(size)}\n' + _THUMBNAIL
    command = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
    result = subprocess.run([str(executable), '-NoProfile', '-NonInteractive', '-EncodedCommand', command],
                            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8,
                            check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return result.stdout.decode('ascii').strip()


def read_preview(path, receipt=None, *, thumbnail_size=240):
    """Load bytes off the UI thread and honor the saved version of a delivery."""
    folder = None
    try:
        workspace = receipt.get('workspace') if receipt else None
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
        return FilePreview('text', content.replace('\r\n', '\n').replace('\r', '\n'), folder)
    except (KeyError, OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return FilePreview('notice', '无法预览此文件。', folder)


class SidebarFilePreview(tk.Frame):
    def __init__(self, parent, app, back):
        super().__init__(parent, bg=C['surface'])
        self._app = app
        self.active = None
        self._pending = None
        self._reading = False
        self._image = None
        self.back_button = FlatButton(self, '返回列表', back, icon='arrow_left', variant='ghost',
                                      height=28, font_size=10)
        self.back_button.pack(anchor='w')
        self.title = label(self, bold=True, justify='left', anchor='w')
        self.title.pack(fill='x', pady=(6, 8))
        self.title.bind('<Configure>', lambda event: self.title.configure(wraplength=max(1, event.width)))
        self.content = tk.Frame(self, bg=C['surface'])
        self.content.pack(fill='x')

    def open(self, path, name, receipt=None, *, forget=None):
        self._forget = forget
        self.title.configure(text=name)
        self._render(FilePreview('notice', '正在读取文件…'))
        self.active = object()
        size = min(480, round(208 * text_scale(self)))
        self._pending = self.active, path, receipt, size
        self._read_next()

    def clear(self):
        self.active = self._pending = None
        self._forget = None
        for widget in self.content.winfo_children():
            widget.destroy()
        self._image = None

    def _read_next(self):
        if self._reading or self._pending is None:
            return
        marker, path, receipt, size = self._pending
        self._pending = None
        self._reading = True

        def work():
            result = read_preview(path, receipt, thumbnail_size=size)
            self._app.events.put(('update', self._read_finished, (marker, result)))

        threading.Thread(target=work, daemon=True).start()

    def _read_finished(self, payload):
        marker, result = payload
        self._reading = False
        if self.winfo_exists() and marker is self.active:
            self._render(result)
        self._read_next()

    def _render(self, result):
        for child in self.content.winfo_children():
            child.destroy()
        self._image = None
        if result.kind == 'image':
            try:
                self._image = tk.PhotoImage(master=self, data=result.content, format='png')
                label(self.content, image=self._image).pack(anchor='center')
            except tk.TclError:
                result = FilePreview('notice', '图片无法显示。', result.folder)
        if result.kind == 'text':
            pane = tk.Frame(self.content, bg=C['surface'])
            pane.pack(fill='x')
            scroll = ttk.Scrollbar(pane, orient='vertical')
            body = tk.Text(pane, width=1, height=10, wrap='word', font=ui_font(self, 10),
                           bg=C['side'], fg=C['text'], relief='flat', bd=0, padx=6, pady=6,
                           yscrollcommand=scroll.set)
            body.insert('1.0', result.content or '空文件')
            body.configure(state='disabled')
            scroll.configure(command=body.yview)
            scroll.pack(side='right', fill='y')
            body.pack(side='left', fill='both', expand=True)
        elif result.kind == 'notice':
            label(self.content, result.content, size=10, color=C['muted'], anchor='w', justify='left',
                  wraplength=max(100, self.winfo_width())).pack(fill='x')
        if result.folder is not None or self._forget is not None:
            footer = tk.Frame(self.content, bg=C['surface'])
            footer.pack(fill='x', pady=(8, 0))
            if result.folder is not None:
                FlatButton(footer, '打开目录', lambda: self._app.open_project_folder(result.folder), icon='folder',
                           variant='ghost', height=28, font_size=9).pack(side='left')
            if self._forget is not None:
                FlatButton(footer, '移除记录', self._forget, variant='ghost', height=28, font_size=9).pack(side='right')
        self._app.summary_scroll.bind_wheel(self.content)
