"""Read and display a bounded CSV or TSV preview without editing the file."""

import csv
from dataclasses import dataclass
from io import StringIO
import tkinter as tk
from tkinter import ttk

from ui_kit import COLORS as C, FlatButton, label, text_scale, ui_font


MAX_ROWS = 100
MAX_COLUMNS = 24
MAX_CELL_CHARS = 160


@dataclass(frozen=True)
class DelimitedTable:
    rows: tuple[tuple[str, ...], ...]
    partial: bool


def read_table(text, suffix, *, incomplete=False):
    delimiter = {'.csv': ',', '.tsv': '\t'}.get(suffix)
    if delimiter is None:
        return None

    stream = StringIO(text, newline='')
    reader = csv.reader(stream, delimiter=delimiter, strict=True)
    rows = []
    partial = incomplete
    try:
        for row in reader:
            if incomplete and stream.tell() == len(text) and not text.endswith(('\n', '\r')):
                break
            if len(rows) == MAX_ROWS:
                partial = True
                break
            partial |= len(row) > MAX_COLUMNS
            cells = []
            for cell in row[:MAX_COLUMNS]:
                cell = cell.replace('\n', ' ⏎ ').replace('\t', ' ⇥ ')
                if len(cell) > MAX_CELL_CHARS:
                    cell = cell[:MAX_CELL_CHARS - 1] + '…'
                    partial = True
                cells.append(cell)
            rows.append(tuple(cells))
    except csv.Error:
        if not incomplete or stream.tell() != len(text):
            return None
    if any(rows):
        return DelimitedTable(tuple(rows), partial)
    return None


class DelimitedPreview(tk.Frame):
    def __init__(self, parent, table, show_source, *, source_partial=False):
        super().__init__(parent, bg=C['surface'])
        self.table = table
        self.show_source = show_source
        self.source_partial = source_partial
        self.source = False
        toolbar = tk.Frame(self, bg=C['surface'])
        toolbar.pack(fill='x', pady=(0, 3))
        self.notice = label(toolbar, '', size=9, color=C['muted'])
        self.notice.pack(side='left')
        self.toggle = FlatButton(toolbar, '查看原文', self._toggle, variant='ghost', height=29, font_size=10)
        self.toggle.pack(side='right')
        self.body = tk.Frame(self, bg=C['surface'])
        self.body.pack(fill='x')
        self._render()

    def _toggle(self):
        self.source = not self.source
        self._render()

    def _render(self):
        for child in self.body.winfo_children():
            child.destroy()
        self.toggle.configure(text='查看表格' if self.source else '查看原文')
        partial = self.source_partial if self.source else self.table.partial
        self.notice.configure(text='显示部分内容' if partial else '')
        if self.source:
            self.show_source(self.body)
        else:
            self._render_table()

    def _render_table(self):
        rows = self.table.rows
        columns = tuple(chr(ord('A') + index) for index in range(max(map(len, rows))))
        visible_rows = min(5, len(rows))
        scale = text_scale(self)
        font = ui_font(self, 10)
        style = ttk.Style(self)
        row_height = int(style.lookup('Treeview', 'rowheight') or 20)
        style.configure('Delimited.Treeview', font=font)
        frame = tk.Frame(self.body, bg=C['surface'], height=(visible_rows + 1) * row_height + 23)
        frame.pack(fill='x')
        frame.grid_propagate(False)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        tree = ttk.Treeview(frame, columns=columns, show='tree headings', height=visible_rows,
                            selectmode='browse', style='Delimited.Treeview')
        tree.heading('#0', text='行')
        number_width = round(38 * scale)
        tree.column('#0', width=number_width, minwidth=number_width, stretch=False, anchor='e')
        for index, column in enumerate(columns):
            tree.heading(column, text=column, anchor='w')
            longest = max((row[index] for row in rows if index < len(row)), key=len, default='')
            width = font.measure(longest[:36])
            tree.column(column, width=min(round(230 * scale), max(round(78 * scale), width + 18)),
                        minwidth=40, stretch=index == len(columns) - 1)
        for number, row in enumerate(rows, 1):
            tree.insert('', 'end', text=str(number), values=row)
        vertical = ttk.Scrollbar(frame, orient='vertical', command=tree.yview)
        horizontal = ttk.Scrollbar(frame, orient='horizontal', command=tree.xview)
        tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        tree.grid(row=0, column=0, sticky='nsew')
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
