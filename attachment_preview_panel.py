"""Preview a selected file without touching the draft until the user confirms."""

from queue import Empty, SimpleQueue
from threading import BoundedSemaphore, Thread
import tkinter as tk
from tkinter import ttk

from attachment_preview import inspect_file
from delimited_preview import DelimitedPreview
from ui_kit import COLORS as C, FlatButton, label, ui_font
from ui_popover import Popover


_READERS = BoundedSemaphore(2)


def _inspect(path, image_box, manager, results):
    if not _READERS.acquire(blocking=False):
        results.put('另有文件正在读取。请稍候重新打开预览。')
        return
    try:
        results.put(inspect_file(path, image_box, manager=manager))
    except FileNotFoundError:
        results.put('找不到文件，请重新选择。')
    except PermissionError:
        results.put('无法读取此文件，请检查文件访问权限。')
    except Exception:
        results.put('无法读取此文件，请确认文件格式和完整性。')
    finally:
        _READERS.release()


def _file_size(size):
    if size < 1024:
        return f'{size} B'
    if size < 1024 ** 2:
        return f'{size / 1024:.1f} KiB'
    return f'{size / 1024 ** 2:.1f} MiB'


class AttachmentPreview(Popover):
    def __init__(self, owner, paths, *, add=None, manager=None):
        super().__init__(owner, '附件预览', icon='file', width=550)
        self.paths = paths
        self.add = add
        self.manager = manager
        self._poll_job = None
        self._current = None
        self._photo = None
        self.insert_button = None
        if len(paths) > 1:
            selectors = tk.Frame(self.body, bg=C['surface'])
            selectors.pack(fill='x', pady=(0, self.px(8)))
            for name, path in paths:
                FlatButton(selectors, name, lambda path=path: self._load(path), variant='ghost',
                           height=28, font_size=10).pack(side='left')
        self.content = tk.Frame(self.body, bg=C['surface'])
        self.content.pack(fill='x')
        self.finish()

    def open(self, anchor):
        super().open(anchor)
        if self.opened:
            self._load(self.paths[0][1])

    def close(self, restore_focus=False, *, fade=False):
        self._cancel_poll()
        return super().close(restore_focus, fade=fade)

    def _cancel_poll(self):
        if self._poll_job is not None:
            self.after_cancel(self._poll_job)
            self._poll_job = None

    def _reset_content(self):
        for child in self.content.winfo_children():
            child.destroy()
        self._photo = None
        self.insert_button = None

    def _load(self, path):
        self._cancel_poll()
        self._current = path
        self._reset_content()
        name = path.name
        self.subtitle.configure(
            text=name if len(name) <= 48 else name[:30] + '…' + name[-16:],
            wraplength=max(64, self._bounds[-1] - self.px(130)), justify='left')
        self._line('正在读取文件…')
        self.scroll.canvas.yview_moveto(0)
        _, top, _, bottom, width = self._bounds
        image_box = (max(64, width - self.px(48)), max(64, min(self.px(330), bottom - top - self.px(165))))
        results = SimpleQueue()
        Thread(target=_inspect, args=(path, image_box, self.manager, results), daemon=True).start()
        self._poll_job = self.after(25, self._poll, results)

    def _poll(self, results):
        self._poll_job = None
        if not self.opened:
            return
        try:
            result = results.get_nowait()
        except Empty:
            self._poll_job = self.after(40, self._poll, results)
            return
        self._reset_content()
        if isinstance(result, str):
            self._line(result)
        else:
            self._render(result)
        for child in self.content.winfo_children():
            self.scroll.bind_wheel(child)

    def _line(self, text):
        label(self.content, text, size=10, color=C['muted'], anchor='w', justify='left',
              wraplength=max(64, self._bounds[-1] - self.px(48))).pack(fill='x', pady=(0, self.px(6)))

    def _render(self, result):
        self._line(f'{result.kind} · {_file_size(result.size)}')
        if result.note:
            self._line(result.note)
        if result.truncated and result.table is None:
            self._line('显示部分内容')
        if result.png:
            self._photo = tk.PhotoImage(master=self, data=result.png, format='png')
            tk.Label(self.content, image=self._photo, bg=C['input'], borderwidth=0).pack(fill='x')
        if result.table is not None:
            DelimitedPreview(self.content, result.table, lambda body: self._render_text(body, result.text),
                             source_partial=result.truncated).pack(fill='x')
        elif result.text:
            self._render_text(self.content, result.text)
        if self.add and (result.can_attach_video or result.can_attach_image or result.can_insert_text):
            action = '添加视频' if result.can_attach_video else '添加图片' if result.can_attach_image else '加入草稿'
            self.insert_button = FlatButton(self.content, action, lambda: self._add(result), variant='primary',
                                            height=32, font_size=10)
            self.insert_button.pack(anchor='e', pady=(self.px(10), 0))

    def _render_text(self, parent, text):
        frame = tk.Frame(parent, bg=C['input'])
        frame.pack(fill='x')
        size = min(10, max(3, len(text) // 75 + text.count('\n') + 1))
        view = tk.Text(frame, height=size, width=1, wrap='char', bg=C['input'], fg=C['text'],
                       bd=0, highlightthickness=0, padx=self.px(8), pady=self.px(7),
                       font=ui_font(self, 10))
        scrollbar = ttk.Scrollbar(frame, orient='vertical', command=view.yview)
        view.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        view.pack(side='left', fill='both', expand=True)
        view.insert('1.0', text)
        view.configure(state='disabled')

    def _add(self, result):
        if self.opened and result.path == self._current:
            self.close()
            self.add(result)
