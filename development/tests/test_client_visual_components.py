"""Vector button icons retain their layout, commands, and theme colors."""
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from ui_kit import (
    CLIENT_LIGHT_COLORS, COLORS, DARK_COLORS, FlatButton, RoundedFrame, apply_theme,
    display_scale, set_text_size, setup_theme, text_scale, ui_font,
)
from ui_vectors import _symbols, disc_image, icon_image


class ClientVisualComponentTests(unittest.TestCase):
    def create_root(self, theme='light', *, dpi=1.25, layout_scale=None):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.tk.call('tk', 'scaling', dpi)
        if layout_scale is not None:
            root._free_ai_display_scale = layout_scale
        setup_theme(root, 'Vector button test', theme=theme,
                    palette=CLIENT_LIGHT_COLORS if theme == 'light' else None)
        root.geometry('640x360+9000+9000')
        return root

    def test_live_theme_keeps_surface_roles_text_tags_and_vector_icons(self):
        root = self.create_root()
        panel = RoundedFrame(root, bg=COLORS['surface'], border=COLORS['line'])
        panel.pack(fill='x')
        text = tk.Text(panel.body, bg=COLORS['input'], fg=COLORS['text'], height=2)
        text.pack()
        text.insert('1.0', '草稿')
        text.tag_add('note', '1.0', '1.2')
        text.tag_configure('note', foreground=COLORS['muted'])
        canvas = tk.Canvas(panel.body, bg=COLORS['surface'], height=24)
        canvas.pack()
        image = canvas.create_image(12, 12, image=icon_image(canvas, 'file', 18, COLORS['accent']))
        previous = canvas.itemcget(image, 'image')
        picker = ttk.Combobox(panel.body, values=('浅色', '深色'), state='readonly')
        picker.pack()
        picker.current(0)
        popup = root.tk.call('ttk::combobox::PopdownWindow', picker)
        options = f'{popup}.f.l'
        self.assertEqual(root.winfo_rgb(panel.color), root.winfo_rgb(text.cget('bg')))
        root.update()

        apply_theme(root, 'dark')
        root.update()
        self.assertEqual(panel.color, COLORS['surface'])
        self.assertEqual(root.winfo_rgb(panel.body.cget('bg')), root.winfo_rgb(DARK_COLORS['surface']))
        self.assertEqual(root.winfo_rgb(text.cget('bg')), root.winfo_rgb(DARK_COLORS['input']))
        self.assertEqual(text.tag_cget('note', 'foreground'), COLORS['muted'])
        self.assertEqual(root.tk.call(options, 'cget', '-background'), COLORS['input'])
        self.assertEqual(picker.get(), '浅色')
        self.assertEqual(text.get('1.0', 'end-1c'), '草稿')
        self.assertNotEqual(canvas.itemcget(image, 'image'), previous)
        apply_theme(root, 'light', palette=CLIENT_LIGHT_COLORS)
        self.assertEqual(canvas.itemcget(image, 'image'), previous)

    def test_each_icon_draws_inside_an_icon_only_button(self):
        root = self.create_root()
        names = tuple(_symbols())
        button = FlatButton(root, width=34, height=34, font_size=11, icon='plus')
        button.pack()
        root.update()
        for icon in names:
            with self.subTest(icon=icon):
                button.configure(icon=icon)
                root.update()
                self.assertEqual(button.cget('icon'), icon)
                self.assertEqual(button.winfo_reqwidth(), 34)
                self.assertFalse(any(button.type(item) == 'text' for item in button.find_all()))
                left, top, right, bottom = button.bbox('button-icon')
                self.assertTrue(0 < left < right < button.winfo_width())
                self.assertTrue(0 < top < bottom < button.winfo_height())

    def test_truncated_caption_reserves_space_for_icon_at_larger_text_size(self):
        root = self.create_root()
        caption = '一个用户创建的很长的项目文件夹名称'
        button = FlatButton(root, caption, icon='folder', anchor='w', max_width=135)
        button.pack()
        set_text_size(root, 'extra_large')
        root.update()

        for icon_side in ('left', 'right'):
            with self.subTest(icon_side=icon_side):
                button.configure(icon_side=icon_side)
                root.update()
                self.assertEqual(button.winfo_reqwidth(), 135)
                self.assertEqual(button.cget('text'), caption)
                text = next(item for item in button.find_all() if button.type(item) == 'text')
                self.assertTrue(button.itemcget(text, 'text').endswith('…'))
                icon_left, _, icon_right, _ = button.bbox('button-icon')
                text_left, _, text_right, _ = button.bbox(text)
                if icon_side == 'left':
                    self.assertLess(icon_right, text_left)
                else:
                    self.assertLess(text_right, icon_left)

        button.place(width=24, height=34)
        root.update()
        self.assertTrue(button.find_withtag('button-icon'))
        self.assertFalse(any(button.type(item) == 'text' for item in button.find_all()))

    def test_icon_tracks_button_foreground_and_disabled_command_state(self):
        for theme in ('light', 'dark', 'cyberpunk'):
            with self.subTest(theme=theme):
                root = self.create_root(theme)
                button = FlatButton(root, command=lambda: 'sent', icon='arrow_up',
                                    variant='primary', width=40, height=40, radius=20)
                button.pack()
                root.update()
                with patch.object(button, 'focus_get', return_value=button):
                    button.draw()
                if theme == 'cyberpunk':
                    focus = button.find_all()[-1]
                    self.assertEqual(button.itemcget(focus, 'outline'), COLORS['primary_fg'])
                else:
                    disc, = button.find_withtag('button-disc')
                    self.assertEqual(button.type(disc), 'image')
                    focus, = button.find_withtag('button-focus')
                    expected = disc_image(button, button.winfo_width(), button.winfo_height(), 'none',
                                          inset=2.5, stroke=COLORS['primary_fg'])
                    self.assertEqual(button.itemcget(focus, 'image'), str(expected))
                self.assertEqual(button.invoke(), 'sent')
                button.config({'state': 'disabled', 'icon': 'stop'})
                self.assertEqual(button.cget('state'), 'disabled')
                self.assertEqual(button.cget('icon'), 'stop')
                icon, = button.find_withtag('button-icon')
                self.assertEqual(button.type(icon), 'image')
                expected = icon_image(button, 'stop', button._icon_size(), COLORS['disabled_fg'])
                self.assertEqual(button.itemcget(icon, 'image'), str(expected))
                self.assertIsNone(button.invoke())

    def test_vector_selector_arrows_keep_native_pointer_actions(self):
        root = self.create_root(dpi=2.0, layout_scale=1.5)
        picker = ttk.Combobox(root, values=('标准', '较大'))
        spin = ttk.Spinbox(root, from_=1, to=5, style='Studio.TSpinbox')
        moves = []
        scrollbar = ttk.Scrollbar(root, orient='horizontal', command=lambda *args: moves.append(args))
        picker.pack()
        spin.pack()
        scrollbar.pack(fill='x')
        scrollbar.set(.2, .6)
        spin.set('3')
        root.update()

        x, y = picker.winfo_width() - 6, picker.winfo_height() // 2
        element = picker.identify(x, y)
        self.assertTrue(element.startswith('FreeAI.') and element.endswith('.downarrow'))
        picker.event_generate('<Button-1>', x=x, y=y)
        root.update()
        popup = root.tk.call('ttk::combobox::PopdownWindow', picker)
        self.assertTrue(root.tk.getboolean(root.tk.call('winfo', 'ismapped', popup)))
        root.tk.call('ttk::combobox::Unpost', picker)

        x = spin.winfo_width() - 6
        for name, expected in (('uparrow', '4'), ('downarrow', '3')):
            y = next(y for y in range(spin.winfo_height()) if spin.identify(x, y).endswith('.' + name))
            self.assertTrue(spin.identify(x, y).startswith('FreeAI.'))
            spin.event_generate('<Button-1>', x=x, y=y)
            spin.event_generate('<ButtonRelease-1>', x=x, y=y)
            self.assertEqual(spin.get(), expected)
        spin.state(('disabled',))
        spin.event_generate('<Button-1>', x=x, y=y)
        spin.event_generate('<ButtonRelease-1>', x=x, y=y)
        self.assertEqual(spin.get(), '3')

        x, y = scrollbar.winfo_width() - 6, scrollbar.winfo_height() // 2
        element = scrollbar.identify(x, y)
        self.assertTrue(element.startswith('FreeAI.') and element.endswith('.rightarrow'))
        scrollbar.event_generate('<Button-1>', x=x, y=y)
        scrollbar.event_generate('<ButtonRelease-1>', x=x, y=y)
        self.assertEqual(moves, [('scroll', '1', 'units')])

    def test_layout_scale_keeps_pixel_dimensions_and_font_points_independent(self):
        for layout_scale in (None, 1.5):
            with self.subTest(layout_scale=layout_scale):
                root = self.create_root(dpi=2.0, layout_scale=layout_scale)
                scale = layout_scale or 1.0
                frame = RoundedFrame(root, padding=(18, 12), radius=12)
                frame.pack()
                button = FlatButton(frame.body, '设置', width=110, height=44, radius=10,
                                    icon='settings', font_size=11, max_width=124)
                button.pack()
                root.update()

                self.assertEqual(display_scale(button), scale)
                self.assertEqual(text_scale(button), scale)
                self.assertEqual(ui_font(button, 11).cget('size'), 11)
                self.assertEqual(button.winfo_reqwidth(), round(110 * scale))
                self.assertEqual(button.winfo_reqheight(), round(44 * scale))
                self.assertEqual(frame.body.pack_info()['padx'], round(18 * scale))
                self.assertEqual(frame.body.pack_info()['pady'], round(12 * scale))
                self.assertEqual(frame.canvas.coords(frame.canvas.find_all()[0])[0], 1 + 12 * scale)
                self.assertEqual(button.coords(button.find_all()[0])[0], 1 + 10 * scale)

                button.configure(width=116, height=48)
                self.assertEqual(button.winfo_reqwidth(), round(116 * scale))
                self.assertEqual(button.winfo_reqheight(), round(48 * scale))
                set_text_size(root, 'extra_large')
                button.configure(text='一个用户创建的很长的项目文件夹名称')
                root.update()
                self.assertEqual(text_scale(button), 1.34 * scale)
                self.assertEqual(ui_font(button, 11).cget('size'), 15)
                self.assertEqual(button.winfo_reqwidth(), round(124 * scale))
