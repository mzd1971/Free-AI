"""Right-aligned message bubbles that keep the transcript's native selectable text."""

import tkinter as tk

from ui_kit import COLORS, rounded


class UserBubbles:
    def __init__(self, text, font, px):
        self.text, self.font = text, font
        self.pad, self.right = px(12), px(18)
        self.messages = {}
        self.edges = []
        self.job = None
        self.width = text.winfo_width()
        self.font_size = font.cget('size')
        text.tag_configure('user_prompt', background=COLORS['prompt_bg'], justify='left',
                           lmargincolor=COLORS['bg'], rmargincolor=COLORS['bg'], rmargin=self.right)
        text.tag_configure('prompt_top', spacing1=px(8))
        text.tag_configure('prompt_bottom', spacing3=px(8))
        text.bind('<Configure>', self.resize, add='+')
        text.bind('<Destroy>', self._destroy, add='+')

    def _natural_width(self, message):
        width = 1
        for line in message.split('\n'):
            if len(line) > 512 or '\t' in line:
                return self.text.winfo_screenwidth()
            width = max(width, self.font.measure(line))
        return width + 2

    def _inset(self, natural):
        available = max(1, self.width - self.right)
        return max(self.pad, available - min(natural, int(available * .8)))

    def add(self, message, start, end):
        text = self.text
        tag = f'prompt-width-{len(self.messages)}'
        natural = self._natural_width(message)
        inset = self._inset(natural)
        self.messages[tag] = (message, natural)
        text.tag_configure(tag, lmargin1=inset, lmargin2=inset)
        stop = text.index(f'{end} + 1c')
        for style in ('user_prompt', tag):
            text.tag_add(style, start, stop)
        text.tag_add('prompt_top', start, f'{start} lineend + 1c')
        text.tag_add('prompt_bottom', f'{end} linestart', stop)
        self.schedule()

    def resize(self, _event=None):
        width, size = self.text.winfo_width(), self.font.cget('size')
        if (width, size) != (self.width, self.font_size):
            self.width = width
            for tag, (message, natural) in self.messages.items():
                if size != self.font_size:
                    natural = self._natural_width(message)
                    self.messages[tag] = (message, natural)
                inset = self._inset(natural)
                self.text.tag_configure(tag, lmargin1=inset, lmargin2=inset)
            self.font_size = size
        self.schedule()

    def reset(self):
        if self.messages:
            self.text.tag_delete(*self.messages)
            self.messages.clear()
        for canvas in self.edges:
            canvas.place_forget()

    def schedule(self):
        if self.messages and self.job is None:
            self.job = self.text.after_idle(self._paint)

    def _destroy(self, event):
        if event.widget is self.text and self.job is not None:
            self.text.after_cancel(self.job)
            self.job = None

    def _paint(self):
        # Only the curved side padding needs drawing. Glyphs and selection stay in Tk Text.
        self.job = None
        text = self.text
        if not text.winfo_ismapped():
            return
        top = int(text.cget('pady'))
        bottom = text.winfo_height() - top
        first = text.index(f'@0,{top}')
        stop = text.index(f'@0,{bottom} lineend + 1c')
        span = text.tag_prevrange('user_prompt', first + ' + 1c')
        if not span or text.compare(span[1], '<=', first):
            span = text.tag_nextrange('user_prompt', first, stop)
        count = 0
        while span:
            head = text.dlineinfo(span[0])
            tail = text.dlineinfo(f'{span[1]} - 1c')
            line = head or tail or text.dlineinfo(first)
            y = head[1] if head else top - self.pad
            end = tail[1] + tail[3] if tail else bottom + self.pad
            if line and min(end, bottom) > max(y, top):
                for left, x in ((True, line[0] - self.pad), (False, self.width - self.right)):
                    self._edge(count, left, x, y, end, top, bottom)
                    count += 1
            span = text.tag_nextrange('user_prompt', span[1], stop)
        for canvas in self.edges[count:]:
            canvas.place_forget()

    def _edge(self, index, left, x, y, end, top, bottom):
        if index == len(self.edges):
            edge = tk.Canvas(self.text, highlightthickness=0, bd=0, takefocus=False, bg=COLORS['bg'])
            edge.bind('<MouseWheel>', lambda event: self.text.event_generate('<MouseWheel>', delta=event.delta))
            self.edges.append(edge)
        edge = self.edges[index]
        clip = max(y, top)
        height = min(end, bottom) - clip
        geometry = (x, clip, height, y - clip, end - clip)
        if edge.winfo_manager() and getattr(edge, '_bubble_geometry', None) == geometry:
            return
        edge._bubble_geometry = geometry
        edge.place(x=x, y=clip, width=self.pad, height=height, bordermode='ignore')
        edge.delete('all')
        x1 = 0 if left else -2 * self.pad
        rounded(edge, x1, y - clip, x1 + 3 * self.pad, end - clip, self.pad,
                fill=COLORS['prompt_bg'], outline='')
