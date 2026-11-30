"""Windows system cache and physical memory counters for the desktop rail."""

import ctypes
from ctypes import wintypes
import sys

from desktop_app import size_text
from ui_kit import COLORS as C, FlatButton, label
from ui_popover import Popover


class _PerformanceInformation(ctypes.Structure):
    _fields_ = [('cb', wintypes.DWORD), ('commit_total', ctypes.c_size_t),
                ('commit_limit', ctypes.c_size_t), ('commit_peak', ctypes.c_size_t),
                ('physical_total', ctypes.c_size_t), ('physical_available', ctypes.c_size_t),
                ('system_cache', ctypes.c_size_t), ('kernel_total', ctypes.c_size_t),
                ('kernel_paged', ctypes.c_size_t), ('kernel_nonpaged', ctypes.c_size_t),
                ('page_size', ctypes.c_size_t), ('handle_count', wintypes.DWORD),
                ('process_count', wintypes.DWORD), ('thread_count', wintypes.DWORD)]


def read_memory_cache():
    if sys.platform != 'win32':
        return None
    try:
        read = ctypes.windll.psapi.GetPerformanceInfo
    except (AttributeError, OSError):
        return None
    read.argtypes = (ctypes.POINTER(_PerformanceInformation), wintypes.DWORD)
    read.restype = wintypes.BOOL
    info = _PerformanceInformation()
    info.cb = ctypes.sizeof(info)
    if not read(ctypes.byref(info), info.cb) or not info.physical_total or not info.page_size:
        return None
    return dict(used=info.system_cache * info.page_size, limit=info.physical_total * info.page_size,
                available=info.physical_available * info.page_size)


class MemoryCachePopover(Popover):
    def __init__(self, owner, show_context):
        super().__init__(owner, '内存缓存', subtitle='Windows 系统内存', icon='memory', width=305)
        self.amount = label(self.body, size=12, bold=True, anchor='w', justify='left', wraplength=self.px(265))
        self.amount.pack(fill='x')
        self.physical = label(self.body, size=9, color=C['muted'], anchor='w', justify='left', wraplength=self.px(265))
        self.physical.pack(fill='x', pady=(self.px(4), self.px(10)))
        FlatButton(self.body, '查看对话上下文', show_context, icon='book', variant='ghost',
                   anchor='w', height=30, font_size=10).pack(fill='x')
        self.finish()

    def update_usage(self, usage):
        if usage is None:
            self.amount.configure(text='暂无系统缓存用量')
            self.physical.configure(text='')
            return
        used, total = usage['used'], usage['limit']
        physical_used = total - usage['available']
        self.amount.configure(text=f'{used / total:.1%} · {size_text(used)} / {size_text(total)}')
        self.physical.configure(text=f'物理内存已用 {physical_used / total:.1%} · {size_text(physical_used)}')
