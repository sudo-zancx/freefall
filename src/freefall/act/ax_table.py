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
import os
import re
import time

from ..commands import element_name
from ..elements import ACTIONABLE, FIELDS, MAX_ELEMENTS, ElementTable
from ..types import Frame

MAX_NODES = 1500  # tree nodes visited per read
ONE_LINE = {"AXTextField", "AXSearchField", "AXComboBox"}
WINDOW_BUTTONS = {"AXCloseButton", "AXMinimizeButton", "AXZoomButton", "AXFullScreenButton"}
PRESSABLE = {"AXButton", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXMenuButton", "AXPopUpButton", "AXLink",
             "AXDisclosureTriangle", "AXTab"}
MAX_TEXTS = 80  # plain texts listed after the controls
# What an app says without it being a control: labels, headings, and the rows of things it draws
# itself, such as a forecast or a chart. Groups count when nothing is inside them.
SAYS = {"AXStaticText", "AXHeading", "AXGenericElement", "AXGroup"}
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


def _web_area(AS, root, limit: int = 400):
    """The web page shown in a window, or None."""
    queue = [root]
    while queue and limit > 0:
        e, limit = queue.pop(0), limit - 1
        if _attr(AS, e, "AXRole") == "AXWebArea":
            return e
        queue.extend(list(_attr(AS, e, "AXChildren") or []))
    return None


def _page_text(AS, web) -> str:
    """Everything the page says, also what is scrolled out of view. One call
    (about 5 ms for 27,000 characters in Safari); "" where it is not offered."""
    err, whole = AS.AXUIElementCopyParameterizedAttributeValue(web, "AXTextMarkerRangeForUIElement", web, None)
    if err != 0 or whole is None:
        return ""
    err, text = AS.AXUIElementCopyParameterizedAttributeValue(web, "AXStringForTextMarkerRange", whole, None)
    if err != 0 or not isinstance(text, str):
        return ""
    lines = (" ".join("".join(c if c.isprintable() else " " for c in line).replace("\ufffc", " ").split())
             for line in text.splitlines())
    return "\n".join(line for line in lines if line)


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
        web = _web_area(AS, root)
        doc, controls, page_refs = [], {}, {}
        if web is not None:
            from .webpage import document, read

            lines, controls, page_refs = read(AS, web, pid, lambda r: to_frame(r, view, frame.width, frame.height))
            doc = document(lines, controls)
        page = "\n".join(doc)
        queue, seen, out, texts, refs = [(root, False)], 0, {}, [], {}
        long_lists = []
        deadline = time.monotonic() + budget_s
        while queue and seen < MAX_NODES and len(out) < MAX_ELEMENTS and time.monotonic() < deadline:
            elem, sheet = queue.pop(0)
            seen += 1
            role = _attr(AS, elem, "AXRole")
            sheet = sheet or role == "AXSheet" or _attr(AS, elem, "AXSubrole") in ("AXDialog", "AXSystemDialog")
            if role == "AXWebArea" and page:
                continue  # read as a document
            if role in ("AXOutline", "AXTable", "AXList") and len(long_lists) < 3:
                err, n = AS.AXUIElementGetAttributeValueCount(elem, "AXRows" if role != "AXList" else "AXChildren", None)
                if err == 0 and n > 12:  # more than shows at once: say how many
                    long_lists.append((str(_attr(AS, elem, "AXDescription") or _attr(AS, elem, "AXTitle") or "list")[:40], int(n)))
            if role in SAYS and not page and len(texts) < MAX_TEXTS:
                value = _attr(AS, elem, "AXValue") if role == "AXStaticText" else None
                if not (isinstance(value, (str, int, float)) and str(value).strip()) and not (role == "AXGroup" and _attr(AS, elem, "AXChildren")):
                    value = _attr(AS, elem, "AXDescription")
                if isinstance(value, (str, int, float)) and str(value).strip():
                    rect = _rect(AS, elem)
                    box = to_frame(rect, view, frame.width, frame.height) if rect else None
                    # Some apps pad shown numbers with invisible direction marks.
                    shown = " ".join("".join(c if c.isprintable() else " " for c in str(value)).split())[:200]
                    if box:
                        texts.append({"role": "AXStaticText", "x": box[0], "y": box[1], "w": box[2], "h": box[3], "value": shown})
                    elif rect and rect[2] > 0 and rect[3] > 0 and len(shown) > 3:  # further up or down: still there to read
                        texts.append({"role": "AXStaticText", "x": 0, "y": 0, "w": 1, "h": 1, "value": shown, "off": out_of_view(rect, view), "at": scaled(rect, view, frame.width, frame.height)})
            if isinstance(role, str) and role in ACTIONABLE:
                rect = _rect(AS, elem)
                box = to_frame(rect, view, frame.width, frame.height) if rect else None
                off = box is None and rect is not None and role in SCROLLED and rect[2] > 0 and rect[3] > 0
                if off:
                    box = (0, 0, 1, 1)
                if box and not (role == "AXButton" and _attr(AS, elem, "AXSubrole") in WINDOW_BUTTONS):
                    el = {"role": role, "x": box[0], "y": box[1], "w": box[2], "h": box[3]}
                    if off:
                        el["off"], el["at"] = out_of_view(rect, view), scaled(rect, view, frame.width, frame.height)
                    for key, attr in TEXT_ATTRS:
                        v = _attr(AS, elem, attr)
                        if isinstance(v, (str, int, float)) and str(v).strip():
                            if role == "AXTextArea" and key == "value":
                                # A text keeps its lines, and its end shows: that is where more gets added.
                                whole = "\n".join(" ".join(x.split()) for x in str(v).strip().splitlines())
                                el[key] = whole if len(whole) <= 200 else whole[:90] + " ... " + whole[-100:]
                                continue
                            el[key] = " ".join(str(v).split())[:200]
                    if role == "AXRow":
                        home = _attr(AS, elem, "AXParent")
                        el["in_table"] = home is not None and _attr(AS, home, "AXRole") in ("AXTable", "AXList")
                    if not any(k in el for k in ("title", "label", "placeholder")):
                        if role in ROWS:
                            text = _first_text(AS, elem)
                            if text:
                                el["title"] = text
                        elif role == "AXTextField" and _attr(AS, elem, "AXSubrole") == "AXSearchField":
                            el["title"] = "Search"
                    if role == "AXTextField" and _attr(AS, elem, "AXSubrole") == "AXSearchField":
                        el["role"] = "AXSearchField"  # some are named after the app ("Apple Maps"): say what it is for
                    if _attr(AS, elem, "AXEnabled") is False:
                        el["enabled"] = False
                    if sheet:
                        el["sheet"] = True  # in the dialog in front: where a press of a shared name goes
                    out[len(out) + 1] = el
                    refs[len(out)] = elem
            children = _attr(AS, elem, "AXChildren")
            if children and role == "AXImage" and _attr(AS, elem, "AXSubrole") == "AXMapArea":
                # A map lists every town on it, also those far outside the window: only a few that show.
                shown = []
                for c in list(children)[:60]:
                    r = _rect(AS, c)
                    if len(shown) < 12 and r and to_frame(r, view, frame.width, frame.height):
                        shown.append(c)
                children = shown
            if children:
                queue.extend((c, sheet) for c in children)
    except Exception:
        return None
    places: set[tuple] = set()
    for n, el in list(out.items()):  # some apps hand out the same control by two ways
        key = (el.get("role"), element_name(el), el.get("at") or (el["x"], el["y"], el["w"], el["h"]))
        if key in places and not el.get("page") and element_name(el):
            del out[n]
            refs.pop(n, None)
        places.add(key)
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
    named = " | ".join(str(el.get(k) or "") for el in out.values() for k in ("title", "label", "value")).casefold()
    for t in [t for t in texts if not t.get("off")] + [t for t in texts if t.get("off")]:
        # After the controls, so their numbers stay put when a text comes or goes.
        if len(out) < MAX_ELEMENTS + MAX_TEXTS and not (t.get("off") and t["value"].casefold() in named):
            out[len(out) + 1] = t
    out.update(controls)
    refs.update(page_refs)
    if not out:
        return None
    table = ElementTable(f"local-{frame.seq}", frame.seq, frame.width, frame.height, out, truncated=bool(queue))
    table.name_by_label()
    table.late = True
    table.page, table.doc = page, doc
    title = _attr(AS, root, "AXTitle")
    table.title = "".join(c for c in title if c.isprintable())[:80] if isinstance(title, str) else ""
    table.document, table.edited = document_state(AS, root)
    if any(el.get("role") in FIELDS for el in out.values()):
        # Where typing goes now and what is there already, also for a field just out of view.
        has = _attr(AS, app, "AXFocusedUIElement")
        if has is not None and _attr(AS, has, "AXRole") in ONE_LINE and _attr(AS, has, "AXSubrole") != "AXSecureTextField":
            name, value = (_attr(AS, has, a) for a in ("AXTitle", "AXValue"))
            name = name or _attr(AS, has, "AXDescription") or _attr(AS, has, "AXPlaceholderValue") or ""
            table.keyboard = (str(name)[:60], value[:80] if isinstance(value, str) else "")
    table.lists = long_lists
    table.refs = refs  # the live elements behind the numbers, for `LocalElements.act`
    return table


def document_state(AS, window) -> tuple[str, bool | None]:
    """The file a window shows, as a path, and whether it has changes not saved yet.
    Apps say the second on the window or on its close button (the dot in it)."""
    from urllib.parse import unquote, urlparse

    try:
        url = _attr(AS, window, "AXDocument")
        url = str(url) if url is not None else ""
        path = unquote(urlparse(url).path) if url.startswith("file:") else url if url.startswith("/") else ""
        edited = _attr(AS, window, "AXEdited")
        if not isinstance(edited, bool):
            close = _attr(AS, window, "AXCloseButton")
            edited = _attr(AS, close, "AXEdited") if close is not None else None
        return path, bool(edited) if isinstance(edited, (bool, int)) else None
    except Exception:
        return "", None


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


def matching(lines: list[str], words: str, most: int = 8, wide: int = 240) -> list[str]:
    """The lines that have the phrase, else those with all of its words, else with most of them;
    each cut to what stands around it."""
    want = " ".join(words.casefold().split())
    parts = want.split()

    def worth(line: str) -> float:
        low = line.casefold()
        return 2.0 if want in low else sum(p in low for p in parts) / max(1, len(parts))

    scored = [(worth(x), i) for i, x in enumerate(lines)]
    best = max((w for w, _ in scored), default=0)
    if best < 0.5:
        return []
    out = []
    for i in [i for w, i in scored if w == best][:most]:
        line, low = lines[i], lines[i].casefold()
        at = max(0, low.find(want if want in low else next(p for p in parts if p in low)) - wide // 3)
        cut = ("..." if at else "") + line[at:at + wide] + ("..." if at + wide < len(line) else "")
        out.append(cut if cut not in out else "")
    return [x for x in out if x]


def scaled(r, view, width: int, height: int) -> tuple[int, int, int, int]:
    """Where `r` would be in the frame if the frame went on: which row it is in, also out of view."""
    fx, fy = width / max(1.0, view[2]), height / max(1.0, view[3])
    return round((r[0] - view[0]) * fx), round((r[1] - view[1]) * fy), round(r[2] * fx), round(r[3] * fy)


def out_of_view(r, view) -> str:
    """Which way something that does not show lies: what to scroll towards."""
    if r[1] + r[3] / 2 < view[1]:
        return "above"
    return "below" if r[1] + r[3] / 2 > view[1] + view[3] else "to the side"


def how_far(r, window) -> float | None:
    """How far down content without a scroll bar is, from where it lies in its window."""
    hidden = r[3] - (window[1] + window[3] - max(window[1], r[1])) if r[1] > window[1] else r[3] - window[3]
    gone = window[1] - r[1]
    return min(1.0, max(0.0, gone / hidden)) if hidden > 1 else None


def overflows(r, window) -> bool:
    """Content taller than the window it is in scrolls, whether or not the app calls it a scroll area."""
    return window is not None and r[2] > 150 and r[3] > window[3] + 40


def seen_part(r, window) -> float:
    """How much of `r` shows in the window, in square points."""
    if window is None:
        return r[2] * r[3]
    wide = min(r[0] + r[2], window[0] + window[2]) - max(r[0], window[0])
    high = min(r[1] + r[3], window[1] + window[3]) - max(r[1], window[1])
    return max(0.0, wide) * max(0.0, high)


def main_pane(panes, window, near=None):
    """Which of the (element, rect) panes `scroll down` means: the one the hand is over,
    unless that is only a list at the side; then the one that shows most."""
    if not panes or window is None:
        return None
    over = [p for p in panes if near and p[1][0] <= near[0] <= p[1][0] + p[1][2] and p[1][1] <= near[1] <= p[1][1] + p[1][3]]
    wide = [p for p in over if seen_part(p[1], window) > 0.35 * window[2] * window[3]]
    return max(wide or panes, key=lambda p: seen_part(p[1], window))[0]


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

    async def wait_for(self, seq: int, width: int, height: int, timeout: float = 1.6) -> ElementTable | None:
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

    async def page_ready(self, timeout: float = 5.0) -> None:
        """Wait while the front window's web page is still loading: a half
        loaded page reads like a page without the answer."""
        def loading() -> bool:
            f = self._latest()
            pid = f.meta.get("focus_pid") if f is not None else None
            if not pid:
                return False
            try:
                import ApplicationServices as AS

                app = AS.AXUIElementCreateApplication(pid)
                AS.AXUIElementSetMessagingTimeout(app, 0.15)
                root = _attr(AS, app, "AXFocusedWindow")
                web = _web_area(AS, root) if root is not None else None
                return web is not None and _attr(AS, web, "AXLoaded") is False
            except Exception:
                return False

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and await asyncio.to_thread(loading):
            await asyncio.sleep(0.1)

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
                if then and not el.get("page") and not el.get("beside") and isinstance(now, str) and " ".join(now.split())[:200] != then:
                    return "stale_target: the control changed"
            if el.get("off"):
                AS.AXUIElementPerformAction(elem, "AXScrollToVisible")
            if verb != "el_press" or el["role"] in FIELDS:
                err = AS.AXUIElementSetAttributeValue(elem, "AXFocused", True)
                if not self._has_keyboard(AS, elem):
                    # Some apps say yes and do nothing; a press does what a click would.
                    AS.AXUIElementPerformAction(elem, "AXPress")
                    if not self._has_keyboard(AS, elem):
                        return "unsupported"
                old = _attr(AS, elem, "AXValue")
                if verb == "el_type" and el["role"] in ONE_LINE and isinstance(old, str) and old:
                    # Typing replaces a one-line field, so a repeated step does no harm.
                    all_of_it = AS.AXValueCreate(AS.kAXValueCFRangeType, (0, len(old.encode("utf-16-le")) // 2))
                    AS.AXUIElementSetAttributeValue(elem, "AXSelectedTextRange", all_of_it)
                    # Some apps take that and select nothing, and the new text would be added to the old.
                    self.select_first = str(_attr(AS, elem, "AXSelectedText") or "") != old
                return None if err == 0 or self._has_keyboard(AS, elem) else "unsupported"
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

    def set_to(self, n: int, text: str) -> tuple[str | None, str | None]:
        """Set a slider, stepper or dial to a number: (error, note). Directly where
        it holds one, else a step at a time, the way its arrow keys would."""
        import ApplicationServices as AS

        elem, m = self.ref(n), re.search(r"-?\d+(?:\.\d+)?", text)
        if elem is None or m is None:
            return "a slider takes a number", None
        want = float(m.group())

        def now() -> float | None:
            v = _attr(AS, elem, "AXValue")
            if isinstance(v, (int, float)):
                return float(v)
            found = re.search(r"-?\d+(?:\.\d+)?", str(v or ""))
            return float(found.group()) if found else None

        if isinstance(_attr(AS, elem, "AXValue"), (int, float)):
            top = _attr(AS, elem, "AXMaxValue")
            if isinstance(top, (int, float)) and 0 < top <= 1 < want <= 100:
                want = want / 100 * top  # 30 percent of a slider that runs from 0 to 1
            AS.AXUIElementSetAttributeValue(elem, "AXValue", want)
            time.sleep(0.05)
        at, still = now(), 0
        for _ in range(400):
            if at is None or abs(at - want) < 1e-6 or still >= 3:
                break
            before = at
            AS.AXUIElementPerformAction(elem, "AXIncrement" if at < want else "AXDecrement")
            time.sleep(0.012)
            at = now()
            still = still + 1 if at == before else 0
            if at is not None and (before - want) * (at - want) < 0:
                break  # its steps are coarser than that: this is as near as it goes
        low, top, says = _attr(AS, elem, "AXMinValue"), _attr(AS, elem, "AXMaxValue"), _attr(AS, elem, "AXValueDescription") or _attr(AS, elem, "AXValue")
        self.track = None
        if all(isinstance(v, (int, float)) for v in (low, top)) and top > low and at is not None:
            if abs(at - want) > 0.01 * (top - low):  # its steps are coarse: the rest by a click on the track
                self.track = min(1.0, max(0.0, (want - low) / (top - low)))
            says = f"{round(100 * (at - low) / (top - low))} percent" if top <= 1 else f"{at:g}"
        if (at is None or still >= 3) and self.track is None:
            return f"it did not move; it is at {says}", None
        return None, f"It is now at {says}."

    def level(self, n: int) -> str | None:
        import ApplicationServices as AS

        at, low, top = (_attr(AS, self.ref(n), a) for a in ("AXValue", "AXMinValue", "AXMaxValue"))
        if not all(isinstance(v, (int, float)) for v in (at, low, top)) or top <= low:
            return None
        return f"It is now at {round(100 * (at - low) / (top - low))} percent." if top <= 1 else f"It is now at {at:g}."

    def _latest(self) -> Frame | None:
        frames = self.ring.latest(1)
        return frames[-1] if frames else None

    async def app_in_front(self, name: str, timeout: float = 4.0, folder: bool = False) -> str | None:
        """Wait until the app (or the Finder, for a folder) that `open` named
        is in front and captured. None on success, else what went wrong."""
        want = "maps" if name.lower().startswith(("directions:", "map:")) else "finder" if name.startswith(("~", "/")) or folder else name.strip().casefold().removesuffix(".app")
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

    def page_address(self) -> str:
        """The address of the web page in front once it has loaded, else ""."""
        f = self._latest()
        pid = f.meta.get("focus_pid") if f is not None else None
        if not pid:
            return ""
        try:
            import ApplicationServices as AS

            app = AS.AXUIElementCreateApplication(pid)
            AS.AXUIElementSetMessagingTimeout(app, 0.15)
            root = _attr(AS, app, "AXFocusedWindow")
            web = _web_area(AS, root) if root is not None else None
            return "" if web is None or _attr(AS, web, "AXLoaded") is False else str(_attr(AS, web, "AXURL") or "")
        except Exception:
            return ""

    async def page_up(self, site: str, before: str, timeout: float = 8.0) -> bool:
        """Wait until the page that was just opened is there: at that address, or
        at another one than before, where the site sent the browser on to."""
        def plain(x: str) -> str:
            return x.split("://")[-1].removeprefix("www.").rstrip("/").casefold()

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            now = await asyncio.to_thread(self.page_address)
            if now.startswith("http") and (plain(now) == plain(site) or now != before):
                return True
            await asyncio.sleep(0.1)
        return False

    async def resolve(self, name: str, verb: str, timeout: float = 1.5, number: int = 0, patience: float = 0.4):
        """(id, element, frame) for a control named in the reply before it was
        on screen, or the reason it cannot be used. Only in the app this reply
        works in: the same name in another app is another control. `patience` is
        how long a window that is there may take to show it."""
        deadline = time.monotonic() + timeout
        near: list[str] = []
        grey = 0.0  # greyed out, until when to wait for it
        while True:
            f = self._latest()
            if f is not None and f.meta.get("focus_pid") and f.meta.get("focus_pid") == self._pid:
                table = await asyncio.to_thread(self.reader, f, self._pid)
                if table is not None:
                    self._table = table
                    self._table_pid = f.meta.get("focus_pid")
                    hits = [number] if table.get(number) else table.find(name, verb)
                    hits = table.own(hits) if verb == "el_press" else hits
                    if len(hits) == 1:
                        el = table.get(hits[0])
                        if el.get("enabled") is not False:
                            return hits[0], el, f
                        grey = grey or time.monotonic() + 0.9
                        if time.monotonic() > grey:
                            return "it is greyed out for now"
                        await asyncio.sleep(0.05)
                        continue
                    if hits:
                        return f"{len(hits)} controls have that name. Say which by its number: {table.places(hits)}"
                    if not near:  # the window is there; give it a moment to finish, no more
                        deadline = min(deadline, time.monotonic() + patience)
                    near = table.near(name) or [element_name(e) for e in table.elements.values() if element_name(e)][:12]
            if time.monotonic() >= deadline:
                return "no such control in the front window" + (f"; it has: {', '.join(near)}" if near else "")
            await asyncio.sleep(0.04)

    def _search(self, AS, text: str):
        """(element, window frame): a control of that name, else the smallest
        piece of text that contains it, on screen or scrolled out of view."""
        want = " ".join(text.split()).casefold()
        if not want or not self._pid:
            return None, None
        app = AS.AXUIElementCreateApplication(self._pid)
        AS.AXUIElementSetMessagingTimeout(app, 0.3)
        root = _attr(AS, app, "AXFocusedWindow") or app
        best, size, queue, at, deadline = None, 10**9, [root], 0, time.monotonic() + 0.8
        while at < len(queue) and at < 6000 and time.monotonic() < deadline:
            elem = queue[at]
            at += 1
            for name in ("AXValue", "AXTitle", "AXDescription"):
                v = _attr(AS, elem, name)
                if isinstance(v, str) and len(v) < size and want in " ".join(v.split()).casefold():
                    if _attr(AS, elem, "AXRole") not in ("AXWindow", "AXWebArea", "AXRadioButton", "AXMenuItem"):
                        best, size = elem, len(v)
            if size == len(want):
                break
            queue.extend(list(_attr(AS, elem, "AXChildren") or []))
        return best, _rect(AS, root)

    def control_at(self, name: str) -> tuple[float, float, float, float] | None:
        """Where a control of the list is (global points), by its #number or name. Many have
        a name for the list and none to read on screen: a plus sign called "Add List"."""
        try:
            import ApplicationServices as AS

            table = self._table
            m = re.fullmatch(r"\s*(?:[a-z]+\s+)?#(\d+).*", name)
            hits = [int(m[1])] if m else table.find(name, "el_press")
            r = _rect(AS, self.ref(hits[0])) if len(hits) == 1 and table.get(hits[0]) else None
            return r if r and r[2] > 0 and r[3] > 0 else None
        except Exception:
            return None

    def locate(self, text: str) -> tuple[float, float, float, float] | None:
        """Where `text` stands on screen (global points), or None."""
        try:
            import ApplicationServices as AS

            best, frame = self._search(AS, text)
            r = _rect(AS, best) if best is not None else None
            inside = r and r[2] > 0 and r[3] > 0 and (frame is None or (
                frame[0] <= r[0] + r[2] / 2 <= frame[0] + frame[2] and frame[1] + 40 <= r[1] + r[3] / 2 <= frame[1] + frame[3]))
            return r if inside else None
        except Exception:
            return None

    def _has_keyboard(self, AS, elem, within: float = 0.15) -> bool:
        """Does the text cursor get to this field? True too when the app does not say."""
        end = time.monotonic() + within
        while True:
            app = AS.AXUIElementCreateApplication(self._pid)
            AS.AXUIElementSetMessagingTimeout(app, 0.1)
            e = _attr(AS, app, "AXFocusedUIElement")
            if e is None or e == elem or _attr(AS, elem, "AXFocused") is True or _attr(AS, e, "AXRole") in FIELDS:
                return True
            if time.monotonic() > end:
                return False
            time.sleep(0.02)

    def typed_nowhere(self) -> str:
        """After typing: a field by name when the window has some and none of them had the keyboard."""
        fields = [element_name(el) for el in self._table.elements.values() if el.get("role") in FIELDS and element_name(el)] if self._table is not None and getattr(self, "_table_pid", self._pid) == self._pid else []
        if not fields:
            return ""
        for _ in range(3):  # a busy app answers late: only a clear no counts
            try:
                import ApplicationServices as AS

                app = AS.AXUIElementCreateApplication(self._pid)
                AS.AXUIElementSetMessagingTimeout(app, 0.2)
                role = _attr(AS, _attr(AS, app, "AXFocusedUIElement"), "AXRole")
            except Exception:
                role = None
            if role is None or role in FIELDS or role == "AXWebArea":
                return ""
            time.sleep(0.04)
        return fields[0]

    def lost_in_typing(self, text: str, timeout: float = 0.8) -> str:
        """The first line of `text` that the document being typed in does not
        have as written; "" when all is there or the app does not say."""
        def plain(t: str) -> str:  # editors turn quotes, dashes and dots into nicer ones
            for a, b in (("\u2018", "'"), ("\u2019", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u2014", "-"), ("\u2013", "-"), ("--", "-"), ("\u2026", "...")):
                t = t.replace(a, b)
            return " ".join(t.split())

        deadline = time.monotonic() + timeout
        lost = ""
        while True:
            try:
                import ApplicationServices as AS

                app = AS.AXUIElementCreateApplication(self._pid)
                AS.AXUIElementSetMessagingTimeout(app, 0.2)
                e = _attr(AS, app, "AXFocusedUIElement")
                value = _attr(AS, e, "AXValue") if e is not None and _attr(AS, e, "AXRole") == "AXTextArea" else None
            except Exception:
                value = None
            if not isinstance(value, str):
                return ""
            has = plain(value)
            lost = next((x.strip() for x in text.split("\n") if plain(x) and plain(x) not in has), "")
            if not lost or time.monotonic() > deadline:
                return lost
            time.sleep(0.05)

    def takes_typing(self) -> bool:
        """Something in the front app has a text cursor."""
        try:
            import ApplicationServices as AS

            app = AS.AXUIElementCreateApplication(self._pid)
            AS.AXUIElementSetMessagingTimeout(app, 0.1)
            e = _attr(AS, app, "AXFocusedUIElement")
            return e is not None and _attr(AS, e, "AXRole") in FIELDS
        except Exception:
            return False

    def text_worked_in(self) -> str:
        """The text of the document with the cursor in it; "" when some of it is selected, which typing replaces."""
        try:
            import ApplicationServices as AS

            app = AS.AXUIElementCreateApplication(self._pid)
            AS.AXUIElementSetMessagingTimeout(app, 0.2)
            e = _attr(AS, app, "AXFocusedUIElement")
            if e is None or _attr(AS, e, "AXRole") != "AXTextArea" or _attr(AS, e, "AXSelectedText"):
                return ""
            return str(_attr(AS, e, "AXValue") or "")[:2000]
        except Exception:
            return ""

    def in_list(self) -> bool:
        """The keyboard is in a list: letters there jump from row to row."""
        try:
            import ApplicationServices as AS

            app = AS.AXUIElementCreateApplication(self._pid)
            AS.AXUIElementSetMessagingTimeout(app, 0.1)
            return _attr(AS, _attr(AS, app, "AXFocusedUIElement"), "AXRole") in ("AXOutline", "AXTable", "AXList", "AXRow", "AXBrowser")
        except Exception:
            return False

    def line_typed(self) -> str | None:
        """What the one-line field with the text cursor holds; None when that
        is something else, or the app does not say."""
        try:
            import ApplicationServices as AS

            app = AS.AXUIElementCreateApplication(self._pid)
            AS.AXUIElementSetMessagingTimeout(app, 0.1)
            e = _attr(AS, app, "AXFocusedUIElement")
            if e is None or _attr(AS, e, "AXRole") not in {"AXTextField", "AXComboBox", "AXSearchField"} or _attr(AS, e, "AXSubrole") == "AXSecureTextField":
                return None
            got = _attr(AS, e, "AXValue")
            return got if isinstance(got, str) else None
        except Exception:
            return None

    def ref(self, n: int):
        return getattr(self._table, "refs", {}).get(n)

    def scroller(self, find: str = "", near: tuple[float, float] | None = None, n: int = 0):
        """What a scroll moves: (its visible rect, the rect of `find` or None,
        a function to read that rect again, one giving how far down the pane
        is, (a function that moves it there, its points of travel) or None). The pane that
        holds `find`, else the one under `near`, else the largest."""
        import ApplicationServices as AS

        app = AS.AXUIElementCreateApplication(self._pid)
        AS.AXUIElementSetMessagingTimeout(app, 0.3)
        window = _attr(AS, app, "AXFocusedWindow")
        frame = _rect(AS, window) if window is not None else None
        target = self.ref(n) if n else self._search(AS, find)[0] if find else None
        goal = _rect(AS, target) if target is not None else None
        pane, up = None, target
        while up is not None and _attr(AS, up, "AXRole") not in ("AXWindow", "AXApplication"):
            if _attr(AS, up, "AXRole") == "AXScrollArea":
                pane = up  # the outermost: on a page the page itself
            up = _attr(AS, up, "AXParent")
        if pane is None and window is not None:
            panes, queue, at = [], [window], 0
            while at < len(queue) and at < 400:
                elem = queue[at]
                at += 1
                role = _attr(AS, elem, "AXRole")
                if role in ("AXScrollArea", "AXGroup"):
                    r = _rect(AS, elem)
                    if r and r[2] > 40 and r[3] > 40 and (role == "AXScrollArea" or overflows(r, frame)):
                        panes.append((elem, r))
                if role != "AXWebArea":
                    queue.extend(list(_attr(AS, elem, "AXChildren") or []))
            pane = main_pane(panes, frame, near)
            under = [p for p in panes if pane is None and near and p[1][0] <= near[0] <= p[1][0] + p[1][2] and p[1][1] <= near[1] <= p[1][1] + p[1][3]]
            if panes and pane is None:
                pane = max(under or panes, key=lambda p: p[1][2] * p[1][3])[0]
        rect = _rect(AS, pane) if pane is not None else frame
        if rect and frame:  # the part of it one can see
            x, y = max(rect[0], frame[0]), max(rect[1], frame[1])
            rect = (x, y, min(rect[0] + rect[2], frame[0] + frame[2]) - x, min(rect[1] + rect[3], frame[1] + frame[3]) - y)

        bar = _attr(AS, pane, "AXVerticalScrollBar") if pane is not None else None
        full = _rect(AS, pane) if pane is not None else None
        inner = [r[3] for c in (_attr(AS, pane, "AXChildren") or [])[:8] if (r := _rect(AS, c))] if pane is not None else []
        span = max(inner, default=0) - (full[3] if full else 0)  # how many points there are to scroll

        def place(v: float) -> bool:
            """Move the page by its scroll bar: no wheel, so nobody's pointer is needed."""
            return AS.AXUIElementSetAttributeValue(bar, "AXValue", min(1.0, max(0.0, v))) == 0

        def progress() -> float | None:
            v = _attr(AS, bar, "AXValue") if bar is not None else None
            if v is None and pane is not None and frame is not None and _attr(AS, pane, "AXRole") == "AXGroup":
                r = _rect(AS, pane)
                return how_far(r, frame) if r and overflows(r, frame) else None
            return float(v) if v is not None else None

        return rect, goal, (lambda: _rect(AS, target) if target is not None else None), progress, (place, span) if bar is not None and span > 1 else None

    def commands(self, limit: int = 60) -> str:
        """What the front app's menu bar can do now, as `press` takes it. For
        an app that shows little or nothing of itself to accessibility."""
        try:
            import ApplicationServices as AS

            app = AS.AXUIElementCreateApplication(self._pid)
            AS.AXUIElementSetMessagingTimeout(app, 0.2)
            out = []
            # The first two are the Apple menu and the app's own.
            for top in list(_attr(AS, _attr(AS, app, "AXMenuBar"), "AXChildren") or [])[2:]:
                for menu in _attr(AS, top, "AXChildren") or []:
                    for item in _attr(AS, menu, "AXChildren") or []:
                        name = str(_attr(AS, item, "AXTitle") or "")
                        if name and _attr(AS, item, "AXEnabled") is not False:
                            out.append(f'"{_attr(AS, top, "AXTitle")} > {name}"')
            return ", ".join(out[:limit])
        except Exception:
            return ""

    def close(self, name: str) -> tuple[str | None, str]:
        """Close the windows of the app called `name`, or the window with that
        title, by their own close buttons: no key that could land elsewhere.
        (what went wrong or None, what happened)."""
        import ApplicationServices as AS
        import Quartz as Q

        want = name.strip().casefold().removesuffix(".app")
        own = os.getpid()
        # From the window server: without a run loop NSWorkspace never learns of
        # apps opened after this process started.
        apps = {int(w["kCGWindowOwnerPID"]): str(w.get("kCGWindowOwnerName") or "")
                for w in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListExcludeDesktopElements, Q.kCGNullWindowID) or []
                if w.get("kCGWindowLayer") == 0 and int(w["kCGWindowOwnerPID"]) != own}
        found = []
        for whole in (True, False):  # the app of that name, else a window title with it
            for pid, called in apps.items():
                if whole != (called.casefold() == want):
                    continue
                app = AS.AXUIElementCreateApplication(pid)
                AS.AXUIElementSetMessagingTimeout(app, 0.4)
                for w in _attr(AS, app, "AXWindows") or []:
                    if whole or want in str(_attr(AS, w, "AXTitle") or "").casefold():
                        found.append((app, w))
            if found:
                break
        if not found:
            return f'no open window of "{name}"', ""
        for app, w in found:
            button = _attr(AS, w, "AXCloseButton")
            if button is not None:
                AS.AXUIElementPerformAction(button, "AXPress")
        end = time.monotonic() + 1.2
        while True:
            left = [w for app, w in found if any(w == x for x in _attr(AS, app, "AXWindows") or [])]
            if not left or time.monotonic() > end:
                break
            time.sleep(0.05)
        if left:
            return f'{len(left)} of {len(found)} windows of "{name}" stayed open: it may be asking something', ""
        return None, f'{name}: {len(found)} window{"s" if len(found) > 1 else ""} closed, nothing of it is left to close'

    def find(self, words: str) -> tuple[str | None, str]:
        """Where the window says `words`: all of a long page, also the parts not shown yet."""
        frame = self._latest()
        table = self.reader(frame, self._pid) if frame is not None and self._pid else self._table
        if table is None:
            return "this window has no text to search: look at the picture", ""
        lines = table.doc or [str(el.get("value") or element_name(el)) for el in table.elements.values()]
        hits = matching(lines, words)
        if not hits:
            return None, f'find "{words}": nothing in this window has it; try another word for it'
        return None, f'find "{words}": ' + " / ".join(hits)

    def select(self, words: str) -> tuple[str | None, str]:
        """Select `words` in the text being worked in, so that typing replaces
        them and delete removes them. (what went wrong or None, a note)."""
        import ApplicationServices as AS

        app = AS.AXUIElementCreateApplication(self._pid)
        AS.AXUIElementSetMessagingTimeout(app, 0.4)
        has = _attr(AS, app, "AXFocusedUIElement")
        texts = [has] if has is not None and _attr(AS, has, "AXRole") in FIELDS else []
        if self._table is not None and getattr(self, "_table_pid", None) in (None, self._pid):
            texts += [r for n, r in getattr(self._table, "refs", {}).items()
                      if (self._table.get(n) or {}).get("role") in FIELDS and r not in texts]
        for e in texts:
            whole = _attr(AS, e, "AXValue")
            if not isinstance(whole, str):
                continue
            at = whole.find(words)
            at = at if at >= 0 else whole.casefold().find(words.casefold())
            if at < 0:  # editors turn quotes and dashes into nicer ones; one letter for one, so places stay
                same = str.maketrans("\u2018\u2019\u201c\u201d\u2013\u2014\u00a0", "''\"\"-- ")
                at = whole.translate(same).casefold().find(words.translate(same).casefold())
                if at < 0:
                    continue
                words = whole[at:at + len(words)]
            units = lambda t: len(t.encode("utf-16-le")) // 2  # noqa: E731
            if e != has:
                AS.AXUIElementSetAttributeValue(e, "AXFocused", True)
            AS.AXUIElementSetAttributeValue(e, "AXSelectedTextRange", AS.AXValueCreate(AS.kAXValueCFRangeType, (units(whole[:at]), units(words))))
            end = time.monotonic() + 0.3
            while str(_attr(AS, e, "AXSelectedText") or "").casefold() != words.casefold():
                if time.monotonic() > end:
                    return "this app does not let its text be selected that way: use double-click, shift and the arrow keys", ""
                time.sleep(0.02)
            more = whole.casefold().count(words.casefold()) - 1
            return None, f'Selected the first "{words[:40]}"; it is there {more} more time{"s" if more > 1 else ""}.' if more else ""
        return f'"{words[:60]}" is not in the text here', ""

    def place(self, name: str, where: str, screen: str = "") -> tuple[str | None, str]:
        """Put an app's front window on a half of a screen, all of it or its middle."""
        import AppKit
        import ApplicationServices as AS
        import Quartz as Q

        want = name.strip().casefold().removesuffix(".app")
        own = os.getpid()
        found = None
        info = [w for w in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListExcludeDesktopElements, Q.kCGNullWindowID) or []
                if w.get("kCGWindowLayer") == 0 and int(w["kCGWindowOwnerPID"]) != own]
        for pid, called in {int(w["kCGWindowOwnerPID"]): str(w.get("kCGWindowOwnerName") or "") for w in info}.items():
            if called.casefold() != want:
                continue
            app = AS.AXUIElementCreateApplication(pid)
            AS.AXUIElementSetMessagingTimeout(app, 0.4)
            found = _attr(AS, app, "AXMainWindow") or next(iter(_attr(AS, app, "AXWindows") or []), None)
        if found is None:
            return f'no open window of "{name}"', ""
        screens = list(AppKit.NSScreen.screens())
        top = screens[0].frame().size.height  # AppKit counts from the bottom of the main screen
        areas = []
        for s in screens:
            f, v = s.frame(), s.visibleFrame()
            areas.append(((f.origin.x, top - f.origin.y - f.size.height, f.size.width, f.size.height),
                          (v.origin.x, top - v.origin.y - v.size.height, v.size.width, v.size.height)))
        x, y, w, h = _rect(AS, found) or (0, 0, 800, 600)
        now = next((i for i, (f, _) in enumerate(areas) if f[0] <= x + w / 2 < f[0] + f[2] and f[1] <= y + h / 2 < f[1] + f[3]), 0)
        i = 0 if screen == "main" else min(1, len(areas) - 1) if screen == "second" else (now + 1) % len(areas) if screen == "other" else now
        ax, ay, aw, ah = areas[i][1]
        new = {"left": (ax, ay, aw / 2, ah), "right": (ax + aw / 2, ay, aw / 2, ah), "top": (ax, ay, aw, ah / 2), "bottom": (ax, ay + ah / 2, aw, ah / 2),
               "full": (ax, ay, aw, ah), "center": (ax + (aw - min(w, aw)) / 2, ay + (ah - min(h, ah)) / 2, min(w, aw), min(h, ah))}[where]
        for _ in range(2):  # the size may be cut to the old screen until the window has moved
            AS.AXUIElementSetAttributeValue(found, "AXPosition", AS.AXValueCreate(AS.kAXValueCGPointType, Q.CGPointMake(new[0], new[1])))
            AS.AXUIElementSetAttributeValue(found, "AXSize", AS.AXValueCreate(AS.kAXValueCGSizeType, Q.CGSizeMake(new[2], new[3])))
        AS.AXUIElementPerformAction(found, "AXRaise")
        time.sleep(0.1)
        got = _rect(AS, found)
        if got is None or abs(got[0] - new[0]) > 30 or abs(got[1] - new[1]) > 30:
            return f"{name} did not let its window be moved there", ""
        short = got[2] < new[2] - 30 or got[3] < new[3] - 30
        return None, f"{name} is in place: {where}" + (", as large as it lets itself be" if short else "") + "."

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

    def menu_called(self, name: str) -> tuple[str, str]:
        """For a name that is nowhere in the window: (path, "") of the one menu
        command called that, or ("", what its menu has) for a menu's own name."""
        try:
            import ApplicationServices as AS
        except Exception:
            return "", ""
        app = AS.AXUIElementCreateApplication(self._pid)
        AS.AXUIElementSetMessagingTimeout(app, 0.3)
        want, found = name.rstrip("….").strip().casefold(), []
        if not want or re.match(r"(close|quit)\b", want):
            return "", ""  # what these take away is to be named in full
        for top in list(_attr(AS, _attr(AS, app, "AXMenuBar"), "AXChildren") or [])[1:]:  # not the Apple menu
            title = str(_attr(AS, top, "AXTitle") or "")
            items = [x for m in _attr(AS, top, "AXChildren") or [] for x in _attr(AS, m, "AXChildren") or []]
            names = [str(_attr(AS, x, "AXTitle") or "") for x in items]
            if title.casefold() == want:
                return "", f'{title} is a menu of the menu bar; press "{title} > ..." with one of: {", ".join(n for n in names if n)[:400]}'
            for x, n in zip(items, names):
                if n.rstrip("….").strip().casefold() == want:
                    found.append(f"{title} > {n}")
                for m in _attr(AS, x, "AXChildren") or []:
                    found += [f"{title} > {n} > {k}" for y in _attr(AS, m, "AXChildren") or []
                              if (k := str(_attr(AS, y, "AXTitle") or "")).rstrip("….").strip().casefold() == want]
        return (found[0], "") if len(found) == 1 else ("", "menu commands of that name: " + ", ".join(found[:5]) if found else "")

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
