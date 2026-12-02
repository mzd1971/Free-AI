"""Small, dependency-free desktop components shared by the two Free AI apps."""
import sys
import tkinter as tk
from contextlib import contextmanager
from tkinter import font as tkfont, ttk
from weakref import WeakSet

from ui_motion import animate
from ui_preferences import DEFAULT_TEXT_SIZE, TEXT_SCALE
from ui_vectors import disc_image, icon_image


@contextmanager
def editable_text(text):
    """Temporarily enable edits without resetting the state of a nested batch."""
    readonly = text.cget('state') == tk.DISABLED
    if readonly:
        text.configure(state=tk.NORMAL)
    try:
        yield text
    finally:
        if readonly:
            text.configure(state=tk.DISABLED)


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
    'bg': '#0d1117', 'side': '#161b22', 'surface': '#21262d', 'input': '#282c31',
    'text': '#e6edf3', 'muted': '#a1aab5', 'line': '#383f48',
    'accent': '#58a6ff', 'link': '#9dc1fb', 'tint': '#192b42', 'success': '#85d39a',
    'hover': '#30363d', 'primary_bg': '#2f65bd', 'primary_fg': '#ffffff',
    'primary_hover': '#2855a1', 'disabled_bg': '#2b3037', 'disabled_fg': '#8d96a0',
    'focus': '#58a6ff', 'selection_bg': '#264e80', 'selection_fg': '#f6fafe',
    'card_border': '#30363d', 'selected_bg': '#273242', 'selected_fg': '#dce8f8',
    'selected_hover': '#2e3d51', 'brand': '#f0f6fc', 'secondary': '#b1bac5',
    'prompt_bg': '#173e76', 'inline_code_bg': '#282c31',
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
CLIENT_SKINS = {'跟随系统': 'system', '白蓝（默认）': 'light', '经典深色': 'dark', '边缘行者 · 霓虹': 'cyberpunk'}
_PALETTES = {'light': LIGHT_COLORS, 'dark': DARK_COLORS, 'cyberpunk': CYBER_COLORS}


def _theme_colors(theme, palette=None):
    values = dict(_PALETTES[theme])
    if palette:
        values.update(palette)
    for role, fallback in (('selected_bg', 'line'), ('selected_fg', 'text'), ('brand', 'text'), ('secondary', 'muted'),
                           ('link', 'accent'), ('prompt_bg', 'tint'), ('inline_code_bg', 'side')):
        values.setdefault(role, values[fallback])
    values.setdefault('danger', '#a13243' if theme == 'light' else '#ff8c9b')
    # Tk retains #rrrrggggbbbb in cget(), while Windows displays the upper byte of each channel.
    # Keep roles distinct even when two surfaces share the same visible RGB in the current skin.
    return {role: f'#{rgb[1:3]}{index:02x}{rgb[3:5] * 2}{rgb[5:7] * 2}'
            for index, (role, rgb) in enumerate(sorted(values.items()), 1)}


COLORS = _theme_colors('light')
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


def _icon_scale(widget):
    return max(display_scale(widget), float(widget.tk.call('tk', 'scaling')) / (96 / 72))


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


def _install_control_arrows(style, root):
    scale = _icon_scale(root)
    replacements = {}
    registered = set(style.element_names())
    foreground, disabled = COLORS['muted'], COLORS['disabled_fg']
    for source, symbol, size, width, height in (
        ('Combobox.downarrow', 'chevron_down', 18, 30, 22),
        ('Spinbox.uparrow', 'chevron_up', 12, 20, 12),
        ('Spinbox.downarrow', 'chevron_down', 12, 20, 12),
        ('Scrollbar.uparrow', 'chevron_up', 12, 16, 16),
        ('Scrollbar.downarrow', 'chevron_down', 12, 16, 16),
        ('Scrollbar.leftarrow', 'chevron_left', 12, 16, 16),
        ('Scrollbar.rightarrow', 'chevron_right', 12, 16, 16),
    ):
        size, width, height = (max(1, round(value * scale)) for value in (size, width, height))
        name = f'FreeAI.{foreground[1:]}.{disabled[1:]}.{size}x{width}x{height}.{source}'
        if name not in registered:
            style.element_create(name, 'image', icon_image(root, symbol, size, foreground),
                ('disabled', icon_image(root, symbol, size, disabled)), width=width, height=height, sticky='')
        replacements[source] = name

    def replace_icons(layout):
        elements = []
        for name, setting in layout:
            setting = dict(setting)
            if 'children' in setting:
                setting['children'] = replace_icons(setting['children'])
            # Native spinbox and scrollbar bindings identify arrows by their suffix.
            original = '.'.join(name.split('.')[-2:])
            elements.append((replacements.get(original, name), setting))
        return elements

    for name in ('TCombobox', 'TSpinbox', 'Vertical.TScrollbar', 'Horizontal.TScrollbar'):
        style.layout(name, replace_icons(style.layout(name)))


def setup_theme(root, title, size=(1320, 880), theme='light', *,
                text_size=DEFAULT_TEXT_SIZE, min_size=(940, 640), palette=None):
    if theme not in _PALETTES:
        raise ValueError('Unknown application theme')
    root.title(title)
    width = min(size[0], root.winfo_screenwidth() - 70)
    height = min(size[1], root.winfo_screenheight() - 95)
    root.geometry(f'{width}x{height}+32+28')
    root.minsize(min(min_size[0], width), min(min_size[1], height))
    _set_theme_palette(root, theme, _theme_colors(theme, palette))
    set_text_size(root, text_size)
    try:
        from paths import ROOT
        icon = str(ROOT / 'assets' / 'free-ai.ico')
        root.iconbitmap(icon)
        if sys.platform == 'win32':
            # Independent dialogs otherwise inherit Tk's window-class icon.
            root.iconbitmap(default=icon)
    except (OSError, tk.TclError):
        pass
    if sys.platform == 'win32':
        root.after_idle(lambda: _set_windows_titlebar_theme(root))


def _set_theme_palette(root, theme, colors):
    COLORS.clear()
    COLORS.update(colors)
    root._free_ai_theme = theme
    root._free_ai_colors = colors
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
    if style.theme_use() != 'clam':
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
                    foreground=COLORS['text'], borderwidth=0, padding=6,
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
                    troughcolor=COLORS['bg'])
    style.map('Vertical.TScrollbar', background=[('active', COLORS['hover'])])
    if hasattr(root, '_free_ai_display_scale'):
        style.layout('Vertical.TScrollbar', [('Vertical.Scrollbar.trough', {
            'sticky': 'ns', 'children': [('Vertical.Scrollbar.thumb', {'expand': '1', 'sticky': 'nswe'})],
        })])
        style.configure('Vertical.TScrollbar', width=round(6 * display_scale(root)), arrowsize=0,
                        borderwidth=0, background=COLORS['line'], troughcolor=COLORS['bg'])
    _install_control_arrows(style, root)
    style.configure('Horizontal.TProgressbar', background=COLORS['accent'], troughcolor=COLORS['side'],
                    borderwidth=0, lightcolor=COLORS['accent'], darkcolor=COLORS['accent'])


_COLOR_OPTIONS = frozenset((
    'background', 'foreground', 'activebackground', 'activeforeground', 'disabledbackground',
    'disabledforeground', 'highlightbackground', 'highlightcolor', 'selectbackground',
    'selectforeground', 'insertbackground', 'readonlybackground', 'selectcolor', 'fill',
    'outline', 'activefill', 'activeoutline', 'disabledfill', 'disabledoutline', 'lmargincolor', 'rmargincolor',
))


def _color_changes(options, replacements):
    changes = {}
    for name in options.keys() & _COLOR_OPTIONS:
        color = str(options[name][-1])
        updated = replacements.get(color, color)
        if updated != color:
            changes[name] = updated
    return changes


def _recolor_canvas(canvas, replacements, icons):
    for item in canvas.find_all():
        options = canvas.itemconfigure(item)
        changes = _color_changes(options, replacements)
        if 'image' in options and (key := icons.get(str(options['image'][-1]))) is not None:
            name, size, color = key
            if color in replacements and replacements[color] != color:
                changes['image'] = icon_image(canvas, name, size, replacements[color])
        if changes:
            canvas.itemconfigure(item, **changes)


def _recolor_dropdown(picker):
    # Tk owns the dropdown listbox and does not expose it through winfo_children().
    listbox = f'{picker._w}.popdown.f.l'
    if picker.tk.getboolean(picker.tk.call('winfo', 'exists', listbox)):
        picker.tk.call(listbox, 'configure', '-background', COLORS['input'], '-foreground', COLORS['text'],
                       '-selectbackground', COLORS['selection_bg'], '-selectforeground', COLORS['selection_fg'])


def apply_theme(root, theme, *, palette=None):
    """Switch palette in place so the window, text and controls keep their identity."""
    if theme not in _PALETTES:
        raise ValueError('Unknown application theme')
    previous = root._free_ai_colors
    colors = _theme_colors(theme, palette)
    if theme == root._free_ai_theme and previous == colors:
        return
    replacements = {color: colors[role] for role, color in previous.items() if role in colors}
    icons = {str(image): key for key, image in getattr(root, '_free_ai_svg_images', {}).items() if len(key) == 3}
    _set_theme_palette(root, theme, colors)
    stack = list(root.winfo_children())
    repaint = []
    while stack:
        widget = stack.pop()
        stack.extend(widget.winfo_children())
        changes = _color_changes(tk.Misc.configure(widget), replacements)
        if changes:
            tk.Misc.configure(widget, **changes)
        refresh = getattr(widget, 'refresh_theme', None)
        if refresh is not None:
            repaint.append(refresh)
        if isinstance(widget, tk.Canvas) and refresh is None:
            _recolor_canvas(widget, replacements, icons)
        elif isinstance(widget, tk.Text):
            for tag in widget.tag_names():
                changes = _color_changes(widget.tag_configure(tag), replacements)
                if changes:
                    widget.tag_configure(tag, **changes)
        elif isinstance(widget, ttk.Combobox):
            _recolor_dropdown(widget)
    for refresh in repaint:
        refresh(replacements)
    if sys.platform == 'win32':
        _set_windows_titlebar_theme(root)
    root.event_generate('<<FreeAIThemeChanged>>')


def _set_windows_titlebar_theme(root):
    import ctypes
    from ctypes import wintypes

    DWMWA_USE_IMMERSIVE_DARK_MODE = 20
    DWMWA_BORDER_COLOR = 34
    DWMWA_CAPTION_COLOR = 35
    DWMWA_TEXT_COLOR = 36

    try:
        get_parent = ctypes.windll.user32.GetParent
        get_parent.argtypes = (wintypes.HWND,)
        get_parent.restype = wintypes.HWND
        set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
        set_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
        set_attribute.restype = ctypes.c_long
        window = root.winfo_id()
        frame = get_parent(window) or window
        if not frame:
            return
        dark = wintypes.BOOL(root._free_ai_theme != 'light')
        set_attribute(frame, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(dark), ctypes.sizeof(dark))
        if not getattr(root, '_free_ai_match_caption', False):
            return
        colors = root._free_ai_colors
        for attribute, role in ((DWMWA_CAPTION_COLOR, 'side'), (DWMWA_TEXT_COLOR, 'text'),
                                (DWMWA_BORDER_COLOR, 'card_border')):
            red, green, blue = root.winfo_rgb(colors[role])
            color = wintypes.DWORD((red >> 8) | ((green >> 8) << 8) | ((blue >> 8) << 16))
            result = set_attribute(frame, attribute, ctypes.byref(color), ctypes.sizeof(color))
            if result != 0 and attribute == DWMWA_CAPTION_COLOR:
                # Windows without these color attributes keeps its native dark/light caption.
                break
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

    def refresh_theme(self, replacements):
        self.color = replacements.get(self.color, self.color)
        self.border = replacements.get(self.border, self.border)
        self.draw()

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


def _paint_button_icon(canvas, icon, left, top, size, color):
    image = icon_image(canvas, icon, round(size), color)
    canvas.create_image(round(left), round(top), image=image, anchor='nw', tags='button-icon')


class Icon(tk.Canvas):
    """A noninteractive vector icon that follows layout density."""

    def __init__(self, parent, icon, *, size=18, color=None, bg=None):
        self.icon, self.color, self.size = icon, color or COLORS['accent'], size
        self._icon_scale = _icon_scale(parent)
        pixels = round(size * self._icon_scale)
        super().__init__(parent, width=pixels, height=pixels, bg=bg or background(parent),
                         bd=0, highlightthickness=0, takefocus=False)
        self.bind('<Configure>', self.draw)

    def refresh_theme(self, replacements):
        self.color = replacements.get(self.color, self.color)
        self.draw()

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

    def refresh_theme(self, _replacements):
        self.draw()

    def __init__(self, parent, text='', command=None, variant='secondary', width=None, height=40,
                 radius=12, font_size=12, anchor='center', state='normal', *, max_width=None,
                 icon=None, icon_side='left', press_outline=False, **kwargs):
        self.value, self.command, self.variant = text, command, variant
        self.button_state, self.radius, self.font_size, self.align = state, radius, font_size, anchor
        self.icon, self.icon_side = icon, icon_side
        self.hovered = False
        self._press_outline = press_outline
        self._pointer_outline = None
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
        self.bind('<FocusOut>', self._reset_pointer_outline)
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
        return max(18, min(round(26 * self._display_scale), self._font.metrics('linespace')))

    def _resize_text(self):
        width, height = self._requested_size()
        super().configure(width=width, height=height)
        self.draw()

    def _focus_on_click(self, event):
        if self.button_state != 'disabled':
            if self._press_outline:
                self._pointer_outline = True
            self.focus_set()
            if self._press_outline:
                self.draw()

    def _reset_pointer_outline(self, event):
        self._pointer_outline = None
        self.draw()

    def _activate(self, event):
        if self._pointer_outline is not None:
            # Keyboard activation returns to the keyboard focus indicator.
            self._pointer_outline = False if event.num == 1 else None
            self.draw()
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
                'link': background(self.master), 'selected': COLORS.get('selected_bg', COLORS['line']),
                'accent': COLORS['tint']}.get(self.variant, COLORS['side'])
        if self.hovered and not disabled:
            if self.variant == 'primary':
                fill = COLORS['primary_hover']
            elif self.variant == 'selected':
                fill = COLORS.get('selected_hover', COLORS['hover'])
            else:
                fill = COLORS['hover']
        foreground = COLORS['primary_fg'] if self.variant == 'primary' else COLORS['text']
        if self.variant == 'selected':
            foreground = COLORS.get('selected_fg', COLORS['text'])
        elif self.variant == 'link':
            foreground = COLORS['link']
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
        circular = not cyberpunk and self._base_width == self._base_height and self.radius >= self._base_height / 2
        if cyberpunk:
            outline = fill
            if not disabled and (self.variant in ('secondary', 'selected', 'accent') or self.hovered):
                outline = COLORS['card_border'] if self.variant == 'secondary' else COLORS['line']
                if self.variant == 'primary':
                    outline = fill
            _chamfered(self, 1, 1, w - 1, h - 1, round(7 * scale), fill=fill, outline=outline)
        elif circular:
            self.create_image(0, 0, image=disc_image(self, w, h, fill, inset=1),
                              anchor='nw', tags='button-disc')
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
        outlined = self.focus_get() == self if self._pointer_outline is None else self._pointer_outline
        if outlined and not disabled:
            focus = COLORS['focus']
            if self.variant == 'primary' and (cyberpunk or self.icon):
                focus = COLORS['primary_fg']
            if cyberpunk:
                _chamfered(self, 3, 3, w - 3, h - 3, round(6 * scale), fill='', outline=focus, width=1)
            elif circular and min(w, h) > 5:
                self.create_image(0, 0, image=disc_image(self, w, h, 'none', inset=2.5, stroke=focus),
                                  anchor='nw', tags='button-focus')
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
        self._body_x = self._body_offset_x = self._body_offset_y = 0
        self._body_width = 1
        self._position = self._scroll_region = None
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
        self.canvas.bind('<Map>', self._remap_body, add='+')
        self.canvas.bind('<MouseWheel>', self.wheel)
        self.body.bind('<MouseWheel>', self.wheel)

    def wheel(self, event):
        if self.body.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-event.delta/120), 'units')
        return 'break'

    def _resize_body(self, event):
        width = min(event.width, self.max_width) if self.max_width else event.width
        if width != self._body_width:
            self._body_width = width
            self.canvas.itemconfigure(self.window, width=width)
        self._body_x = (event.width - width) // 2
        self._position_body()

    def _remap_body(self, _event):
        # Tk may unmap the embedded window while this canvas is hidden.
        self._position = self._scroll_region = None
        self._position_body()

    def _position_body(self):
        position = (self._body_x + self._body_offset_x, self._body_offset_y)
        if position != self._position:
            self._position = position
            self.canvas.coords(self.window, *position)
        self._update_scroll_region()

    def settle(self, *, dx=0, dy=8):
        scale = display_scale(self)

        def draw(progress):
            self._body_offset_x = round(dx * scale * (1 - progress))
            self._body_offset_y = round(dy * scale * (1 - progress))
            self._position_body()

        animate(self.canvas, draw)

    def _update_scroll_region(self, event=None):
        height = self.body.winfo_reqheight() + max(0, self._body_offset_y)
        region = (0, 0, self.canvas.winfo_width(), height)
        if region != self._scroll_region:
            self._scroll_region = region
            self.canvas.configure(scrollregion=region)

    def bind_wheel(self, widget):
        if isinstance(widget, (tk.Text, ttk.Treeview)):
            return
        if widget not in (self.body, self.canvas):
            widget.bind('<MouseWheel>', self.wheel, add='+')
        for child in widget.winfo_children():
            self.bind_wheel(child)
