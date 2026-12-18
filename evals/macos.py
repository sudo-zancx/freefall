"""Read-only views of apps, windows and their text, through AppKit and the Accessibility API (pyobjc).

No app is scripted: apps are found and quit through NSWorkspace / NSRunningApplication
(terminate, never force), and windows and text are read through AXUIElement. The only
action used is AXPress on a window's own close button. No input events are posted.
Everything fails soft: on any error the reads return empty results.
"""
from __future__ import annotations

import time

BUNDLE_IDS = {
    "Calculator": "com.apple.calculator",
    "TextEdit": "com.apple.TextEdit",
    "Preview": "com.apple.Preview",
    "Safari": "com.apple.Safari",
    "Finder": "com.apple.finder",
    "System Settings": "com.apple.systempreferences",
}
MAX_DEPTH = 12
MAX_NODES = 4000


def _fresh() -> None:
    """Let AppKit take in what changed: NSWorkspace's app list and front app only update while
    the process's run loop runs, and a long eval run never runs it (it reported the app that
    was in front when the run began)."""
    try:
        from Foundation import NSDate, NSRunLoop

        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.05))
    except Exception:
        pass


def _apps(name: str) -> list:
    try:
        from AppKit import NSWorkspace
    except Exception:
        return []
    _fresh()
    bid = BUNDLE_IDS.get(name)
    out = []
    for app in NSWorkspace.sharedWorkspace().runningApplications():
        try:
            if (bid and app.bundleIdentifier() == bid) or app.localizedName() == name:
                if not app.isTerminated():
                    out.append(app)
        except Exception:
            continue
    return out


def running(name: str) -> bool:
    return bool(_apps(name))


def frontmost() -> str:
    try:
        from AppKit import NSWorkspace

        _fresh()
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return str(app.localizedName()) if app is not None else ""
    except Exception:
        return ""


def quit_app(name: str, wait_s: float = 5.0) -> bool:
    """Ask the app to quit (NSRunningApplication.terminate, never forceTerminate). True if it is gone."""
    apps = _apps(name)
    for app in apps:
        try:
            app.terminate()
        except Exception:
            pass
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline and running(name):
        time.sleep(0.1)
    return not running(name)


# ------------------------------------------------------------------ AX reads

def _AS():
    import ApplicationServices as AS

    return AS


def _attr(AS, elem, name):
    try:
        err, val = AS.AXUIElementCopyAttributeValue(elem, name, None)
    except Exception:
        return None
    return val if err == 0 else None


def _str(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, (str, int, float)):
        return str(v)
    try:  # NSURL
        s = v.absoluteString()
        return str(s) if s else None
    except Exception:
        return None


def windows(name: str) -> list:
    """AX window elements of every running instance of the app."""
    try:
        AS = _AS()
    except Exception:
        return []
    out = []
    for app in _apps(name):
        try:
            ax = AS.AXUIElementCreateApplication(app.processIdentifier())
        except Exception:
            continue
        wins = _attr(AS, ax, "AXWindows") or []
        out.extend(list(wins))
    return out


def window_title(win) -> str:
    try:
        return _str(_attr(_AS(), win, "AXTitle")) or ""
    except Exception:
        return ""


def window_titles(name: str) -> list[str]:
    return [window_title(w) for w in windows(name)]


def _walk(win, attrs: tuple[str, ...]) -> list[str]:
    AS = _AS()
    out: list[str] = []
    stack = [(win, 0)]
    seen = 0
    while stack and seen < MAX_NODES:
        elem, depth = stack.pop()
        seen += 1
        for a in attrs:
            s = _str(_attr(AS, elem, a))
            if s:
                out.append(s)
        if depth < MAX_DEPTH:
            kids = _attr(AS, elem, "AXChildren") or []
            stack.extend((k, depth + 1) for k in reversed(list(kids)))
    return out


def window_text(name: str) -> str:
    """Titles and values of every element in the app's windows, one per line."""
    try:
        return "\n".join(s for w in windows(name) for s in _walk(w, ("AXTitle", "AXValue", "AXDescription")))
    except Exception:
        return ""


def window_urls(win) -> list[str]:
    """AXURL of web areas in a window (Safari's page URL) plus the address field's value."""
    try:
        return _walk(win, ("AXURL",))
    except Exception:
        return []


def safari_urls() -> list[str]:
    return [u for w in windows("Safari") for u in window_urls(w)]


def close_window(win) -> bool:
    """AXPress the window's own close button. False when there is none or it did not close."""
    try:
        AS = _AS()
        button = _attr(AS, win, "AXCloseButton")
        if button is None:
            return False
        return AS.AXUIElementPerformAction(button, "AXPress") == 0
    except Exception:
        return False


class Mac:
    """What checkers read from the screen; tests replace it with a stub."""

    running = staticmethod(running)
    frontmost = staticmethod(frontmost)
    window_titles = staticmethod(window_titles)
    window_text = staticmethod(window_text)
    safari_urls = staticmethod(safari_urls)
