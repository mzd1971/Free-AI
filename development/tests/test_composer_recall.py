from types import SimpleNamespace
import tkinter as tk
import unittest

from composer_recall import ComposerRecall
from keyboard_shortcuts import CONTROL, SHIFT


class ComposerRecallTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        self.editor = tk.Text(self.root, undo=True)
        self.editor.pack()
        self.history = [
            {'role': 'user', 'content': '读文件'},
            {'role': 'assistant', 'content': '已经读完。'},
            {'role': 'user', 'content': '先修改函数\n再运行测试'},
            {'role': 'assistant', 'content': '检查通过。'},
        ]
        blocked = self.blocked = []
        self.recall = ComposerRecall(self.editor, self.history.copy, blocked=lambda: bool(blocked))

    def browse(self, direction, *, state=0, keycode=0):
        event = SimpleNamespace(widget=self.editor, state=state, keycode=keycode)
        return self.recall._browse(event, direction)

    def text(self):
        return self.editor.get('1.0', 'end-1c')

    def test_browses_sent_user_messages_and_returns_to_empty(self):
        self.root.geometry('360x250+9000+9000')
        self.root.deiconify()
        self.root.update()
        self.editor.focus_force()
        self.root.update()
        self.editor.event_generate('<Up>')
        self.assertEqual(self.text(), '先修改函数\n再运行测试')
        self.assertEqual(self.editor.index('insert'), self.editor.index('end-1c'))
        self.editor.event_generate('<Up>')
        self.assertEqual(self.text(), '读文件')
        self.editor.event_generate('<Up>')
        self.assertEqual(self.text(), '读文件')
        self.editor.event_generate('<Down>')
        self.assertEqual(self.text(), '先修改函数\n再运行测试')
        self.editor.event_generate('<Down>')
        self.assertEqual(self.text(), '')
        self.assertTrue(self.editor.edit_modified())

    def test_leaves_existing_and_edited_drafts_alone(self):
        self.editor.insert('1.0', '现有草稿\n  ')
        self.assertIsNone(self.browse(1))
        self.assertEqual(self.text(), '现有草稿\n  ')
        self.editor.delete('1.0', 'end')
        self.assertEqual(self.browse(1), 'break')
        self.editor.insert('end-1c', '，记录退出码')
        self.assertIsNone(self.browse(1))
        self.assertIsNone(self.browse(-1))
        self.assertEqual(self.text(), '先修改函数\n再运行测试，记录退出码')

    def test_does_not_steal_caret_navigation_or_ime(self):
        self.assertIsNone(self.browse(1, keycode=229))
        self.assertIsNone(self.browse(1, state=SHIFT))
        self.assertIsNone(self.browse(1, state=CONTROL))
        self.assertEqual(self.text(), '')
        self.assertEqual(self.browse(1), 'break')
        self.editor.mark_set('insert', '1.0')
        self.assertIsNone(self.browse(-1))
        self.assertEqual(self.text(), '先修改函数\n再运行测试')

    def test_blocks_with_attachments_and_uses_history_after_reset(self):
        self.blocked.append('image.png')
        self.assertIsNone(self.browse(1))
        self.assertEqual(self.text(), '')
        self.blocked.clear()
        self.assertEqual(self.browse(1), 'break')
        self.history[:] = [{'role': 'user', 'content': '另一个会话'}]
        self.recall.reset()
        self.editor.delete('1.0', 'end')
        self.assertEqual(self.browse(1), 'break')
        self.assertEqual(self.text(), '另一个会话')
        self.assertEqual(self.browse(-1), 'break')
        self.assertEqual(self.text(), '')


if __name__ == '__main__':
    unittest.main()
