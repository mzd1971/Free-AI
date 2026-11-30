"""Read and follow the Windows application color preference."""

from tkinter import TclError


_PERSONALIZE_KEY = r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'
_POLL_INTERVAL_MS = 1000


def system_theme():
    """Return the Windows default app mode, with light as the fallback."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PERSONALIZE_KEY) as key:
            preference, value_type = winreg.QueryValueEx(key, 'AppsUseLightTheme')
    except (ImportError, OSError):
        return 'light'
    return 'dark' if value_type == winreg.REG_DWORD and preference == 0 else 'light'


class SystemThemeWatcher:
    """Poll on Tk's event loop while the application follows the system."""

    def __init__(self, root, callback, *, reader=None):
        self.root = root
        self._callback = callback
        self._read = system_theme if reader is None else reader
        self._theme = self._job = None
        self._running = self._closed = False
        root.bind('<Destroy>', self._on_destroy, add='+')

    def start(self):
        """Return the initial theme and notify only about subsequent changes."""
        if not self._running and not self._closed:
            self._theme = self._read()
            self._running = True
            self._schedule()
        return self._theme

    def stop(self):
        self._running = False
        if self._job is not None:
            job, self._job = self._job, None
            try:
                self.root.after_cancel(job)
            except TclError:
                pass

    def _schedule(self):
        try:
            self._job = self.root.after(_POLL_INTERVAL_MS, self._poll)
        except TclError:
            self._running = False

    def _poll(self):
        self._job = None
        if not self._running:
            return
        theme = self._read()
        # Schedule first so a callback can stop or restart the watcher.
        self._schedule()
        if self._running and theme != self._theme:
            self._theme = theme
            self._callback(theme)

    def _on_destroy(self, event):
        if event.widget is self.root:
            self._closed = True
            self.stop()
