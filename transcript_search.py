"""Cooperative literal search of the visible text in a Tk transcript."""
import re
from tkinter import TclError


_SLICE_INDICES = 4096


class TranscriptSearch:
    def __init__(self, text):
        self._text = text
        self._after_id = None
        self._generation = 0
        self._destroyed = False
        text.bind('<Destroy>', self._on_destroy, add='+')

    def _on_destroy(self, event):
        if event.widget is self._text:
            self._destroyed = True
            self.cancel()

    def start(self, query, on_complete):
        """Cancel the previous scan and report chronological, non-overlapping ranges."""
        self.cancel()
        if self._destroyed:
            return
        if not query:
            on_complete(())
            return
        generation = self._generation
        scan = self._scan(query)

        def step():
            if generation != self._generation:
                return
            self._after_id = None
            try:
                next(scan)
            except StopIteration as finished:
                on_complete(finished.value)
            except TclError:
                if not self._destroyed:
                    raise
            else:
                self._after_id = self._text.after(1, step)

        self._after_id = self._text.after(1, step)

    def cancel(self):
        self._generation += 1
        if self._after_id is not None:
            try:
                self._text.after_cancel(self._after_id)
            except TclError:
                pass
            self._after_id = None

    def _scan(self, query):
        text = self._text
        pattern = re.compile(re.escape(query), re.IGNORECASE)
        end = text.index('end - 1 indices')
        cursor = '1.0'
        # Tk 8.6 writes supplementary characters as two column units, even
        # though relative Text index movement counts the complete character.
        utf16_columns = int(text.tk.call('string', 'length', '😀')) == 2
        visibility = {}
        for tag in text.tag_names():
            elide = text.tag_cget(tag, 'elide')
            if elide != '':
                visibility[tag] = not text.tk.getboolean(elide)

        tail = ''
        tail_positions = []
        pending = None
        ranges = []
        while text.compare(cursor, '<', end):
            stop = text.index(f'{cursor} + {_SLICE_INDICES} indices')
            at_end = text.compare(stop, '>=', end)
            if at_end:
                stop = end
            characters, positions = [], []
            if pending is not None:
                previous, position = pending
                characters.append(previous)
                positions.append(position)
                pending = None

            # Dump returns a segment's real index, unlike get(), which drops
            # embedded windows/images and loses the offsets surrounding them.
            for _, value, index in text.dump(cursor, stop, text=True):
                if visibility and not next((visibility[tag] for tag in reversed(text.tag_names(index))
                                            if tag in visibility), True):
                    continue
                line, column = map(int, index.split('.'))
                for character in value:
                    code = ord(character)
                    if (0xDC00 <= code <= 0xDFFF and characters and 0xD800 <= ord(characters[-1]) <= 0xDBFF
                            and positions[-1] == (line, column - 1)):
                        # A tag boundary can split a supplementary character into surrogate halves.
                        characters[-1] = chr(0x10000 + ((ord(characters[-1]) - 0xD800) << 10) + code - 0xDC00)
                    else:
                        characters.append(character)
                        positions.append((line, column))
                    line, column = _after_character(line, column, character, utf16_columns)

            if not at_end and characters and 0xD800 <= ord(characters[-1]) <= 0xDBFF:
                pending = characters.pop(), positions.pop()
            visible = tail + ''.join(characters)
            positions = tail_positions + positions
            consumed = 0
            for match in pattern.finditer(visible):
                first_line, first_column = positions[match.start()]
                last_line, last_column = positions[match.end() - 1]
                after_line, after_column = _after_character(last_line, last_column, visible[match.end() - 1],
                                                           utf16_columns)
                ranges.append((f'{first_line}.{first_column}', f'{after_line}.{after_column}'))
                consumed = match.end()

            # Keep just the unconsumed suffix that can complete on the next slice.
            retain_from = max(consumed, len(visible) - len(query) + 1)
            tail, tail_positions = visible[retain_from:], positions[retain_from:]
            cursor = stop
            if not at_end:
                yield
        return tuple(ranges)


def _after_character(line, column, character, utf16_columns):
    if character == '\n':
        return line + 1, 0
    return line, column + (2 if utf16_columns and ord(character) > 0xFFFF else 1)
