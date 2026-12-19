"""Executor: runs validated commands as OS input (live) or prints them (dry-run)."""
from __future__ import annotations

import asyncio
import math
import os
import random
import time
import re
from pathlib import Path
from copy import deepcopy
from dataclasses import dataclass, field, replace

from ..clock import SessionClock
from ..capture.focus import COMPOSING, OWN, active_pid, keyboard_to
from ..commands import ELEMENT_VERBS, Command, element_name, PACES
from ..elements import FIELDS
from ..safety.killswitch import KillSwitch
from ..types import Frame
from .events import HeldState, OSEvent, plan_events, release_all
from .mapping import Mapping
from .shell import NEW

TAKEN_OVER = "the user took the mouse or keyboard"
INPUT_VERBS = {"move", "click", "double", "drag", "scroll", "type", "press", "hold", "release", "wait"}


@dataclass
class ExecResult:
    command: Command
    events: list[OSEvent] = field(default_factory=list)
    posted_t: float | None = None  # session time the last OS event was posted
    injected: bool = False
    error: str | None = None
    note: str = ""  # something worth knowing about a step that ran


def maps_address(target: str, at: tuple[float, float] | None = None) -> str | None:
    """The Maps link for `directions: A to B` or `map: PLACE`, else None.
    Built here, so nothing but Maps can be reached with it. `at` is where the town it names is."""
    import re
    from urllib.parse import quote

    m = re.fullmatch(r"\s*directions:\s*(?:from\s+)?(?:(.+?)\s+)?to\s+(.+?)\s*", target, re.I)
    if m:
        return "maps://?" + (f"saddr={quote(m.group(1), safe='')}&" if m.group(1) else "") + f"daddr={quote(m.group(2), safe='')}&dirflg=d"
    m = re.fullmatch(r"\s*directions:\s*(.+?)\s*", target, re.I)  # only where to: from where the user is
    if m:
        return f"maps://?daddr={quote(m.group(1), safe='')}&dirflg=d"
    m = re.fullmatch(r"\s*map:\s*(.+?)\s*", target, re.I)
    if not m:
        return None
    from .places import IN_TOWN

    place = IN_TOWN.fullmatch(m.group(1))
    if place and at:
        return f"maps://?q={quote(place.group(1), safe='')}&sll={at[0]:.4f},{at[1]:.4f}&z=13"
    if at:  # a place by name: there are several Saint Petersburgs
        return f"maps://?q={quote(m.group(1), safe='')}&sll={at[0]:.4f},{at[1]:.4f}&z=15"
    return f"maps://?q={quote(m.group(1), safe='')}"


def web_address(target: str) -> str | None:
    """The https address `open "github.com"` means, or None. Only plain web
    addresses: no other scheme, no name or password in it, no bare machine name.
    `open "web: words"` is a search."""
    t = target.strip()
    if m := re.fullmatch(r"web:\s*(.{1,300})", t, re.I | re.S):
        from urllib.parse import quote_plus

        return "https://www.google.com/search?q=" + quote_plus(" ".join(m.group(1).split()))
    m = re.fullmatch(r"(?:https?://)?((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,24})(/[^\s\\]*|\?[^\s\\]*)?", t, re.I)
    if not m or m.group(1).lower().endswith((".app", ".local", ".txt", ".pdf", ".md", ".sh", ".command", ".png", ".jpg", ".jpeg", ".gif", ".heic", ".rtf", ".doc", ".docx", ".csv", ".json", ".zip", ".mov", ".mp4", ".mp3", ".pages", ".numbers", ".key")) and "://" not in t:
        return None
    return "https://" + m.group(1).lower() + (m.group(2) or "")


def web_browser() -> str:
    """The name of the user's own browser."""
    try:
        from AppKit import NSURL, NSWorkspace

        app = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(NSURL.URLWithString_("https://example.com"))
        return str(app.lastPathComponent()).removesuffix(".app")
    except Exception:
        return "Safari"


# Files that only show something when opened: text, pictures, PDFs, office documents, sound and film.
DOCUMENTS = {"txt", "text", "md", "markdown", "rtf", "rtfd", "csv", "tsv", "json", "xml", "yaml", "yml", "log", "ini", "pdf",
             "png", "jpg", "jpeg", "gif", "heic", "heif", "tif", "tiff", "bmp", "webp", "doc", "docx", "odt", "pages", "numbers",
             "key", "xls", "xlsx", "ods", "ppt", "pptx", "odp", "mp3", "m4a", "wav", "aiff", "flac", "mp4", "mov", "m4v"}


def is_document(path: str) -> bool:
    """A file open can show without running anything: a known document kind, and not executable."""
    import os

    return path.rsplit(".", 1)[-1].casefold() in DOCUMENTS and "." in os.path.basename(path) and not os.access(path, os.X_OK)


def opens_with(path: str) -> str:
    """The name of the app the Mac opens this file with; "" when it cannot tell."""
    try:
        from AppKit import NSURL, NSWorkspace

        app = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(NSURL.fileURLWithPath_(path))
        return str(app.lastPathComponent()).removesuffix(".app") if app is not None else ""
    except Exception:
        return ""


def open_locally(target: str, at: tuple[float, float] | None = None, app: str = "") -> str | None:
    """Launch or bring forward an app by name, or open a folder or a document. None on success."""
    import os
    import subprocess
    import sys

    if sys.platform != "darwin":
        return "open is only available on macOS here"
    target = target.strip()
    path = os.path.expanduser(target)
    if target.startswith(("~", "/")):
        if os.path.isfile(path) and is_document(path):
            argv = ["/usr/bin/open"] + (["-a", app] if app else []) + [path]  # a document, in the app the Mac opens it with or the one just opened
        elif os.path.isfile(path):
            return f"{target} is not a document open may show (it could run something): open its folder instead"
        elif not os.path.isdir(path):
            return f"no such file or folder: {target}"
        else:
            argv = ["/usr/bin/open", path]  # a folder; never a script, an app or a URL
    elif address := maps_address(target, at):
        argv = ["/usr/bin/open", address]
    elif m := re.fullmatch(r"\s*music:\s*(.+?)\s*", target, re.I):
        from urllib.parse import quote

        argv = ["/usr/bin/open", f"music://music.apple.com/search?term={quote(m[1], safe='')}"]
    elif address := web_address(target):
        argv = ["/usr/bin/open"] + (["-a", app] if app else []) + [address]  # a new tab, in the browser named or the user's own
    elif target.startswith("-") or "/" in target or ":" in target:
        return "open takes an app name, a folder or a web address"
    else:
        argv = ["/usr/bin/open", "-a", target]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=10)
    except Exception as exc:
        return f"open failed: {exc}"
    if done.returncode != 0 and argv[1] == "-a":
        # No app of that name: perhaps a folder one would find in the home folder, on the disk, or a disk.
        folders = folders_called(target)
        if folders:
            done = subprocess.run(["/usr/bin/open", folders[0]], capture_output=True, text=True, timeout=10)
    if done.returncode == 0 and argv[1] == "-a":
        to_front(target)
    return None if done.returncode == 0 else (done.stderr.strip()[:120] or "open failed")


def to_front(name: str, wait: float = 3.0) -> bool:
    """Bring a running app to the front through Accessibility. Since macOS 14 an app started
    with `open -a` from a process in the background launches but is not brought forward
    (cooperative activation), so a spoken "open Safari" left the window the user was in on top."""
    import time as clock

    try:
        import AppKit
        import ApplicationServices as AS
    except Exception:
        return False
    want = name.strip().casefold().removesuffix(".app")
    end = clock.monotonic() + wait
    while True:
        for app in AppKit.NSWorkspace.sharedWorkspace().runningApplications():
            if str(app.localizedName() or "").casefold() == want and app.activationPolicy() == 0:
                el = AS.AXUIElementCreateApplication(app.processIdentifier())
                AS.AXUIElementSetAttributeValue(el, "AXFrontmost", True)
                app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
                return True
        if clock.monotonic() > end:
            return False
        clock.sleep(0.03)  # launching: not in the list yet


def window_called(title: str) -> tuple[str | None, str]:
    """Bring the window of that title to the front, whatever app it is in: (the app's name, "").
    Its whole title first, then the one window that has the words in it. "TextEdit, Untitled 2"
    names the app too. (None, why) when there is none or which one is open to doubt."""
    import time as clock

    try:
        import AppKit
        import ApplicationServices as AS

        from .ax import _attr

        only, _, rest = title.partition(",")
        apps = {str(a.localizedName() or "").casefold() for a in AppKit.NSWorkspace.sharedWorkspace().runningApplications() if a.activationPolicy() == 0}
        only = only.strip().casefold() if rest and only.strip().casefold() in apps else ""
        want, found = " ".join((re.sub(r"^\s*window\s+", "", rest).strip(' "') if only else title).casefold().split()), []
        if len(want) < 3:
            return None, ""
        for app in AppKit.NSWorkspace.sharedWorkspace().runningApplications():
            if app.activationPolicy() != 0 or only and str(app.localizedName() or "").casefold() != only:
                continue
            e = AS.AXUIElementCreateApplication(app.processIdentifier())
            AS.AXUIElementSetMessagingTimeout(e, 0.2)
            for w in _attr(AS, e, "AXWindows") or []:
                name = " ".join(str(_attr(AS, w, "AXTitle") or "").casefold().split())
                if name and (name == want or want in name):
                    found.append((name != want, app, e, w))
        exact = [f for f in found if not f[0]] or found
        if len(exact) != 1:
            return None, ("several windows are called that, say which: " + ", ".join(f'open "{f[1].localizedName()}, {_attr(AS, f[3], "AXTitle")}"' for f in exact[:5])) if exact else ""
        _, app, e, w = exact[0]
        if _attr(AS, w, "AXMinimized"):
            AS.AXUIElementSetAttributeValue(w, "AXMinimized", False)
        app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
        for _ in range(10):  # an app comes forward with the window it had last
            AS.AXUIElementPerformAction(w, "AXRaise")
            AS.AXUIElementSetAttributeValue(w, "AXMain", True)
            clock.sleep(0.05)
            if _attr(AS, e, "AXMainWindow") == w:
                break
        return str(app.localizedName() or "") or None, ""
    except Exception:
        return None, ""


def mac_volume(new: float | None = None) -> float | None:
    """The Mac's output volume in percent, after setting it to `new` if given. None: this output has none."""
    import ctypes

    class Address(ctypes.Structure):
        _fields_ = [("what", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("part", ctypes.c_uint32)]

    code = lambda t: int.from_bytes(t.encode(), "big")  # noqa: E731
    try:
        ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")

        def get(thing, what, scope, kind):
            at, value = Address(code(what), code(scope), 0), kind()
            size = ctypes.c_uint32(ctypes.sizeof(value))
            return value.value if ca.AudioObjectGetPropertyData(thing, ctypes.byref(at), 0, None, ctypes.byref(size), ctypes.byref(value)) == 0 else None

        out = get(1, "dOut", "glob", ctypes.c_uint32)
        if out is None:
            return None
        if new is not None:
            at, value = Address(code("vmvc"), code("outp"), 0), ctypes.c_float(min(1.0, max(0.0, new / 100)))
            if ca.AudioObjectSetPropertyData(out, ctypes.byref(at), 0, None, 4, ctypes.byref(value)) != 0:
                return None
        now = get(out, "vmvc", "outp", ctypes.c_float)
        return None if now is None else round(100 * now)
    except Exception:
        return None


def folders_called(name: str) -> list[str]:
    """Where a folder or disk of this name is: the home folder, the startup disk, the disks."""
    import os

    if not name or "/" in name or name.startswith((".", "~")):
        return []
    return [f for at in (os.path.expanduser("~"), "/", "/Volumes") if os.path.isdir(f := os.path.join(at, name))]


def pointer_position():
    try:
        import Quartz

        return Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    except Exception:
        return None


def what_is_at(x: float, y: float) -> dict:
    """What the app says is at a point: {"role", "title", "subrole"} of the thing
    there, or of the nearest thing around it that has a name."""
    from .ax import _attr, element_chain

    chain = element_chain(x, y, depth=2)
    if not chain:
        return {}
    try:
        import ApplicationServices as AS

        sub = str(_attr(AS, chain[0].ref, "AXSubrole") or "")
    except Exception:
        sub = ""
    if sub in ("AXCloseButton", "AXMinimizeButton", "AXZoomButton", "AXFullScreenButton"):
        return {"role": "AXButton", "subrole": sub, "title": {"AXCloseButton": "Close window", "AXMinimizeButton": "Minimize window"}.get(sub, "Zoom window")}
    for el in chain:
        if name := " ".join((el.title or el.description or el.value).split()):
            return {"role": el.role, "subrole": sub if el is chain[0] else "", "title": name[:200]}
    return {}


def put_pointer(point) -> None:
    import Quartz

    Quartz.CGWarpMouseCursorPosition(point)
    Quartz.CGAssociateMouseAndMouseCursorPosition(True)


GO_MENU = {"Desktop", "Documents", "Downloads", "Applications"}


def apps_here() -> str:
    """The apps that are open and the ones in the Dock, by the names `open`
    takes: people call them by half a name ("the phone mirroring thing")."""
    try:
        import AppKit
        import ApplicationServices as AS

        apps = AppKit.NSWorkspace.sharedWorkspace().runningApplications()
        running = sorted({str(a.localizedName()) for a in apps if a.activationPolicy() == 0})
        dock, names = next((a for a in apps if a.bundleIdentifier() == "com.apple.dock"), None), []
        if dock is not None:
            elem = AS.AXUIElementCreateApplication(dock.processIdentifier())
            AS.AXUIElementSetMessagingTimeout(elem, 0.2)
            for group in AS.AXUIElementCopyAttributeValue(elem, "AXChildren", None)[1] or []:
                for item in AS.AXUIElementCopyAttributeValue(group, "AXChildren", None)[1] or []:
                    if AS.AXUIElementCopyAttributeValue(item, "AXSubrole", None)[1] == "AXApplicationDockItem":
                        names.append(str(AS.AXUIElementCopyAttributeValue(item, "AXTitle", None)[1]))
        rest = [n for n in names if n not in running]
        return f"Apps open now: {', '.join(running)}." + (f" Also in the Dock: {', '.join(rest)}." if rest else "")
    except Exception:
        return ""


def _plain(task: str) -> str:
    """The request without the way people open one: "hey, can you open ..."."""
    import re

    return re.sub(r"^\s*(?:(?:hey|hi|hello|yo|ok(?:ay)?|so|right|now|and|then|please|pls|just|freefall|mate|bro|"
                  r"(?:can|could|would|will)\s+you|i\s+(?:want|need)\s+you\s+to|go\s+and)\b[\s,!.]*)+", "", task, flags=re.I)


def named_app(task: str) -> str | None:
    """The installed app or home folder a task starts in ("Open Calculator and ...", "In
    Dictionary, look up ..."), or None. Only a name the user wrote, in a
    phrase that puts the work there."""
    import re

    task = _plain(task)

    folder = re.match(r"\s*(?:please\s+)?(?:open|show|go to)\s+(?:up\s+)?(?:the\s+|my\s+)?(\w+)\s+folder\b", task, re.I)
    if folder:
        for name in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Movies"):
            if folder.group(1).casefold() == name.casefold():
                return f"~/{name}"
    names = {"Finder"}
    for d in ("/Applications", "/System/Applications", "/Applications/Utilities", "/System/Applications/Utilities",
              str(Path.home() / "Applications")):
        try:
            names.update(p.stem for p in Path(d).iterdir() if p.suffix == ".app")
        except OSError:
            continue
    best, end, opens = None, 0, False
    for name in names:
        # Said aloud, "iPhone Mirroring" is "the phone mirroring".
        said = re.escape(name[1:]) if re.match(r"i[A-Z]", name) else None
        m = re.match(rf"\s*(?:please\s+)?(open|launch|start|go to|switch to|in|on|using|with)\s+(?:up\s+)?(?:the\s+|my\s+)?(?:{re.escape(name)}{'|' + said if said else ''})\b", task, re.I)
        if m and m.end() > end:
            best, end, opens = name, m.end(), m.group(1).casefold() not in ("in", "on", "using", "with")
    if best and opens and not re.match(r"\s*(?:$|[,.;:!?]|(?:and|then|to|so|app|application|tab|window|up|for|in|on|please|again|now)\b)", task[end:], re.I):
        return None  # "open Phone something": another thing than Phone, the model knows better
    return best


ASKING = "macOS is asking the user a permission or password question: only they may answer it. Say so and stop"
SEPARATE_PROMPTS = {"UserNotificationCenter"}  # never part of another app's window


def reflex(task: str) -> list[str] | None:
    """The command lines for a request that says exactly what to do, or None
    when it needs thinking: "open Notes", "open the Downloads folder in
    Finder", "open System Settings and show the Displays page". All of the
    request must be understood; a single word left over goes to the model."""
    import re

    start = named_app(task)
    if start is None:
        return None
    bare = start.removeprefix("~/")
    text = _plain(task).strip().rstrip(".!").strip()
    m = re.match(rf"(?:please\s+)?(?:(?:open|launch|start|show|go to|switch to|bring up)(?:\s+up)?|in)\s+(?:the\s+|my\s+)?(?:{re.escape(bare)}{'|' + re.escape(bare[1:]) if re.match('i[A-Z]', bare) else ''})"
                 r"(?:\s+(?:app|folder|tab|window))?(?:\s+in\s+(?:the\s+)?finder)?", text, re.I)
    if not m:
        return None
    rest = text[m.end():]
    lines = [f'open "{start}"']
    if not rest.strip():
        return None if re.match(r"(?:please\s+)?in\b", text, re.I) else lines
    m = re.fullmatch(r"\s*(?:,\s*)?(?:and\s+|then\s+|and then\s+)?(?:show(?:\s+me)?|go to|open|select|switch to)\s+(?:the\s+)?"
                     r"([\w&’' -]{2,40}?)(?:\s+(?:page|pane|panel|tab|section|settings))?", rest, re.I)
    if not m or re.search(r"\b(and|then|or|with|for|to|in|of|first|last|next|new|my|all|website|site|page|com|news)\b", m.group(1), re.I):
        return None
    return lines + [f'press "{m.group(1).strip()}"']


def plain(text: str) -> str:
    """Text without what a field may change by itself: case, spaces, curly quotes."""
    return "".join(text.casefold().translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"'}).split())


class Executor:
    def __init__(self, backend, clock: SessionClock, killswitch: KillSwitch | None = None, live: bool = False):
        self._app_opened: tuple[str, float] | None = None  # the app an open brought in front, and when
        self.backend = backend
        self.clock = clock
        self.killswitch = killswitch or KillSwitch()
        self.live = live
        self.held = HeldState()
        # A run with no app client (the command line) does these itself:
        self.local_elements = None  # ax_table.LocalElements: `press #N` acts on the control itself
        self.pace = "normal"  # commands.PACES: the user sets it by asking, the model by `pace`
        self.system_prompt = None  # focus.system_prompt: no input while a macOS prompt is up
        self._shortcut_t = 0.0  # when the last key combination was pressed
        self._typed = ""  # what was typed last, until another key
        self._keys_t = 0.0  # when the last key event was posted (monotonic)
        self._hand = (0.0, 0.0, 0.0)  # where Freefall's pointer went last (global points), and when it got there
        self.overlay = None  # overlay.Overlay: shows each action where it happens
        self.shells = None  # act.shell.OwnShells, where Freefall may have terminal windows of its own
        self.still_true = None  # (command, frame) -> bool: is the picture it was aimed at still on screen?
        self.taken_over = None  # () -> bool: has the user just used the mouse or the keyboard?
        self._pressed = ("", 0.0)  # the control pressed last, by name, and when
        self.local_open = False  # `open "App"` launches or activates the app

    async def execute(self, cmd: Command, frame: Frame | None) -> ExecResult:
        typed_address = getattr(self, "_typed_address", None)
        self._typed_address = None
        if typed_address and cmd.verb == "press" and [k.lower() for k in cmd.args.get("keys", [])] in (["return"], ["enter"]):
            # Return after an address went into the browser's address bar: the next step reads
            # the new page, so it is waited for here, not with a model turn spent on "wait".
            res = await self.execute(cmd, frame)
            if res.error is None and self.live and self.local_elements is not None and hasattr(self.local_elements, "page_up"):
                await self.local_elements.page_up(*typed_address, timeout=6.0)
            return res
        res = ExecResult(cmd)
        if cmd.verb in {"mark", "sticky", "clear"}:
            return await self._mark(cmd, res, frame)
        if self.live and self.system_prompt is not None and cmd.verb in INPUT_VERBS - {"wait", "release"}:
            # Mouse and key events go to whatever is in front, so a prompt could take them.
            if await asyncio.to_thread(self.system_prompt):
                res.error = ASKING
                return res
        if cmd.verb == "el_type" and self.live and self.shells is not None and not await asyncio.to_thread(self.shells.refuses):
            # A terminal has one place to type in, whatever it was called.
            as_typed = Command("type", {"text": cmd.args["text"]}, f'type "{cmd.args["text"]}"', cmd.index, source=cmd.as_written)
            res = await self.execute(as_typed, frame)
            res.command = cmd
            return res
        if cmd.verb in ELEMENT_VERBS:
            if self.local_elements is None:
                # Only a client that sent the element table can act on its ids.
                res.error = "element commands need a client with an element table"
                return res
            if self.live and self.system_prompt is not None:
                # The permission pop-up is a window of its own process, so a press
                # that names a control of another app cannot answer it. Password
                # and sign-in sheets can sit inside the app's own window: there
                # nothing at all is pressed.
                owner = await asyncio.to_thread(self.system_prompt)
                front = frame.meta.get("focus") if frame is not None else None
                if owner and (owner not in SEPARATE_PROMPTS or front == owner):
                    res.error = ASKING
                    return res
            el, n = cmd.args["element"], cmd.args["el"]
            if cmd.verb == "el_press":
                self._pressed = (element_name(el), time.monotonic())
            if not n:  # a control that was not on screen when the line was written
                if not self.live:
                    return res
                if " > " in element_name(el):
                    res.posted_t = self.clock.now()
                    res.error = await asyncio.to_thread(self.local_elements.menu, element_name(el))
                    res.injected = res.error is None
                    return res
                press = cmd.verb == "el_press" and not el.get("number")
                found = await self.local_elements.resolve(element_name(el), cmd.verb, number=el.get("number", 0), **({"patience": 0.0} if press else {}))
                if press and isinstance(found, str) and found.startswith("no such control"):
                    # Not in the list. If it is there to read, word for word and once, it is clicked
                    # at once; only what is nowhere yet is waited for.
                    if (clicked := await self._press_seen(cmd, element_name(el), found, res, sure=True)) is not None:
                        return clicked
                    found = await self.local_elements.resolve(element_name(el), cmd.verb)
                if isinstance(found, str) and cmd.verb == "el_press" and not el.get("number") and found.startswith("no such control"):
                    return await self._press_seen(cmd, element_name(el), found, res)
                if isinstance(found, str):
                    res.error = found
                    return res
                n, el, frame = found
            x, y = el["x"] + el["w"] // 2, el["y"] + el["h"] // 2
            # Accessibility calls can overtake key events still in the app's queue.
            behind = 0.06 - (time.monotonic() - self._keys_t)
            if self.live and behind > 0:
                await asyncio.sleep(behind)
            why: str | None = "unsupported"
            if self.live and cmd.verb == "el_type" and el.get("role") in {"AXSlider", "AXIncrementor"} and not self.killswitch.stopped:
                await self._show(x, y, frame)
                res.posted_t = self.clock.now()
                res.error, res.note = await asyncio.to_thread(self.local_elements.set_to, n, cmd.args["text"])
                if (part := getattr(self.local_elements, "track", None)) is not None and res.error is None and el["w"] > 3 * el["h"]:
                    knob = el["h"]  # its middle runs from half a knob in to half a knob before the end
                    spot = Command("click", {"x": round(el["x"] + knob / 2 + part * (el["w"] - knob)), "y": y, "button": "left", "count": 1}, cmd.raw, cmd.index)
                    if (clicked := await self.execute(spot, frame)).error is None:
                        await asyncio.sleep(0.15)
                        res.note = await asyncio.to_thread(self.local_elements.level, n)
                res.injected, res.command = res.error is None, cmd
                return res
            if self.live and not self.killswitch.stopped:
                at = await self._bring(n) if el.get("off") else None
                if at is not None:
                    await self._reach(*at)
                else:
                    await self._show(x, y, frame)
                why = await asyncio.to_thread(self.local_elements.act, n, cmd.verb)
                if why and why != "unsupported":
                    res.error = why
                    return res
            if why is None:
                res.posted_t, res.injected = self.clock.now(), True
                if cmd.verb == "el_press":
                    self._shortcut_t = time.monotonic()  # it may open a tab or a field, like a shortcut
                await asyncio.sleep(0.02)  # keeps the order of quick presses visible and gives the app a beat
            else:
                if el.get("off"):  # it has been scrolled into view; find out where it is now
                    await asyncio.sleep(0.15)
                    found = await self.local_elements.resolve(element_name(el), cmd.verb)
                    if isinstance(found, str) or found[1].get("off"):
                        res.error = "that control is scrolled out of view and cannot be pressed from here"
                        return res
                    n, el, frame = found
                    x, y = el["x"] + el["w"] // 2, el["y"] + el["h"] // 2
                # No accessibility action on this control: a real click on its centre.
                click = Command("click", {"x": x, "y": y, "button": "left", "count": 1}, cmd.raw, cmd.index)
                res = await self.execute(click, frame)
            if cmd.verb == "el_type" and res.error is None:
                from freefall.commands import ADDRESS_BAR
                address = bool(ADDRESS_BAR.fullmatch(" ".join(element_name(el).split())))
                if self.live and (address or getattr(self.local_elements, "select_first", False)):
                    # A browser's address bar keeps the current URL when focused this way: typed
                    # onto it, the new address becomes a web search for both. Replace it.
                    self.local_elements.select_first = False
                    await self.execute(Command("press", {"keys": ["cmd", "a"]}, cmd.raw, cmd.index), frame)
                typed = await self.execute(Command("type", {"text": cmd.args["text"]}, cmd.raw, cmd.index), frame)
                res.events += typed.events
                res.error, res.posted_t, res.injected = typed.error, typed.posted_t, typed.injected
                if res.error is None and self.live:
                    await self.local_elements.typed(n, cmd.args["text"])
                if res.error is None and self.live and address and "." in cmd.args["text"] and " " not in cmd.args["text"].strip() and hasattr(self.local_elements, "page_address"):
                    self._typed_address = (cmd.args["text"].strip(), await asyncio.to_thread(self.local_elements.page_address))
            if cmd.verb == "el_press" and res.error is None and self.live and (t := getattr(self.local_elements, "_table", None)) is not None and hasattr(t, "only_selects"):
                res.note = t.only_selects(n) or res.note
            res.command = cmd
            return res
        if cmd.verb == "open" and self.live:
            if not self.local_open:
                # Opening apps and folders is done by the Freefall app client.
                res.error = "open needs the Freefall app client"
                return res
            name = cmd.args.get("text", "")
            folder = getattr(self, "_folder", "")
            if folder and "/" not in name and not name.startswith("~") and os.path.exists(os.path.join(folder, name)):
                name = os.path.join(folder, name)  # "banner.png" in the folder just opened, not a web site of that name
            if name.startswith(("~", "/")) and os.path.isdir(os.path.expanduser(name)):
                self._folder = os.path.expanduser(name)
            res.posted_t = self.clock.now()  # the app can be on screen before `open` returns
            place = name.rstrip("/").removeprefix(str(Path.home()) + "/").removeprefix("~/").removeprefix("/")
            if self.local_elements is not None and place in GO_MENU and name.startswith(("~", "/")):
                # Finder goes there itself. `open` would need this process to
                # have access to the folder, and macOS would stop to ask.
                res.error = await asyncio.to_thread(open_locally, "Finder") or await self.local_elements.app_in_front("Finder")
                if res.error is None:
                    res.error = await asyncio.to_thread(self.local_elements.menu, f"Go > {place}")
            elif louder := re.fullmatch(r"volume:\s*(\d{1,3})", name, re.I):
                now = await asyncio.to_thread(mac_volume, int(louder[1]))
                res.error = "this output has no volume of its own: it is set on the speakers or the screen" if now is None else None
                res.note = None if now is None else f"The Mac's output volume is {now} percent now."
            else:
                at = town = None
                site = web_address(name)
                before = await asyncio.to_thread(self.local_elements.page_address) if site and self.local_elements is not None else ""
                if name.lower().startswith("map:"):
                    from . import places

                    if town := places.IN_TOWN.fullmatch(name[4:]):
                        at = await places.locate(town.group(2))
                    elif "," in name:  # "Lakhta Center, Saint Petersburg" is one place, and not the one in Florida
                        at = await places.locate(name[4:].strip())
                own = self.shells is not None and NEW.fullmatch(name)
                if own:
                    res.error, name = await asyncio.to_thread(self.shells.open_new), "Terminal"
                else:
                    doc = name.startswith(("~", "/")) and os.path.isfile(os.path.expanduser(name))
                    # "open Preview" then "open the file": the file is meant for the app just opened,
                    # not for whatever the Mac opens it with (a picture went to Safari).
                    then = self._app_opened if doc and self._app_opened and time.monotonic() - self._app_opened[1] < 30 else None
                    with_app = then[0] if then and then[0].casefold() != (await asyncio.to_thread(opens_with, os.path.expanduser(name))).casefold() else ""
                    with_app = with_app or (cmd.args.get("app", "") if site or doc else "")
                    res.error = await (asyncio.to_thread(open_locally, name, at, with_app) if with_app else asyncio.to_thread(open_locally, name, at) if at else asyncio.to_thread(open_locally, name))
                if res.error and "find application" in res.error:
                    app, why = await asyncio.to_thread(window_called, name)  # a window, by its title
                    res.error, name = (None, app) if app else (why or res.error, name)
                if res.error is None and self.local_elements is not None:
                    # The next line may type: never before the app is really in front.
                    if site:
                        res.error = await self.local_elements.app_in_front(web_browser())
                        if res.error is None and not await self.local_elements.page_up(site, before):
                            res.note = f"{name} is still loading. Wait for it; opening it again only makes another tab."
                    elif name.startswith(("~", "/")) and os.path.isfile(os.path.expanduser(name)):
                        # A document comes up in the app the Mac opens it with, not in the Finder.
                        app = with_app or await asyncio.to_thread(opens_with, os.path.expanduser(name))
                        res.error = await self.local_elements.app_in_front(app) if app else None
                        res.note = f"Opened {os.path.basename(name)} in {app}." if app else ""
                    else:
                        name = "Music" if name.lower().startswith("music:") else name
                        res.error = await self.local_elements.app_in_front(name, 0.8 if folders_called(name) else 4.0)
                        if res.error is None and not folders_called(name) and "/" not in name:
                            self._app_opened = (name, time.monotonic())
                    if res.error is None and town:
                        res.note = (f"Maps searched around {places.LAST}. If another town of that name is meant, add its country." if at and places.LAST else "" if at else
                                    f"Where {town.group(2)} is could not be found out: Maps searched around the user instead. Check the town of what it lists.")
                    if res.error is None and (same := folders_called(name)):
                        res.note = f'Opened the app {name}. There is a folder of that name too: open "{same[0]}"'
                    if res.error is not None and (folders := folders_called(name)):
                        res.error = await self.local_elements.app_in_front(name, 1.0, folder=True)
                        if res.error is None and len(folders) > 1:
                            res.note = f'Opened the folder {folders[0]}. Another of that name: open "{folders[1]}"'
            res.injected = res.error is None
            return res
        if cmd.verb == "close" and self.live:
            if self.local_elements is None or not hasattr(self.local_elements, "close"):
                res.error = "close needs accessibility"
                return res
            res.posted_t = self.clock.now()
            res.error, res.note = await asyncio.to_thread(self.local_elements.close, cmd.args["text"])
            res.injected = res.error is None
            return res
        if cmd.verb in {"select", "place", "find"} and self.live:
            if self.local_elements is None or not hasattr(self.local_elements, cmd.verb):
                res.error = f"{cmd.verb} needs accessibility"
                return res
            behind = 0.08 - (time.monotonic() - self._keys_t)
            if behind > 0:
                await asyncio.sleep(behind)  # keys still on their way to the app
            if cmd.verb == "find" and hasattr(self.local_elements, "page_ready"):
                await asyncio.sleep(0.15 if time.monotonic() - self._keys_t > 1 else 0.4)  # a page just asked for has to start loading
                await self.local_elements.page_ready()
            do = getattr(self.local_elements, cmd.verb)
            args = (cmd.args["text"],) if cmd.verb != "place" else (cmd.args["text"], cmd.args["where"], cmd.args["screen"])
            res.posted_t = self.clock.now()
            res.error, res.note = await asyncio.to_thread(do, *args)
            res.injected = res.error is None
            return res
        if cmd.verb == "glide":
            return await self._glide(cmd, frame, res)
        if cmd.verb == "pace":
            self.pace = cmd.args["text"].strip().lower()
        if cmd.verb not in INPUT_VERBS:
            res.posted_t = self.clock.now()
            return res
        if self.live and cmd.verb in {"click", "double", "drag", "move", "scroll"} and "x" in cmd.args:
            await self._show(cmd.args["x"], cmd.args["y"], frame)
        if cmd.verb == "type" and self.live and self.local_elements is not None and time.monotonic() - self._shortcut_t < 1.0:
            # A shortcut just opened a tab, a window or a field: type once it takes typing.
            end = time.monotonic() + 0.8
            await asyncio.sleep(0.08)
            while time.monotonic() < end and not await asyncio.to_thread(self.local_elements.takes_typing):
                await asyncio.sleep(0.03)
        first_letter, whole = False, cmd
        if cmd.verb == "type" and self.live and hasattr(self.local_elements, "takes_typing") and not await asyncio.to_thread(self.local_elements.takes_typing):
            table = getattr(self.local_elements, "_table", None)
            if getattr(table, "page", "") or hasattr(self.local_elements, "in_list") and await asyncio.to_thread(self.local_elements.in_list):
                # In a list loose letters jump from row to row.
                # On a web page loose letters are shortcuts of the site, or go nowhere.
                fields = [element_name(el) for el in table.elements.values() if el.get("role") in FIELDS and element_name(el)]
                if len(fields) == 1 and not getattr(table, "page", ""):
                    return await self._into_field(cmd, frame, fields[0])
                res.error = ("no field here has the text cursor, so nothing was typed; name the field: "
                             + (", ".join(f'type in "{f[:40]}" "..."' for f in fields[:4]) or "none is listed, so click it first"))
                return res
            pressed, at = self._pressed
            if pressed and time.monotonic() - at < 3:  # press "Search", then type: it meant the field of that name
                into = await self._into_field(cmd, frame, pressed)
                if into.error is None:
                    return into
            res.note = (f'The app shows no text cursor where you typed "{cmd.args["text"][:40]}". Look whether it is there. '
                        'If it is, good, do not type it again; if not, it went nowhere: put the cursor in the field first, with type in "Field" "text", a click or a double click.')
            first_letter = len(cmd.args["text"]) > 1 and cmd.args["text"][0].isprintable()
        meant = getattr(self.local_elements, "_pid", None)
        if self.live and meant and cmd.verb in {"type", "press", "hold"}:
            mine = await asyncio.to_thread(keyboard_to, meant)
            if mine is False:
                await asyncio.sleep(0.15)  # it may be on its way to the front
                mine = await asyncio.to_thread(keyboard_to, meant)
            if mine is False:
                now = await asyncio.to_thread(active_pid)
                res.error = ("the user is typing to you in Freefall's own box, so nothing was pressed; wait until they are done" if COMPOSING.is_set()
                             else "Freefall's own panel kept the keyboard, so nothing was pressed; try once more" if now in OWN
                             else "another app has come to the front and would have got these keys, so nothing was pressed; look again")
                return res
        if self.live and cmd.verb == "press" and set(cmd.args.get("keys") or ()) in ({"cmd", "q"}, {"cmd", "w"}):
            # These go to whatever has the keyboard now, which can be another app than the one seen.
            now = await asyncio.to_thread(active_pid)
            if meant and now != meant:
                res.error = "another app has come to the front, so this would have closed the wrong thing; look again"
                return res
        if self.live and cmd.verb == "press" and cmd.args.get("keys") == ["return"] and self._typed and time.monotonic() - self._keys_t < 2.0:
            # A field that has only just opened can drop what was typed; Return
            # would then take whatever it suggests instead.
            want, end = plain(self._typed), time.monotonic() + 0.8
            while (has := await asyncio.to_thread(self.local_elements.line_typed)) is not None and want not in plain(has):
                if time.monotonic() > end:
                    res.error = f'the field holds "{has[:60]}" and not what you typed, so return was not pressed; type it again'
                    self._typed = ""
                    return res
                await asyncio.sleep(0.03)
        self._typed = cmd.args["text"] if cmd.verb == "type" and hasattr(self.local_elements, "line_typed") else ""
        leaving = getattr(self.local_elements, "_pid", None) if self.live and set(cmd.args.get("keys") or ()) == {"cmd", "q"} and cmd.verb == "press" else None
        if cmd.verb == "press" and len(cmd.args.get("keys") or []) > 1:
            self._shortcut_t = time.monotonic()
        try:
            mapping = Mapping.for_frame(frame) if frame is not None else None
            if first_letter:
                # A selected note or cell opens its text with the first letter, and loses
                # those that come while it does: one letter, then the rest when it is ready.
                first = replace(cmd, args={**cmd.args, "text": cmd.args["text"][0]})
                res.events = plan_events(first, mapping, deepcopy(self.held))
                await self._post_events(res)
                end = time.monotonic() + 0.4
                while time.monotonic() < end and not (ready := await asyncio.to_thread(self.local_elements.takes_typing)):
                    await asyncio.sleep(0.03)
                if ready:
                    res.note = None
                    await asyncio.sleep(0.05)
                cmd = replace(cmd, args={**cmd.args, "text": cmd.args["text"][1:]})
            res.events = plan_events(cmd, mapping, deepcopy(self.held))
        except Exception as exc:
            res.error = str(exc)
            return res
        if self.live and self.still_true is not None and not await asyncio.to_thread(self.still_true, cmd, frame):
            res.error = "the window changed before it was done"
            return res
        # With a pointer of its own on screen, a click borrows the user's for an instant.
        home = None
        if self.live and self.overlay is not None and self.overlay.running and cmd.verb in {"click", "double"}:
            home = pointer_position()
        try:
            await self._post_events(res)
            cmd = whole
            if home is not None and res.error is None:
                await asyncio.sleep(0.03)  # the app has taken the click by then
                put_pointer(home)
        except BaseException:
            self.release_all()
            raise
        if res.error:
            self.release_all()
        if cmd.verb in {"type", "press", "hold"}:
            self._keys_t = time.monotonic()
        res.posted_t = self.clock.now()
        res.injected = self.live and res.error is None
        if res.injected and cmd.verb == "type" and len(cmd.args["text"]) > 1 and hasattr(self.local_elements, "typed_nowhere"):
            field = await asyncio.to_thread(self.local_elements.typed_nowhere)
            if field:
                res.note = f'No text field had the keyboard when you typed, so the words may have gone nowhere. This window has the field "{field[:60]}": type in "{field[:60]}" "..." puts them there.'
        if res.injected and not res.note and cmd.verb == "type" and len(cmd.args["text"]) > 40 and hasattr(self.local_elements, "lost_in_typing"):
            lost = await asyncio.to_thread(self.local_elements.lost_in_typing, cmd.args["text"])
            if lost:
                res.note = f'Not all of the text arrived as you wrote it. Missing or changed: "{lost[:120]}". Look at the document and put that right.'
        if leaving and res.error is None:
            res.note = await self._gone(leaving)
        return res

    async def _gone(self, pid: int) -> str:
        """Did the app quit? Another one is in front the moment it has."""
        import os

        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            try:
                os.kill(pid, 0)
            except OSError:
                return "The app has quit; what is in front now is another one, leave it alone."
            await asyncio.sleep(0.05)
        return "The app is still open: it may be asking something."

    async def _show(self, x: float, y: float, frame: Frame | None) -> None:
        """Move Freefall's pointer there the way a hand would: longer ways take
        longer, and the press comes as it lands. Presses in a quick run (digits
        on a keypad) do not wait for it."""
        if self.overlay is None or frame is None or not self.overlay.running:
            return
        gx, gy = Mapping.for_frame(frame).to_global(x, y)
        await self._reach(gx, gy)

    async def _into_field(self, cmd: Command, frame: Frame | None, name: str) -> ExecResult:
        """Typing with no cursor anywhere, when it is plain which field is meant."""
        element = {"role": "AXTextField", "title": name, "x": 0, "y": 0, "w": 1, "h": 1}
        into = Command("el_type", {"el": 0, "element": element, "table": None, "text": cmd.args["text"]}, f'type in "{name}" "{cmd.args["text"]}"', cmd.index, source=cmd.as_written)
        res = await self.execute(into, frame)
        res.command = cmd
        if res.error is None:
            res.note = f'No field had the cursor, so it went into "{name[:40]}".'
        return res

    async def _press_seen(self, cmd: Command, name: str, why: str, res: ExecResult, sure: bool = False) -> ExecResult | None:
        """No list of the app names this, but it may be there to read: then it is clicked where it stands.
        `sure`: only if it says exactly that in one place, else None and nothing is done."""
        from . import see_text

        frame = self.local_elements._latest()
        if sure and frame is None:
            return None
        if frame is None or not frame.meta.get("focus_pid") or frame.meta.get("focus_pid") != getattr(self.local_elements, "_pid", None):
            if sure:
                return None
            res.error = why
            return res
        lines = await asyncio.to_thread(see_text.read, frame.jpeg, frame.width, frame.height)
        hits = see_text.match(lines, name)
        if sure and (len(hits) != 1 or see_text._plain(hits[0][0]) != see_text._plain(name)):
            return None
        if not any(see_text._plain(t) == see_text._plain(name) for t, _b in hits) and hasattr(self.local_elements, "menu_called"):
            path, has = await asyncio.to_thread(self.local_elements.menu_called, name)
            if path:
                res.posted_t = self.clock.now()
                res.error = await asyncio.to_thread(self.local_elements.menu, path)
                res.injected, res.command = res.error is None, cmd
                return res
            if has and not hits:
                res.error = has
                return res
        if len(hits) != 1:
            grid = lambda b: f"{round((b[0] + b[2] / 2) * 1000 / frame.width)} {round((b[1] + b[3] / 2) * 1000 / frame.height)}"  # noqa: E731
            of = see_text.match(lines, name.split(" of ", 1)[1]) if " of " in name else []
            res.error = (f"{len(hits)} places in the window say that; click the one you mean: " + ", ".join(f"click {grid(b)}" for _t, b in hits[:5]) if hits
                         else f"no such control; {of[0][0]!r} itself is there: press it, or click {grid(of[0][1])}" if of
                         else "that is nowhere in the window, neither as a control nor to read. What can be read there: " + ", ".join(t[:40] for t, _b in lines[:30]) if lines else why)
            return res
        _text, (x, y, w, h) = hits[0]
        click = Command("click", {"x": x + w // 2, "y": y + h // 2, "button": "left", "count": 1}, cmd.raw, cmd.index)
        res = await self.execute(click, frame)
        self._shortcut_t = time.monotonic()
        res.command = cmd
        return res

    async def _bring(self, n: int) -> tuple[float, float] | None:
        """Scroll a control into view like `scroll to`, and say where it is now."""
        try:
            (x, y, w, h), goal, again, progress, bar = await asyncio.to_thread(self.local_elements.scroller, "", None, n)
            if goal is None:
                return None
            if bar:
                await self._roll(ExecResult(None), x + w / 2, y + h / 2, 0, goal[1] + min(goal[3], h) / 2 - (y + h * 0.42), bar, progress)
                goal = await asyncio.to_thread(again) or goal
            px, py = goal[0] + min(goal[2] / 2, 160), goal[1] + goal[3] / 2
            return (px, py) if x <= px <= x + w and y <= py <= y + h else None
        except Exception:
            return None

    async def _glide(self, cmd: Command, frame: Frame | None, res: ExecResult) -> ExecResult:
        """`scroll down`, `scroll right "Gallery"`, `scroll to "Tech Specs"`:
        the pointer goes over what is to move, then it moves smoothly."""
        a, res.posted_t = cmd.args, self.clock.now()
        if not self.live:
            return res
        if self.local_elements is None:
            res.error = "scroll by name needs the app's accessibility tree"
            return res
        find = a["find"]
        try:
            until = self.clock.now() + (1.5 if find else 0)
            while True:
                pane, goal, again, progress, bar = await asyncio.to_thread(self.local_elements.scroller, find, self._hand[:2])
                if goal is not None or self.clock.now() >= until:
                    break
                await asyncio.sleep(0.15)  # the step before may still be bringing it up
        except Exception:
            pane = goal = None
        if pane is None:
            res.error = "nothing to scroll in the front window"
            return res
        if find and goal is None:
            res.error = f'"{find}" is not in this window; use words exactly as the page has them'
            return res
        x, y, w, h = pane
        px, py = hand = self._hand[:2]
        main = x + w * random.uniform(0.58, 0.7), y + h * random.uniform(0.45, 0.6)
        if a["way"] != "to" and goal and x <= goal[0] + goal[2] / 2 <= x + w and y <= goal[1] + goal[3] / 2 <= y + h:
            px, py = goal[0] + goal[2] / 2, goal[1] + goal[3] / 2  # over the thing itself: a gallery, a list
        elif not (x + w * 0.35 < px < x + w - 24 and y + 60 < py < y + h - 24):
            px, py = main  # not where a list at the side was just pressed: what there is to read is in the middle
        await self._reach(px, py, click=False)
        before = await asyncio.to_thread(progress)
        if a["way"] == "to":
            for _ in range(3):  # pages load and move while they are scrolled
                off = goal[1] + min(goal[3], h) / 2 - (y + h * 0.38)
                if abs(off) < h * 0.12 or res.error:
                    break
                await self._roll(res, px, py, 0, off, bar, progress)
                await asyncio.sleep(0.08)
                was, goal = goal, await asyncio.to_thread(again) or goal
                if abs(was[1] - goal[1]) < 2:
                    break  # the end of the page
        else:
            sign = 1 if a["way"] in ("down", "right") else -1
            side = a["way"] in ("left", "right")
            far = sign * (a["px"] or (w if side else h) * 0.8)
            seen = self._view()
            await self._roll(res, px, py, far if side else 0, 0 if side else far, bar, progress)
            await asyncio.sleep(0.05)
            if before is None and not goal and res.error is None and not await self._moved(seen):
                # No scroll bar to ask and the picture stands still: perhaps the other pane.
                for px, py in (p for p in (main, hand, (x + w * 0.15, y + h * 0.5)) if abs(p[0] - px) > 40 and x < p[0] < x + w and y < p[1] < y + h):
                    await self._reach(px, py, click=False)
                    await self._roll(res, px, py, far if side else 0, 0 if side else far, bar, progress)
                    if await self._moved(seen):
                        break
                else:
                    res.note = f"{cmd.as_written}: nothing moved, this is all there is in that direction"
        now = await asyncio.to_thread(progress)
        if now is not None and a["way"] not in ("left", "right"):
            res.note = f"{cmd.as_written}: now {now:.0%} down" + (", it did not move" if before is not None and abs(now - before) < 0.001 else "")
        res.posted_t, res.injected = self.clock.now(), res.error is None
        return res

    def _view(self) -> bytes:
        from ..brain.loop import glimpse_of

        f = self.local_elements._latest() if hasattr(self.local_elements, "_latest") else None
        return glimpse_of(f) if f is not None else b""

    async def _moved(self, seen: bytes, within: float = 0.35) -> bool:
        """Has the picture changed since `seen`? Yes too when there is none to ask."""
        from ..brain.loop import differs

        end = time.monotonic() + within
        while seen:
            if differs(seen, await asyncio.to_thread(self._view), by=6):
                return True
            if time.monotonic() > end:
                return False
            await asyncio.sleep(0.04)
        return True

    async def _roll(self, res: ExecResult, x: float, y: float, dx: float, dy: float, bar=None, progress=None) -> None:
        """One flick: quick off, slow to rest."""
        far = max(abs(dx), abs(dy))
        seconds = min(0.85, 0.22 + far / 4200) * PACES[self.pace]
        at = await asyncio.to_thread(progress) if bar and dy else None
        home = pointer_position() if at is None and self.overlay is not None and self.overlay.running else None
        start, sent_x, sent_y, u = time.monotonic(), 0, 0, 0.0
        while u < 1:
            await asyncio.sleep(1 / 120)
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                return
            if self.taken_over is not None and self.taken_over():
                res.error = TAKEN_OVER
                break
            u = min(1.0, (time.monotonic() - start) / seconds)
            e = u * u * (3 - 2 * u) if u < 0.2 else 1 - (1 - u) ** 3 * (1 - 0.104) / 0.512
            tx, ty = round(dx * e), round(dy * e)
            if at is not None:
                await asyncio.to_thread(bar[0], at + dy * e / bar[1])
            elif (tx, ty) != (sent_x, sent_y):
                self.backend.post(OSEvent("scroll_px", x, y, dx=sent_x - tx, dy=sent_y - ty, flags=self.held.flags))
                sent_x, sent_y = tx, ty
        if home is not None:
            put_pointer(home)

    async def _reach(self, gx: float, gy: float, click: bool = True) -> None:
        if self.overlay is None or not self.overlay.running:
            return
        now, (px, py, t) = time.monotonic(), self._hand
        away = ((gx - px) ** 2 + (gy - py) ** 2) ** 0.5
        if not click and away < 6:
            return
        quick = click and now - t < 0.35
        seconds = 0.09 if quick else min(0.24, 0.09 + 0.03 * math.log2(1 + away / 40)) * PACES[self.pace]
        self._hand = (gx, gy, now + (0 if quick else seconds))
        self.overlay.fly(gx, gy, seconds, click=click)
        if not quick:
            await asyncio.sleep(seconds * 0.85)

    async def _mark(self, cmd: Command, res: ExecResult, frame: Frame | None = None) -> ExecResult:
        """Drawing on the screen. It touches no app, so nothing can go wrong by it."""
        if not self.live or self.overlay is None or not self.overlay.running:
            return res
        if cmd.verb == "sticky":
            self.overlay.sticky(cmd.args["text"])
        elif cmd.verb == "clear":
            self.overlay.clear()
        else:
            what = cmd.args["find"]
            rect = None
            if hasattr(self.local_elements, "control_at"):
                rect = await asyncio.to_thread(self.local_elements.control_at, what)
            spot = re.fullmatch(r"\s*(\d{1,4})\s*[, ]\s*(\d{1,4})\s*", what)
            if rect is None and spot and frame is not None and max(int(spot[1]), int(spot[2])) <= 1000:
                x, y = Mapping.for_frame(frame).to_global(int(spot[1]) * frame.width // 1000, int(spot[2]) * frame.height // 1000)
                rect = (x - 18, y - 18, 36, 36)
            if rect is None and self.local_elements:
                rect = await asyncio.to_thread(self.local_elements.locate, what)
            if rect is None and self.local_elements and not what.startswith("#"):  # further up or down: go there first
                await self._glide(Command("glide", {"way": "to", "px": 0, "find": cmd.args["find"]}, cmd.raw, cmd.index), None, ExecResult(cmd))
                rect = await asyncio.to_thread(self.local_elements.locate, cmd.args["find"])
            if rect is None:
                res.error = "that is not on screen; use a shorter piece of the text, exactly as shown, or the control's number: circle #12 \"note\""
                return res
            self.overlay.mark(cmd.args["kind"], rect, cmd.args["label"])
            self._hand = (rect[0] + rect[2], rect[1] + rect[3], time.monotonic())
            await asyncio.sleep(0.55 * PACES[self.pace])  # let the line be drawn before the next thing happens
        return res

    async def _post_events(self, res: ExecResult) -> None:
        prev: OSEvent | None = None
        for ev in res.events:
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                break
            if ev.kind == "sleep":
                await asyncio.sleep(ev.ms / 1000.0)
                continue
            if self.live and prev is not None and prev.kind == "mouse_move" and ev.kind == "mouse_down":
                await asyncio.sleep(0.015)  # let the target see hover before the press
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                break
            if self.taken_over is not None and self.taken_over():
                res.error = TAKEN_OVER
                break
            self.backend.post(ev)
            if ev.kind == "key_down" and ev.key not in self.held.keys:
                self.held.keys.append(ev.key)
            elif ev.kind == "key_up" and ev.key in self.held.keys:
                self.held.keys.remove(ev.key)
            elif ev.kind == "mouse_down":
                self.held.button = ev.button
            elif ev.kind == "mouse_up":
                self.held.button = None
            prev = ev

    def release_all(self) -> list[OSEvent]:
        evs = release_all(self.held)
        for ev in evs:
            try:
                self.backend.post(ev)
            except Exception:
                pass
        return evs
