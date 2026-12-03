"""Screen geometry and DPI awareness for absolute pointer positioning."""

from __future__ import annotations

import sys

_dpi_aware = False


def make_dpi_aware() -> None:
    """Without this, Windows display scaling (125 %, 150 %) stops the cursor short of the screen edges."""
    global _dpi_aware
    if _dpi_aware or sys.platform != "win32":
        return
    _dpi_aware = True
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def screen_bounds(target: str = "primary") -> tuple[int, int, int, int]:
    """(left, top, width, height) in the coordinate space used by the mouse."""
    if sys.platform == "win32":
        import ctypes

        metric = ctypes.windll.user32.GetSystemMetrics
        if target == "virtual":  # all monitors
            return (metric(76), metric(77), metric(78), metric(79))
        return (0, 0, metric(0), metric(1))
    try:
        import tkinter

        root = tkinter.Tk()
        root.withdraw()
        try:
            return (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
        finally:
            root.destroy()
    except Exception:
        return (0, 0, 1920, 1080)
