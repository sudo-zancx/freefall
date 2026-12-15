"""Executor: runs validated commands as OS input (live) or prints them (dry-run)."""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from copy import deepcopy
from dataclasses import dataclass, field

from ..clock import SessionClock
from ..commands import ELEMENT_VERBS, Command, element_name
from ..safety.killswitch import KillSwitch
from ..types import Frame
from .events import HeldState, OSEvent, plan_events, release_all
from .mapping import Mapping

INPUT_VERBS = {"move", "click", "double", "drag", "scroll", "type", "press", "hold", "release", "wait"}


@dataclass
class ExecResult:
    command: Command
    events: list[OSEvent] = field(default_factory=list)
    posted_t: float | None = None  # session time the last OS event was posted
    injected: bool = False
    error: str | None = None


def open_locally(target: str) -> str | None:
    """Launch or bring forward an app by name, or open a folder. None on success."""
    import os
    import subprocess
    import sys

    if sys.platform != "darwin":
        return "open is only available on macOS here"
    target = target.strip()
    path = os.path.expanduser(target)
    if target.startswith(("~", "/")):
        if not os.path.isdir(path):
            return f"no such folder: {target}"
        argv = ["/usr/bin/open", path]  # folders only: never a file, a script or a URL
    elif target.startswith("-") or "/" in target or ":" in target:
        return "open takes an app name or a folder"
    else:
        argv = ["/usr/bin/open", "-a", target]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=10)
    except Exception as exc:
        return f"open failed: {exc}"
    return None if done.returncode == 0 else (done.stderr.strip()[:120] or "open failed")


def pointer_position():
    try:
        import Quartz

        return Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    except Exception:
        return None


def put_pointer(point) -> None:
    import Quartz

    Quartz.CGWarpMouseCursorPosition(point)
    Quartz.CGAssociateMouseAndMouseCursorPosition(True)


GO_MENU = {"Desktop", "Documents", "Downloads", "Applications"}


def named_app(task: str) -> str | None:
    """The installed app or home folder a task starts in ("Open Calculator and ...", "In
    Dictionary, look up ..."), or None. Only a name the user wrote, in a
    phrase that puts the work there."""
    import re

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
    best = None
    for name in names:
        m = re.match(rf"\s*(?:please\s+)?(?:open|launch|start|go to|switch to|in|using|with)\s+(?:the\s+|up\s+)?{re.escape(name)}\b", task, re.I)
        if m and (best is None or len(name) > len(best)):
            best = name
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
    text = task.strip().rstrip(".!").strip()
    m = re.match(rf"(?:please\s+)?(?:(?:open|launch|start|show|go to|switch to|bring up)(?:\s+up)?|in)\s+(?:the\s+|my\s+)?{re.escape(bare)}"
                 r"(?:\s+(?:app|folder))?(?:\s+in\s+(?:the\s+)?finder)?", text, re.I)
    if not m:
        return None
    rest = text[m.end():]
    lines = [f'open "{start}"']
    if not rest.strip():
        return None if re.match(r"(?:please\s+)?in\b", text, re.I) else lines
    m = re.fullmatch(r"\s*(?:,\s*)?(?:and\s+|then\s+|and then\s+)?(?:show(?:\s+me)?|go to|open|select|switch to)\s+(?:the\s+)?"
                     r"([\w&’' -]{2,40}?)(?:\s+(?:page|pane|panel|tab|section|settings))?", rest, re.I)
    if not m or re.search(r"\b(and|then|or|with|for|to|in|of|first|last|next|new|my|all)\b", m.group(1), re.I):
        return None
    return lines + [f'press "{m.group(1).strip()}"']


class Executor:
    def __init__(self, backend, clock: SessionClock, killswitch: KillSwitch | None = None, live: bool = False):
        self.backend = backend
        self.clock = clock
        self.killswitch = killswitch or KillSwitch()
        self.live = live
        self.held = HeldState()
        # A run with no app client (the command line) does these itself:
        self.local_elements = None  # ax_table.LocalElements: `press #N` acts on the control itself
        self.system_prompt = None  # focus.system_prompt: no input while a macOS prompt is up
        self._keys_t = 0.0  # when the last key event was posted (monotonic)
        self.overlay = None  # overlay.Overlay: shows each action where it happens
        self.local_open = False  # `open "App"` launches or activates the app

    async def execute(self, cmd: Command, frame: Frame | None) -> ExecResult:
        res = ExecResult(cmd)
        if self.live and self.system_prompt is not None and cmd.verb in INPUT_VERBS - {"wait", "release"}:
            # Mouse and key events go to whatever is in front, so a prompt could take them.
            if await asyncio.to_thread(self.system_prompt):
                res.error = ASKING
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
            if not n:  # a control that was not on screen when the line was written
                if not self.live:
                    return res
                if " > " in element_name(el):
                    res.posted_t = self.clock.now()
                    res.error = await asyncio.to_thread(self.local_elements.menu, element_name(el))
                    res.injected = res.error is None
                    return res
                found = await self.local_elements.resolve(element_name(el), cmd.verb)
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
            if self.live and not self.killswitch.stopped:
                self._show(x, y, frame)
                why = await asyncio.to_thread(self.local_elements.act, n, cmd.verb)
                if why and why != "unsupported":
                    res.error = why
                    return res
            if why is None:
                res.posted_t, res.injected = self.clock.now(), True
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
                typed = await self.execute(Command("type", {"text": cmd.args["text"]}, cmd.raw, cmd.index), frame)
                res.events += typed.events
                res.error, res.posted_t, res.injected = typed.error, typed.posted_t, typed.injected
                if res.error is None and self.live:
                    await self.local_elements.typed(n, cmd.args["text"])
            res.command = cmd
            return res
        if cmd.verb == "open" and self.live:
            if not self.local_open:
                # Opening apps and folders is done by the Freefall app client.
                res.error = "open needs the Freefall app client"
                return res
            name = cmd.args.get("text", "")
            res.posted_t = self.clock.now()  # the app can be on screen before `open` returns
            place = name.rstrip("/").removeprefix(str(Path.home()) + "/").removeprefix("~/").removeprefix("/")
            if self.local_elements is not None and place in GO_MENU and name.startswith(("~", "/")):
                # Finder goes there itself. `open` would need this process to
                # have access to the folder, and macOS would stop to ask.
                res.error = await asyncio.to_thread(open_locally, "Finder") or await self.local_elements.app_in_front("Finder")
                if res.error is None:
                    res.error = await asyncio.to_thread(self.local_elements.menu, f"Go > {place}")
            else:
                res.error = await asyncio.to_thread(open_locally, name)
                if res.error is None and self.local_elements is not None:
                    # The next line may type: never before the app is really in front.
                    res.error = await self.local_elements.app_in_front(name)
            res.injected = res.error is None
            return res
        if cmd.verb not in INPUT_VERBS:
            res.posted_t = self.clock.now()
            return res
        if self.live and cmd.verb in {"click", "double", "drag", "move", "scroll"} and "x" in cmd.args:
            self._show(cmd.args["x"], cmd.args["y"], frame)
        try:
            mapping = Mapping.for_frame(frame) if frame is not None else None
            res.events = plan_events(cmd, mapping, deepcopy(self.held))
        except Exception as exc:
            res.error = str(exc)
            return res
        # With a pointer of its own on screen, a click borrows the user's for an instant.
        home = None
        if self.live and self.overlay is not None and self.overlay.running and cmd.verb in {"click", "double"}:
            home = pointer_position()
        try:
            await self._post_events(res)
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
        return res

    def _show(self, x: float, y: float, frame: Frame | None) -> None:
        if self.overlay is not None and frame is not None:
            self.overlay.fly(*Mapping.for_frame(frame).to_global(x, y))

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
