"""An accessibility element table read on this machine, for the command line.

The Freefall app client sends such tables over the wire (`elements.py`). A
local run has no client, so this reads the front app's accessibility tree
itself and hands the brain the same `ElementTable`: each control's role, name
and exact rectangle in the frame. The model then writes `press #7` and the
click lands on the control's centre, whatever the model's eye for pixels.

Needs the Accessibility permission. Every failure returns None and the turn
goes on from pixels alone.
"""
from __future__ import annotations

import asyncio
import time

from ..commands import element_name
from ..elements import ACTIONABLE, FIELDS, MAX_ELEMENTS, ElementTable
from ..types import Frame

MAX_NODES = 1500  # tree nodes visited per read
ONE_LINE = {"AXTextField", "AXSearchField", "AXComboBox"}
WINDOW_BUTTONS = {"AXCloseButton", "AXMinimizeButton", "AXZoomButton", "AXFullScreenButton"}
PRESSABLE = {"AXButton", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXMenuButton", "AXPopUpButton", "AXLink",
             "AXDisclosureTriangle", "AXTab"}
MAX_TEXTS = 40  # plain texts listed after the controls
TEXT_ATTRS = (("title", "AXTitle"), ("label", "AXDescription"), ("placeholder", "AXPlaceholderValue"),
              ("id", "AXIdentifier"), ("value", "AXValue"))


def _attr(AS, elem, name):
    try:
        err, val = AS.AXUIElementCopyAttributeValue(elem, name, None)
    except Exception:
        return None
    return val if err == 0 else None


def _rect(AS, elem) -> tuple[float, float, float, float] | None:
    pos, size = _attr(AS, elem, "AXPosition"), _attr(AS, elem, "AXSize")
    if pos is None or size is None:
        return None
    try:
        ok1, p = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
        ok2, s = AS.AXValueGetValue(size, AS.kAXValueCGSizeType, None)
    except Exception:
        return None
    return (float(p.x), float(p.y), float(s.width), float(s.height)) if ok1 and ok2 else None


def to_frame(rect, view, width: int, height: int) -> tuple[int, int, int, int] | None:
    """A global rectangle in the frame's pixels, or None when its centre is outside the view."""
    x, y, w, h = rect
    vx, vy, vw, vh = view
    if w <= 0 or h <= 0 or not (vx <= x + w / 2 < vx + vw and vy <= y + h / 2 < vy + vh):
        return None
    kx, ky = width / vw, height / vh
    return round((x - vx) * kx), round((y - vy) * ky), max(1, round(w * kx)), max(1, round(h * ky))


ROWS = {"AXRow", "AXCell"}
SCROLLED = {"AXRow", "AXButton", "AXLink", "AXCheckBox", "AXPopUpButton"}  # listed even when scrolled out of view


def _first_text(AS, elem, limit: int = 12) -> str | None:
    """A row's name is the first text in it."""
    queue = list(_attr(AS, elem, "AXChildren") or [])
    while queue and limit > 0:
        e, limit = queue.pop(0), limit - 1
        if _attr(AS, e, "AXRole") in ("AXStaticText", "AXTextField"):
            v = _attr(AS, e, "AXValue")
            if isinstance(v, str) and v.strip():
                return " ".join("".join(c for c in v if c.isprintable()).split())[:80]
        queue.extend(_attr(AS, e, "AXChildren") or [])
    return None


def read_table(frame: Frame, pid: int, budget_s: float = 0.25) -> ElementTable | None:
    """The actionable elements of app `pid` that lie inside `frame`'s view."""
    d = frame.display
    if d is None:
        return None
    try:
        import ApplicationServices as AS
    except Exception:
        return None
    view = (d.x, d.y, d.width_pt, d.height_pt)
    try:
        app = AS.AXUIElementCreateApplication(pid)
        AS.AXUIElementSetMessagingTimeout(app, 0.15)  # a busy app must not stall the turn (default is 6 s a call)
        root = _attr(AS, app, "AXFocusedWindow") or app
        queue, seen, out, texts, refs = [root], 0, {}, [], {}
        deadline = time.monotonic() + budget_s
        while queue and seen < MAX_NODES and len(out) < MAX_ELEMENTS and time.monotonic() < deadline:
            elem = queue.pop(0)
            seen += 1
            role = _attr(AS, elem, "AXRole")
            if role == "AXStaticText" and len(texts) < MAX_TEXTS:
                value = _attr(AS, elem, "AXValue")
                if isinstance(value, (str, int, float)) and str(value).strip():
                    rect = _rect(AS, elem)
                    box = to_frame(rect, view, frame.width, frame.height) if rect else None
                    if box:
                        # Some apps pad shown numbers with invisible direction marks.
                        shown = " ".join("".join(c for c in str(value) if c.isprintable()).split())[:200]
                        texts.append({"role": role, "x": box[0], "y": box[1], "w": box[2], "h": box[3], "value": shown})
            if isinstance(role, str) and role in ACTIONABLE:
                rect = _rect(AS, elem)
                box = to_frame(rect, view, frame.width, frame.height) if rect else None
                off = box is None and rect is not None and role in SCROLLED and rect[2] > 0 and rect[3] > 0
                if off:
                    box = (0, 0, 1, 1)
                if box and not (role == "AXButton" and _attr(AS, elem, "AXSubrole") in WINDOW_BUTTONS):
                    el = {"role": role, "x": box[0], "y": box[1], "w": box[2], "h": box[3]}
                    if off:
                        el["off"] = True
                    for key, attr in TEXT_ATTRS:
                        v = _attr(AS, elem, attr)
                        if isinstance(v, (str, int, float)) and str(v).strip():
                            el[key] = " ".join(str(v).split())[:200]
                    if not any(k in el for k in ("title", "label", "placeholder")):
                        if role in ROWS:
                            text = _first_text(AS, elem)
                            if text:
                                el["title"] = text
                        elif _attr(AS, elem, "AXSubrole") == "AXSearchField":
                            el["title"] = "Search"
                    if _attr(AS, elem, "AXEnabled") is False:
                        el["enabled"] = False
                    out[len(out) + 1] = el
                    refs[len(out)] = elem
            children = _attr(AS, elem, "AXChildren")
            if children:
                queue.extend(list(children))
    except Exception:
        return None
    gone = [n for n, el in out.items() if el.get("off") and not element_name(el)]
    if gone:
        kept = [n for n in out if n not in set(gone)]
        refs = {i: refs[n] for i, n in enumerate(kept, 1)}
        out = {i: out[n] for i, n in enumerate(kept, 1)}

    def inside(a: dict, b: dict) -> bool:
        cx, cy = a["x"] + a["w"] / 2, a["y"] + a["h"] / 2
        return b["x"] <= cx <= b["x"] + b["w"] and b["y"] <= cy <= b["y"] + b["h"]

    # A row, the cell in it and the text in that are one thing to a person.
    rows = [el for el in out.values() if el["role"] == "AXRow" and el.get("title")]
    for n in [n for n, el in out.items() if el["role"] == "AXCell" and any(r["title"] == el.get("title") and inside(el, r) for r in rows)]:
        del out[n]
    if rows:
        kept = list(out)
        refs = {i: refs[n] for i, n in enumerate(kept, 1)}
        out = {i: out[n] for i, n in enumerate(kept, 1)}
        texts = [t for t in texts if not any(r["title"] == t["value"] and inside(t, r) for r in rows)]
    for t in texts:  # after the controls, so their numbers stay put when a text comes or goes
        if len(out) < MAX_ELEMENTS:
            out[len(out) + 1] = t
    if not out:
        return None
    table = ElementTable(f"local-{frame.seq}", frame.seq, frame.width, frame.height, out, truncated=bool(queue))
    table.late = True
    title = _attr(AS, root, "AXTitle")
    table.title = "".join(c for c in title if c.isprintable())[:80] if isinstance(title, str) else ""
    table.refs = refs  # the live elements behind the numbers, for `LocalElements.act`
    return table


def _live_text(AS, elem) -> tuple:
    return tuple(_attr(AS, elem, a) for a in ("AXRole", "AXTitle", "AXDescription"))


def _sidebar_cell(AS, row):
    """The cell that takes AXOpen when `row` belongs to a sidebar like the
    Finder's, whose rows accept a selection and then go nowhere. Only for
    sidebars: in a file list, AXOpen would open the file."""
    outline = _attr(AS, row, "AXParent")
    if str(_attr(AS, outline, "AXDescription") or "").casefold() != "sidebar":
        return None
    for cell in list(_attr(AS, row, "AXChildren") or [])[:1]:
        err, names = AS.AXUIElementCopyActionNames(cell, None)
        if err == 0 and "AXOpen" in (names or []):
            return cell
    return None


class LocalElements:
    """What the brain expects of an element store (`wait_for`, `for_frame`),
    answered by reading the front app here. A table belongs to one frame: its
    rectangles are in that frame's pixels, and it is read when the turn starts."""

    def __init__(self, ring, reader=read_table):
        self.ring = ring
        self.reader = reader
        self._table: ElementTable | None = None
        self._pid: int | None = None  # the app this reply works in

    def _frame(self, seq: int, width: int, height: int) -> Frame | None:
        for f in reversed(self.ring.latest(64)):
            if f.seq == seq and (f.width, f.height) == (width, height):
                return f
        return None

    async def wait_for(self, seq: int, width: int, height: int, timeout: float = 0.4) -> ElementTable | None:
        frame = self._frame(seq, width, height)
        pid = frame.meta.get("focus_pid") if frame is not None else None
        self._table, self._pid = None, pid
        if frame is None or not pid:
            return None  # whole-screen frame: no one app to read
        try:
            self._table = await asyncio.wait_for(asyncio.to_thread(self.reader, frame, pid), timeout)
        except Exception:
            self._table = None
        return self._table

    def for_frame(self, width: int, height: int) -> ElementTable | None:
        t = self._table
        return t if t is not None and t.fits(width, height) else None

    def act(self, n: int, verb: str) -> str | None:
        """Press or focus element `n` itself, without the mouse. None on
        success, "unsupported" when the control has no such action (click it
        instead), or the reason it must not be acted on."""
        elem = getattr(self._table, "refs", {}).get(n)
        el = self._table.get(n) if self._table is not None else None
        if elem is None or el is None:
            return "unsupported"
        try:
            import ApplicationServices as AS

            role, title, label = _live_text(AS, elem)
            if role is None:
                return "stale_target: the control is gone"
            for now, then in ((title, el.get("title")), (label, el.get("label"))):
                if then and isinstance(now, str) and " ".join(now.split())[:200] != then:
                    return "stale_target: the control changed"
            if el.get("off"):
                AS.AXUIElementPerformAction(elem, "AXScrollToVisible")
            if verb != "el_press" or el["role"] in FIELDS:
                err = AS.AXUIElementSetAttributeValue(elem, "AXFocused", True)
                old = _attr(AS, elem, "AXValue")
                if err == 0 and verb == "el_type" and el["role"] in ONE_LINE and isinstance(old, str) and old:
                    # Typing replaces a one-line field, so a repeated step does no harm.
                    all_of_it = AS.AXValueCreate(AS.kAXValueCFRangeType, (0, len(old.encode("utf-16-le")) // 2))
                    AS.AXUIElementSetAttributeValue(elem, "AXSelectedTextRange", all_of_it)
            elif el["role"] == "AXRow" and (cell := _sidebar_cell(AS, elem)) is not None:
                err = AS.AXUIElementPerformAction(cell, "AXOpen")
            elif el["role"] == "AXRow":
                err = AS.AXUIElementSetAttributeValue(elem, "AXSelected", True)
                time.sleep(0.03)
                if not _attr(AS, elem, "AXSelected"):
                    return "unsupported"  # some lists (Finder's sidebar) take it and do nothing
            elif el["role"] in PRESSABLE:
                err = AS.AXUIElementPerformAction(elem, "AXPress")
            else:
                return "unsupported"
        except Exception:
            return "unsupported"
        return None if err == 0 else "unsupported"

    def _latest(self) -> Frame | None:
        frames = self.ring.latest(1)
        return frames[-1] if frames else None

    async def app_in_front(self, name: str, timeout: float = 4.0) -> str | None:
        """Wait until the app (or the Finder, for a folder) that `open` named
        is in front and captured. None on success, else what went wrong."""
        want = "finder" if name.startswith(("~", "/")) else name.strip().casefold().removesuffix(".app")
        deadline = time.monotonic() + timeout
        seen = ""
        while time.monotonic() < deadline:
            f = self._latest()
            seen = str((f.meta.get("focus") if f else "") or "")
            got = seen.casefold()
            if got and (want in got or got in want):
                self._pid = f.meta.get("focus_pid")
                return None
            await asyncio.sleep(0.02)
        return f"opened, but the front window is {seen or 'unknown'}"

    async def resolve(self, name: str, verb: str, timeout: float = 1.5):
        """(id, element, frame) for a control named in the reply before it was
        on screen, or the reason it cannot be used. Only in the app this reply
        works in: the same name in another app is another control."""
        deadline = time.monotonic() + timeout
        near: list[str] = []
        while True:
            f = self._latest()
            if f is not None and f.meta.get("focus_pid") and f.meta.get("focus_pid") == self._pid:
                table = await asyncio.to_thread(self.reader, f, self._pid)
                if table is not None:
                    self._table = table
                    hits = table.find(name, verb)
                    if len(hits) == 1:
                        el = table.get(hits[0])
                        return "the control is disabled" if el.get("enabled") is False else (hits[0], el, f)
                    if hits:
                        return f"{len(hits)} controls have that name"
                    if not near:  # the window is there; give it a moment to finish, no more
                        deadline = min(deadline, time.monotonic() + 0.4)
                    near = [element_name(e) for e in table.elements.values() if element_name(e)][:12]
            if time.monotonic() >= deadline:
                return "no such control in the front window" + (f"; it has: {', '.join(near)}" if near else "")
            await asyncio.sleep(0.04)

    def menu(self, path: str) -> str | None:
        """Press a menu bar command of the app this reply works in: "File > New".
        Nothing opens on screen. None on success, else what is there instead."""
        try:
            import ApplicationServices as AS
        except Exception:
            return "menus need Accessibility"
        app = AS.AXUIElementCreateApplication(self._pid)
        AS.AXUIElementSetMessagingTimeout(app, 0.5)
        node = _attr(AS, app, "AXMenuBar")
        for part in (p.strip() for p in path.split(" > ")):
            kids = list(_attr(AS, node, "AXChildren") or []) if node is not None else []
            if len(kids) == 1 and _attr(AS, kids[0], "AXRole") == "AXMenu":
                kids = list(_attr(AS, kids[0], "AXChildren") or [])
            names = [str(_attr(AS, k, "AXTitle") or "") for k in kids]
            plain = [n.rstrip("….").strip().casefold() for n in names]
            want = part.rstrip("….").strip().casefold()
            if want not in plain:
                return f"no menu item {part}; there is: {', '.join(n for n in names if n)[:300]}"
            node = kids[plain.index(want)]
        if _attr(AS, node, "AXEnabled") is False:
            return "that menu item is disabled now"
        return None if AS.AXUIElementPerformAction(node, "AXPress") == 0 else "the menu item did not respond"

    async def typed(self, n: int, text: str, timeout: float = 0.5) -> None:
        """Wait until field `n` shows the typed text: key events are handled
        after a press that follows them if nobody waits."""
        elem = getattr(self._table, "refs", {}).get(n)
        if elem is None:
            return
        try:
            import ApplicationServices as AS
        except Exception:
            return
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = await asyncio.to_thread(_attr, AS, elem, "AXValue")
            if not isinstance(value, str) or text.strip() in value:
                return
            await asyncio.sleep(0.01)
