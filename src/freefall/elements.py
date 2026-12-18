"""Accessibility element tables from the client (`ax.elements`, PROTOCOL.md).

The client reads the target app's accessibility tree into a numbered table
(id, role, name, value, enabled, rect in the frame's pixels) and pushes it
when it changes. The planner gets it next to the screenshot and may act on an
element by id (`press #12`, `type #7 "Jev"`, `focus #3`) instead of guessing
pixels. The client re-reads the element before acting and refuses with
`stale_target` when its role, name or frame changed since the table.

Privacy: tables are accepted only from a client that limits capture and input
to one target app; the client reads only that app's process. Elements whose
centre is outside the frame are dropped here as well, so nothing the
screenshot does not show reaches a model through the table.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

from .commands import element_name, element_role, quote

MAX_ELEMENTS = 150  # what the prompt may carry; the client sends at most this many
PROMPT_ELEMENTS = 150  # what one turn shows the model: every element is read again at each turn (~25 tokens each)
MAX_WIRE_ELEMENTS = 300  # a table longer than this is refused outright
MAX_TEXT = 200
PROMPT_VALUE_CHARS = 60
PROMPT_TEXT_CHARS = 160  # what a window says: a forecast, a place with its rating. The end often matters most
TEXT_KEYS = ("title", "label", "placeholder", "id", "value")
FIELDS = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
ACTIONABLE = {
    "AXButton", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXMenuButton", "AXPopUpButton", "AXLink",
    "AXDisclosureTriangle", "AXTab", "AXTextField", "AXTextArea", "AXSearchField", "AXComboBox", "AXCell", "AXRow",
    "AXSlider", "AXIncrementor", "AXColorWell",
}


def _clean_text(v: Any) -> str | None:
    """One line of printable text, capped; None when empty or not a string."""
    if not isinstance(v, str):
        return None
    s = " ".join("".join(ch if ch.isprintable() else " " for ch in v).split())
    return s[:MAX_TEXT] or None


def _int(v: Any) -> int | None:
    return v if type(v) is int and -(2**31) <= v < 2**31 else None


def shown_value(value: str, role: str = "") -> str:
    """A control's value as the prompt quotes it. A long one says that it goes on: cut off
    without a word, the start of a text reads as all of it ("Water t"). A text area keeps
    its end too, which is where more gets added."""
    if len(value) <= PROMPT_VALUE_CHARS:
        return quote(value)
    if role == "AXTextArea":
        if len(value) <= MAX_TEXT:
            return quote(value)
        return f"{quote(value[:PROMPT_VALUE_CHARS])} ... {quote(value[-PROMPT_TEXT_CHARS:])} (the text goes on between; it ends as shown)"
    return quote(value[:PROMPT_VALUE_CHARS]) + " (goes on)"


@dataclass
class ElementTable:
    table: str  # the client's id for this table; element commands carry it back
    frame_seq: int
    width: int  # the frame size the rects are in
    height: int
    elements: dict[int, dict]
    truncated: bool = False
    t: float = field(default_factory=time.monotonic)
    # A name that is not in this table may still be looked up when the step
    # runs (a window an earlier line of the same reply opens).
    late: bool = False
    chosen: str = ""  # the row pressed last: "Play" right after means the Play in it
    doc: list[str] = field(default_factory=list)  # the web page, line by line, with its controls
    page: str = ""  # all the text of the web page in the window
    lists: list[tuple[str, int]] = field(default_factory=list)  # long lists: name, rows in all
    keyboard: tuple[str, str] | None = None  # the one-line field typing goes to: its name and what it holds
    document: str = ""  # the file the front window shows, as a path ("" when it shows none or it is not known)
    edited: bool | None = None  # that document has changes not yet saved; None: not known (no document, or the app does not say)

    def get(self, n: int) -> dict | None:
        return self.elements.get(n)

    def __len__(self) -> int:
        return len(self.elements)

    def fits(self, width: int, height: int) -> bool:
        return (self.width, self.height) == (width, height)

    def find(self, name: str, kind: str) -> list[int]:
        """Ids of the elements called `name` that `kind` (el_press, el_type,
        el_focus) can act on. Exact name, case aside: a near match could be
        another control. Controls made for the action win over the rest."""
        def same(text: str) -> str:  # macOS writes "Don’t Allow", a model often "Don't Allow"
            return " ".join(text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"').split()).casefold()

        want = same(name)
        hits = [n for n, el in self.elements.items()
                if el.get("role") != "AXStaticText" and same(element_name(el)) == want]
        if not hits and len(want) >= 4:
            # On a web page names run on into descriptions ("M5 Max chip Our most
            # powerful ..."): the beginning is enough where only one fits.
            hits = [n for n, el in self.elements.items() if el.get("page") and same(element_name(el)).startswith(want)]
            if not hits:  # "New Game" for "N or R New Game": whole words, and only when one control has them
                near = [n for n, el in self.elements.items() if el.get("role") != "AXStaticText" and f" {want} " in f" {same(element_name(el))} "]
                if not near and len(want) >= 12:  # a long name written down only as far as it was shown
                    near = [n for n, el in self.elements.items() if el.get("role") != "AXStaticText" and same(element_name(el)).startswith(want)]
                hits = near if len(near) == 1 else []
            first = [n for n in hits if self.elements[n].get("role") in ("AXRadioButton", "AXCheckBox")]
            hits = first if len(first) == 1 else hits
        if not hits and kind != "el_press" and want in ("search", "search field", "search bar", "search box"):
            # Apps give theirs all sorts of names ("Apple Maps"): what it is for is enough when there is one.
            fields = [n for n, el in self.elements.items() if el.get("role") == "AXSearchField"]
            hits = fields if len(fields) == 1 else []
        if not hits and " of " in want:  # `press "Play" of "Legends"`: the one in that row
            for at in (i for i in range(len(want)) if want.startswith(" of ", i)):
                what, whose = want[:at], want[at + 4:]
                hits = [n for n, el in self.elements.items() if el.get("role") != "AXStaticText" and same(element_name(el)) == what
                        and whose in (same(self._plain(t)) for t in self._names_row(n))]
                if hits:
                    break
        fit = [n for n in hits if (self.elements[n].get("role") in FIELDS) == (kind != "el_press")]
        return fit or hits

    def near(self, name: str) -> list[str]:
        """Controls whose name shares a word with `name`."""
        want = {w for w in name.casefold().split() if len(w) > 2}
        return [element_name(el)[:60] for el in self.elements.values() if want & set(element_name(el).casefold().split())][:8]

    def _plain(self, n: int) -> str:
        """A row's name or a text without the little icons apps write into it."""
        el = self.elements[n]
        text = element_name(el) if el.get("role") == "AXRow" else self.text_of(n)
        return " ".join(text.replace("\ufffc", " ").split())[:PROMPT_VALUE_CHARS].strip()

    def text_of(self, n: int) -> str:
        return str(self.elements[n].get("value") or element_name(self.elements[n])).strip()[:PROMPT_VALUE_CHARS].strip()

    def _box(self, n: int) -> tuple[int, int, int, int]:
        el = self.elements[n]
        return el.get("at") or (el["x"], el["y"], el["w"], el["h"])

    def row_of(self, n: int) -> int | None:
        """The app's own named row that control `n` stands in."""
        x, y, w, h = self._box(n)
        for i, el in self.elements.items():
            if el.get("role") == "AXRow" and i != n and element_name(el):
                rx, ry, rw, rh = self._box(i)
                if rx <= x + w / 2 <= rx + rw and ry <= y + h / 2 <= ry + rh:
                    return i
        return None

    def own(self, hits: list[int]) -> list[int]:
        """Every row of a list has a "Play", and the window has one: said without
        a row, it is the window's. `hits` as they are when that does not settle it."""
        own = [n for n in hits if not self.elements[n].get("off") and self.row_of(n) is None] if len(hits) > 1 else []
        return own if len(own) == 1 else hits

    def places(self, hits: list[int]) -> str:
        """Things of one name told apart by what and where they are."""
        out = []
        for n in hits[:6]:
            x, y, w, h = self._box(n)
            up, side = (y + h / 2) / max(1, self.height), (x + w / 2) / max(1, self.width)
            at = " ".join(p for p in ("top" if up < 0.2 else "bottom" if up > 0.8 else "", "left" if side < 0.33 else "right" if side > 0.67 else "") if p) or "middle"
            out.append(f"#{n} {element_role(self.elements[n])} at the {at}" + (" (scrolled out of view)" if self.elements[n].get("off") else ""))
        return ", ".join(out)

    def name_by_label(self) -> None:
        """A slider or menu without a name of its own goes by the label beside it."""
        for n, el in self.elements.items():
            if el.get("role") in ("AXSlider", "AXIncrementor", "AXPopUpButton", "AXCheckBox") and not el.get("title") and not el.get("label") and not el.get("page"):
                x = self._box(n)[0]
                near = [i for i in self.beside(n) if self._box(i)[0] < x or el["role"] == "AXCheckBox"]
                if near:
                    el["title"], el["beside"] = self.text_of(near[0])[:60], True

    def _names_row(self, n: int) -> list[int]:
        """What control `n` can be told by: the app's own row, else the texts next to it.
        (Something that floats over a row, like a small player, is next to it too.)"""
        row = self.row_of(n)
        return [row] if row is not None else self.beside(n)

    def in_row(self, name: str, kind: str, row: str) -> int | None:
        """Of several controls called `name`, the one in the row called `row`."""
        hits = self.find(f"{name} of {row}", kind) if row else []
        return hits[0] if len(hits) == 1 else None

    def only_selects(self, n: int) -> str:
        """What to know after pressing row `n` of a list of things: that marks it and no more."""
        el = self.elements.get(n) or {}
        if el.get("role") != "AXRow" or not el.get("in_table"):
            return ""
        name = self._plain(n)
        has = [element_name(b) for i, b in self.elements.items() if b.get("role") in ("AXButton", "AXMenuButton") and element_name(b) and self.row_of(i) == n]
        x, y, w, h = self._box(n)
        at = f"double {round((x + w / 2) * 1000 / max(1, self.width))} {round((y + h / 2) * 1000 / max(1, self.height))}"
        return f'{quote(name)} is only selected now: nothing was opened, started or played. ' + (
            f'Its row has {", ".join(has[:6])}: press {quote(next((b for b in has if b in ("Play", "Open")), has[0]))} of {quote(name)}' if has
            else "" if el.get("off") else f"To open it: {at}")

    def whose(self, n: int) -> str:
        """The row control `n` stands in, by name; "" when it is in none."""
        lead = next(iter(self._names_row(n)), None)
        return self._plain(lead) if lead is not None else ""

    def beside(self, n: int, most: int = 5) -> list[int]:
        """The texts in the same row as control `n`, nearest first: what tells
        one "Play" or "More" from the next, as the eye does it."""
        x, y, w, h = self._box(n)
        mid, right = y + h / 2, x + w
        row = []
        for i, t in self.elements.items():
            if t.get("role") != "AXStaticText" or t.get("page") or len(self.text_of(i)) < 2:
                continue
            tx, ty, tw, th = self._box(i)
            if th <= 120 and abs(ty + th / 2 - mid) <= max(h, th) / 2:
                row.append((max(tx - right, x - tx - tw, 0), ty, i))
        return [x[2] for x in sorted(row)[:most]]

    def _rows(self) -> tuple[dict[int, tuple[list[str], list[str]]], set[int]]:
        """Buttons that only their row tells apart, under the text that leads the
        row: {text: (button names, other texts)}, and the ids those lines cover."""
        count: dict[str, int] = {}
        for el in self.elements.values():
            if el.get("role") != "AXStaticText" and not el.get("page"):
                count[element_name(el)] = count.get(element_name(el), 0) + 1
        rows: dict[int, tuple[list[str], list[str]]] = {}
        covered: set[int] = set()
        for n, el in self.elements.items():
            name = element_name(el)
            if el.get("role") not in ("AXButton", "AXMenuButton") or el.get("page") or el.get("enabled") is False or not name or count[name] < 2:
                continue
            texts = self.beside(n)
            lead = self.row_of(n) or next((t for t in texts if t in rows), texts[0] if texts else None)
            if lead is None or self.find(f"{name} of {self._plain(lead)}", "el_press") != [n]:
                continue
            buttons, rest = rows.setdefault(lead, ([], []))
            buttons.append(name[:PROMPT_VALUE_CHARS])
            covered.add(n)
            for t in texts:
                if t != lead and t not in covered and t not in rows:
                    if self._plain(t) != self._plain(lead):
                        rest.append(self._plain(t))
                    covered.add(t)
        for n in [n for n, el in self.elements.items() if el.get("role") == "AXCell" and rows]:
            if self.row_of(n) in rows:
                covered.add(n)  # its words are in the row's line
        return rows, covered

    def named_lines(self, space: str = "pixels") -> list[str]:
        """`button "Equals"`: elements by the name the model uses for them.
        An id and a place are given only where the name is missing or shared.
        (Ids next to names like "1" and "2" get mixed up.)"""
        out = []
        rows, in_row = self._rows()
        for n, el in self.elements.items():
            if el.get("page"):
                continue  # in the page's own document
            name, role = element_name(el), element_role(el)
            if n in rows:
                buttons, rest = rows[n]
                out.append(f"row {quote(self._plain(n))}" + (f" ({', '.join(rest)})" if rest else "") + ": " + ", ".join(buttons)
                           + (f" ({el['off']})" if isinstance(el.get("off"), str) else ""))
                continue
            if n in in_row:
                continue
            if el.get("role") == "AXStaticText":
                where = f" ({el['off']})" if el.get("off") else ""
                out.append(f"shows {quote(str(el.get('value') or name)[:PROMPT_TEXT_CHARS])}{where}")
                continue
            kind = "el_type" if el.get("role") in FIELDS else "el_press"
            if name and len(name) <= PROMPT_VALUE_CHARS and self.find(name, kind) == [n]:
                line = f"{role} {quote(name)}"
            else:
                cx, cy = el["x"] + el["w"] // 2, el["y"] + el["h"] // 2
                if space == "norm1000":
                    cx, cy = round(cx * 1000 / max(1, self.width)), round(cy * 1000 / max(1, self.height))
                line = f"#{n} {role}" + (f" {quote(name[:PROMPT_TEXT_CHARS])}" if name else "") + f" @{cx},{cy}"
            value = el.get("value")
            if value and value != name:
                line += " = " + shown_value(value, el.get("role", ""))
            if el.get("enabled") is False:
                line += " (disabled)"
            if el.get("off"):
                line = line.split(" @")[0] + f" ({el['off'] if isinstance(el['off'], str) else 'out of view'})"
            out.append(line)
        return out

    def lines(self, space: str = "pixels", limit: int = PROMPT_ELEMENTS) -> list[str]:
        """Compact prompt lines: `#2 button "Search" @734,144`.

        The point is the element's centre in the coordinate space the model
        writes (pixels or the 0-1000 grid), so it can match ids to the image.
        """
        out = []
        for n, el in list(self.elements.items())[:limit]:
            cx, cy = el["x"] + el["w"] // 2, el["y"] + el["h"] // 2
            if space == "norm1000":
                cx, cy = round(cx * 1000 / max(1, self.width)), round(cy * 1000 / max(1, self.height))
            name = element_name(el)
            line = f"#{n} {element_role(el)}"
            if name:
                line += " " + quote(name[:PROMPT_VALUE_CHARS])
            value = el.get("value")
            if value and value != name:
                line += " = " + shown_value(value, el.get("role", ""))
            if el.get("enabled") is False:
                line += " (disabled)"
            out.append(f"{line} @{cx},{cy}")
        return out

    def state_text(self, limit: int = 40, long: int = PROMPT_VALUE_CHARS) -> str:
        """Names and values for a decision question ("App state ..."). Values are cut after `long`."""
        parts = []
        for n, el in list(self.elements.items())[:limit]:
            name, value = element_name(el), el.get("value")
            if not (name or value):
                continue
            s = f"{element_role(el)} {quote(name[:40])}" if name else element_role(el)
            if value and value != name:
                s += f" = {quote(value[:long])}" + (" (goes on)" if len(value) > long else "")
            parts.append(s)
        return "; ".join(parts)


def parse_table(data: dict) -> ElementTable:
    """Validate an `ax.elements` payload. Raises ValueError when malformed.

    Keeps elements whose centre lies inside the frame and caps the table at
    MAX_ELEMENTS in the client's order (actionable and enabled first).
    """
    table, seq, frame, els = data.get("table"), data.get("frame_seq"), data.get("frame"), data.get("elements")
    if not (isinstance(table, str) and 0 < len(table) <= 64 and table.isprintable()):
        raise ValueError("invalid element table id")
    if _int(seq) is None or seq < 0:
        raise ValueError("invalid element table frame_seq")
    if not (isinstance(frame, list) and len(frame) == 2 and all(_int(v) is not None and v > 0 for v in frame)):
        raise ValueError("invalid element table frame size")
    if not isinstance(els, list) or len(els) > MAX_WIRE_ELEMENTS:
        raise ValueError("invalid or oversized element list")
    w, h = frame
    out: dict[int, dict] = {}
    for e in els:
        if not isinstance(e, dict):
            raise ValueError("invalid element")
        n, role = _int(e.get("n")), _clean_text(e.get("role"))
        box = [_int(e.get(k)) for k in ("x", "y", "w", "h")]
        if n is None or n < 1 or role is None or None in box or n in out:
            raise ValueError("invalid element")
        x, y, ew, eh = box
        if ew <= 0 or eh <= 0 or not (0 <= x + ew // 2 < w and 0 <= y + eh // 2 < h):
            continue  # not on the frame: the model cannot see it, so it does not get it
        el: dict[str, Any] = {"role": role[:64], "x": x, "y": y, "w": ew, "h": eh}
        for k in TEXT_KEYS:
            v = _clean_text(e.get(k))
            if v:
                el[k] = v
        if e.get("enabled") is False:
            el["enabled"] = False
        out[n] = el
        if len(out) >= MAX_ELEMENTS:
            break
    capped = len(out) >= MAX_ELEMENTS and len(els) > len(out)
    return ElementTable(table, seq, w, h, out, truncated=data.get("truncated") is True or capped)


class ElementStore:
    """The newest table from the client, and a way to wait for one that
    matches a frame (the client reads AX right after it sends the frame)."""

    def __init__(self) -> None:
        self.latest: ElementTable | None = None
        self._changed = asyncio.Event()  # frame updates, including unchanged tables
        self._replaced = asyncio.Event()  # Live lookups wait for new contents only
        self.received = 0

    def put(self, table: ElementTable) -> None:
        self.latest = table
        self.received += 1
        self._changed.set()
        self._replaced.set()

    def receive(self, data: dict) -> None:
        """An `ax.elements` payload: a full table, or `unchanged: true` saying
        the table it names still holds for a newer frame."""
        if data.get("unchanged") is True:
            t, seq, frame = self.latest, data.get("frame_seq"), data.get("frame")
            if t is not None and data.get("table") == t.table and _int(seq) is not None and frame == [t.width, t.height]:
                t.frame_seq = max(t.frame_seq, seq)
                self.received += 1
                self._changed.set()
            return
        self.put(parse_table(data))

    def clear(self) -> None:
        self.latest = None

    def for_frame(self, width: int, height: int) -> ElementTable | None:
        t = self.latest
        return t if t is not None and t.fits(width, height) else None

    async def next_table(self, previous: ElementTable | None) -> ElementTable:
        """Wait for new contents. An `unchanged` update only advances frame_seq."""
        while self.latest is None or self.latest is previous:
            self._replaced.clear()
            await self._replaced.wait()
        return self.latest

    async def wait_for(self, seq: int, width: int, height: int, timeout: float = 0.3) -> ElementTable | None:
        """The newest table for this frame size, waiting (bounded) for one
        read at or after frame `seq` when the newest is older."""
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while True:
            t = self.latest
            if t is not None and t.frame_seq >= seq:
                break
            left = end - loop.time()
            if left <= 0 or self.received == 0:
                break
            self._changed.clear()
            try:
                await asyncio.wait_for(self._changed.wait(), left)
            except TimeoutError:
                break
        return self.for_frame(width, height)
