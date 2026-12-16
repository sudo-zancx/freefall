"""What the user has in front of them: the screens, the windows that can be
seen on each, and where their mouse is. People say "this", "that window", "on
my screen" and mean what they look at, which is often not the front app."""
from __future__ import annotations

import sys

GRID = 12  # points per side that stand for a window when asking how much of it shows


def windows_seen(windows: list[dict], own: set[int] = frozenset()) -> list[dict]:
    """The windows with the share of each that nothing in front covers, front to back."""
    out, above = [], []
    for w in windows:
        if w["pid"] in own:
            continue
        x, y, width, height = w["rect"]
        free = 0
        for i in range(GRID):
            for j in range(GRID):
                px, py = x + (i + 0.5) * width / GRID, y + (j + 0.5) * height / GRID
                free += not any(a <= px < a + c and b <= py < b + d for a, b, c, d in above)
        above.append(w["rect"])
        out.append({**w, "seen": free / GRID ** 2})
    return out


def describe(displays, windows: list[dict], mouse: tuple[float, float], under: str = "") -> str:
    """The desk in a few lines, for the model."""
    def inside(p, r):
        return r[0] <= p[0] < r[0] + r[2] and r[1] <= p[1] < r[1] + r[3]

    def name(w):
        return w["app"] + (f' "{w["title"][:70]}"' if w["title"] and w["title"] != w["app"] else "")

    lines, names = [], {}
    for i, d in enumerate(displays):
        rect = (d.x, d.y, d.width_pt, d.height_pt)
        names[i] = "the screen" if len(displays) == 1 else "the main screen" if d.is_main else "the second screen" if len(displays) == 2 else f"screen {i + 1}"
        here = []
        for w in windows:
            x, y, width, height = w["rect"]
            if not inside((x + width / 2, y + height / 2), rect) or w["seen"] < 0.08:
                continue
            here.append(name(w) + ("" if w["seen"] > 0.85 else " (partly covered)" if w["seen"] > 0.4 else " (mostly covered)"))
        lines.append(f"On {names[i]}, front to back: {'; '.join(here[:7]) or 'no windows'}.")
    at = next((names[i] for i, d in enumerate(displays) if inside(mouse, (d.x, d.y, d.width_pt, d.height_pt))), "")
    over = next((w for w in windows if inside(mouse, w["rect"])), None)
    if at:
        lines.append(f"The user's mouse is on {at}, over {name(over) if over else 'the desktop'}{', at ' + under if under else ''}.")
    return "\n".join(lines)


def desk(own: set[int] = frozenset()) -> str:
    """The desk as it is now; "" where it cannot be read."""
    if sys.platform != "darwin":
        return ""
    try:
        import os

        import Quartz as Q

        from .displays import cursor_position, list_displays

        raw = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements, Q.kCGNullWindowID)
        windows = []
        for w in raw or []:
            b = w["kCGWindowBounds"]
            if w.get("kCGWindowLayer") != 0 or float(w.get("kCGWindowAlpha", 1)) <= 0.05 or b["Width"] < 120 or b["Height"] < 80:
                continue
            windows.append({"pid": int(w["kCGWindowOwnerPID"]), "app": str(w.get("kCGWindowOwnerName") or ""), "title": str(w.get("kCGWindowName") or ""),
                            "rect": (float(b["X"]), float(b["Y"]), float(b["Width"]), float(b["Height"]))})
        mouse = cursor_position()
        from ..act.executor import mac_volume

        loud = mac_volume()
        return describe(list_displays(), windows_seen(windows, {os.getpid(), *own}), mouse, _under(mouse)) + (f"\nMac volume: {loud} percent." if loud is not None else "")
    except Exception:
        return ""


def _under(point: tuple[float, float]) -> str:
    """The control or text under the mouse, by name."""
    try:
        import ApplicationServices as AS

        everything = AS.AXUIElementCreateSystemWide()
        AS.AXUIElementSetMessagingTimeout(everything, 0.15)
        err, el = AS.AXUIElementCopyElementAtPosition(everything, point[0], point[1], None)
        for _ in range(3):  # a label often sits on the control around the text
            if err or el is None:
                return ""
            for key in ("AXTitle", "AXDescription", "AXValue"):
                got = AS.AXUIElementCopyAttributeValue(el, key, None)[1]
                if isinstance(got, str) and got.strip():
                    role = str(AS.AXUIElementCopyAttributeValue(el, "AXRoleDescription", None)[1] or "")
                    return f'{role} "{" ".join(got.split())[:80]}"'.strip()
            err, el = AS.AXUIElementCopyAttributeValue(el, "AXParent", None)
    except Exception:
        pass
    return ""
