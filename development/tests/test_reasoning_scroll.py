"""Native Tk coverage for following streamed model reasoning."""

import tkinter as tk
import unittest

from reasoning_view import ReasoningPanel


def lines(start, stop):
    return ''.join(f'模型思考的第 {number} 行\n' for number in range(start, stop))


class ReasoningScrollTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(self.root.destroy)
        self.root.geometry('440x180')
        self.panel = ReasoningPanel(self.root)
        self.panel.pack(fill='x')
        self.display = self.panel._display
        self.root.update()

    def test_stream_follows_bottom_until_the_reader_scrolls_up(self):
        self.panel.append(lines(0, 40))
        self.root.update()
        self.assertEqual(self.display.yview()[1], 1)

        sequence = '<Button-4>' if self.root.tk.call('tk', 'windowingsystem') == 'x11' else '<MouseWheel>'
        self.display.event_generate(sequence, **({'delta': 120} if sequence == '<MouseWheel>' else {}))
        self.root.update()
        self.assertLess(self.display.yview()[1], 1)
        anchor = self.display.index('@0,0')
        self.panel.append(lines(40, 70))
        self.panel.finish()
        self.root.update()
        self.assertEqual(self.display.index('@0,0'), anchor)

        command = self.panel._scrollbar.cget('command')
        self.root.tk.call(command, 'moveto', 1)
        self.panel.append(lines(70, 80))
        self.root.update()
        self.assertEqual(self.display.yview()[1], 1)
        self.assertIsNotNone(self.display.dlineinfo('end-1c'))

    def test_collapse_retains_the_view_while_more_text_arrives(self):
        self.panel.append(lines(0, 45))
        self.root.update()
        self.display.yview('12.0')
        self.root.update()
        self.panel.toggle()
        self.panel.append(lines(45, 75))
        self.panel.finish()
        self.panel.toggle()
        self.root.update()
        self.assertEqual(self.display.index('@0,0'), '12.0')

        self.display.yview_moveto(1)
        self.root.update()
        self.panel.toggle()
        self.panel.append(lines(75, 105))
        self.root.geometry('240x180')
        self.root.update()
        self.panel.append('需要换行的模型思考' * 12 + '\n')
        self.panel.toggle()
        self.root.update()
        self.assertEqual(self.display.yview()[1], 1)
        self.assertIsNotNone(self.display.dlineinfo('end-1c'))

    def test_project_snapshots_follow_and_restored_history_starts_at_top(self):
        text = lines(0, 50)
        self.panel.set_text(text)
        self.panel.finish()
        self.root.update()
        self.assertEqual(self.display.yview()[0], 0)

        self.display.yview_moveto(1)
        self.root.update()
        text += lines(50, 70)
        self.panel.set_text(text)
        self.root.update()
        self.assertEqual(self.display.yview()[1], 1)

        self.display.yview('20.0')
        self.root.update()
        self.panel.set_text(text + lines(70, 90))
        self.panel.finish()
        self.root.update()
        self.assertEqual(self.display.index('@0,0'), '20.0')

    def test_scrollbar_only_appears_when_text_overflows(self):
        self.panel.append('简短的模型思考')
        self.root.update()
        self.assertFalse(self.panel._scrollbar.winfo_ismapped())
        self.panel.append('\n' + lines(0, 15))
        self.root.update()
        self.assertTrue(self.panel._scrollbar.winfo_ismapped())
        self.panel.set_text('恢复为简短正文')
        self.root.update()
        self.assertFalse(self.panel._scrollbar.winfo_ismapped())


if __name__ == '__main__':
    unittest.main()
