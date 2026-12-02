"""Keyboard shortcuts scoped to the main Free AI window."""
from collections.abc import Callable
from functools import lru_cache
import sys
from tkinter import ttk
from typing import NamedTuple


SETTINGS_KEY = 'client_shortcuts'
DEFAULT_SEND_KEY = 'Enter'
SEND_KEYS = (DEFAULT_SEND_KEY, 'Ctrl+Enter')
SHIFT, CONTROL, ALT = 0x1, 0x4, 0x20000
_MOD1, _MOD2, _MOD3 = 0x8, 0x10, 0x20
# Leave Caps Lock and the platform-dependent Num Lock bit out of shortcut matching.
KEY_MODIFIER_MASK = 0x300ED
_CONTROL_KEYSYMS = {'comma': ',', 'bracketleft': '[', 'bracketright': ']'}


def focus_input(app):
    if app.current_page != 0:
        app.select_page(0)
    app.input.focus_set()


def stop_task(app):
    if app.current_page not in (0, 3) or not app.busy or not app.cancellable:
        return False
    app.stop_generation()


def show_shortcuts(app):
    app.select_page(2)
    app.settings_panel.select_category('shortcuts')


class Shortcut(NamedTuple):
    name: str
    keys: str
    description: str
    action: Callable


RECENT_CHAT_SHORTCUTS = tuple(
    Shortcut(f'recent_chat_{number}', f'Ctrl+Alt+{number}', f'打开第 {number} 条最近对话',
             lambda app, index=number - 1: app.open_recent_chat(index))
    for number in range(1, 7)
)


SHORTCUTS = (
    Shortcut('new_chat', 'Ctrl+N', '开始新对话', lambda app: app.new_conversation()),
    Shortcut('chat_back', 'Ctrl+[', '返回上一段浏览的对话', lambda app: app.navigate_conversation(forward=False)),
    Shortcut('chat_forward', 'Ctrl+]', '前往下一段浏览的对话', lambda app: app.navigate_conversation(forward=True)),
    Shortcut('focus_chat', 'Ctrl+L', '把光标移到聊天输入框', focus_input),
    Shortcut('quick_actions', 'Ctrl+Shift+P', '打开快捷操作', lambda app: app.open_quick_actions()),
    Shortcut('find_in_chat', 'Ctrl+F', '在当前对话中查找', lambda app: app.open_conversation_find()),
    Shortcut('find_chat', 'Ctrl+Shift+F', '查找对话和聊天内容', lambda app: app.search_sessions()),
    Shortcut('find_project_file', 'Ctrl+P', '查找并预览项目文件',
             lambda app: app.open_project_files(preview=True) is not None),
    Shortcut('mark_unread', 'Ctrl+Shift+U', '将当前对话标为未读', lambda app: app.mark_current_chat_unread()),
    Shortcut('next_unread', 'Ctrl+Alt+A', '打开下一条未读对话', lambda app: app.open_next_unread_chat()),
    *RECENT_CHAT_SHORTCUTS,
    Shortcut('settings', 'Ctrl+,', '打开设置', lambda app: app.select_page(2)),
    Shortcut('sidebar', 'Ctrl+B', '展开或收起侧栏', lambda app: app.toggle_sidebar()),
    Shortcut('activity_view', 'Ctrl+Alt+U', '打开或收起活动视图', lambda app: app.toggle_activity_view()),
    Shortcut('memory', 'Ctrl+Shift+M', '打开或收起长期记忆', lambda app: app.open_memory()),
    Shortcut('workspace', 'Ctrl+Shift+O', '选择这段对话要处理的项目文件夹',
             lambda app: app.show_workspace_picker()),
    Shortcut('copy_answer', 'Ctrl+Shift+C', '复制当前对话里最后一条回答', lambda app: app.copy_answer()),
    Shortcut('stop', 'Esc', '在聊天或训练页停止正在运行且可取消的任务', stop_task),
    Shortcut('shortcuts', 'F1', '查看快捷键', show_shortcuts),
)

DEFAULT_SHORTCUTS = {shortcut.name: shortcut.keys for shortcut in SHORTCUTS}
SHORTCUT_FORMAT = '可用 Esc、F1 至 F9、Ctrl+B/F/L/N/P/逗号/方括号/数字、Ctrl+Alt+A/U/1–6、Ctrl+Shift+字母，例如 Ctrl+Shift+J。'
RESERVED_KEYS = {
    'Ctrl+A', 'Ctrl+C', 'Ctrl+D', 'Ctrl+E', 'Ctrl+H', 'Ctrl+I', 'Ctrl+K',
    'Ctrl+O', 'Ctrl+T', 'Ctrl+V', 'Ctrl+W', 'Ctrl+X', 'Ctrl+Y', 'Ctrl+Z',
    'Ctrl+Shift+A', 'Ctrl+Shift+V', 'Ctrl+Shift+X', 'Ctrl+Shift+Y', 'Ctrl+Shift+Z',
}
SUPPORTED_KEYS = {
    'Esc', 'Ctrl+B', 'Ctrl+F', 'Ctrl+L', 'Ctrl+N', 'Ctrl+P', 'Ctrl+,', 'Ctrl+[', 'Ctrl+]', 'Ctrl+Alt+A', 'Ctrl+Alt+U',
    *(f'F{number}' for number in range(1, 10)),
    *(f'Ctrl+{number}' for number in range(10)),
    *(shortcut.keys for shortcut in RECENT_CHAT_SHORTCUTS),
    *(f'Ctrl+Shift+{key}' for key in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'),
} - RESERVED_KEYS
CANONICAL_KEYS = {key.casefold(): key for key in SUPPORTED_KEYS | RESERVED_KEYS}


def validate_shortcut_keys(keys):
    normalized = {}
    used = {}
    for shortcut in SHORTCUTS:
        value = keys.get(shortcut.name, shortcut.keys)
        key = CANONICAL_KEYS.get(''.join(value.split()).casefold()) if isinstance(value, str) else None
        if key in RESERVED_KEYS:
            raise ValueError(f'{key} 已保留给文本编辑。')
        if key is None:
            raise ValueError(SHORTCUT_FORMAT)
        if key in used:
            raise ValueError(f'{key} 已用于“{used[key]}”。')
        normalized[shortcut.name] = key
        used[key] = shortcut.description
    return normalized


def load_shortcut_preferences(sessions):
    saved = sessions.get(SETTINGS_KEY)
    if not isinstance(saved, dict):
        return DEFAULT_SEND_KEY, DEFAULT_SHORTCUTS.copy()
    send_key = saved.get('send_key')
    if send_key not in SEND_KEYS:
        send_key = DEFAULT_SEND_KEY
    keys = saved.get('keys')
    if isinstance(keys, dict):
        keys = keys.copy()
        # Existing custom bindings take precedence when new actions receive defaults.
        used = {''.join(value.split()).casefold() for name, value in keys.items()
                if name in DEFAULT_SHORTCUTS and isinstance(value, str)}
        preferred = {'quick_actions': 'Ctrl+Shift+K', 'find_chat': 'Ctrl+Shift+G',
                     'activity_view': 'Ctrl+Shift+R', 'mark_unread': 'Ctrl+Shift+J', 'next_unread': 'Ctrl+Shift+Q'}
        spare_keys = sorted(SUPPORTED_KEYS.difference(DEFAULT_SHORTCUTS.values()))
        for name, default in DEFAULT_SHORTCUTS.items():
            if name not in keys and default.casefold() in used:
                choices = (preferred[name], *spare_keys) if name in preferred else spare_keys
                keys[name] = next(key for key in choices if key.casefold() not in used)
                used.add(keys[name].casefold())
    try:
        return send_key, validate_shortcut_keys(keys if isinstance(keys, dict) else {})
    except ValueError:
        return send_key, DEFAULT_SHORTCUTS.copy()


def save_shortcut_preferences(sessions, send_key, keys):
    if send_key not in SEND_KEYS:
        raise ValueError('请选择 Enter 或 Ctrl+Enter 发送。')
    normalized = validate_shortcut_keys(keys)
    sessions.set(SETTINGS_KEY, {'send_key': send_key, 'keys': normalized})
    return normalized


def shortcut_hint(send_key):
    if send_key == 'Ctrl+Enter':
        return 'Ctrl + Enter 发送 · Enter 或 Shift + Enter 换行'
    return 'Enter 发送 · Shift + Enter 换行'


def key_modifiers(event):
    state = event.state
    modifiers = state & KEY_MODIFIER_MASK
    if sys.platform == 'win32':
        # Native Tk uses ALT_MASK. Synthetic Tk events may use its mapped Mod2 bit.
        modifiers &= ~(_MOD1 | _MOD3)  # Num Lock and Scroll Lock on Windows.
        if state & _MOD2:
            modifiers |= ALT
    elif sys.platform == 'darwin':
        if state & _MOD2:
            modifiers |= ALT  # Option is Mod2 on Aqua.
    elif state & _MOD1:
        modifiers = (modifiers & ~_MOD1) | ALT  # Typical X11 Alt mapping.
    return modifiers


def _windows_right_alt_down():
    from ctypes import windll

    # Windows can report AltGr as Control + Alt while entering a character.
    return bool(windll.user32.GetKeyState(0xA5) & 0x8000)  # VK_RMENU, high bit means down.


@lru_cache(maxsize=1)
def _ime_api():
    from ctypes import WinDLL, c_void_p
    from ctypes.wintypes import BOOL, DWORD, HWND, LONG

    imm = WinDLL('imm32')
    imm.ImmGetContext.argtypes = (HWND,)
    imm.ImmGetContext.restype = c_void_p
    imm.ImmGetCompositionStringW.argtypes = (c_void_p, DWORD, c_void_p, DWORD)
    imm.ImmGetCompositionStringW.restype = LONG
    imm.ImmReleaseContext.argtypes = (HWND, c_void_p)
    imm.ImmReleaseContext.restype = BOOL
    return imm


@lru_cache(maxsize=1)
def _ime_position_api():
    from ctypes import POINTER, Structure, WinDLL, c_int, c_void_p
    from ctypes.wintypes import BOOL, DWORD, POINT, RECT

    class CompositionForm(Structure):
        _fields_ = [('style', DWORD), ('position', POINT), ('area', RECT)]

    composition = _ime_api().ImmSetCompositionWindow
    composition.argtypes = (c_void_p, POINTER(CompositionForm))
    composition.restype = BOOL
    caret = WinDLL('user32').SetCaretPos
    caret.argtypes = (c_int, c_int)
    caret.restype = BOOL
    return CompositionForm, composition, caret


def position_windows_ime(root, x, y):
    """Refresh the native anchor using client coordinates in Tk's top-level HWND."""
    from ctypes import byref
    from ctypes.wintypes import POINT

    form_type, set_composition, set_caret = _ime_position_api()
    set_caret(x, y)
    hwnd = root.winfo_id()
    imm = _ime_api()
    context = imm.ImmGetContext(hwnd)
    if not context:
        return False
    try:
        return bool(set_composition(context, byref(form_type(0x0002, POINT(x, y)))))  # CFS_POINT
    finally:
        imm.ImmReleaseContext(hwnd, context)


def is_ime_event(event):
    # VK_PROCESSKEY marks keyboard input handled by the Windows input method.
    if getattr(event, 'keycode', None) == 229:
        return True
    if sys.platform != 'win32':
        return False
    imm = _ime_api()
    window = event.widget.winfo_id()
    context = imm.ImmGetContext(window)
    if context:
        try:
            return imm.ImmGetCompositionStringW(context, 0x0008, None, 0) > 0  # GCS_COMPSTR
        finally:
            imm.ImmReleaseContext(window, context)
    return False


def shortcut_available(event, root):
    # Tk's combobox popup can grab input using a window with no Python widget.
    return (event.widget.winfo_toplevel() is root and not root.tk.call('grab', 'current', root._w)
            and not is_ime_event(event))


def _event_keys(event):
    modifiers = key_modifiers(event)
    key = event.keysym
    if modifiers == 0:
        return 'Esc' if key == 'Escape' else key
    if modifiers == CONTROL:
        return 'Ctrl+' + _CONTROL_KEYSYMS.get(key, key.upper())
    if modifiers == CONTROL | SHIFT:
        return 'Ctrl+Shift+' + key.upper()
    if modifiers == CONTROL | ALT:
        return 'Ctrl+Alt+' + key.upper()
    return None


def dispatch_shortcut(app, event, scope, shortcuts):
    key = _event_keys(event)
    for shortcut in shortcuts:
        if key != app.shortcut_keys[shortcut.name]:
            continue
        if key == 'Esc' and isinstance(event.widget, ttk.Combobox):
            return None
        if key.startswith('Ctrl+Alt+') and sys.platform == 'win32' and _windows_right_alt_down():
            return None
        if shortcut_available(event, scope) and shortcut.action(app) is not False:
            return 'break'
        return None
    return None


def install_shortcuts(app):
    if getattr(app, '_shortcut_binding', None) is not None:
        return
    root = app.root

    def handle(event):
        if (event.keysym == 'Escape' and not isinstance(event.widget, ttk.Combobox) and not key_modifiers(event)
                and shortcut_available(event, root) and app.close_conversation_find()):
            return 'break'
        return dispatch_shortcut(app, event, root, SHORTCUTS)

    app._shortcut_binding = root.bind('<KeyPress>', handle, add='+')
