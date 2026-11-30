"""Popover placement tests that run without a Tk window."""

import unittest
from ctypes import cast, sizeof
from unittest.mock import Mock, patch

from ui_popover import Popover, _absolute_geometry, _monitor_work_area, _popover_bounds


class PopoverGeometryTests(unittest.TestCase):
    def test_bounds_on_left_and_right_monitors(self):
        cases = (
            ((-1600, -150, 1100, 780), (-1920, -200, 0, 840), (-1588, -138, -512, 618)),
            ((2100, 120, 1500, 1100), (1920, 0, 3840, 1040), (2112, 132, 3588, 1028)),
            ((1850, 120, 1100, 780), (1920, 0, 3840, 1040), (1932, 132, 2938, 888)),
        )
        for owner, monitor, expected in cases:
            with self.subTest(owner=owner, monitor=monitor):
                self.assertEqual(_popover_bounds(owner, monitor, 12), expected)

    def test_bounds_preserve_a_tiny_visible_area(self):
        work_area = (0, 0, 1920, 1040)
        self.assertEqual(_popover_bounds((1919, 1038, 1100, 780), work_area, 12), (1919, 1038, 1920, 1040))
        self.assertIsNone(_popover_bounds((1920, 0, 1100, 780), work_area, 12))

    def test_absolute_geometry_uses_signed_offsets_from_left_and_top(self):
        self.assertEqual(_absolute_geometry(480, 360, -1588, -138), '480x360+-1588+-138')
        self.assertEqual(_absolute_geometry(480, 360, 2112, 132), '480x360+2112+132')

    def test_fit_keeps_popover_inside_negative_monitor_bounds(self):
        panel = Mock()
        panel._fade_on_fit = False
        panel._bounds = (-1588, -138, -512, 618, 480)
        panel.scroll.winfo_height.return_value = 700
        panel._chrome_height.return_value = 70
        panel.body.winfo_reqheight.return_value = 310
        panel._anchor.winfo_rootx.return_value = -560
        panel._anchor.winfo_rooty.return_value = 220
        panel._anchor.winfo_height.return_value = 30
        panel.px.return_value = 8
        Popover._fit(panel)
        panel.geometry.assert_called_with('480x380+-992+238')

    def test_non_windows_uses_tk_virtual_root_bounds(self):
        owner = Mock()
        owner.winfo_vrootx.return_value = -1000
        owner.winfo_vrooty.return_value = -200
        owner.winfo_vrootwidth.return_value = 2800
        owner.winfo_vrootheight.return_value = 1280
        with patch('ui_popover.sys.platform', 'linux'):
            self.assertEqual(_monitor_work_area(owner), (-1000, -200, 1800, 1080))

    def test_windows_uses_owner_monitor_work_area(self):
        owner = Mock()
        owner.winfo_id.return_value = 123
        user32 = Mock()
        user32.MonitorFromWindow.return_value = 456

        def fill_monitor_info(monitor, result):
            self.assertEqual(monitor, 456)
            info = cast(result, user32.GetMonitorInfoW.argtypes[1]).contents
            self.assertEqual(info.size, sizeof(info))
            info.work.left, info.work.top = -1920, -200
            info.work.right, info.work.bottom = 0, 840
            return True

        user32.GetMonitorInfoW.side_effect = fill_monitor_info
        with (patch('ui_popover.sys.platform', 'win32'),
              patch('ctypes.WinDLL', return_value=user32, create=True)):
            self.assertEqual(_monitor_work_area(owner), (-1920, -200, 0, 840))
        user32.MonitorFromWindow.assert_called_once_with(123, 2)
