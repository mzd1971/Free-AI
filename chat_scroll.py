"""Keep a chat at the live edge without interrupting someone reading its history."""
import tkinter as tk

from ui_kit import FlatButton


class ChatScroll:
    def __init__(self, text):
        self.text = text
        self.following = True
        self.unread = False
        self._pending = self._user_pending = None
        self._restore_index = None
        self._closed = False
        self.button = FlatButton(text.master, '回到最新', self.jump_to_latest,
                                 icon='chevron_down', variant='selected',
                                 height=34, font_size=10, radius=17)
        for sequence in ('<MouseWheel>', '<Button-4>', '<Button-5>', '<Prior>', '<Next>',
                         '<Up>', '<Down>', '<Home>', '<End>'):
            text.bind(sequence, self._user_scroll, add='+')
        text.bind('<Control-End>', self._key_latest, add='+')
        text.bind('<Control-Home>', self._key_first, add='+')
        text.bind('<ButtonPress-1>', self._selection_started, add='+')
        text.bind('<ButtonRelease-1>', self._user_scroll, add='+')
        text.bind('<Configure>', lambda event: self.changed(), add='+')
        text.bind('<Map>', lambda event: self.changed(), add='+')
        text.bind('<Destroy>', self._destroyed, add='+')

    def _cancel(self, name):
        pending = getattr(self, name)
        if pending is not None:
            try:
                self.text.after_cancel(pending)
            except tk.TclError:
                pass
            setattr(self, name, None)

    def _pause(self):
        self.following = False
        self._restore_index = None
        self._cancel('_pending')

    def _selection_started(self, _event=None):
        self._pause()
        self._cancel('_user_pending')

    def _user_scroll(self, _event=None):
        # Runs before Tk's native Text binding. Observe the resulting position
        # after that binding, not the viewport from before the gesture.
        self._pause()
        self._cancel('_user_pending')
        self._user_pending = self.text.after_idle(self._observe_user)

    def _observe_user(self):
        self._user_pending = None
        if self._closed:
            return
        self.following = self.at_bottom() and not self.text.tag_ranges('sel')
        if self.following:
            self.unread = False
        self.changed()

    def scroll(self, *args):
        """Scrollbar commands represent an explicit change of reading position."""
        self._pause()
        self._cancel('_user_pending')
        self.text.yview(*args)
        self._observe_user()

    def _key_latest(self, _event=None):
        self.jump_to_latest()
        return 'break'

    def _key_first(self, _event=None):
        self.scroll('moveto', 0)
        return 'break'

    def at_bottom(self):
        if self.text.yview()[1] >= .9999:
            return True
        # Tk can leave the scrollbar fraction approximate after wrapping text.
        line = self.text.dlineinfo('end-1c')
        return line is not None and line[1] + line[3] <= self.text.winfo_height()

    def can_capture_position(self):
        return self._restore_index is None and self.text.winfo_ismapped()

    def restore_position(self, index):
        """Wait for the transcript to be mapped before revealing a saved location."""
        self._pause()
        self._cancel('_user_pending')
        self.unread = False
        self._restore_index = index
        self.changed()

    def view_changed(self, _first=None, _last=None):
        # Content, embedded windows, font size and viewport height also trigger
        # yscrollcommand. They must never be mistaken for a user scrolling up.
        self.changed()

    def changed(self, *, content=False):
        if self._closed:
            return
        if content and not self.following:
            self.unread = True
        if self._pending is None:
            self._pending = self.text.after_idle(self._flush)

    def _flush(self):
        self._pending = None
        if self._closed:
            return
        if not self.text.winfo_ismapped():
            self.button.place_forget()
            return
        index, self._restore_index = self._restore_index, None
        if index is not None:
            self.text.yview(index)
        at_bottom = self.at_bottom()
        if index is not None:
            self.following = at_bottom
        if self.following and not at_bottom:
            self.text.yview_moveto(1)
        if self.following or at_bottom:
            self.button.place_forget()
        else:
            caption = '有新内容 · 回到最新' if self.unread else '回到最新'
            if self.button.cget('text') != caption:
                self.button.configure(text=caption)
            self.button.place(relx=.5, rely=1, y=-10, anchor='s')
            self.button.tk.call('raise', str(self.button))

    def reset(self):
        """Resume following the newest content."""
        self._cancel('_pending')
        self._cancel('_user_pending')
        self._restore_index = None
        self.following, self.unread = True, False
        self.button.place_forget()
        self.changed()

    def jump_to_latest(self):
        self.reset()

    def _destroyed(self, event):
        if event.widget is self.text:
            self.dispose()

    def dispose(self):
        if self._closed:
            return
        self._closed = True
        self._cancel('_pending')
        self._cancel('_user_pending')
        try:
            self.button.destroy()
        except tk.TclError:
            pass
