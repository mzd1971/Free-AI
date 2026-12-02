"""Win32 notification-area icon and click events, hosted by Tk's UI thread."""
import ctypes as ct
from ctypes import wintypes as w
from hashlib import blake2s
import os
from struct import pack
from uuid import uuid4


_MESSAGE = 0x8001  # WM_APP + 1
_LEFT_UP, _SELECT, _KEY_SELECT, _BALLOON_CLICK = 0x202, 0x400, 0x401, 0x405
_ADD, _MODIFY, _DELETE, _SET_VERSION = 0, 1, 2, 4
_MESSAGE_FLAG, _ICON, _TIP, _INFO, _SHOW_TIP = 1, 2, 4, 16, 128
_WINDOW_PROC_RESULT = ct.c_ssize_t


class _WindowClass(ct.Structure):
    _fields_ = [('style', w.UINT), ('proc', ct.c_void_p), ('class_extra', ct.c_int),
                ('window_extra', ct.c_int), ('instance', w.HINSTANCE), ('icon', w.HICON),
                ('cursor', w.HANDLE), ('background', w.HBRUSH), ('menu', w.LPCWSTR), ('name', w.LPCWSTR)]


class _IconData(ct.Structure):
    _fields_ = [('size', w.DWORD), ('window', w.HWND), ('identity', w.UINT), ('flags', w.UINT),
                ('message', w.UINT), ('icon', w.HICON), ('tip', w.WCHAR * 128),
                ('state', w.DWORD), ('state_mask', w.DWORD), ('text', w.WCHAR * 256),
                ('version', w.UINT), ('title', w.WCHAR * 64), ('info_flags', w.DWORD),
                ('guid', ct.c_byte * 16), ('balloon_icon', w.HICON)]


def _api(dll, name, result, *arguments):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, arguments
    return fn


def _bounded(value, units):
    # Windows buffers have UTF-16 units, including a trailing NUL.
    return value.encode('utf-16-le', 'replace')[:2 * (units - 1)].decode('utf-16-le', 'ignore')


def _avatar_resource(identity):
    size = 32
    seed = blake2s(identity.encode('utf-8')).digest()
    colors = ((48, 91, 186), (123, 65, 171), (18, 111, 108), (149, 69, 52), (61, 94, 145))
    red, green, blue = colors[seed[0] % len(colors)]
    pixels, mask = bytearray(), bytearray()
    for y in reversed(range(size)):
        mask_row = 0
        for x in range(size):
            inside = (x - 15.5) ** 2 + (y - 15.5) ** 2 < 15.5 ** 2
            if not inside:
                mask_row |= 1 << (31 - x)
                pixels.extend((0, 0, 0, 0))
                continue
            dx, dy = (x - 6) // 4, (y - 6) // 4
            mark = 0 <= dx < 5 and 0 <= dy < 5 and seed[1 + dy * 3 + min(dx, 4 - dx)] & 1
            pixels.extend((255, 255, 255, 255) if mark else (blue, green, red, 255))
        mask.extend(mask_row.to_bytes(4, 'big'))
    header = pack('<IiiHHIIiiII', 40, size, 2 * size, 1, 32, 0, len(pixels), 0, 0, 0, 0)
    return header + pixels + mask


class WindowsTaskTray:
    def __init__(self, logo):
        user = ct.WinDLL('user32', use_last_error=True)
        kernel = ct.WinDLL('kernel32', use_last_error=True)
        shell = ct.WinDLL('shell32', use_last_error=True)
        pointer = ct.c_void_p
        self._notify = _api(shell, 'Shell_NotifyIconW', w.BOOL, w.DWORD, ct.POINTER(_IconData))
        self._foreground = _api(user, 'GetForegroundWindow', w.HWND)
        self._window_process = _api(user, 'GetWindowThreadProcessId', w.DWORD, w.HWND, ct.POINTER(w.DWORD))
        self._load_icon = _api(user, 'LoadImageW', w.HICON, w.HINSTANCE, w.LPCWSTR, w.UINT, ct.c_int, ct.c_int, w.UINT)
        self._avatar_icon = _api(user, 'CreateIconFromResourceEx', w.HICON, pointer, w.DWORD, w.BOOL,
                                 w.DWORD, ct.c_int, ct.c_int, w.UINT)
        self._destroy_icon = _api(user, 'DestroyIcon', w.BOOL, w.HICON)
        self._destroy_window = _api(user, 'DestroyWindow', w.BOOL, w.HWND)
        self._unregister = _api(user, 'UnregisterClassW', w.BOOL, w.LPCWSTR, w.HINSTANCE)
        default_proc = _api(user, 'DefWindowProcW', _WINDOW_PROC_RESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        register = _api(user, 'RegisterClassW', w.ATOM, ct.POINTER(_WindowClass))
        create = _api(user, 'CreateWindowExW', w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ct.c_int,
                      ct.c_int, ct.c_int, ct.c_int, w.HWND, w.HMENU, w.HINSTANCE, pointer)
        self._instance = _api(kernel, 'GetModuleHandleW', w.HINSTANCE, w.LPCWSTR)(None)
        self._restart_message = _api(user, 'RegisterWindowMessageW', w.UINT, w.LPCWSTR)('TaskbarCreated')
        self._class = 'FreeAITray_' + uuid4().hex
        self._clicks, self._targets = [], {}
        self._identity, self._installed, self._restart = 1, False, False
        self._handle, self._profile, self._target = None, None, None
        self._window, self._logo = None, str(logo)

        @ct.WINFUNCTYPE(_WINDOW_PROC_RESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        def receive(window, message, wparam, lparam):
            if message == _MESSAGE:
                kind, number = lparam & 0xffff, (lparam >> 16) & 0xffff
                if kind == _BALLOON_CLICK and number in self._targets:
                    self._clicks.append(self._targets[number])
                elif kind in (_LEFT_UP, _SELECT, _KEY_SELECT) and number == self._identity:
                    self._clicks.append(None)
                return 0
            if message == self._restart_message:
                self._restart = True
                return 0
            return default_proc(window, message, wparam, lparam)

        self._receive = receive
        window_class = _WindowClass(proc=ct.cast(receive, pointer), instance=self._instance, name=self._class)
        if not register(ct.byref(window_class)):
            raise ct.WinError(ct.get_last_error())
        self._window = create(0, self._class, '', 0x80000000, 0, 0, 0, 0, None, None, self._instance, None)
        if not self._window:
            error = ct.WinError(ct.get_last_error())
            self._unregister(self._class, self._instance)
            raise error

    def _data(self, flags=0):
        data = _IconData(size=ct.sizeof(_IconData), window=self._window, identity=self._identity, flags=flags)
        data.message = _MESSAGE
        data.icon = self._handle
        if self._profile:
            data.tip = _bounded('Free AI · ' + self._profile[1], 128)
        return data

    def _publish(self):
        if not self._handle or not self._window:
            return False
        data = self._data(_MESSAGE_FLAG | _ICON | _TIP | _SHOW_TIP)
        if self._installed and self._notify(_MODIFY, ct.byref(data)):
            return True
        self._installed = bool(self._notify(_ADD, ct.byref(data)))
        if self._installed:
            data.version = 4
            self._notify(_SET_VERSION, ct.byref(data))
        return self._installed

    def profile(self, identity, name):
        if self._profile == (identity, name):
            return
        if not self._profile or self._profile[0] != identity:
            previous = self._handle
            handle = self._load_icon(None, self._logo, 1, 32, 32, 0x10) if identity == 'freeai' else None
            if not handle:
                resource = ct.create_string_buffer(_avatar_resource(identity))
                handle = self._avatar_icon(resource, len(resource) - 1, True, 0x30000, 32, 32, 0)
            if not handle:
                raise ct.WinError(ct.get_last_error())
            self._handle = handle
            if previous:
                self._destroy_icon(previous)
        self._profile = identity, name
        self._publish()

    def notify(self, target, title, text):
        # A different conversation gets a different callback ID so queued shell
        # clicks still carry their original session after the user switches chat.
        if self._target and self._target[0] != target[0]:
            self._remove_icon()
            self._identity = self._identity % 65535 + 1
        self._target = target
        self._targets[self._identity] = target
        while len(self._targets) > 32:
            self._targets.pop(next(iter(self._targets)))
        if not self._installed and not self._publish():
            return False
        data = self._data(_INFO)
        data.title, data.text = _bounded(title, 64), _bounded(text, 256)
        data.info_flags = 0x80 | 0x20 | 4  # respect quiet time, large custom icon
        data.balloon_icon = self._handle
        return bool(self._notify(_MODIFY, ct.byref(data)))

    def poll(self):
        if self._restart:
            self._restart = self._installed = False
            self._publish()
        clicks, self._clicks = self._clicks, []
        return clicks

    def is_foreground(self):
        window = self._foreground()
        process = w.DWORD()
        return bool(window and self._window_process(window, ct.byref(process)) and process.value == os.getpid())

    def _remove_icon(self):
        if self._installed:
            self._notify(_DELETE, ct.byref(self._data()))
            self._installed = False

    def close(self):
        if self._window:
            self._remove_icon()
            self._destroy_window(self._window)
            self._window = None
            self._unregister(self._class, self._instance)
        if self._handle:
            self._destroy_icon(self._handle)
            self._handle = None
