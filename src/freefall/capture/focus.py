"""The part of the screen worth sending: the front app's window.

A whole display scaled to fit a model's frame leaves a button a few pixels
high (a 24 pt control on a 1920 pt display is 8 px in a 640 px clip), and
clicks miss. The front window at its own size keeps controls readable in the
same number of pixels. Frames carry the window's rectangle as their geometry,
so a point in the frame maps to the right place on screen with no other change.
"""
from __future__ import annotations

import os
import sys
import threading
import time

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


def on_display(rect: tuple[float, float, float, float], displays) -> tuple | None:
    """(clamped rect, display) for the display holding the middle of `rect`, or None."""
    x, y, w, h = rect
    cx, cy = x + w / 2, y + h / 2
    for d in displays:
        if d.x <= cx < d.x + d.width_pt and d.y <= cy < d.y + d.height_pt:
            clamped = clamp(rect, d)
            return (clamped, d) if clamped else None
    return None


def active_pid() -> int | None:
    """The app that has the keyboard, asked anew; None when macOS does not say."""
    try:
        import ApplicationServices as AS

        everything = AS.AXUIElementCreateSystemWide()
        AS.AXUIElementSetMessagingTimeout(everything, 0.15)
        err, app = AS.AXUIElementCopyAttributeValue(everything, "AXFocusedApplication", None)
        return int(AS.AXUIElementGetPid(app, None)[1]) if err == 0 and app is not None else None
    except Exception:
        return None


OWN: set[int] = {os.getpid()}  # Freefall's own processes: the panel is one
COMPOSING = threading.Event()  # the user is typing to Freefall in its own box


def keyboard_to(pid: int) -> bool:
    """Give the keyboard to the app whose window is worked in, when the app that
    has it shows no window at all. Closing an app's last window leaves it so,
    and keys would go to it unseen. Spotlight and the like keep the keyboard.
    False when another app with a window of its own has it: keys would go there."""
    try:
        import AppKit
        import ApplicationServices as AS
        import Quartz

        now = active_pid()
        if not now or now == pid:
            return True
        if now in OWN:
            # Freefall's own panel has the keyboard: what it types would land in Freefall.
            # While the user types to it there, that is theirs; otherwise it goes back.
            if COMPOSING.is_set():
                return False
            AS.AXUIElementSetAttributeValue(AS.AXUIElementCreateApplication(pid), "AXFrontmost", True)
            end = time.monotonic() + 0.5
            while active_pid() in OWN and time.monotonic() < end:
                time.sleep(0.01)
            return active_pid() not in OWN
        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(now)
        if app is None or app.activationPolicy() != 0:
            return True
        for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID) or []:
            if int(w["kCGWindowOwnerPID"]) == now and float(w.get("kCGWindowAlpha", 1.0)) > 0.05:
                return False
        AS.AXUIElementSetAttributeValue(AS.AXUIElementCreateApplication(pid), "AXFrontmost", True)
        end = time.monotonic() + 0.5
        while active_pid() != pid and time.monotonic() < end:
            time.sleep(0.01)
    except Exception:
        pass
    return True


def front_window(display: DisplayGeometry) -> tuple | None:
    """(app name, rectangle in global points, its display, the app's pid) of
    the front window, or None: no such window, another system, or the lookup
    failed. The window may be on another display than `display`: the task
    follows the front app, not the screen it started on.

    Front means the top window of the app that has the keyboard. The window
    server's order alone is wrong with two screens: an app that only sits on
    the other one can come first. Without an answer, that order has to do. A
    process with no run loop gets a stale answer from NSWorkspace."""
    if sys.platform != "darwin":
        return None
    try:
        import os

        import Quartz

        from .displays import list_displays

        displays = list_displays() or [display]
        windows = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID
        )
        active = active_pid()
        order = sorted(windows or [], key=lambda w: w.get("kCGWindowOwnerPID") != active)  # stable: front to back
        for w in order:
            # 8 is where macOS puts a dialog its app waits for (a welcome, "What's new"): the app
            # shows nothing else until it is answered, so that is what is in front.
            dialog = w.get("kCGWindowLayer") == 8 and w.get("kCGWindowOwnerPID") == active
            if not dialog and w.get("kCGWindowLayer") != 0 or w.get("kCGWindowOwnerPID") == os.getpid():
                continue
            if float(w.get("kCGWindowAlpha", 1.0)) <= 0.05:
                continue
            b = w["kCGWindowBounds"]
            found = on_display((float(b["X"]), float(b["Y"]), float(b["Width"]), float(b["Height"])), displays)
            if found:
                return str(w.get("kCGWindowOwnerName") or ""), found[0], found[1], int(w.get("kCGWindowOwnerPID") or 0)
    except Exception:
        return None
    return None


# Processes that show macOS permission, password and security prompts.
PROMPT_OWNERS = {"UserNotificationCenter", "SecurityAgent", "CoreServicesUIAgent", "universalAccessAuthWarn",
                 "LocalAuthenticationRemoteService", "coreautha", "coreauthd", "authorizationhost", "AuthenticationServicesAgent"}


def system_prompt() -> str | None:
    """The process whose permission, password or security prompt is on screen,
    or None. Those questions are for the person at the Mac: while one is up
    the agent sends no input, since a click or a key could answer it."""
    if sys.platform != "darwin":
        return None
    try:
        import Quartz

        for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []:
            b = w.get("kCGWindowBounds") or {}
            if (w.get("kCGWindowOwnerName") in PROMPT_OWNERS and float(w.get("kCGWindowAlpha", 1.0)) > 0.05
                    and float(b.get("Width", 0)) > 100 and float(b.get("Height", 0)) > 60):
                return str(w.get("kCGWindowOwnerName"))
    except Exception:
        return None
    return None
