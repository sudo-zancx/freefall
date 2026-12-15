"""The part of the screen worth sending: the front app's window.

A whole display scaled to fit a model's frame leaves a button a few pixels
high (a 24 pt control on a 1920 pt display is 8 px in a 640 px clip), and
clicks miss. The front window at its own size keeps controls readable in the
same number of pixels. Frames carry the window's rectangle as their geometry,
so a point in the frame maps to the right place on screen with no other change.
"""
from __future__ import annotations

import sys

from ..types import DisplayGeometry

MIN_W, MIN_H = 160, 120  # smaller than this is a palette or a tooltip, not a place to work


def clamp(rect: tuple[float, float, float, float], display: DisplayGeometry) -> tuple[float, float, float, float] | None:
    """The part of `rect` (global points) on `display`, or None if too little is."""
    x, y, w, h = rect
    x0, y0 = max(x, display.x), max(y, display.y)
    x1, y1 = min(x + w, display.x + display.width_pt), min(y + h, display.y + display.height_pt)
    if x1 - x0 < MIN_W or y1 - y0 < MIN_H:
        return None
    return x0, y0, x1 - x0, y1 - y0


def front_window(display: DisplayGeometry) -> tuple[str, tuple[float, float, float, float]] | None:
    """(app name, rectangle in global points) of the front app's top window on
    `display`, or None: no such window, another system, or the lookup failed."""
    if sys.platform != "darwin":
        return None
    try:
        import Quartz
        from AppKit import NSWorkspace

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return None
        pid = app.processIdentifier()
        windows = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID
        )
        for w in windows or []:  # front to back
            if w.get("kCGWindowOwnerPID") != pid or w.get("kCGWindowLayer") != 0:
                continue
            b = w["kCGWindowBounds"]
            rect = clamp((float(b["X"]), float(b["Y"]), float(b["Width"]), float(b["Height"])), display)
            if rect:
                return str(app.localizedName() or ""), rect
    except Exception:
        return None
    return None
