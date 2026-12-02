"""Exercise transcript search indices and cancellation with real Tk text widgets."""
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from transcript_search import TranscriptSearch


class TranscriptSearchTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        self.callback_errors = []
        self.root.report_callback_exception = lambda *args: self.callback_errors.append(args)
        self.text = tk.Text(self.root, height=3)
        self.text.pack()
        self.finder = TranscriptSearch(self.text)

    def wait_for(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.001)
        self.assertEqual(self.callback_errors, [])
        self.assertTrue(condition(), 'Tk callback did not complete')

    def search(self, query):
        results = []
        self.finder.start(query, results.append)
        self.wait_for(lambda: bool(results))
        self.assertEqual(len(results), 1)
        return results[0]

    def test_visible_text_and_emoji_produce_exact_real_indices_without_moving_view(self):
        self.text.tag_configure('hidden', elide=True)
        self.text.tag_configure('explicit_visible', elide=False)
        self.text.insert('end', 'Opening😀aBc\n前面')
        self.text.insert('end', '**', 'hidden')
        self.text.insert('end', '中文')
        self.text.window_create('end', window=tk.Label(self.text, text='控件文字'))
        self.text.insert('end', '后面')
        self.text.insert('end', '*显示*', 'hidden')
        self.text.tag_add('explicit_visible', 'end-4c', 'end-2c')
        self.text.insert('end', '\n' + '尾部\n' * 20)
        self.text.tag_add('sel', '2.0', '2.2')
        self.text.mark_set('insert', '2.2')
        self.text.yview_moveto(0.4)
        self.root.update_idletasks()
        before = self.text.yview(), self.text.tag_ranges('sel'), self.text.index('insert')

        hit, = self.search('😀ABC')
        self.assertEqual(self.text.get(*hit), '😀aBc')
        self.assertEqual(self.text.get(hit[1], f'{hit[1]} + 1 indices'), '\n')
        visible, = self.search('前面中文后面')
        self.assertEqual(self.text.tk.call(self.text._w, 'get', '-displaychars', *visible), '前面中文后面')
        shown, = self.search('显示')
        self.assertEqual(self.text.get(*shown), '显示')
        self.assertEqual(self.search('**'), ())
        self.assertEqual(self.search('控件文字'), ())
        self.assertEqual((self.text.yview(), self.text.tag_ranges('sel'), self.text.index('insert')), before)

    def test_matches_cross_slice_and_line_boundaries_in_chronological_order(self):
        self.text.insert('end', 'xxx😀FIND\nxxx😀find\n')
        with patch('transcript_search._SLICE_INDICES', 5):
            ranges = self.search('😀find\n')
        self.assertEqual([self.text.get(*match) for match in ranges], ['😀FIND\n', '😀find\n'])
        self.assertTrue(self.text.compare(ranges[0][1], '<', ranges[1][0]))

    def test_a_style_boundary_can_split_an_emoji_without_losing_a_match(self):
        self.text.insert('end', 'a😀b')
        self.text.tag_configure('style', foreground='red')
        self.text.tag_add('style', '1.2', '1.3')
        with patch('transcript_search._SLICE_INDICES', 1):
            match, = self.search('😀b')
        self.assertEqual(self.text.get(*match), '😀b')

    def test_absent_query_still_yields_between_bounded_slices_of_one_long_line(self):
        self.text.insert('end', 'x' * 30_000)
        results, slices, checkpoint = [], [], []
        dump = self.text.dump

        def inspect(start, stop, **kwargs):
            slices.append(self.text.count(start, stop, 'indices')[0])
            if len(slices) == 1:
                self.root.after(0, lambda: checkpoint.append((len(slices), bool(results))))
            return dump(start, stop, **kwargs)

        with patch.object(self.text, 'dump', side_effect=inspect):
            self.finder.start('not present', results.append)
            self.wait_for(lambda: bool(results))
        self.assertEqual(results, [()])
        self.assertEqual(checkpoint, [(1, False)])
        self.assertGreater(len(slices), 1)
        self.assertLessEqual(max(slices), 4096)
        self.assertEqual(sum(slices), 30_000)

    def test_replacement_cancel_empty_and_destroy_discard_obsolete_callbacks(self):
        self.text.insert('end', 'older ' + 'x' * 10_000 + ' newer')
        results = []
        self.finder.start('older', lambda matches: results.append(('obsolete', matches)))
        self.finder.start('newer', lambda matches: results.append(('latest', matches)))
        self.wait_for(lambda: bool(results))
        self.assertEqual([label for label, _ in results], ['latest'])
        self.assertEqual(self.text.get(*results[0][1][0]), 'newer')

        self.finder.start('older', lambda matches: results.append(('canceled', matches)))
        self.finder.cancel()
        self.finder.start('', lambda matches: results.append(('empty', matches)))
        self.finder.start('newer', lambda matches: results.append(('destroyed', matches)))
        self.text.destroy()
        self.finder.cancel()
        finished = []
        self.root.after(10, lambda: finished.append(True))
        self.wait_for(lambda: bool(finished))
        self.assertEqual([label for label, _ in results], ['latest', 'empty'])
        self.assertEqual(results[-1][1], ())
