"""Small, dependency-free desktop components shared by the two Free AI apps."""
import sys
import tkinter as tk
from tkinter import font as tkfont, ttk
from weakref import WeakSet

from ui_preferences import DEFAULT_TEXT_SIZE, TEXT_SCALE

LIGHT_COLORS = {
    'bg': '#f7f9fc', 'side': '#f3f5f9', 'surface': '#ffffff', 'input': '#ffffff',
    'text': '#202937', 'muted': '#59677b', 'line': '#dce3ed',
    'accent': '#245bcc', 'tint': '#eef4ff', 'success': '#18724b',
    'hover': '#eaf0f9', 'primary_bg': '#2864e8', 'primary_fg': '#ffffff',
    'primary_hover': '#2155ca', 'disabled_bg': '#e9edf3', 'disabled_fg': '#64748b',
    'focus': '#245bcc', 'selection_bg': '#dce8ff', 'selection_fg': '#163b8c',
    'card_border': '#e3e8f0', 'selected_bg': '#eaf1ff', 'selected_fg': '#204eaf',
    'brand': '#202937', 'secondary': '#526176',
}
CLIENT_LIGHT_COLORS = {
    'bg': '#ffffff', 'side': '#f6f8fc', 'surface': '#ffffff', 'input': '#ffffff',
    'text': '#202937', 'muted': '#59677b', 'line': '#dce3ed',
    'accent': '#245bcc', 'tint': '#eef4ff', 'success': '#16714c',
    'hover': '#eaf0f9', 'primary_bg': '#2864e8', 'primary_fg': '#ffffff',
    'primary_hover': '#2155ca', 'disabled_bg': '#e9edf3', 'disabled_fg': '#606b7c',
    'focus': '#245bdb', 'selection_bg': '#dce8ff', 'selection_fg': '#133b96',
    'card_border': '#e3e8f0', 'selected_bg': '#eaf1ff', 'selected_fg': '#204eaf',
    'brand': '#202937', 'secondary': '#526176',
}
DARK_COLORS = {
    'bg': '#161719', 'side': '#202226', 'surface': '#282b30', 'input': '#353940',
    'text': '#f5f6f8', 'muted': '#c2c8d1', 'line': '#686f7b',
    'accent': '#b5d1f8', 'tint': '#4b617e', 'success': '#a5dbb0',
    'hover': '#515967', 'primary_bg': '#f5f6f8', 'primary_fg': '#17191d',
    'primary_hover': '#cddcf0', 'disabled_bg': '#343841', 'disabled_fg': '#949ba7',
    'focus': '#a9cbff', 'selection_bg': '#506989', 'selection_fg': '#ffffff',
    'card_border': '#616873',
}
CYBER_COLORS = {
    'bg': '#050909', 'side': '#091315', 'surface': '#0b191c', 'input': '#10282d',
    'text': '#e8f6ed', 'muted': '#b4d1cf', 'line': '#40949a',
    'accent': '#00eeee', 'tint': '#14494c', 'success': '#92ff59',
    'hover': '#20565a', 'primary_bg': '#a5ff24', 'primary_fg': '#061011',
    'primary_hover': '#ceff77', 'disabled_bg': '#203536', 'disabled_fg': '#98aeac',
    'focus': '#00eeee', 'selection_bg': '#a5ff24', 'selection_fg': '#061011',
    'card_border': '#32747a', 'selected_bg': '#14494c', 'selected_fg': '#b3ff3b',
    'brand': '#a5ff24', 'secondary': '#fff12a',
}
CLIENT_SKINS = {'白蓝（默认）': 'light', '经典深色': 'dark', '边缘行者 · 霓虹': 'cyberpunk'}
COLORS = LIGHT_COLORS.copy()
FONT = 'Microsoft YaHei UI'


def _font_registry(root):
    if not hasattr(root, '_free_ai_fonts'):
        root._free_ai_text_size = DEFAULT_TEXT_SIZE
        root._free_ai_fonts = {}
        root._free_ai_buttons = WeakSet()
    return root._free_ai_fonts


def ui_font(widget, size=12, bold=False, family=FONT):
    """Return an app-wide named font so existing widgets and tags can resize in place."""
    root = widget._root()
    fonts = _font_registry(root)
    key = (family, size, bold)
    if key not in fonts:
        fonts[key] = tkfont.Font(root=root, family=family, weight='bold' if bold else 'normal',
                                 size=round(size * TEXT_SCALE[root._free_ai_text_size]))
    return fonts[key]


def display_scale(widget):
    """Return the app's layout scale for pixel dimensions."""
    return getattr(widget._root(), '_free_ai_display_scale', 1.0)


def text_scale(widget):
    choice = getattr(widget._root(), '_free_ai_text_size', DEFAULT_TEXT_SIZE)
    return TEXT_SCALE[choice] * display_scale(widget)


def set_text_size(root, choice):
    if choice not in TEXT_SCALE:
        raise ValueError('未知字号')
    root = root._root()
    fonts = _font_registry(root)
    root._free_ai_text_size = choice
    for (_, size, _), font in fonts.items():
        font.configure(size=round(size * TEXT_SCALE[choice]))
    if getattr(root, '_free_ai_theme', None):
        style = ttk.Style(root)
        style.configure('Treeview', rowheight=max(38, ui_font(root, 11).metrics('linespace') + 14))
        style.configure('Knowledge.Treeview', rowheight=max(34, ui_font(root, 12).metrics('linespace') + 12))
    for button in root._free_ai_buttons:
        button._resize_text()
    root.event_generate('<<FreeAITextSizeChanged>>')


def background(parent):
    try:
        return parent.cget('bg')
    except tk.TclError:
        return COLORS['bg']


def setup_theme(root, title, size=(1320, 880), theme='light', *,
                text_size=DEFAULT_TEXT_SIZE, min_size=(940, 640), palette=None):
    palettes = {'light': LIGHT_COLORS, 'dark': DARK_COLORS, 'cyberpunk': CYBER_COLORS}
    if theme not in palettes:
        raise ValueError('Unknown application theme')
    COLORS.clear()
    COLORS.update(palette or palettes[theme])
    root._free_ai_theme = theme
    root.title(title)
    width = min(size[0], root.winfo_screenwidth() - 70)
    height = min(size[1], root.winfo_screenheight() - 95)
    root.geometry(f'{width}x{height}+32+28')
    root.minsize(min(min_size[0], width), min(min_size[1], height))
    root.configure(bg=COLORS['bg'])
    root.option_add('*Font', ui_font(root))
    root.option_add('*Menu.background', COLORS['surface'])
    root.option_add('*Menu.foreground', COLORS['text'])
    root.option_add('*Menu.activeBackground', COLORS['tint'])
    root.option_add('*Menu.activeForeground', COLORS['text'])
    root.option_add('*Menu.relief', 'flat')
    root.option_add('*Menu.borderWidth', 0)
    root.option_add('*Menu.disabledForeground', COLORS['disabled_fg'])
    for widget in ('Text', 'Entry', 'Listbox'):
        root.option_add(f'*{widget}.background', COLORS['input'])
        root.option_add(f'*{widget}.foreground', COLORS['text'])
        root.option_add(f'*{widget}.selectBackground', COLORS['selection_bg'])
        root.option_add(f'*{widget}.selectForeground', COLORS['selection_fg'])
        root.option_add(f'*{widget}.highlightBackground', COLORS['line'])
        root.option_add(f'*{widget}.highlightColor', COLORS['focus'])
    for widget in ('Text', 'Entry'):
        root.option_add(f'*{widget}.insertBackground', COLORS['text'])
    for widget in ('Checkbutton', 'Radiobutton'):
        root.option_add(f'*{widget}.background', COLORS['bg'])
        root.option_add(f'*{widget}.foreground', COLORS['text'])
        root.option_add(f'*{widget}.activeBackground', COLORS['hover'])
        root.option_add(f'*{widget}.activeForeground', COLORS['text'])
        root.option_add(f'*{widget}.selectColor', COLORS['input'])
        root.option_add(f'*{widget}.disabledForeground', COLORS['disabled_fg'])
    style = ttk.Style(root)
    style.theme_use('clam')
    style.configure('.', font=ui_font(root), background=COLORS['bg'], foreground=COLORS['text'],
                    bordercolor=COLORS['line'], lightcolor=COLORS['line'], darkcolor=COLORS['line'],
                    focuscolor=COLORS['focus'], selectbackground=COLORS['selection_bg'],
                    selectforeground=COLORS['selection_fg'], insertcolor=COLORS['text'])
    style.map('.', foreground=[('disabled', COLORS['disabled_fg'])])
    style.configure('TFrame', background=COLORS['bg'])
    style.configure('TLabel', background=COLORS['bg'], foreground=COLORS['text'])
    style.configure('TSeparator', background=COLORS['card_border'])
    style.configure('TButton', background=COLORS['side'], borderwidth=0, padding=(12, 8))
    style.map('TButton', background=[('disabled', COLORS['side']), ('active', COLORS['hover'])])
    style.configure('Primary.TButton', foreground=COLORS['primary_fg'], background=COLORS['primary_bg'])
    style.map('Primary.TButton',
              background=[('disabled', COLORS['disabled_bg']), ('active', COLORS['primary_hover'])],
              foreground=[('disabled', COLORS['disabled_fg'])])
    style.configure('TNotebook', borderwidth=0, background=COLORS['bg'])
    style.configure('TNotebook.Tab', background=COLORS['side'], padding=(14, 8), borderwidth=0)
    style.map('TNotebook.Tab', background=[('selected', COLORS['surface'])])
    style.configure('Treeview', background=COLORS['surface'], fieldbackground=COLORS['surface'],
                    borderwidth=0, font=ui_font(root, 11))
    style.configure('Treeview.Heading', background=COLORS['side'], borderwidth=0, font=ui_font(root, 11))
    style.configure('Knowledge.Treeview', font=ui_font(root))
    style.configure('Knowledge.TNotebook.Tab', font=ui_font(root))
    style.map('Treeview', background=[('selected', COLORS['tint'])], foreground=[('selected', COLORS['text'])])
    style.configure('TEntry', fieldbackground=COLORS['input'], borderwidth=0, padding=8)
    style.map('TEntry', bordercolor=[('focus', COLORS['focus'])],
              lightcolor=[('focus', COLORS['focus'])], darkcolor=[('focus', COLORS['focus'])])
    style.configure('TCombobox', fieldbackground=COLORS['input'], background=COLORS['side'],
                    foreground=COLORS['text'], arrowcolor=COLORS['text'], borderwidth=0, padding=6,
                    selectforeground=COLORS['selection_fg'], selectbackground=COLORS['selection_bg'])
    style.map('TCombobox',
              fieldbackground=[('disabled', COLORS['disabled_bg']), ('readonly', COLORS['input'])],
              foreground=[('disabled', COLORS['disabled_fg']), ('readonly', COLORS['text'])],
              selectforeground=[('readonly', COLORS['selection_fg'])],
              selectbackground=[('readonly', COLORS['selection_bg'])],
              background=[('active', COLORS['hover']), ('readonly', COLORS['side'])])
    style.configure('TCheckbutton', indicatorbackground=COLORS['input'],
                    indicatorforeground=COLORS['text'])
    style.map('TCheckbutton', background=[('active', COLORS['side'])],
              indicatorbackground=[('selected', COLORS['tint'])])
    style.configure('Vertical.TScrollbar', background=COLORS['side'],
                    troughcolor=COLORS['bg'], arrowcolor=COLORS['muted'])
    style.map('Vertical.TScrollbar', background=[('active', COLORS['hover'])])
    if hasattr(root, '_free_ai_display_scale'):
        style.layout('Vertical.TScrollbar', [('Vertical.Scrollbar.trough', {
            'sticky': 'ns', 'children': [('Vertical.Scrollbar.thumb', {'expand': '1', 'sticky': 'nswe'})],
        })])
        style.configure('Vertical.TScrollbar', width=round(6 * display_scale(root)), arrowsize=0,
                        borderwidth=0, background=COLORS['line'], troughcolor=COLORS['bg'])
    style.configure('Horizontal.TProgressbar', background=COLORS['accent'], troughcolor=COLORS['side'],
                    borderwidth=0, lightcolor=COLORS['accent'], darkcolor=COLORS['accent'])
    set_text_size(root, text_size)
    try:
        from paths import ROOT
        root.iconbitmap(str(ROOT / 'assets/free-ai.ico'))
    except (OSError, tk.TclError):
        pass
    if sys.platform == 'win32':
        root.after_idle(lambda: _set_windows_titlebar_theme(root))


def _set_windows_titlebar_theme(root):
    import ctypes
    from ctypes import wintypes

    try:
        get_parent = ctypes.windll.user32.GetParent
        get_parent.argtypes = (wintypes.HWND,)
        get_parent.restype = wintypes.HWND
        set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
        set_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
        set_attribute.restype = ctypes.c_long
        window = root.winfo_id()
        frame = get_parent(window) or window
        if frame:
            dark = wintypes.BOOL(root._free_ai_theme != 'light')
            set_attribute(frame, 20, ctypes.byref(dark), ctypes.sizeof(dark))
    except (AttributeError, OSError, tk.TclError):
        pass


def rounded(canvas, x1, y1, x2, y2, radius, **kwargs):
    radius = max(0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    points = [x1+radius,y1,x2-radius,y1,x2,y1,x2,y1+radius,
              x2,y2-radius,x2,y2,x2-radius,y2,x1+radius,y2,
              x1,y2,x1,y2-radius,x1,y1+radius,x1,y1]
    return canvas.create_polygon(points, smooth=True, splinesteps=24, **kwargs)


def _is_cyberpunk(widget):
    return getattr(widget.winfo_toplevel(), '_free_ai_theme', 'light') == 'cyberpunk'


def _chamfered(canvas, x1, y1, x2, y2, size, **kwargs):
    cut = max(0, min(size, (x2 - x1) / 2, (y2 - y1) / 2))
    return canvas.create_polygon(
        x1 + cut, y1, x2, y1, x2, y2 - cut, x2 - cut, y2, x1, y2, x1, y1 + cut,
        **kwargs,
    )


def paint_circuit(canvas):
    """Draw a static circuit trace along the bottom of the cyberpunk header."""
    tag = 'header-circuit'
    canvas.delete(tag)
    width, height = canvas.winfo_width(), canvas.winfo_height()
    if not _is_cyberpunk(canvas) or width < 56 or height < 10:
        return
    start, end = 8, width - 8
    left, right = start + (end - start) * .22, start + (end - start) * .81
    top, bottom = 3, height - 4
    step = min(9, (right - left) / 4)
    canvas.create_line(
        start, bottom, left, bottom, left + step, top, right - step, top,
        right, bottom, end, bottom, fill=COLORS['line'], tags=tag,
    )
    canvas.create_line(left + step, top, left + 2 * step, top,
                       fill=COLORS['accent'], width=2, tags=tag)
    for x, y in ((start, bottom), ((left + right) / 2, top), (end, bottom)):
        canvas.create_oval(x - 2, y - 2, x + 2, y + 2, fill=COLORS['bg'],
                           outline=COLORS['accent'], tags=tag)


class RoundedFrame(tk.Frame):
    def __init__(self, parent, bg=None, radius=18, padding=18, border=None, **kwargs):
        super().__init__(parent, bg=background(parent), bd=0, highlightthickness=0, **kwargs)
        self.color = bg or COLORS['surface']
        self.radius = radius
        self.border = border if border is not None else COLORS['card_border']
        self.canvas = tk.Canvas(self, bg=background(parent), highlightthickness=0, bd=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.body = tk.Frame(self, bg=self.color, bd=0)
        pad_x, pad_y = padding if isinstance(padding, tuple) else (padding, padding)
        scale = display_scale(self)
        if scale != 1.0:
            pad_x, pad_y = round(pad_x * scale), round(pad_y * scale)
        self.body.pack(fill='both', expand=True, padx=pad_x, pady=pad_y)
        self.canvas.bind('<Configure>', self.draw)

    def draw(self, event=None):
        self.canvas.delete('all')
        right, bottom = max(2, self.winfo_width() - 1), max(2, self.winfo_height() - 1)
        scale = display_scale(self)
        if _is_cyberpunk(self):
            cut = round(12 * scale)
            _chamfered(self.canvas, 1, 1, right, bottom, cut,
                        fill=self.color, outline=self.border or COLORS['card_border'], width=1)
            if right >= 48 * scale and bottom >= 34 * scale:
                short, long = round(19 * scale), round(29 * scale)
                self.canvas.create_line(1, short, 1, 1 + cut, 1 + cut, 1, 1 + long, 1,
                                        fill=COLORS['accent'], width=2)
                self.canvas.create_line(right, bottom - short, right, bottom - cut,
                                        right - cut, bottom, right - long, bottom,
                                        fill=COLORS['accent'], width=2)
        else:
            rounded(self.canvas, 1, 1, right, bottom, self.radius * scale,
                    fill=self.color, outline=self.border or self.color, width=1)


# Icon paths share a 24×24 drawing area with an inset for rounded strokes.
_PANEL_OUTLINE = (6, 4, 18, 4, 20, 6, 20, 18, 18, 20, 6, 20, 4, 18, 4, 6, 6, 4)
_BUTTON_ICON_PATHS = {
    'sidebar': (_PANEL_OUTLINE, (9, 4, 9, 20), (6.5, 8, 6.7, 8), (6.5, 11, 6.7, 11)),
    'plus': ((12, 5, 12, 19), (5, 12, 19, 12)),
    'folder': ((4, 7, 6, 5, 10, 5, 12, 8, 18, 8, 20, 10, 20, 17, 18, 19, 6, 19, 4, 17, 4, 7),),
    'grid': (
        (4.5, 4.5, 10, 4.5, 10, 10, 4.5, 10, 4.5, 4.5),
        (14, 4.5, 19.5, 4.5, 19.5, 10, 14, 10, 14, 4.5),
        (4.5, 14, 10, 14, 10, 19.5, 4.5, 19.5, 4.5, 14),
        (14, 14, 19.5, 14, 19.5, 19.5, 14, 19.5, 14, 14),
    ),
    'sparkle': (
        (10, 4, 12, 9, 17, 11, 12, 13, 10, 18, 8, 13, 3, 11, 8, 9, 10, 4),
        (18.5, 15.5, 18.5, 20), (16.25, 17.75, 20.75, 17.75),
    ),
    'memory': (
        (8, 5, 16, 5, 19, 8, 19, 16, 16, 19, 8, 19, 5, 16, 5, 8, 8, 5),
        (9.5, 9.5, 14.5, 9.5, 14.5, 14.5, 9.5, 14.5, 9.5, 9.5),
        (9, 2.5, 9, 5), (15, 2.5, 15, 5), (9, 19, 9, 21.5), (15, 19, 15, 21.5),
        (2.5, 9, 5, 9), (2.5, 15, 5, 15), (19, 9, 21.5, 9), (19, 15, 21.5, 15),
    ),
    'settings': (
        (10, 3, 14, 3, 14.7, 6, 16.3, 7, 19.2, 6.1, 21.2, 9.5, 19, 11.1, 19, 12.9,
         21.2, 14.5, 19.2, 17.9, 16.3, 17, 14.7, 18, 14, 21, 10, 21,
         9.3, 18, 7.7, 17, 4.8, 17.9, 2.8, 14.5, 5, 12.9, 5, 11.1, 2.8, 9.5,
         4.8, 6.1, 7.7, 7, 9.3, 6, 10, 3),
    ),
    'chevron_down': ((6, 9, 12, 15, 18, 9),),
    'more': (),
    'arrow_up': ((12, 20, 12, 4), (5, 11, 12, 4, 19, 11)),
    'arrow_left': ((20, 12, 4, 12), (11, 5, 4, 12, 11, 19)),
    'stop': ((8, 6, 16, 6, 18, 8, 18, 16, 16, 18, 8, 18, 6, 16, 6, 8, 8, 6),),
    'copy': (
        (10, 8, 18, 8, 20, 10, 20, 19, 18, 21, 10, 21, 8, 19, 8, 10, 10, 8),
        (4, 16, 4, 5, 6, 3, 16, 3),
    ),
    'panel': (_PANEL_OUTLINE, (15, 4, 15, 20)),
    'close': ((6, 6, 18, 18), (6, 18, 18, 6)),
    'chevron_up': ((6, 15, 12, 9, 18, 15),),
    'download': ((12, 3, 12, 15), (7, 10, 12, 15, 17, 10), (4, 16, 4, 21, 20, 21, 20, 16)),
    'play': ((7, 4, 20, 12, 7, 20, 7, 4),),
    'refresh': ((20, 9, 17, 5, 12, 3, 7, 5, 4, 10), (20, 3, 20, 9, 14, 9),
                (4, 15, 7, 19, 12, 21, 17, 19, 20, 14), (4, 21, 4, 15, 10, 15)),
    'check': ((5, 12, 10, 17, 20, 6),),
    'info': ((12, 11, 12, 17), (12, 7, 12, 7.2)),
    'keyboard': ((3, 5, 21, 5, 21, 19, 3, 19, 3, 5), (7, 9, 7.1, 9), (12, 9, 12.1, 9),
                 (17, 9, 17.1, 9), (7, 13, 7.1, 13), (12, 13, 12.1, 13), (17, 13, 17.1, 13), (8, 16, 16, 16)),
    'clock': ((12, 6, 12, 12, 16, 14),),
    'file': ((5, 3, 14, 3, 20, 9, 20, 21, 5, 21, 5, 3), (14, 3, 14, 9, 20, 9), (9, 13, 16, 13), (9, 17, 16, 17)),
    'image': (_PANEL_OUTLINE, (4, 17, 10, 11, 14, 15, 17, 12, 20, 16), (15, 8, 15.2, 8)),
    'microphone': ((9, 4, 12, 2, 15, 4, 15, 12, 12, 14, 9, 12, 9, 4),
                   (5, 10, 5, 13, 8, 17, 16, 17, 19, 13, 19, 10), (12, 17, 12, 22), (8, 22, 16, 22)),
    'volume': ((3, 9, 7, 9, 12, 5, 12, 19, 7, 15, 3, 15, 3, 9), (16, 8, 18, 12, 16, 16), (19, 5, 22, 12, 19, 19)),
    'trash': ((4, 6, 20, 6), (9, 6, 9, 3, 15, 3, 15, 6), (6, 6, 7, 21, 17, 21, 18, 6), (10, 10, 10, 17), (14, 10, 14, 17)),
    'search': ((15, 15, 21, 21),),
    'book': ((12, 5, 7, 3, 3, 4, 3, 20, 7, 19, 12, 21, 17, 19, 21, 20, 21, 4, 17, 3, 12, 5, 12, 21),),
    'save': ((5, 3, 17, 3, 21, 7, 21, 21, 3, 21, 3, 3, 5, 3), (7, 3, 7, 9, 16, 9, 16, 3), (7, 21, 7, 14, 17, 14, 17, 21)),

    'shield': ((12, 3, 20, 6, 19, 14, 16, 18, 12, 21, 8, 18, 5, 14, 4, 6, 12, 3), (8, 11, 11, 14, 16, 9)),
    'eye': ((2, 12, 6, 7, 12, 5, 18, 7, 22, 12, 18, 17, 12, 19, 6, 17, 2, 12),
            (9, 12, 10, 9.5, 14, 9.5, 15, 12, 14, 14.5, 10, 14.5, 9, 12)),
    'terminal': (_PANEL_OUTLINE, (7, 9, 10, 12, 7, 15), (12, 15, 17, 15)),
    'code': ((8, 7, 3, 12, 8, 17), (16, 7, 21, 12, 16, 17), (14, 4, 10, 20)),
    'edit': ((5, 15, 16, 4, 20, 8, 9, 19, 4, 20, 5, 15), (13, 7, 17, 11)),
    'globe': ((12, 3, 18, 5, 21, 12, 18, 19, 12, 21, 6, 19, 3, 12, 6, 5, 12, 3),
              (12, 3, 8, 8, 8, 16, 12, 21, 16, 16, 16, 8, 12, 3), (3, 12, 21, 12)),
    'checklist': ((4, 6, 6, 8, 9, 4), (12, 6, 20, 6), (4, 13, 6, 15, 9, 11), (12, 13, 20, 13), (5, 20, 20, 20)),
}


def _paint_button_icon(canvas, icon, left, top, size, color):
    unit = size / 24
    stroke = max(1, size * .065)
    for path in _BUTTON_ICON_PATHS[icon]:
        coords = [(top if index % 2 else left) + value * unit for index, value in enumerate(path)]
        canvas.create_line(coords, fill=color, width=stroke, capstyle='round',
                           joinstyle='round', tags='button-icon')
    if icon in ('info', 'clock', 'search'):
        edge = 17 if icon == 'search' else 21
        canvas.create_oval(left + 3 * unit, top + 3 * unit, left + edge * unit, top + edge * unit,
                           outline=color, width=stroke, tags='button-icon')
    elif icon == 'settings':
        canvas.create_oval(left + 9 * unit, top + 9 * unit, left + 15 * unit, top + 15 * unit,
                           outline=color, width=stroke, tags='button-icon')
    elif icon == 'more':
        for x in (5, 12, 19):
            canvas.create_oval(left + (x - 1.45) * unit, top + 10.55 * unit,
                               left + (x + 1.45) * unit, top + 13.45 * unit,
                               fill=color, outline='', tags='button-icon')


class Icon(tk.Canvas):
    """A noninteractive vector icon that follows layout density."""

    def __init__(self, parent, icon, *, size=18, color=None, bg=None):
        self.icon, self.color, self.size = icon, color or COLORS['accent'], size
        self._icon_scale = max(display_scale(parent), float(parent.tk.call('tk', 'scaling')) / (96 / 72))
        pixels = round(size * self._icon_scale)
        super().__init__(parent, width=pixels, height=pixels, bg=bg or background(parent),
                         bd=0, highlightthickness=0, takefocus=False)
        self.bind('<Configure>', self.draw)

    def draw(self, event=None):
        self.delete('all')
        size = min(self.winfo_width(), self.winfo_height())
        if size > 1:
            _paint_button_icon(self, self.icon, (self.winfo_width() - size) / 2,
                               (self.winfo_height() - size) / 2, size, self.color)

    def configure(self, cnf=None, **options):
        if isinstance(cnf, str):
            return super().configure(cnf, **options)
        options = {**(cnf or {}), **options}
        if not options:
            return super().configure()
        for name in ('icon', 'color'):
            if name in options:
                setattr(self, name, options.pop(name))
        if 'size' in options:
            self.size = options.pop('size')
            pixels = round(self.size * self._icon_scale)
            options.update(width=pixels, height=pixels)
        if options:
            super().configure(**options)
        self.draw()

    config = configure

    def cget(self, name):
        if name in ('icon', 'color', 'size'):
            return getattr(self, name)
        return super().cget(name)


class FlatButton(tk.Canvas):
    """Canvas button with an optional vector icon beside or in place of the caption."""

    _ICON_GAP = 7

    def __init__(self, parent, text='', command=None, variant='secondary', width=None, height=40,
                 radius=12, font_size=12, anchor='center', state='normal', *, max_width=None,
                 icon=None, icon_side='left', **kwargs):
        self.value, self.command, self.variant = text, command, variant
        self.button_state, self.radius, self.font_size, self.align = state, radius, font_size, anchor
        self.icon, self.icon_side = icon, icon_side
        self.hovered = False
        self._base_width, self._base_height = width, height
        self._max_width = max_width
        self._display_scale = display_scale(parent)
        self._font = ui_font(parent, font_size)
        width, height = self._requested_size()
        super().__init__(parent, width=width, height=height, bg=background(parent), bd=0,
                         highlightthickness=0, takefocus=state != 'disabled',
                         cursor='arrow' if state == 'disabled' else 'hand2', **kwargs)
        self._root()._free_ai_buttons.add(self)
        self.bind('<Configure>', self.draw)
        self.bind('<Enter>', lambda e: self._hover(True))
        self.bind('<Leave>', lambda e: self._hover(False))
        self.bind('<Button-1>', self._focus_on_click)
        self.bind('<ButtonRelease-1>', self._activate)
        self.bind('<Return>', self._activate)
        self.bind('<space>', self._activate)
        self.bind('<FocusIn>', self.draw)
        self.bind('<FocusOut>', self.draw)
        self.bind('<Destroy>', lambda e: self._root()._free_ai_buttons.discard(self))

    def _requested_size(self):
        scale = self._display_scale
        text_width = self._font.measure(self.value)
        default_width = self._base_height if self.icon and not self.value else 66
        base_width = self._base_width if self._base_width is not None else default_width
        min_width = round(base_width * scale)
        if self.icon and not self.value:
            width = self._icon_size() + round(12 * scale)
        elif self.icon:
            width = text_width + self._icon_size() + round(self._ICON_GAP * scale) + round(24 * scale)
        else:
            padding = 28 if self.align == 'w' or self._base_width is None else 20
            if self._base_width is not None and self.align == 'center' and len(self.value) == 1:
                padding = 8
            width = text_width + round(padding * scale)
        width = max(min_width, width)
        max_width = round(self._max_width * scale) if self._max_width is not None else None
        if max_width is not None:
            width = min(width, max_width)
        height = max(round(self._base_height * scale), self._font.metrics('linespace') + round(8 * scale))
        if self._base_width == self._base_height and self.radius >= self._base_height / 2:
            width = height = max(width, height)
            if self.icon and max_width is not None:
                width = min(width, max_width)
        return width, height

    def _icon_size(self):
        return max(18, min(26, self._font.metrics('linespace')))

    def _resize_text(self):
        width, height = self._requested_size()
        super().configure(width=width, height=height)
        self.draw()

    def _focus_on_click(self, event):
        if self.button_state != 'disabled':
            self.focus_set()

    def _activate(self, event):
        self.invoke()
        return 'break'

    def _hover(self, value):
        self.hovered = value
        self.draw()

    def configure(self, cnf=None, **kwargs):
        if cnf:
            kwargs.update(cnf)
        for source, target in (
            ('text', 'value'), ('command', 'command'), ('variant', 'variant'), ('state', 'button_state'),
            ('icon', 'icon'), ('icon_side', 'icon_side'),
        ):
            if source in kwargs:
                setattr(self, target, kwargs.pop(source))
        if 'width' in kwargs:
            self._base_width = kwargs.pop('width')
        if 'height' in kwargs:
            self._base_height = kwargs.pop('height')
        if self.button_state == 'disabled':
            kwargs.update(takefocus=False, cursor='arrow')
        else:
            kwargs.update(takefocus=True, cursor='hand2')
        result = super().configure(**kwargs)
        self._resize_text()
        return result
    config = configure

    def cget(self, name):
        if name == 'state':
            return self.button_state
        if name == 'text':
            return self.value
        if name == 'icon':
            return self.icon
        if name == 'icon_side':
            return self.icon_side
        return super().cget(name)

    def invoke(self):
        if self.button_state != 'disabled' and self.command:
            return self.command()

    def _draw_icon_content(self, width, height, color):
        scale = self._display_scale
        inset = round(8 * scale)
        size = min(self._icon_size(), width - inset, height - inset)
        if size <= 0:
            return
        padding = min(round(12 * scale), (width - size) / 2)
        gap = round(self._ICON_GAP * scale)
        available = width - 2 * padding - size - gap
        text = self.value
        text_width = self._font.measure(text)
        if text and text_width > available:
            if self._font.measure('…') <= available:
                text = text[:int(len(text) * available / text_width)]
                while text and self._font.measure(text + '…') > available:
                    text = text[:-1]
                text += '…'
            else:
                text = ''
        if not text:
            _paint_button_icon(self, self.icon, (width - size) / 2, (height - size) / 2, size, color)
            return

        text_width = self._font.measure(text)
        content_width = size + gap + text_width
        left = padding if self.align == 'w' else (width - content_width) / 2
        if self.icon_side == 'right':
            icon_left, text_left = left + text_width + gap, left
        else:
            icon_left, text_left = left, left + size + gap
        _paint_button_icon(self, self.icon, icon_left, (height - size) / 2, size, color)
        self.create_text(text_left, height / 2, text=text, anchor='w', fill=color, font=self._font)

    def draw(self, event=None):
        self.delete('all')
        disabled = self.button_state == 'disabled'
        fill = {'primary': COLORS['primary_bg'], 'secondary': COLORS['side'], 'ghost': background(self.master),
                'selected': COLORS.get('selected_bg', COLORS['line']), 'accent': COLORS['tint']}.get(self.variant, COLORS['side'])
        if self.hovered and not disabled:
            fill = COLORS['primary_hover'] if self.variant == 'primary' else COLORS['hover']
        foreground = COLORS['primary_fg'] if self.variant == 'primary' else COLORS['text']
        if self.variant == 'selected':
            foreground = COLORS.get('selected_fg', COLORS['text'])
        if disabled:
            foreground = COLORS['disabled_fg']
            if self.variant == 'primary':
                fill = COLORS['disabled_bg']
        w, h = self.winfo_width(), self.winfo_height()
        if w < 3 or h < 3:
            return
        scale = self._display_scale
        radius = self.radius * scale
        cyberpunk = _is_cyberpunk(self)
        if cyberpunk:
            outline = fill
            if not disabled and (self.variant in ('secondary', 'selected', 'accent') or self.hovered):
                outline = COLORS['card_border'] if self.variant == 'secondary' else COLORS['line']
                if self.variant == 'primary':
                    outline = fill
            _chamfered(self, 1, 1, w - 1, h - 1, round(7 * scale), fill=fill, outline=outline)
        else:
            if self._base_width == self._base_height and self.radius >= self._base_height / 2:
                self.create_oval(1, 1, w-1, h-1, fill=fill, outline=fill)
            else:
                rounded(self, 1, 1, w-1, h-1, radius, fill=fill, outline=fill)
        if self.icon:
            self._draw_icon_content(w, h, foreground)
        else:
            text = self.value
            available = w - round((24 if self.align == 'w' else 8) * scale)
            text_width = self._font.measure(text)
            if text_width > available and len(text) > 1:
                text = text[:max(0, int(len(text) * available / text_width))]
                while text and self._font.measure(text + '…') > available:
                    text = text[:-1]
                text += '…'
            self.create_text(round(16 * scale) if self.align == 'w' else w/2, h/2, text=text,
                             anchor=self.align, fill=foreground, font=self._font)
        if self.focus_get() == self and not disabled:
            focus = COLORS['focus']
            if self.variant == 'primary' and (cyberpunk or self.icon):
                focus = COLORS['primary_fg']
            if cyberpunk:
                _chamfered(self, 3, 3, w - 3, h - 3, round(6 * scale), fill='', outline=focus, width=1)
            else:
                rounded(self, 2, 2, w-2, h-2, radius, fill='', outline=focus, width=1)


def label(parent, text='', size=12, bold=False, color=None, **kwargs):
    return tk.Label(parent, text=text, bg=background(parent), fg=color or COLORS['text'],
                    font=ui_font(parent, size, bold), bd=0, **kwargs)


class ScrollArea(tk.Frame):
    def __init__(self, parent, bg=None, *, max_width=None, scrollbar=False, **kwargs):
        color = bg or background(parent)
        super().__init__(parent, bg=color, **kwargs)
        self.max_width = max_width
        self.canvas = tk.Canvas(self, bg=color, bd=0, highlightthickness=0)
        if scrollbar:
            bar = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview)
            bar.pack(side='right', fill='y')
            self.canvas.configure(yscrollcommand=bar.set)
        self.canvas.pack(side='left', fill='both', expand=True)
        self.body = tk.Frame(self.canvas, bg=color)
        self.window = self.canvas.create_window((0, 0), window=self.body, anchor='nw', width=1)
        self.body.bind('<Configure>', self._update_scroll_region)
        self.canvas.bind('<Configure>', self._resize_body)
        self.canvas.bind('<MouseWheel>', self.wheel)
        self.body.bind('<MouseWheel>', self.wheel)

    def wheel(self, event):
        if self.body.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-event.delta/120), 'units')
        return 'break'

    def _resize_body(self, event):
        width = min(event.width, self.max_width) if self.max_width else event.width
        self.canvas.itemconfigure(self.window, width=width)
        self.canvas.coords(self.window, (event.width - width) // 2, 0)
        self._update_scroll_region()

    def _update_scroll_region(self, event=None):
        self.canvas.configure(scrollregion=(0, 0, self.canvas.winfo_width(), self.body.winfo_reqheight()))

    def bind_wheel(self, widget):
        if isinstance(widget, (tk.Text, ttk.Treeview)):
            return
        if widget not in (self.body, self.canvas):
            widget.bind('<MouseWheel>', self.wheel, add='+')
        for child in widget.winfo_children():
            self.bind_wheel(child)
