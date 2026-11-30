"""Browse past user messages from an empty chat composer."""
from keyboard_shortcuts import key_modifiers, shortcut_available


class ComposerRecall:
    def __init__(self, editor, get_history, *, blocked):
        self._editor = editor
        self._root = editor.winfo_toplevel()
        self._get_history = get_history
        self._blocked = blocked
        self.reset()
        editor.bind('<Up>', lambda event: self._browse(event, 1), add='+')
        editor.bind('<Down>', lambda event: self._browse(event, -1), add='+')

    def reset(self):
        self._messages = ()
        self._position = -1

    def _browse(self, event, direction):
        if key_modifiers(event) or not shortcut_available(event, self._root):
            return
        editor = self._editor
        if self._blocked() or editor.cget('state') == 'disabled':
            self.reset()
            return
        text = editor.get('1.0', 'end-1c')
        if self._messages and (text != self._messages[self._position]
                               or editor.tag_ranges('sel')
                               or not editor.compare('insert', '==', 'end-1c')):
            self.reset()
        if not self._messages:
            if text or direction < 0:
                return
            self._messages = tuple(message['content'] for message in reversed(self._get_history())
                                   if message['role'] == 'user' and message['content'].strip())
            if not self._messages:
                return

        position = min(self._position + direction, len(self._messages) - 1)
        if position != self._position:
            value = self._messages[position] if position >= 0 else ''
            if position < 0:
                self.reset()
            else:
                self._position = position
            editor.edit_separator()
            editor.replace('1.0', 'end-1c', value)
            editor.edit_separator()
            editor.mark_set('insert', 'end-1c')
            editor.see('insert')
        return 'break'
