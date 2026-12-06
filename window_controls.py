"""Native actions for the main window's in-app caption buttons."""


def resized_bounds(bounds, edge, dx, dy, minimum):
    """Resize from the original drag bounds, anchoring the opposite edge."""
    x, y, width, height = bounds
    min_width, min_height = minimum
    if 'left' in edge:
        width = max(min_width, width - dx)
        x += bounds[2] - width
    elif 'right' in edge:
        width = max(min_width, width + dx)
    if 'top' in edge:
        height = max(min_height, height - dy)
        y += bounds[3] - height
    elif 'bottom' in edge:
        height = max(min_height, height + dy)
    return x, y, width, height


class WindowControls:
    def __init__(self, exit_fullscreen=None):
        self._window = None
        self.maximized = False
        self.fullscreen = False
        self._exit_fullscreen = exit_fullscreen
        self._fullscreen_restore = None
        self._resize_start = None

    def _on_ui(self, action):
        from System import Action
        native = self._window.native
        if native.InvokeRequired:
            native.Invoke(Action(action))
        else:
            action()

    def get_state(self):
        return {"maximized": self.maximized, "fullscreen": self.fullscreen}

    def sync_native_state(self):
        def read():
            from System.Windows.Forms import FormWindowState
            self.maximized = (not self.fullscreen and
                              self._window.native.WindowState == FormWindowState.Maximized)
        self._on_ui(read)
        return self.get_state()

    def minimize(self):
        self._window.minimize()

    def toggle_maximize(self):
        if self.fullscreen:
            self._exit_fullscreen()
            if self.maximized:
                self._window.restore()
                self.maximized = False
        else:
            def toggle():
                from System.Windows.Forms import FormWindowState, Screen
                native = self._window.native
                if native.WindowState == FormWindowState.Maximized:
                    native.WindowState = FormWindowState.Normal
                    self.maximized = False
                else:
                    native.MaximizedBounds = Screen.FromControl(native).WorkingArea
                    native.WindowState = FormWindowState.Maximized
                    self.maximized = True
            self._on_ui(toggle)
        return self.get_state()

    def toggle_fullscreen(self):
        def toggle():
            from System.Drawing import Rectangle
            from System.Windows.Forms import FormWindowState, Screen
            native = self._window.native
            if not self.fullscreen:
                was_maximized = native.WindowState == FormWindowState.Maximized
                bounds = native.RestoreBounds if was_maximized else native.Bounds
                self._fullscreen_restore = (bounds, was_maximized, native.MaximizedBounds)
                screen_bounds = Screen.FromControl(native).Bounds
                # Keep fullscreen separate from WinForms maximize and its working-area bounds.
                native.WindowState = FormWindowState.Normal
                native.MaximizedBounds = Rectangle.Empty
                native.Bounds = screen_bounds
                self.fullscreen = True
                self.maximized = False
            else:
                bounds, was_maximized, maximized_bounds = self._fullscreen_restore
                native.WindowState = FormWindowState.Normal
                native.MaximizedBounds = maximized_bounds
                native.Bounds = bounds
                self.fullscreen = False
                self.maximized = was_maximized
                if was_maximized:
                    native.MaximizedBounds = Screen.FromControl(native).WorkingArea
                    native.WindowState = FormWindowState.Maximized
            self._resize_start = None
        self._on_ui(toggle)
        return self.get_state()

    def close(self):
        self._window.destroy()

    def begin_resize(self, edge):
        edges = {'left', 'right', 'top', 'bottom', 'top-left', 'top-right',
                 'bottom-left', 'bottom-right'}
        if edge not in edges or self.maximized or self.fullscreen:
            return False
        def begin():
            native = self._window.native
            bounds = native.Bounds
            self._resize_start = (edge, (bounds.X, bounds.Y, bounds.Width, bounds.Height),
                                  (native.MinimumSize.Width, native.MinimumSize.Height))
        self._on_ui(begin)
        return True

    def resize(self, dx, dy):
        import math
        if not all(isinstance(value, (int, float)) and math.isfinite(value) for value in (dx, dy)):
            return
        def apply():
            if not self._resize_start or self.maximized or self.fullscreen:
                return
            from System.Drawing import Rectangle
            edge, bounds, minimum = self._resize_start
            self._window.native.Bounds = Rectangle(*resized_bounds(bounds, edge, round(dx), round(dy), minimum))
        self._on_ui(apply)

    def end_resize(self):
        self._on_ui(lambda: setattr(self, '_resize_start', None))
