"""A web page as one document: everything it says and everything that can be
pressed, in reading order, with the state of each option. Scrolled out of
view or not makes no difference: the page is read from the browser's
accessibility tree, not from the picture. About 60 ms for a large shop page."""
from __future__ import annotations

import time

from ..commands import quote

NAMES = ["AXRole", "AXSubrole", "AXValue", "AXTitle", "AXDescription", "AXEnabled", "AXChildren", "AXPosition", "AXSize",
         "AXPlaceholderValue", "AXExpanded"]
PRESS = {"AXButton", "AXLink", "AXRadioButton", "AXCheckBox", "AXPopUpButton", "AXMenuButton", "AXMenuItem", "AXTab",
         "AXDisclosureTriangle", "AXSlider", "AXIncrementor", "AXColorWell"}
TYPE = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
CHOICE = {"AXRadioButton", "AXCheckBox", "AXTab"}
WORD = {"AXPopUpButton": "menu", "AXMenuButton": "menu", "AXRadioButton": "option", "AXCheckBox": "checkbox", "AXTextArea": "textfield",
        "AXSearchField": "textfield", "AXComboBox": "textfield", "AXDisclosureTriangle": "button", "AXMenuItem": "menuitem"}
NAME_CHARS = 60  # a longer name is written in full once and pressed by its number
MAX_NODES = 12_000
_numbers: dict = {}  # (app, role, name, which of them) -> its number, the same on every read


def clean(v) -> str:
    if not isinstance(v, str):
        return ""
    return " ".join("".join(c if c.isprintable() else " " for c in v).replace("￼", " ").split())


def read(AS, web, pid: int, place, budget_s: float = 1.0):
    """(lines, controls, refs): the document, and its controls by number.
    `place(rect)` gives a rectangle in the frame's pixels, None off screen."""
    lines: list[tuple[str, int | None]] = []
    controls: dict[int, dict] = {}
    refs: dict = {}
    count: dict = {}
    para: list[str] = []
    seen, deadline = 0, time.monotonic() + budget_s

    def flush() -> None:
        text = " ".join(para).strip()
        para.clear()
        if text and (not lines or lines[-1][0] != text):
            lines.append((text, None))

    def words(elem, left: int = 40) -> str:
        """What stands in a control that has no name of its own."""
        out, queue = [], [elem]
        while queue and left:
            left -= 1
            err, v = AS.AXUIElementCopyMultipleAttributeValues(queue.pop(0), ["AXRole", "AXValue", "AXDescription", "AXChildren"], 0, None)
            if err or not v:
                continue
            if v[0] == "AXStaticText":
                out.append(clean(v[1]))
            elif v[0] == "AXImage":
                out.append(clean(v[2]))
            elif isinstance(v[3], (list, tuple)) or hasattr(v[3], "count"):
                queue = list(v[3]) + queue
        return " ".join(x for x in out if x)

    def walk(elem, depth: int) -> None:
        nonlocal seen
        seen += 1
        if seen > MAX_NODES or depth > 90 or time.monotonic() > deadline:
            return
        err, v = AS.AXUIElementCopyMultipleAttributeValues(elem, NAMES, 0, None)
        if err or not v:
            return
        role, sub = v[0], v[1]
        children = list(v[6]) if hasattr(v[6], "__len__") and not isinstance(v[6], str) else []
        if role == "AXStaticText":
            text = clean(v[2])
            if text:
                para.append(text)
            return
        if role == "AXHeading":
            name = clean(v[3]) or clean(v[4]) or words(elem)
            flush()
            if name:
                lines.append(("## " + name[:200], None))
            for c in children:  # a heading can hold the button that opens its section
                walk_controls(c, depth + 1)
            return
        if role in PRESS or role in TYPE:
            flush()
            control(elem, role, sub, v)
            return
        if role == "AXImage":
            return
        block = role not in ("AXGroup", "AXStaticText") or sub not in (None, "", "AXEmptyGroup") or len(children) > 1
        if block:
            flush()
        for c in children:
            walk(c, depth + 1)
        if block:
            flush()

    def walk_controls(elem, depth: int) -> None:
        err, v = AS.AXUIElementCopyMultipleAttributeValues(elem, NAMES, 0, None)
        if err or not v or depth > 90:
            return
        if v[0] in PRESS or v[0] in TYPE:
            control(elem, v[0], v[1], v)
        elif hasattr(v[6], "__len__") and not isinstance(v[6], str):
            for c in v[6]:
                walk_controls(c, depth + 1)

    def control(elem, role, sub, v) -> None:
        name = clean(v[3]) or clean(v[4]) or clean(v[9]) or (words(elem) if role not in TYPE else "")
        if not name and role not in TYPE:
            return
        rect = None
        try:
            ok1, p = AS.AXValueGetValue(v[7], AS.kAXValueCGPointType, None)
            ok2, s = AS.AXValueGetValue(v[8], AS.kAXValueCGSizeType, None)
            rect = (p.x, p.y, s.width, s.height) if ok1 and ok2 else None
        except Exception:
            pass
        box = place(rect) if rect else None
        key = (pid, role, name)
        count[key] = count.get(key, 0) + 1
        if len(_numbers) > 6000:
            _numbers.clear()
        n = _numbers.setdefault((*key, count[key]), 200 + len(_numbers))
        el = {"role": role, "title": name[:200], "page": True, **dict(zip("xywh", box or (0, 0, 1, 1)))}
        if box is None:
            el["off"] = True
        if v[5] is False or v[5] == 0 and not hasattr(v[5], "__len__"):
            el["enabled"] = False
        if sub == "AXSecureTextField":
            el["subrole"] = sub
        value = v[2]
        if role in CHOICE:
            el["chosen"] = str(value) in ("1", "True", "1.0")
        elif role in TYPE | {"AXPopUpButton", "AXSlider"} and sub != "AXSecureTextField" and clean(str(value) if isinstance(value, (int, float)) else value):
            el["value"] = clean(str(value))[:200]
        if v[10] is True or v[10] == 1 and not hasattr(v[10], "__len__"):
            el["open"] = True
        controls[n], refs[n] = el, elem
        lines.append(("", n))

    walk(web, 0)
    flush()
    return lines, controls, refs


def document(lines, controls: dict[int, dict]) -> list[str]:
    """The document's lines as the model reads them."""
    shared: dict[str, int] = {}
    for el in controls.values():
        k = el["title"].casefold()
        shared[k] = shared.get(k, 0) + 1
    out = []
    for text, n in lines:
        if n is None:
            out.append(text)
            continue
        el = controls[n]
        name, role = el["title"], el["role"]
        own = name and len(name) <= NAME_CHARS and shared[name.casefold()] == 1
        line = ("" if own else f"#{n} ") + WORD.get(role, role[2:].lower()) + (f" {quote(name)}" if name else "")
        if el.get("value") and el["value"] != name:
            line += " = " + quote(el["value"][:80])
        state = [w for w, on in (("chosen", el.get("chosen")), ("open", el.get("open")), ("greyed out", el.get("enabled") is False)) if on]
        out.append(line + (f" ({', '.join(state)})" if state else ""))
    return out


def open_choices(doc: list[str]) -> list[str]:
    """Headings whose options can be picked and none is, where controls
    further down are greyed out: what the page is waiting for."""
    groups: list[tuple[str, list[str]]] = [("", [])]
    for line in doc:
        if line.startswith("## "):
            groups.append((line[3:], []))
        elif " option " in f" {line}":
            groups[-1][1].append(line)
    grey = max((i for i, (_, o) in enumerate(groups) if o and all("greyed out" in x for x in o)), default=-1)
    out = []
    for head, options in groups[:max(0, grey)]:
        free = [x for x in options if "greyed out" not in x]
        if len(free) > 1 and not any("(chosen" in x for x in options):
            out.append(f'"{head[:60]}" ({"; ".join(x[:90] for x in free[:6])})')
    return out


def changes(before: list[str], now: list[str]) -> list[str] | None:
    """The lines of `now` that are new or different, each under its heading.
    None when it is another page."""
    old = set(before)
    new = [i for i, line in enumerate(now) if line not in old]
    if len(new) > 0.5 * len(now):
        return None
    out, told = [], None
    for i in new:
        head = next((k for k in range(i, -1, -1) if now[k].startswith("## ")), None)
        if head is not None and head != told and head != i:
            out.append(now[head])
        told = head
        out.append(now[i])
    left = set(now)
    gone = [line for line in dict.fromkeys(before) if line not in left and not any(line.split(" (")[0] == x.split(" (")[0] for x in out)]
    if gone:
        out.append("No longer there: " + "; ".join(line[:60] for line in gone[:8]) + (f" and {len(gone) - 8} more" if len(gone) > 8 else ""))
    return out
