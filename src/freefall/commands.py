"""Line-command grammar, incremental parser and validation.

One command per line; a line is executed as soon as its newline arrives.

    move X Y            click X Y [left|right|middle] [xN]     double X Y
    drag X1 Y1 X2 Y2    scroll X Y DX DY                        type "text"
    press KEY[+KEY]     hold KEY | release KEY                  wait MS
    hold mouse [left|right|middle] | release mouse
    inspect X Y W H     say "short spoken reply"                done "summary"
    task add "..." | task activate ID | task done ID | note "..."
    point "Click the Apply button"   (hand one mouse step to the pointer lane)
    open "Safari" | open "Downloads"  (open or bring forward an app, or open a
                                       folder; the client resolves the name)
    press #N | click #N  type #N "text"  focus #N   (act on element N of the
                                                     accessibility table)
    point X Y ["label"] | point #N ["label"]        (Guide: show, never act)
    circle X Y R    arrow X1 Y1 X2 Y2    highlight X Y W H    clear
                                                    (ink on the overlay; an
                                                     `ink ` prefix is accepted)

Coordinates are screenshot pixels. Element lines are valid only when the
parser has the element table the model was shown (`elements=`); the id must
be in it. They carry no coordinates: the client acts on the element itself. The parser is lenient with what models
actually write: bullets, numbering, backticks, code fences, commas between
numbers, `click(10, 20)` and smart quotes are accepted. Prose lines that do
not start with a verb are ignored (kept in `LineParser.prose`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Union

from .act.keys import MODIFIERS, normalize_key, parse_combo

INK_VERBS = {"circle", "arrow", "highlight", "clear"}
MARK_VERBS = {"circle", "underline", "arrow", "highlight", "sticky"}  # `circle "text on screen" "note"`: drawn around what it names
VERBS = {
    "move", "click", "double", "drag", "scroll", "type", "press", "hold", "release",
    "wait", "inspect", "say", "done", "task", "note", "point", "focus", "open", "ink", "think", "plan", "tick", "glide", "pace", "close", "select", "place", "find", "expect",
} | INK_VERBS | MARK_VERBS
VERB_ALIASES = {
    "doubleclick": "double", "double_click": "double", "dblclick": "double",
    "rightclick": "click", "right_click": "click", "mouse_move": "move", "hover": "move",
    "key": "press", "hotkey": "press", "keypress": "press", "sleep": "wait",
    "finish": "done", "write": "type",
}
# Commands that change the outside world (used by safety and timing).
# Element commands (internal verbs; the wire line is `press #N`, `type #N "..."`,
# `focus #N`). They act on an accessibility element by its id in the table.
ELEMENT_VERBS = {"el_press", "el_type", "el_focus"}
MUTATING = {"click", "double", "drag", "type", "press", "hold", "scroll", "glide", "open", "close", "select", "place"} | ELEMENT_VERBS
POINTER = {"move", "click", "double", "drag", "scroll", "inspect"}
# Guide mode shows, it never acts: `point X Y` (point_at), `point #N`
# (el_point) and ink only draw on the client's overlay.
SHOW_VERBS = {"point_at", "el_point"} | INK_VERBS
# Element-id lines the client resolves in its table (acting or not).
ELEMENT_REF_VERBS = ELEMENT_VERBS | {"el_point"}
# Lines with screenshot coordinates (grid conversion, stale checks).
COORD_VERBS = POINTER | {"point_at", "circle", "arrow", "highlight"}
# Everything Guide mode lets through. Anything else (including `open`) is
# refused in code (brain and client), so a verb added later is refused until
# it is listed here.
GUIDE_VERBS = {"say", "done", "note", "task", "wait", "inspect"} | SHOW_VERBS
PACES = {"fast": 0.4, "normal": 1.0, "careful": 1.5}  # how long movements take, against normal
STRING_VERBS = {"type", "say", "done", "note", "think", "plan", "tick", "pace", "close", "point", "open", "select", "find", "expect"}
PLACES = ("left", "right", "top", "bottom", "full", "center")
MAX_WAIT_MS = 10_000
MAX_TYPE_CHARS = 2_000
MAX_POINT_CHARS = 200
MAX_OPEN_CHARS = 200
MAX_LABEL_CHARS = 120
MAX_ELEMENT_ID = 100_000
_ELEMENT = re.compile(r"#(\d{1,6})\b(.*)$", re.S)
# `{read "Died"}` in a done or say: filled when the line runs with what the window
# says after that label, so a lookup ends in the reply that opens the page.
READ = re.compile(r"""\{\s*read\s+(?:"([^"{}]{1,80})"|'([^'{}]{1,80})')\s*\}""", re.I)
READ_OPEN = re.compile(r"\{\s*read\b", re.I)


def read_labels(text: str) -> list[str]:
    """The labels of the `{read "..."}` placeholders in `text`, in order."""
    return [(m.group(1) or m.group(2)).strip() for m in READ.finditer(text)]


def quote(text: str) -> str:
    """Double-quoted, with the escapes `_unquote` (and the Swift parser) read."""
    s = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
    return f'"{s}"'


def element_name(el: dict) -> str:
    """The element's visible name: title, label, placeholder, then id."""
    for k in ("title", "label", "placeholder", "id"):
        v = el.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def element_role(el: dict) -> str:
    """AXButton -> button, AXTextField -> textfield."""
    r = str(el.get("role") or "")
    return (r[2:] if r.startswith("AX") else r).lower() or "element"


def element_text(cmd: "Command") -> str:
    """What an element id stands for: `button "Send"` (name capped at 80
    characters), or "" for other commands. Role and name come from the
    target app, so callers treat this as untrusted app text."""
    el = cmd.args.get("element") if cmd.verb in ELEMENT_REF_VERBS else None
    if not el:
        return ""
    name = element_name(el)
    return f"{element_role(el)}{' ' + quote(name[:80]) if name else ''}"


def describe_command(cmd: "Command") -> str:
    """The line plus what an element id stands for, for the confirmation pill
    and logs: `press #12 (button "Send")`."""
    what = element_text(cmd)
    return f"{cmd.raw} ({what})" if what else cmd.raw


@dataclass
class Command:
    verb: str
    args: dict[str, Any]
    raw: str
    index: int = 0
    # The line as the model wrote it, when `raw` was rewritten (coordinates
    # converted from the model's grid). Shown back to that model.
    source: str | None = None

    def summary(self) -> str:
        return self.raw

    @property
    def as_written(self) -> str:
        return self.source or self.raw


@dataclass
class Rejected:
    raw: str
    reason: str
    index: int = 0


Parsed = Union[Command, Rejected]

_PREFIX = re.compile(r"^\s*(?:[-*•>]+\s*|\d+[.)]\s+|`+)?")
_NUM = r"-?\d+(?:\.\d+)?"
_SMART = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'"})


def _unquote(text: str) -> str:
    s = text.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1]
        out, i = [], 0
        while i < len(s):
            ch = s[i]
            if ch == "\\" and i + 1 < len(s):
                nxt = s[i + 1]
                out.append({"n": "\n", "t": "\t", '"': '"', "'": "'", "\\": "\\"}.get(nxt, "\\" + nxt))
                i += 2
                continue
            out.append(ch)
            i += 1
        return "".join(out)
    return s


def _unterminated_quote(text: str) -> bool:
    """True when `text` opens a quote that never closes (a cut-off line)."""
    s = text.strip()
    if not s or s[0] not in "\"'":
        return False
    i = 1
    while i < len(s):
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == s[0]:
            return False
        i += 1
    return True


def _clean(line: str) -> str:
    s = line.translate(_SMART).strip()
    s = _PREFIX.sub("", s, count=1)
    s = re.sub(r"<\|im\w*\|?>?\s*$", "", s).strip()  # the model's own end mark, half written
    s = s if re.match(r"press\s+\S*\+`$", s, re.I) else s.rstrip("`").strip()  # cmd+` is a key, not markup
    if re.match(r"(press|select|find|open|focus|scroll to)\s+\"", s) and s.count('"') == 1:
        s += '"'  # the closing quote of a name got lost; for text to type that would mean a cut
    # click(10, 20) / click 10,20 -> click 10 20
    s = re.sub(r"^([A-Za-z_]+)\((.*)\)\s*;?$", r"\1 \2", s)
    s = re.sub(r"^(type\s+(?:in|into)|set|focus)\s+(?:[a-z]+\s+)?(#\d{1,6})(?=\s|$)", r'\1 "\2"', s)
    if m := re.match(r'^set\s+"?(?:mac|system|output|mac output|computer)\s+volume"?\s+(?:to\s+)?"?(\d{1,3})\s*%?"?\s*$', s, re.I):
        return f'open "volume: {m[1]}"'
    # set "Volume" 30: what `type in` does for a field, for a slider or dial
    return re.sub(r'^set\s+("[^"]{1,120}")\s+(?:to\s+)?"?(-?\d+(?:\.\d+)?)\s*%?"?\s*$', r'type in \1 "\2"', s)


def _nums(tokens: list[str], n: int) -> list[int] | None:
    if len(tokens) < n:
        return None
    out = []
    for t in tokens[:n]:
        if not re.fullmatch(_NUM, t):
            return None
        value = float(t)
        if not -(2**31) <= value <= 2**31 - 1:
            return None
        out.append(round(value))
    return out


def _label(tail: str) -> str | None:
    """An optional quoted label after a point: "" when absent, None when the
    tail is not one short quoted string."""
    tail = tail.strip()
    if tail.startswith(":"):
        tail = tail[1:].strip()
    if not tail:
        return ""
    if not (len(tail) >= 2 and tail[0] in "\"'" and tail[-1] == tail[0]):
        return None
    text = " ".join(_unquote(tail).split())
    if len(text) > MAX_LABEL_CHARS or not text.isprintable():
        return None
    return text


def _element_line(verb: str, verb_raw: str, verb_word: str, rest: str, raw: str, index: int, elements) -> Parsed | None:
    """`press #N`, `click #N`, `type #N "text"`, `focus #N`, `point #N "label"`."""

    def bad(reason: str) -> Rejected:
        return Rejected(raw=raw, reason=reason, index=index)

    m = _ELEMENT.match(rest)
    if not m:
        return None if verb_word[0].isupper() else bad(f"{verb} needs #N (an element id from the table)")
    n, tail = int(m.group(1)), m.group(2).strip()
    if not 1 <= n <= MAX_ELEMENT_ID:
        return bad(f"no element #{n} in the table")
    text = None
    label = None
    # The list's own wording, copied whole: `press #579 link "Mac"`. The name must be that control's.
    if verb in {"press", "click", "focus"} and (said := re.fullmatch(r'([a-z]+)(?:\s+"(.*)")?(?:\s+@\d+,\d+)?', tail)) and said.group(1) not in {"left", "right", "middle", "x2", "x3"}:
        el = elements.get(n) if elements is not None else None
        name = " ".join((said.group(2) or "").split()).casefold()
        if isinstance(el, dict) and said.group(1) and (not name or " ".join(element_name(el).split()).casefold().startswith(name.rstrip("\u2026."))):
            tail = ""
        elif isinstance(el, dict):
            return bad(f"#{n} is now {element_role(el)} {quote(element_name(el)[:60])}, not what you wrote")
    if verb == "point":
        label = _label(tail)
        if label is None:
            return bad('point #N takes an optional quoted label: point #N "label"')
        kind = "el_point"
    elif verb in {"press", "click"}:
        if verb_raw in {"rightclick", "right_click"} or tail:
            return bad("press #N takes no options; use coordinates for right or multiple clicks")
        kind = "el_press"
    elif verb == "focus":
        if tail:
            return bad("focus #N takes no options")
        kind = "el_focus"
    else:
        if tail.startswith(":"):
            tail = tail[1:].strip()
        if not (len(tail) >= 2 and tail[0] in "\"'" and tail[-1] == tail[0]):
            return bad('type #N needs quoted text: type #N "text"')
        text = _unquote(tail)
        if not text:
            return bad("type needs text")
        if len(text) > MAX_TYPE_CHARS:
            return bad(f"type text longer than {MAX_TYPE_CHARS} chars")
        kind = "el_type"
    if elements is None:
        return bad("no element table this turn; use coordinates")
    el = elements.get(n)
    if not isinstance(el, dict):
        return bad(f"no element #{n} in the table")
    if kind not in {"el_focus", "el_point"} and el.get("enabled") is False:
        if getattr(elements, "late", False) and element_name(el):
            # The step before it may be what enables it: looked up again when its turn comes.
            args = {"el": 0, "element": {**el, "number": n if el.get("page") else 0}, "table": None}
            if kind == "el_type":
                args["text"] = text
            return Command(kind, args, f"{'type' if kind == 'el_type' else 'press'} {quote(element_name(el)[:60])}", index, source=raw)
        return bad(f"element #{n} is disabled")
    args: dict[str, Any] = {"el": n, "element": el, "table": getattr(elements, "table", None)}
    if kind == "el_point":
        args["label"] = label or element_name(el)[:MAX_LABEL_CHARS]
        line = f"point #{n}" + (f" {quote(label)}" if label else "")
    elif text is None:
        line = f"{'focus' if kind == 'el_focus' else 'press'} #{n}"
    else:
        args["text"] = text
        line = f"type #{n} {quote(text)}"
    return Command(kind, args, line, index, source=raw if raw != line else None)


_NAMED = re.compile(r'"([^"]{1,200})"\s*$')
_NAMED_TYPE = re.compile(r'(?:in|into)\s+"([^"]{1,200})"\s*:?\s*(".*")\s*$', re.S)


class _NothingYet:
    """A window whose controls are not read yet."""

    late = True

    def find(self, _name: str, _kind: str) -> list[int]:
        return []

    def get(self, _n: int) -> None:
        return None


ADDRESS_BAR = re.compile(r"(?:the\s+)?(?:(?:web\s+)?address|url|location|smart\s+search|search\s+or\s+enter\s+website\s+name)(?:\s+(?:and\s+search\s+)?(?:bar|field|box))?", re.I)
ADDRESS_NAMES = ("smart search field", "Address and search bar", "Search or enter website name", "Address", "URL")


def _named_line(verb: str, rest: str, raw: str, index: int, elements) -> Parsed | None:
    """`press "Equals"`, `type in "Search" "tea"`, `focus "Search"`: an element
    by its name. None when the line is not of this form."""
    if elements is None:
        if verb != "type" or not _NAMED_TYPE.match(rest):
            return None
        elements = _NothingYet()  # `type in "Search" "tea"` before any list: the field is looked up when its turn comes
    rest = re.sub(r'^(in\s+|into\s+)?[a-z]{3,20}\s+(?=["#]\S)', r"\1", rest)  # the list's own wording
    if verb != "type":
        rest = re.sub(r'^"([^"]{1,90})"\s+(?:of|in|for)\s+(?:row\s+)?"([^"]{1,100})"\s*$', r'"\1 of \2"', rest)  # the button of that row
    if verb == "type":
        m = _NAMED_TYPE.match(rest)
        if not m:
            if re.match(r'(?:in|into)\s+"[^"]*"\s*$', rest):  # never type the words `in "1"` into the app
                return Rejected(raw=raw, reason='type in "Field" needs the text too: type in "Field" "text". '
                                'To push a button write press "Name"', index=index)
            return None
        name, tail = m.group(1), " " + m.group(2)
        kind = "el_type"
    else:
        m = _NAMED.match(rest)
        if not m:
            return None
        name, tail = m.group(1), ""
        kind = "el_focus" if verb == "focus" else "el_press"
    by_id = re.fullmatch(r"#(\d{1,6})", name.strip())  # `type in "#6" "tea"`
    menu = " > " in name and kind == "el_press"
    hits = [int(by_id.group(1))] if by_id else [] if menu else elements.find(name, kind)
    if not hits and not by_id and ADDRESS_BAR.fullmatch(name.strip()):
        # Each browser names its address bar its own way ("smart search field" in Safari,
        # "Address and search bar" in Chrome): "Address" for any of them, not a wasted turn.
        for other in ADDRESS_NAMES:
            if len(found := elements.find(other, kind)) == 1:
                hits = found
                break
    if len(hits) > 1 and kind == "el_press" and (mine := getattr(elements, "in_row", lambda *a: None)(name, kind, getattr(elements, "chosen", ""))):
        hits = [mine]  # it has just gone to that row
    if kind == "el_press" and hasattr(elements, "own"):
        hits = elements.own(hits)
    if len(hits) == 1 and kind == "el_press" and (elements.get(hits[0]) or {}).get("role") == "AXRow":
        elements.chosen = " ".join(name.replace("\ufffc", " ").split())
    if len(hits) == 1:
        got = _element_line(verb, verb, verb, f"#{hits[0]}{tail}", raw, index, elements)
        if isinstance(got, Command):
            got.source = raw
        return got
    if len(hits) > 1 and not by_id and len(inside := [h for h in hits if (elements.get(h) or {}).get("sheet")]) == 1:
        hits = inside  # one of them is in the dialog in front: that is the one meant
    if len(hits) == 1:
        got = _element_line(verb, verb, verb, f"#{hits[0]}{tail}", raw, index, elements)
        if isinstance(got, Command):
            got.source = raw
        return got
    if hits and kind == "el_press" and all((elements.get(h) or {}).get("role") == "AXLink" for h in hits):
        # Links of one name on a page: menu, logo and text lead to the same place. The first in view.
        first = next((h for h in hits if not elements.get(h).get("off")), hits[0])
        got = _element_line(verb, verb, verb, f"#{first}", raw, index, elements)
        if isinstance(got, Command):
            got.source = raw
        return got
    if hits:
        rows = all(elements.row_of(h) is not None for h in hits) if hasattr(elements, "row_of") else True
        of = [w for w in (elements.whose(h) for h in hits[:8]) if w] if hasattr(elements, "whose") and rows else []
        if not of and hasattr(elements, "places"):
            return Rejected(raw=raw, reason=f"{len(hits)} elements are called {quote(name)}. Say which by its number: {elements.places(hits)}", index=index)
        how = f'say which: press {quote(name)} of {quote(of[0])}' + (f" (there is one of: {', '.join(map(quote, of[1:]))})" if of[1:] else "") if of else "use #N from the list"
        return Rejected(raw=raw, reason=f"{len(hits)} elements are called {quote(name)}: {how}", index=index)
    if not getattr(elements, "late", False):
        return Rejected(raw=raw, reason=f"no element called {quote(name)} in the list", index=index)
    # Not on screen yet: the executor looks it up when this step's turn comes.
    el = {"role": "AXTextField" if kind == "el_type" else "AXButton", "title": name, "x": 0, "y": 0, "w": 1, "h": 1}
    args: dict[str, Any] = {"el": 0, "element": el, "table": None}
    if kind == "el_type":
        args["text"] = _unquote(tail.strip())
        if not args["text"] or len(args["text"]) > MAX_TYPE_CHARS:
            return Rejected(raw=raw, reason="type needs text of a sensible length", index=index)
    return Command(kind, args, raw, index)


def _ink_line(verb: str, verb_word: str, rest: str, raw: str, index: int, in_bounds) -> Parsed | None:
    """`circle X Y R`, `arrow X1 Y1 X2 Y2`, `highlight X Y W H`, `clear`.
    A line that does not start with a number ("Circle the total") is prose."""

    def bad(reason: str) -> Rejected:
        return Rejected(raw=raw, reason=reason, index=index)

    if verb == "clear":
        return Command("clear", {}, raw, index) if not rest else None
    tokens = [t for t in re.split(r"[\s,]+", rest) if t]
    if not tokens or not re.match(_NUM, tokens[0]):
        return None
    n = {"circle": 3, "arrow": 4, "highlight": 4}[verb]
    v = _nums(tokens, n)
    if v is None or len(tokens) != n:
        return bad({"circle": "circle needs X Y R", "arrow": "arrow needs X1 Y1 X2 Y2",
                    "highlight": "highlight needs X Y W H"}[verb])
    if verb == "circle":
        if not in_bounds(v[0], v[1]):
            return bad(f"circle centre {v[0]},{v[1]} outside screenshot")
        if v[2] <= 0:
            return bad("circle needs a positive R")
        return Command("circle", {"x": v[0], "y": v[1], "r": v[2]}, raw, index)
    if verb == "arrow":
        if not (in_bounds(v[0], v[1]) and in_bounds(v[2], v[3])):
            return bad("arrow point outside screenshot")
        if (v[0], v[1]) == (v[2], v[3]):
            return bad("arrow needs two different points")
        return Command("arrow", {"x1": v[0], "y1": v[1], "x2": v[2], "y2": v[3]}, raw, index)
    if not in_bounds(v[0], v[1]):
        return bad(f"highlight corner {v[0]},{v[1]} outside screenshot")
    if v[2] <= 0 or v[3] <= 0:
        return bad("highlight needs positive W H")
    return Command("highlight", {"x": v[0], "y": v[1], "w": v[2], "h": v[3]}, raw, index)


def parse_line(line: str, *, width: int | None = None, height: int | None = None, index: int = 0,
               elements=None) -> Parsed | None:
    """Parse one line. Returns None for blank lines and prose.

    `elements`: the element table the model was shown this turn (anything
    with `.get(n) -> dict`, optionally `.table` for its id). Without it,
    element lines are rejected so the model falls back to coordinates.
    """
    s = _clean(line)
    if not s or s.startswith("#") or s.startswith("//"):
        return None
    s = re.sub(r'""([^"]+)""', r'"\1"', s)  # press ""Name"": the name, quoted once
    m = re.match(r"([A-Za-z_]+)\b(.*)$", s)
    if not m:
        return None
    verb = m.group(1).lower()
    rest = m.group(2).strip()
    verb_raw = verb
    verb = VERB_ALIASES.get(verb, verb)
    if verb not in VERBS:
        return None
    # A capitalised prose sentence like "Move the mouse to..." has no numbers;
    # treat verb lines that clearly aren't commands as prose, not errors.
    raw = s

    def bad(reason: str) -> Rejected:
        return Rejected(raw=raw, reason=reason, index=index)

    def in_bounds(x: int, y: int) -> bool:
        if width is None or height is None:
            return x >= 0 and y >= 0
        return 0 <= x < width and 0 <= y < height

    if verb == "ink":
        sub = re.match(r"([A-Za-z_]+)\b(.*)$", rest)
        if not sub or sub.group(1).lower() not in INK_VERBS:
            return None if m.group(1)[0].isupper() else bad("ink needs circle, arrow, highlight or clear")
        verb, rest = sub.group(1).lower(), sub.group(2).strip()

    if verb in {"circle", "underline", "arrow"} and re.match(r"#\d+(\s+\"|$)", rest):
        rest = re.sub(r"^(#\d+)", r'"\1"', rest)
    if verb in MARK_VERBS and (rest.startswith('"') or verb in {"underline", "sticky"}):
        words = re.findall(r'"((?:[^"\\]|\\.)*)"', rest)
        if not words or not words[0].strip():
            return bad(f'{verb} needs a quoted text: {verb} "what it says on screen"')
        if verb == "sticky":
            return Command("sticky", {"text": _unquote('"' + words[0] + '"')[:240]}, raw, index)
        return Command("mark", {"kind": verb, "find": _unquote('"' + words[0] + '"')[:200], "label": _unquote('"' + words[1] + '"')[:90] if len(words) > 1 else ""}, raw, index)

    if verb in {"press", "click", "type", "focus"} and '"' in rest:
        named = _named_line(verb, rest, raw, index, elements)
        if named is not None:
            return named

    if verb == "scroll" and (m3 := re.fullmatch(r"(down|up|left|right)\s+x\d+", rest.strip(), re.I)):
        rest = m3.group(1)  # how the steps so far are told back; one at a time, then look
    if verb == "click" and (m3 := re.fullmatch(r"(\d{3,})[\s,]+\1", rest.strip())) and int(m3.group(1)) % 50 and elements is not None and elements.get(int(m3.group(1))):
        rest = "#" + m3.group(1)  # "click 274 274": the number of a control, not a place
    if verb == "focus" or (verb in {"press", "click", "type", "point"} and rest.startswith("#")):
        return _element_line(verb, verb_raw, m.group(1), rest, raw, index, elements)

    if verb == "point" and re.match(_NUM, rest):
        # Guide mode: show a place (the pointer overlay flies there with a label).
        pm = re.match(rf"({_NUM})[\s,]+({_NUM})(.*)$", rest, re.S)
        xy = _nums([pm.group(1), pm.group(2)], 2) if pm else None
        if xy is None:
            return bad('point needs X Y: point X Y "label"')
        if not in_bounds(*xy):
            return bad(f"point {xy[0]},{xy[1]} outside screenshot")
        label = _label(pm.group(3))
        if label is None:
            return bad('point X Y takes an optional quoted label: point X Y "label"')
        return Command("point_at", {"x": xy[0], "y": xy[1], "label": label}, raw, index)

    if verb == "place":
        m2 = re.fullmatch(r'"([^"]{1,120})"\s+(?:on\s+the\s+)?([a-z]+)(?:\s+half)?(?:\s+(?:of|on)\s+(?:the\s+)?(main|second|other)(?:\s+screen)?)?', rest.strip(), re.I)
        if not m2 or m2.group(2).lower() not in PLACES:
            return bad('place needs an app and where: place "Notes" left (or right, top, bottom, full, center; add on second screen)')
        return Command("place", {"text": m2.group(1), "where": m2.group(2).lower(), "screen": (m2.group(3) or "").lower()}, raw, index)

    if verb in INK_VERBS:
        return _ink_line(verb, m.group(1), rest, raw, index, in_bounds)

    if verb in STRING_VERBS:
        quoted = len(rest) >= 2 and rest[0] in "\"'" and rest[-1] == rest[0]
        if not quoted and m.group(1)[0].isupper():
            return None  # "Type the query into..." is prose, not a command
        if rest.startswith(":"):
            rest = rest[1:].strip()
        if _unterminated_quote(rest):
            return bad("unterminated quoted string")
        text = _unquote(rest)
        if verb == "pace" and text.strip().lower() not in PACES:
            return bad("pace is fast, normal or careful")
        if verb == "expect" and not (text.strip() and len(text) <= 120):
            return bad("expect needs a short text the window will show, such as a title or a result")
        if verb == "find" and not (text.strip() and len(text) <= 120):
            return bad("find needs a word or two to look for")
        if verb in {"done", "say"} and READ_OPEN.search(text):
            if len(READ_OPEN.findall(text)) != len(READ.findall(text)) or not all(read_labels(text)):
                return bad('read needs the label the page shows before the value, in quotes: {read "Died"}')
            return Command(verb, {"text": text, "reads": read_labels(text)}, raw, index)
        if verb == "select" and not 0 < len(text) <= 2000:
            return bad("select needs the words to select")
        if verb == "close" and not (text.strip() and len(text) <= MAX_OPEN_CHARS and text.isprintable()):
            return bad("close needs the name of an app or a window title")
        if verb in {"type"} and not text:
            return bad("type needs text")
        if verb == "type" and len(text) > MAX_TYPE_CHARS:
            return bad(f"type text longer than {MAX_TYPE_CHARS} chars")
        if verb == "point" and not (text.strip() and len(text) <= MAX_POINT_CHARS and text.isprintable()):
            return bad(f"point needs one short instruction (1-{MAX_POINT_CHARS} printable chars)")
        if verb == "open" and not (text.strip() and len(text) <= MAX_OPEN_CHARS and text.isprintable()):
            return bad(f"open needs an app or folder name (1-{MAX_OPEN_CHARS} printable chars)")
        if verb == "open" and (m := re.fullmatch(r'-a\s+(?:"([^"]+)"|(\S+))\s+"?([^"]+?)"?\s*', text)):
            return Command(verb, {"text": m.group(3), "app": m.group(1) or m.group(2)}, raw, index)  # open -a TextEdit file, as in a shell
        if verb == "open" and (m := re.fullmatch(r'"([^"]+)"\s+(?:in|with)\s+"?([^"]{1,60}?)"?\s*', text)):
            return Command(verb, {"text": m.group(1), "app": m.group(2)}, raw, index)  # open "page" in Safari
        return Command(verb, {"text": text}, raw, index)

    tokens = [t for t in re.split(r"[\s,]+", rest) if t]

    if verb in {"move", "double"}:
        xy = _nums(tokens, 2)
        if xy is None:
            return bad(f"{verb} needs X Y") if tokens and re.match(_NUM, tokens[0]) else None
        if not in_bounds(*xy):
            return bad(f"point {xy[0]},{xy[1]} outside screenshot")
        return Command(verb, {"x": xy[0], "y": xy[1]}, raw, index)

    if verb == "click":
        xy = _nums(tokens, 2)
        if xy is None:
            return bad("click needs X Y") if tokens and re.match(_NUM, tokens[0]) else None
        if not in_bounds(*xy):
            return bad(f"point {xy[0]},{xy[1]} outside screenshot")
        button = "right" if verb_raw in {"rightclick", "right_click"} else "left"
        count = 1
        for t in tokens[2:]:
            tl = t.lower().strip("[]")
            if tl in {"left", "right", "middle"}:
                button = tl
            elif re.fullmatch(r"x[1-3]", tl):
                count = int(tl[1:])
            else:
                return bad(f"unknown click option {t!r}")
        if not 1 <= count <= 3:
            return bad("click count must be 1-3")
        return Command("click", {"x": xy[0], "y": xy[1], "button": button, "count": count}, raw, index)

    if verb == "drag":
        v = _nums(tokens, 4)
        if v is None:
            return bad("drag needs X1 Y1 X2 Y2")
        if not (in_bounds(v[0], v[1]) and in_bounds(v[2], v[3])):
            return bad("drag point outside screenshot")
        return Command("drag", {"x1": v[0], "y1": v[1], "x2": v[2], "y2": v[3]}, raw, index)

    if verb == "scroll" and (m := re.fullmatch(r'(down|up|left|right|to)\b\s*(\d{1,5})?\s*(?:in\s+|over\s+)?("(?:.+)")?', rest.strip(), re.I)):
        way, find = m.group(1).lower(), (m.group(3) or "").strip('"')
        if way == "to" and not find:
            return bad('scroll to needs a text: scroll to "Tech Specs"')
        return Command("glide", {"way": way, "px": int(m.group(2) or 0), "find": find}, raw, index)
    if verb == "scroll":
        v = _nums(tokens, 4)
        if v is None:
            return bad("scroll needs X Y DX DY")
        if not in_bounds(v[0], v[1]):
            return bad("scroll point outside screenshot")
        return Command("scroll", {"x": v[0], "y": v[1], "dx": v[2], "dy": v[3]}, raw, index)

    if verb == "inspect":
        v = _nums(tokens, 4)
        if v is None:
            return bad("inspect needs X Y W H")
        if v[2] <= 0 or v[3] <= 0:
            return bad("inspect needs positive W H")
        return Command("inspect", {"x": v[0], "y": v[1], "w": v[2], "h": v[3]}, raw, index)

    if verb == "press":
        if not tokens:
            return bad("press needs KEY[+KEY]")
        combo = parse_combo(rest.replace(" ", "")) if "+" in rest else parse_combo(tokens[0])
        if combo is None:
            if rest[:1] == '"':
                return bad(f"no control called {rest} is there now; if you see it in a picture, click it there")
            return bad(f"unknown key in {rest!r}")
        return Command("press", {"keys": combo}, raw, index)

    if verb in {"hold", "release"}:
        if not tokens:
            return bad(f"{verb} needs KEY")
        if tokens[0].lower() == "mouse":
            # hold mouse [left|right|middle] / release mouse: press or release a
            # button at the current pointer (pair with move for drags).
            button = tokens[1].lower() if len(tokens) > 1 else "left"
            if button not in {"left", "right", "middle"}:
                return bad(f"unknown mouse button {tokens[1]!r}")
            return Command(verb, {"key": "mouse", "button": button, "modifier": False}, raw, index)
        key = normalize_key(tokens[0])
        if key is None:
            if verb == "release" and tokens[0].lower() == "all":
                return Command("release", {"key": "all"}, raw, index)
            return bad(f"unknown key {tokens[0]!r}")
        return Command(verb, {"key": key, "modifier": key in MODIFIERS}, raw, index)

    if verb == "wait":
        v = _nums(tokens, 1) if tokens else [1000]  # wait alone: a second
        if v is None:
            return bad("wait needs MS")
        if 0 < v[0] <= 30:
            v = [v[0] * 1000]  # "wait 2" is two seconds, not two milliseconds
        if not 0 <= v[0] <= MAX_WAIT_MS:
            return bad(f"wait must be 0-{MAX_WAIT_MS} ms")
        return Command("wait", {"ms": v[0]}, raw, index)

    if verb == "task":
        sub, _, tail = rest.partition(" ")
        sub = sub.lower()
        if sub == "add":
            if _unterminated_quote(tail):
                return bad("unterminated quoted string")
            text = _unquote(tail)
            if not text:
                return bad("task add needs text")
            return Command("task", {"op": "add", "text": text}, raw, index)
        if sub in {"activate", "done"}:
            tid = tail.strip().strip('"')
            if not re.fullmatch(r"[0-9]{1,18}", tid):
                return bad(f"task {sub} needs a numeric ID")
            return Command("task", {"op": sub, "id": int(tid)}, raw, index)
        return bad("task needs add|activate|done")

    return None


# --------------------------------------------------------------- coordinates
# How a model writes X and Y. "pixels": screenshot pixels (the grammar's
# native space). "norm1000": a 0-1000 grid over the screenshot, x then y,
# which Gemini models use whatever the prompt says. Lines in "norm1000" are
# validated on the grid, then converted to the frame's pixels (the whole
# display or the app crop, whichever the frame is) and rewritten, so the
# safety gate, the logs and the client only ever see pixels.
PIXELS, NORM1000 = "pixels", "norm1000"
COORDINATE_SPACES = (PIXELS, NORM1000)
GRID = 1000


def grid_to_px(value: int, size: int) -> int:
    """0-1000 grid -> [0, size - 1] pixels (same rule as Gemini computer use)."""
    v = max(0, min(GRID - 1, value))
    return max(0, min(size - 1, int(v / GRID * size)))


def grid_len_to_px(value: int, size: int) -> int:
    """A width or height on the grid -> pixels, at least 1."""
    return max(1, round(max(0, min(GRID, value)) / GRID * size))


def format_command(cmd: Command) -> str:
    """Canonical line for a pointer command (used after a coordinate change)."""
    a = cmd.args
    if cmd.verb in {"move", "double"}:
        return f"{cmd.verb} {a['x']} {a['y']}"
    if cmd.verb == "click":
        tail = f" {a['button']}" + (f" x{a['count']}" if a["count"] > 1 else "")
        return f"click {a['x']} {a['y']}{tail}"
    if cmd.verb == "drag":
        return f"drag {a['x1']} {a['y1']} {a['x2']} {a['y2']}"
    if cmd.verb == "scroll":
        return f"scroll {a['x']} {a['y']} {a['dx']} {a['dy']}"
    if cmd.verb in {"inspect", "highlight"}:
        return f"{cmd.verb} {a['x']} {a['y']} {a['w']} {a['h']}"
    if cmd.verb == "point_at":
        return f"point {a['x']} {a['y']}" + (f" {quote(a['label'])}" if a.get("label") else "")
    if cmd.verb == "circle":
        return f"circle {a['x']} {a['y']} {a['r']}"
    if cmd.verb == "arrow":
        return f"arrow {a['x1']} {a['y1']} {a['x2']} {a['y2']}"
    return cmd.raw


def grid_to_frame(cmd: Command, width: int, height: int) -> Command:
    """Convert a command written on the 0-1000 grid to frame pixels.

    Points, inspect and highlight sizes are scaled; a circle's radius is
    scaled by the mean of the frame's width and height (the grid stretches
    the two axes differently). Scroll amounts (DX DY) stay as they are, since
    the grammar defines them as an amount to scroll, not a place.
    """
    if cmd.verb not in COORD_VERBS:
        return cmd
    a = dict(cmd.args)
    for kx, ky in (("x", "y"), ("x1", "y1"), ("x2", "y2")):
        if kx in a:
            a[kx], a[ky] = grid_to_px(a[kx], width), grid_to_px(a[ky], height)
    if cmd.verb in {"inspect", "highlight"}:
        a["w"], a["h"] = grid_len_to_px(a["w"], width), grid_len_to_px(a["h"], height)
    if cmd.verb == "circle":
        a["r"] = grid_len_to_px(a["r"], round((width + height) / 2))
    out = Command(cmd.verb, a, cmd.raw, cmd.index, source=cmd.raw)
    out.raw = format_command(out)
    return out


@dataclass
class LineParser:
    """Feed streamed text; get complete, validated commands back immediately.

    `width`/`height` are the frame's pixel size. With `space="norm1000"` the
    model's numbers are read on a 0-1000 grid and converted to that size.
    """

    width: int | None = None
    height: int | None = None
    buffer: str = ""
    count: int = 0
    in_fence: bool = False
    open_lines: list[str] = field(default_factory=list)  # a quoted text whose end has not come yet
    prose: list[str] = field(default_factory=list)
    space: str = PIXELS
    elements: Any = None  # the element table shown to the model this turn

    def __post_init__(self) -> None:
        if self.space not in COORDINATE_SPACES:
            raise ValueError(f"unknown coordinate space {self.space!r}; use one of {COORDINATE_SPACES}")
        if self.space == NORM1000 and not (self.width and self.height and self.width > 0 and self.height > 0):
            # Without the frame size, grid points cannot be converted and
            # would reach the client as if they were pixels.
            raise ValueError(f"{NORM1000} needs the frame width and height, got {self.width}x{self.height}")

    def feed(self, chunk: str) -> list[Parsed]:
        self.buffer += chunk
        out: list[Parsed] = []
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            out.extend(self._whole(line))
        return out

    def _whole(self, line: str) -> list[Parsed]:
        """Text to type may hold real line breaks: keep its lines together
        until the quote closes. A line with quotes of its own is another step,
        so then the quote was forgotten and every line stands alone."""
        quotes = len(re.findall(r'(?<!\\)"', line))
        if not self.open_lines:
            if quotes % 2 and re.match(r"\s*(type|write|say|done|note)\b", line, re.I) and not self.in_fence:
                self.open_lines = [line]
                return []
            return self._line(line)
        if quotes == 0 and len(self.open_lines) < 200:
            self.open_lines.append(line)
            return []
        lines, self.open_lines = [*self.open_lines, line], []
        if quotes == 1 and line.rstrip().endswith('"'):
            return self._line("\\n".join(x if i == len(lines) - 1 else x.rstrip("\r") for i, x in enumerate(lines)))
        return [p for x in lines for p in self._line(x)]

    def flush(self) -> list[Parsed]:
        line, self.buffer = self.buffer, ""
        out = self._whole(line) if line.strip() else []
        left, self.open_lines = self.open_lines, []
        return out + [p for x in left for p in self._line(x)]

    def _line(self, line: str) -> list[Parsed]:
        stripped = line.strip()
        if stripped.startswith("```"):
            self.in_fence = not self.in_fence
            rest = stripped.lstrip("`").strip()
            # ```text  -> language tag, ignore; ```click 1 2``` -> command
            if not rest or re.fullmatch(r"[A-Za-z0-9_-]+", rest) and rest.lower() not in VERBS:
                return []
            line = rest
        if self.space == NORM1000:
            # Validate on the grid (0..1000 inclusive), then convert.
            p = parse_line(line, width=GRID + 1, height=GRID + 1, index=self.count, elements=self.elements)
            if isinstance(p, Command):
                p = grid_to_frame(p, self.width, self.height)
        else:
            p = parse_line(line, width=self.width, height=self.height, index=self.count, elements=self.elements)
        if p is None:
            if stripped:
                self.prose.append(stripped)
            return []
        if isinstance(p, Command) and p.verb == "open" and getattr(self.elements, "late", False):
            # From here on the reply is about another app: "Search" is the one over
            # there, not the one in the window the model saw when it wrote this.
            t = self.elements
            self.elements = type(t)(t.table, t.frame_seq, t.width, t.height, {}, late=True)
        self.count += 1
        return [p]


def parse_all(text: str, *, width: int | None = None, height: int | None = None, space: str = PIXELS,
              elements=None) -> list[Parsed]:
    p = LineParser(width=width, height=height, space=space, elements=elements)
    return p.feed(text) + p.flush()


def coordinate_space(provider, override: str | None = None) -> str:
    """The space a planner writes coordinates in: `override` (config) when it
    names a space, else the provider's own `coordinate_space`, else pixels."""
    if override and override != "auto":
        if override not in COORDINATE_SPACES:
            raise ValueError(f"unknown coordinate space {override!r}; use auto or one of {COORDINATE_SPACES}")
        return override
    space = getattr(provider, "coordinate_space", PIXELS)
    return space if space in COORDINATE_SPACES else PIXELS


def model_space(model: str) -> str:
    """Convention by model id, for adapters that serve many vendors' models.

    Gemini models, and Qwen from Qwen3 on (the Freefall-trained Qwen4
    included), point on a 0-1000 grid; Qwen2/2.5-VL answer in pixels."""
    m = model.lower()
    qwen_grid = "qwen" in m and not re.search(r"qwen[-_ ]?(1|2)(\D|$)", m)
    return NORM1000 if "gemini" in m or qwen_grid else PIXELS
