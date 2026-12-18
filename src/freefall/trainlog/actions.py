"""Parse a model reply (Freefall's command language) into structured actions.

This parser works offline, without the element table the brain had: named
lines (`press "Send"`, `type in "Search" "tea"`) keep the name as `target`,
and coordinate lines keep their numbers as written, which for Freefall's
local models is the 0-1000 grid over the screenshot.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# Verbs as the model writes them (NATIVE_PROMPT and commands.VERBS), plus aliases.
KNOWN = {
    "move", "click", "double", "drag", "scroll", "type", "press", "hold", "release", "wait", "inspect",
    "say", "done", "task", "note", "point", "focus", "open", "think", "plan", "tick", "glide", "pace",
    "close", "select", "place", "find", "expect", "set", "circle", "underline", "arrow", "highlight",
    "sticky", "clear", "ink",
}
ALIASES = {
    "doubleclick": "double", "double_click": "double", "dblclick": "double", "rightclick": "click",
    "right_click": "click", "mouse_move": "move", "hover": "move", "key": "press", "hotkey": "press",
    "keypress": "press", "sleep": "wait", "finish": "done", "write": "type",
}
# Verbs that change something on the Mac (mirrors commands.MUTATING, by written verb).
MUTATING = {"click", "double", "drag", "type", "press", "hold", "scroll", "open", "close", "select", "place", "focus", "set"}

_PREFIX = re.compile(r"^\s*(?:[-*•>]+\s*|\d+[.)]\s+|`+)?")
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')
_INT = re.compile(r"(?<![\w#.])-?\d+(?:\.\d+)?(?![\w.])")
_SMART = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'"})


def unescape(s: str) -> str:
    out, i = [], 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s):
            out.append({"n": "\n", "t": "\t", '"': '"', "'": "'", "\\": "\\"}.get(s[i + 1], "\\" + s[i + 1]))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


@dataclass
class Action:
    line: str  # the line as written
    verb: str  # normalized written verb (press, type, click, ...)
    args: dict[str, Any] = field(default_factory=dict)
    # Points on the 0-1000 grid, in order (click: one, drag: two).
    coords: list[tuple[int, int]] = field(default_factory=list)
    outcome: str = "not_run"  # ok | failed | rejected | denied | not_run
    reason: str = ""  # why rejected/failed/denied, as logged

    @property
    def mutating(self) -> bool:
        return self.verb in MUTATING

    def to_dict(self) -> dict:
        return {"line": self.line, "verb": self.verb, "args": self.args, "coords": [list(c) for c in self.coords],
                "outcome": self.outcome, "reason": self.reason}


def _clean(line: str) -> str:
    s = line.translate(_SMART).strip()
    s = _PREFIX.sub("", s, count=1).strip().strip("`").strip()
    return s


def _nums(rest: str) -> list[int]:
    no_quotes = _QUOTED.sub(" ", rest)
    return [round(float(x)) for x in _INT.findall(no_quotes)]


def parse_line(line: str) -> Action | None:
    """One line -> Action, or None for prose, blank lines and fences."""
    s = _clean(line)
    if not s or s.startswith(("#", "//")):
        return None
    m = re.match(r"([A-Za-z_]+)\b(.*)$", s, re.S)
    if not m:
        return None
    word = m.group(1)
    verb = ALIASES.get(word.lower(), word.lower())
    if verb not in KNOWN:
        return None
    rest = m.group(2).strip()
    if rest.startswith(":"):
        rest = rest[1:].strip()
    quoted = [unescape(q) for q in _QUOTED.findall(rest)]
    nums = _nums(rest)
    if word[0].isupper() and not quoted and not nums and verb not in {"clear"}:
        return None  # "Type the query..." is prose
    a = Action(line=s, verb=verb)
    args = a.args

    if verb == "ink":
        sub = parse_line(rest)
        return Action(line=s, verb=sub.verb, args=sub.args, coords=sub.coords) if sub else None
    el = re.match(r"#(\d{1,6})\b", rest)
    if verb in {"click", "double", "move"}:
        if quoted or el:  # click "Send" / click #12: an element, not a place
            args["target"] = quoted[0] if quoted else f"#{el.group(1)}"
            if el:
                args["el"] = int(el.group(1))
        elif len(nums) >= 2:
            a.coords = [(nums[0], nums[1])]
            low = rest.lower()
            if verb == "click":
                args["button"] = "right" if ("right" in low or word.lower() in {"rightclick", "right_click"}) else "middle" if "middle" in low else "left"
                cnt = re.search(r"\bx([1-3])\b", low)
                args["count"] = int(cnt.group(1)) if cnt else 1
        else:
            return None
    elif verb == "drag":
        if len(nums) < 4:
            return None
        a.coords = [(nums[0], nums[1]), (nums[2], nums[3])]
    elif verb == "scroll":
        d = re.match(r"(down|up|left|right|to)\b", rest, re.I)
        if d:
            args["direction"] = d.group(1).lower()
            if quoted:
                args["target"] = quoted[0]
            if nums:
                args["amount"] = nums[0]
        elif len(nums) >= 4:
            a.coords = [(nums[0], nums[1])]
            args["dx"], args["dy"] = nums[2], nums[3]
        else:
            return None
    elif verb in {"inspect", "highlight"} and len(nums) >= 4 and not quoted:
        a.coords = [(nums[0], nums[1])]
        args["w"], args["h"] = nums[2], nums[3]
    elif verb == "press":
        if el:
            args["el"] = int(el.group(1))
            args["target"] = f"#{el.group(1)}"
        elif quoted:
            args["target"] = quoted[0]
            if " > " in quoted[0]:
                args["menu"] = [p.strip() for p in quoted[0].split(" > ")]
        elif rest:
            combo = rest.split()[0] if "+" not in rest else rest.replace(" ", "")
            args["keys"] = [k.lower() for k in combo.split("+") if k]
        else:
            return None
    elif verb == "type":
        named = re.match(r'(?:in|into)\s+"((?:[^"\\]|\\.)*)"\s*:?\s*"((?:[^"\\]|\\.)*)"\s*$', rest, re.S)
        if named:
            args["target"], args["text"] = unescape(named.group(1)), unescape(named.group(2))
        elif el:
            args["el"] = int(el.group(1))
            args["target"] = f"#{el.group(1)}"
            args["text"] = quoted[0] if quoted else rest[el.end():].strip()
        elif quoted:
            args["text"] = quoted[0]
        else:
            return None
    elif verb == "focus":
        if not (quoted or el):
            return None
        args["target"] = quoted[0] if quoted else f"#{el.group(1)}"
    elif verb == "set":
        if not quoted:
            return None
        args["target"] = quoted[0]
        if nums:
            args["value"] = nums[-1]
    elif verb == "place":
        if not quoted:
            return None
        args["app"] = quoted[0]
        w = re.search(r"\b(left|right|top|bottom|full|center)\b", _QUOTED.sub(" ", rest), re.I)
        args["where"] = w.group(1).lower() if w else ""
    elif verb in {"wait"}:
        if not nums:
            return None
        args["ms"] = nums[0]
    elif verb == "tick":
        args["step"] = nums[0] if nums else None
    elif verb in {"hold", "release"}:
        args["key"] = rest.split()[0].lower() if rest else ""
    elif verb == "pace":
        args["text"] = (quoted[0] if quoted else rest).strip().lower()
    elif verb == "clear":
        pass
    elif verb in {"circle", "underline", "arrow", "highlight", "sticky", "point"}:
        if quoted:
            args["target"] = quoted[0]
            if len(quoted) > 1:
                args["label"] = quoted[1]
        elif len(nums) >= 2:
            a.coords = [(nums[0], nums[1])] + ([(nums[2], nums[3])] if verb == "arrow" and len(nums) >= 4 else [])
        else:
            return None
    elif verb == "task":
        args["text"] = rest
    else:  # string verbs: open, close, find, expect, think, note, say, done, plan, select
        if quoted:
            args["text"] = quoted[0]
        elif rest and not word[0].isupper():
            args["text"] = rest.strip("'\"")
        elif verb == "done":
            args["text"] = ""
        else:
            return None
    return a


def parse_reply(text: str) -> list[Action]:
    """Every command line of a reply, in order. Text inside a quote that spans
    lines (type "a\\nb" written over two lines) is kept together."""
    out: list[Action] = []
    pending: list[str] = []
    fence = False
    for raw in (text or "").splitlines():
        if raw.strip().startswith("```"):
            fence = not fence
            rest = raw.strip().lstrip("`").strip()
            if not rest or re.fullmatch(r"[A-Za-z0-9_-]+", rest) and rest.lower() not in KNOWN:
                continue
            raw = rest
        if pending:
            pending.append(raw)
            if len(re.findall(r'(?<!\\)"', raw)) % 2:
                a = parse_line("\\n".join(pending))
                pending = []
                if a:
                    out.append(a)
            continue
        if len(re.findall(r'(?<!\\)"', raw)) % 2 and re.match(r"\s*(type|write|say|done|note)\b", raw, re.I):
            pending = [raw]
            continue
        a = parse_line(raw)
        if a:
            out.append(a)
    for raw in pending:
        a = parse_line(raw)
        if a:
            out.append(a)
    return out
