"""Rasterize local SVG artwork at the display's requested size using Tk."""
from functools import lru_cache
from pathlib import Path
import sys
import tkinter as tk
from xml.etree import ElementTree as ET


_ROOT = Path(__file__).resolve().parent
_ASSETS = _ROOT / 'assets'
_SVG_NS = 'http://www.w3.org/2000/svg'


@lru_cache(maxsize=1)
def _symbols():
    document = ET.parse(_ASSETS / 'interface-icons.svg')
    icons = {}
    for symbol in document.findall(f'.//{{{_SVG_NS}}}symbol'):
        for shape in symbol:
            shape.tag = shape.tag.split('}')[-1]
        icons[symbol.attrib['id']] = ''.join(ET.tostring(shape, encoding='unicode') for shape in symbol)
    return icons


def _svg_images(widget):
    root = widget._root()
    if not hasattr(root, '_free_ai_svg_images'):
        if int(root.tk.call('package', 'present', 'Tk').split('.')[0]) < 9:
            if sys.platform == 'win32':
                # libtksvg.dll from https://pypi.org/project/tksvg/0.7.4/ (win_amd64).
                # SHA-256: 48bc5243110ec462d8a8fc9049f0b90e30e3f29e1cde4b6270958745e54cac4f.
                root.tk.call('load', str(_ROOT / 'third_party' / 'tksvg' / 'libtksvg.dll'), 'tksvg')
            else:
                root.tk.call('package', 'require', 'tksvg')
        root._free_ai_svg_images = {}
    return root, root._free_ai_svg_images


def _svg_photo(widget, key, document, image_format='svg'):
    root, cache = _svg_images(widget)
    if key not in cache:
        cache[key] = tk.PhotoImage(master=root, data=document, format=image_format)
    return cache[key]


def _css_color(widget, color):
    if not color or color == 'none':
        return color
    if color.startswith('#'):
        if len(color) == 7:
            return color
        if len(color) == 13:
            return f'#{color[1:3]}{color[5:7]}{color[9:11]}'
    red, green, blue = (component >> 8 for component in widget.winfo_rgb(color))
    return f'#{red:02x}{green:02x}{blue:02x}'


def icon_image(widget, name, size, color):
    key = (name, size, color)
    root, cache = _svg_images(widget)
    if key not in cache:
        stroke = _css_color(widget, color)
        shapes = _symbols()[name]
        document = (f'<svg xmlns="{_SVG_NS}" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
                    f'stroke="{stroke}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
                    f'{shapes}</svg>')
        cache[key] = tk.PhotoImage(master=root, data=document, format='svg')
    return cache[key]


def disc_image(widget, width, height, fill, *, inset=0, stroke=None):
    key = ('disc', width, height, fill, inset, stroke)
    radius = min(width, height) / 2 - inset
    outline = f' stroke="{_css_color(widget, stroke)}" stroke-width="1"' if stroke else ''
    document = (f'<svg xmlns="{_SVG_NS}" width="{width}" height="{height}">'
                f'<circle cx="{width / 2}" cy="{height / 2}" r="{radius}" fill="{_css_color(widget, fill)}"{outline}/></svg>')
    return _svg_photo(widget, key, document)


def switch_image(widget, width, height, track_color, active, focus_color=None, *, thumb=None):
    center = thumb if thumb is not None else (35 if active else 15)
    key = ('switch', width, height, track_color, center, focus_color)
    focus = (f'<rect x="1" y="1" width="48" height="28" rx="14" fill="none" '
             f'stroke="{_css_color(widget, focus_color)}" stroke-width="1.25"/>' if focus_color else '')
    document = (f'<svg xmlns="{_SVG_NS}" width="{width}" height="{height}" viewBox="0 0 50 30">'
                f'<rect x="3" y="3" width="44" height="24" rx="12" fill="{_css_color(widget, track_color)}"/>'
                f'<circle cx="{center}" cy="15" r="9" fill="#ffffff"/>{focus}</svg>')
    return _svg_photo(widget, key, document)


def brand_image(widget, size):
    return _svg_photo(widget, ('brand', size), _brand_svg(), ('svg', '-scaletowidth', size))


@lru_cache(maxsize=1)
def _brand_svg():
    return (_ASSETS / 'free-ai.svg').read_text(encoding='utf-8')
