import unittest
from unittest.mock import Mock
from window_controls import WindowControls, resized_bounds


class WindowControlsTests(unittest.TestCase):
    def setUp(self):
        self.exit_fullscreen = Mock()
        self.controls = WindowControls(exit_fullscreen=self.exit_fullscreen)
        self.controls._window = Mock()

    def test_minimize_preserves_tray_event(self):
        self.controls.minimize()
        self.controls._window.minimize.assert_called_once_with()

    def test_close_preserves_shutdown(self):
        self.controls.close()
        self.controls._window.destroy.assert_called_once_with()

    def test_fullscreen_caption_restore_exits_fullscreen(self):
        self.controls.fullscreen = True
        self.controls.toggle_maximize()
        self.exit_fullscreen.assert_called_once_with()
        self.controls._window.maximize.assert_not_called()

    def test_invalid_and_expanded_resize_does_not_touch_window(self):
        self.controls._on_ui = Mock()
        self.assertFalse(self.controls.begin_resize('unknown'))
        self.controls.maximized = True
        self.assertFalse(self.controls.begin_resize('left'))
        self.controls.maximized = False
        self.controls.fullscreen = True
        self.assertFalse(self.controls.begin_resize('right'))
        self.controls._on_ui.assert_not_called()

    def test_edges_anchor_opposite_side_and_obey_minimum(self):
        bounds = (100, 200, 1000, 720)
        self.assertEqual(resized_bounds(bounds, 'bottom-right', 100, 80, (850, 600)), (100, 200, 1100, 800))
        self.assertEqual(resized_bounds(bounds, 'top-left', 300, 300, (850, 600)), (250, 320, 850, 600))
        self.assertEqual(resized_bounds(bounds, 'left', -100, 0, (850, 600)), (0, 200, 1100, 720))
        self.assertEqual(resized_bounds(bounds, 'top-right', 50, -50, (850, 600)), (100, 150, 1050, 770))

    def test_invalid_resize_delta_does_not_reach_native_thread(self):
        self.controls._on_ui = Mock()
        self.controls.resize(float('nan'), 10)
        self.controls.resize(10, float('inf'))
        self.controls._on_ui.assert_not_called()


if __name__ == '__main__':
    unittest.main()
