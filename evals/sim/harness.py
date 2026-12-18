"""Wire the real Brain to the simulated desktop.

The brain, its prompt, its parser, the provider and the safety gate are the
real ones. What is swapped out is everything that would touch this Mac:
capture (frames are drawn from the sim), the accessibility reader (tables come
from the sim's controls) and the executor's OS side (commands change the sim).
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from freefall.act.events import OSEvent
from freefall.act.executor import ExecResult, Executor
from freefall.capture.desk import describe, windows_seen
from freefall.capture.gate import downscale, encode_jpeg
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.commands import ELEMENT_VERBS, MUTATING, Command, element_name
from freefall.elements import FIELDS
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame

from .desktop import SCREEN_H, SCREEN_W, TITLE_H, App, Desktop

MODS = {"cmd", "shift", "option", "control", "fn", "rightcmd", "rightshift", "rightoption", "rightcontrol"}


class SimBackend:
    """Takes the OS events the real executor plans and applies them to the sim."""

    name = "sim"

    def __init__(self, desk: Desktop) -> None:
        self.desk = desk
        self.mods: set[str] = set()
        self.posted: list[OSEvent] = []

    def post(self, e: OSEvent) -> None:
        self.posted.append(e)
        d = self.desk
        if e.kind == "mouse_move" and e.x is not None:
            d.pointer = (e.x, e.y)
        elif e.kind == "mouse_down":
            x, y = (e.x, e.y) if e.x is not None else d.pointer
            d.click(x, y, e.click_state, e.button)
        elif e.kind == "key_down":
            if e.key in MODS:
                self.mods.add(e.key)
            else:
                d.key(e.key, set(self.mods))
        elif e.kind == "key_up" and e.key in MODS:
            self.mods.discard(e.key)
        elif e.kind == "unicode" and e.text:
            d.type_text(e.text)
        elif e.kind == "scroll":
            d.scroll(e.x if e.x is not None else d.pointer[0], e.y if e.y is not None else d.pointer[1], -e.dy)


class SimCapture:
    """Draws the desk after each change, as the capture stream would: the front
    window (video_focus = window) at most `max_edge` px, a moment after the change."""

    def __init__(self, desk: Desktop, ring: FrameRing, clock: SessionClock, max_edge: int = 1280,
                 view: str = "window", latency_s: float = 0.04, quality: int = 70) -> None:
        self.desk, self.ring, self.clock = desk, ring, clock
        self.max_edge, self.view, self.latency_s, self.quality = max_edge, view, latency_s, quality
        self._seen = -1
        self.frames = 0
        self.render_ms: list[float] = []

    def snap(self) -> Frame:
        t0 = time.monotonic()
        d = self.desk
        self._seen = d.version
        app = d.front()
        img = d.render()
        vx, vy, vw, vh = d.view_of(app) if self.view == "window" else (0, 0, SCREEN_W, SCREEN_H)
        img = downscale(img.crop((round(vx), round(vy), round(vx + vw), round(vy + vh))), self.max_edge)
        meta = {"backend": "sim", "windows": len(d.windows())}
        if app is not None:
            meta.update(focus=app.name, focus_pid=app.pid, title=app.title())
        f = Frame(encode_jpeg(img, self.quality), img.width, img.height, self.clock.now(),
                  display=DisplayGeometry(1, vx, vy, vw, vh, 2.0), meta=meta)
        self.ring.push(f)
        self.frames += 1
        self.render_ms.append((time.monotonic() - t0) * 1000)
        return f

    async def run(self) -> None:
        changed_at = None
        while True:
            await asyncio.sleep(0.02)
            if self.desk.version != self._seen:
                now = time.monotonic()
                changed_at = changed_at or now
                if now - changed_at >= self.latency_s:  # the app takes a moment to draw
                    changed_at = None
                    self.snap()


class SimElements:
    """The element store the brain reads: the front window's controls, read now."""

    def __init__(self, desk: Desktop, ring: FrameRing) -> None:
        self.desk, self.ring = desk, ring
        self._table = None
        self.reads = 0

    def _frame(self, seq: int, width: int, height: int) -> Frame | None:
        for f in reversed(self.ring.latest(64)):
            if f.seq == seq and (f.width, f.height) == (width, height):
                return f
        return None

    async def wait_for(self, seq: int, width: int, height: int, timeout: float = 1.6):
        self.reads += 1
        f = self._frame(seq, width, height)
        self._table = None
        front = self.desk.front()
        if f is None or f.display is None or front is None or f.meta.get("focus") != front.name:
            return None  # the window has changed since this frame: as a real read of another app's pid, nothing fits
        d = f.display
        self._table = self.desk.table(seq, width, height, (d.x, d.y, d.width_pt, d.height_pt))
        return self._table

    def for_frame(self, width: int, height: int):
        t = self._table
        return t if t is not None and t.fits(width, height) else None

    async def page_ready(self, timeout: float = 5.0) -> None:
        return None

    def commands(self, limit: int = 60) -> str:
        app = self.desk.front()
        return ", ".join(f'"{p}"' for p in list(app.menus())[:limit]) if app else ""


class SimExecutor(Executor):
    """The real executor for pointer and key commands (planned into OS events that
    the sim backend applies); element, open, close, select, find and scroll-by-name
    commands are done on the sim directly, as the live executor does them through
    accessibility. Never live: nothing reaches this Mac."""

    def __init__(self, desk: Desktop, clock: SessionClock, killswitch: KillSwitch | None = None) -> None:
        super().__init__(SimBackend(desk), clock, killswitch, live=False)
        self.desk = desk
        self.first_action_t: float | None = None  # monotonic
        self.log: list[str] = []

    async def execute(self, cmd: Command, frame: Frame | None) -> ExecResult:
        if cmd.verb in MUTATING and self.first_action_t is None:
            self.first_action_t = time.monotonic()
        res = await self._sim(cmd, frame)
        if res is None:
            res = await super().execute(cmd, frame)
            res.injected = res.error is None and cmd.verb in MUTATING
        self.log.append(f"{cmd.as_written} -> {res.error or 'ok'}" + (f" ({res.note})" if res.note else ""))
        return res

    async def _sim(self, cmd: Command, frame: Frame | None) -> ExecResult | None:
        res = ExecResult(cmd)
        d, v, a = self.desk, cmd.verb, cmd.args
        if v in ELEMENT_VERBS:
            res.posted_t = self.clock.now()
            res.error = self._element(cmd)
        elif v == "open":
            res.posted_t = self.clock.now()
            res.error = d.open(a.get("text", ""))
        elif v == "close":
            res.posted_t = self.clock.now()
            res.error = d.close(a.get("text", ""))
        elif v == "place":
            res.posted_t = self.clock.now()
            res.note = "windows stay where they are in this desk"
        elif v == "select":
            res.posted_t = self.clock.now()
            res.error = self._select(a["text"])
        elif v == "find":
            res.posted_t = self.clock.now()
            res.error, res.note = self._find(a["text"])
        elif v == "glide":
            res.posted_t = self.clock.now()
            res.error, res.note = self._glide(a)
        else:
            return None
        res.injected = res.error is None
        await asyncio.sleep(0.01)  # a beat, as the app takes the action
        return res

    def _element(self, cmd: Command) -> str | None:
        d = self.desk
        el, n = cmd.args["element"], cmd.args["el"]
        name = element_name(el)
        if " > " in name and cmd.verb == "el_press" and not n:
            return d.menu(name)
        sid = el.get("sid") if n else None
        if sid is None:  # named in the reply before it was on screen: look it up in the window as it is now
            app = d.front()
            if app is None:
                return "no window in front"
            t = d.table(0, *app.rect[2:4], app.rect)  # in window points
            hits = t.find(name, cmd.verb)
            if len(hits) > 1:
                hits = t.own(hits)
            if not hits:
                near = t.near(name)
                return f"no such control {name!r} in {app.title()}" + (f"; there is {', '.join(near[:4])}" if near else "")
            if len(hits) > 1:
                return f"{len(hits)} controls are called {name!r}: {t.places(hits)}"
            sid = t.get(hits[0])["sid"]
        app = d.apps.get(sid[0])
        w = d.find(app, sid[1]) if app is not None and app.name not in d.hidden else None
        if w is None:
            return "that control is not there any more"
        if cmd.verb != "el_press" and d.front() is not app:
            d.activate(app.name)  # keys go to the front app: the field's app comes to the front first
            d.changed(f"activate {app.name}")
        if cmd.verb == "el_focus":
            return d.act(app, w, "focus")
        if cmd.verb == "el_press":
            return d.act(app, w, "press")
        text = cmd.args["text"]
        if w.role in FIELDS:
            d.set_field(app, w.key, text)
            return None
        if w.role == "AXPopUpButton":
            opts = app.options(w.key)
            pick = next((o for o in opts if o.casefold() == text.strip().casefold()), None)
            if pick is None:
                return f"{w.name!r} has no choice {text!r}; it has {', '.join(opts)}"
            app.choose(w.key, pick, d)
            d.changed(f"choose {app.name}.{w.key}={pick}")
            return None
        why = d.act(app, w, "press")  # not a field: it is clicked, then the text typed
        if why is None:
            d.type_text(text)
        return why

    def _select(self, words: str) -> str | None:
        f = self.desk.focused()
        if f is None:
            return "no text field has the cursor"
        app, w = f
        val = app.values.get(w.key, "")
        if words.casefold() not in val.casefold():
            return f'the field holds "{val[:60]}", not "{words[:60]}"'
        if words.casefold() == val.casefold():
            app.sel_all = True
        else:
            i = val.casefold().index(words.casefold())
            app.values[w.key] = val[:i] + val[i + len(words):]  # what is typed next replaces it: the rest stays
            app.sel_all = False
        self.desk.changed(f"select {words!r}")
        return None

    def _find(self, words: str) -> tuple[str | None, str]:
        app = self.desk.front()
        if app is None:
            return "no window in front", ""
        lines = [str(w.value or w.name) for w in self.desk.controls(app) if words.casefold() in str(w.value or w.name).casefold()]
        if not lines:
            return f'"{words}" is not in this window', ""
        return None, f'{len(lines)} place(s): ' + "; ".join(lines[:8])

    def _glide(self, a: dict) -> tuple[str | None, str]:
        d = self.desk
        app = d.front()
        if app is None:
            return "nothing to scroll in the front window", ""
        if a["way"] == "to":
            want = a["find"].casefold()
            w = next((w for w in d.controls(app) if want in str(w.value or w.name).casefold()), None)
            if w is None:
                return f'"{a["find"]}" is not in this window; use words exactly as the page has them', ""
            if w.off and w.role == "AXRow" and hasattr(app, "offset"):
                rows = [x.key for x in app.widgets() if x.role == "AXRow"]
                app.offset = max(0, rows.index(w.key) - 3)
                d.changed("scroll to")
            return None, ""
        if a["way"] in ("left", "right"):
            return None, "scroll: nothing moved, this is all there is in that direction"
        n = 10 if a["way"] == "down" else -10
        if not app.scroll(n, 0, 0):
            return None, "scroll: nothing moved, this is all there is in that direction"
        d.changed(f"scroll {app.name} {n}")
        return None, ""


class Collect:
    """Telemetry stand-in: keeps the brain's events in memory (nothing is written to runs/)."""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.t0 = time.monotonic()

    def event(self, type_: str, **fields) -> None:
        self.events.append({"type": type_, "t": round(time.monotonic() - self.t0, 3), **fields})

    def __bool__(self) -> bool:
        return True


class CallCounter:
    """Counts requests to the model server by kind, via an httpx request hook."""

    def __init__(self) -> None:
        self.turns = self.reads = 0
        self.hooked: set[int] = set()

    async def hook(self, request) -> None:
        try:
            body = json.loads(request.content or b"{}")
        except Exception:
            body = {}
        if body.get("stream"):
            self.turns += 1
        else:
            self.reads += 1

    def install(self):
        from freefall.providers import _http

        real = _http.client

        def client(base_url: str = ""):
            c = real(base_url)
            if id(c) not in self.hooked:
                self.hooked.add(id(c))
                c.event_hooks["request"] = [*c.event_hooks.get("request", []), self.hook]
            return c

        _http.client = client
        return lambda: setattr(_http, "client", real)


def desk_text(desk: Desktop) -> str:
    """What capture.desk.desk would say about this desk."""
    disp = [DisplayGeometry(1, 0, 0, SCREEN_W, SCREEN_H, 2.0)]
    return describe(disp, windows_seen(desk.windows()), desk.pointer)


def named_app(task: str, names: list[str]) -> str | None:
    """executor.named_app over the sim's apps: the app a task plainly starts in."""
    from freefall.act.executor import _plain

    text = _plain(task)
    for name in sorted(names, key=len, reverse=True):
        m = re.match(rf"\s*(?:please\s+)?(open|launch|start|go to|switch to|in|on|using|with)\s+(?:up\s+)?(?:the\s+|my\s+)?{re.escape(name)}\b", text, re.I)
        if m:
            rest = text[m.end():]
            opens = m.group(1).casefold() not in ("in", "on", "using", "with")
            if opens and not re.match(r"\s*(?:$|[,.;:!?]|(?:and|then|to|so|app|application|tab|window|up|for|in|on|please|again|now)\b)", rest, re.I):
                return None
            return name
    return None


@dataclass
class Run:
    """One task run's measurements."""

    status: str = ""
    summary: str = ""
    said: list[str] = field(default_factory=list)
    turns: int = 0
    commands: int = 0
    seconds: float = 0.0
    first_action_s: float | None = None
    first_token_ms: list[float] = field(default_factory=list)
    model_turns: int = 0
    model_reads: int = 0
    steps: list[str] = field(default_factory=list)
    replies: list[str] = field(default_factory=list)
    printed: list[str] = field(default_factory=list)
    reflex: str = ""
    error: str | None = None
    frames: int = 0

    @property
    def answer(self) -> str:
        return " ".join([self.summary, *self.said]).strip()


async def run_brain(desk: Desktop, prompt: str, provider, decider, bcfg, *, max_edge: int = 1280, view: str = "window",
                    risk: dict | None = None, warm: bool = True, timeout_s: float | None = None,
                    counter: CallCounter | None = None, on_brain: Callable | None = None) -> Run:
    """Run the real Brain on `prompt` against `desk` until it ends. `desk` is left in its final state."""
    from freefall.brain import Brain
    from freefall.brain.prompt import NATIVE_PROMPT
    from freefall.safety.gate import SafetyGate

    clock, ring, ks = SessionClock(), FrameRing(64), KillSwitch()
    cap = SimCapture(desk, ring, clock, max_edge=max_edge, view=view)
    cap.snap()
    executor = SimExecutor(desk, clock, ks)
    elements = SimElements(desk, ring)

    async def allow(cmd, verdict) -> bool:  # nobody at this desk to ask: a risky step is allowed and noted
        printed.append(f"confirm asked for {cmd.as_written}: allowed")
        return True

    gate = SafetyGate(decider, confirm=allow, live=False, confirmations=False, **(risk or {}))
    tele, printed, run = Collect(), [], Run()
    brain = Brain(provider=provider, decider=decider, ring=ring, executor=executor, gate=gate, clock=clock,
                  telemetry=tele, killswitch=ks, config=bcfg, printer=printed.append, elements=elements)
    brain.before = [f"Apps open now: {', '.join(sorted(n for n in desk.apps if n not in desk.hidden))}."]
    brain.desk = lambda: desk_text(desk)
    if on_brain:
        on_brain(brain)
    capture = asyncio.create_task(cap.run())
    t0 = time.monotonic()
    turns0, reads0 = (counter.turns, counter.reads) if counter else (0, 0)
    try:
        ready = asyncio.create_task(provider.warm(NATIVE_PROMPT)) if warm and getattr(provider, "_base", None) == [] else None
        # The CLI opens the app a request starts in before the model is asked (executor.reflex/named_app).
        app = named_app(prompt, list(desk.apps))
        if app:
            res = await executor.execute(Command("open", {"text": app}, f'open "{app}"'), ring.newest())
            line = f'open "{app}" ({res.error or "ok"})'
            run.reflex = line
            rest = re.sub(rf"^\s*(?:please\s+)?(?:open|launch|start|switch to|go to)\s+(?:the\s+)?{re.escape(app)}(?:\s+app)?\s*[.!]?\s*$", "", prompt, flags=re.I)
            if not rest.strip() and res.error is None:
                if ready is not None:
                    ready.cancel()
                run.status, run.summary = "done", f"{app} is open"
                return run
            brain.hints.append("Already done for this task: " + line)
        if ready is not None:
            await ready
        t0 = time.monotonic()  # timed from when the request reaches the brain, as the CLI's task line
        coro = brain.run(prompt)
        result = await (asyncio.wait_for(coro, timeout_s) if timeout_s else coro)
        run.status, run.summary, run.turns, run.commands, run.error = result.status, result.summary, result.turns, result.commands, result.error
    except asyncio.TimeoutError:
        ks.trigger("harness timeout")
        run.status, run.error = "harness_timeout", f"no result after {timeout_s} s"
    except Exception as exc:  # a crash in the brain is a result too
        run.status, run.error = "harness_error", f"{type(exc).__name__}: {exc}"
    finally:
        run.seconds = round(time.monotonic() - t0, 3)
        capture.cancel()
        await asyncio.gather(capture, return_exceptions=True)
        run.said = list(brain.said)
        run.steps = list(executor.log)
        run.first_action_s = round(executor.first_action_t - t0, 3) if executor.first_action_t and executor.first_action_t >= t0 else (0.0 if executor.first_action_t else None)
        run.first_token_ms = [round(e["ttft_ms"]) for e in tele.events if e["type"] == "turn_done" and e.get("ttft_ms") is not None]
        run.replies = [e.get("text", "") for e in tele.events if e["type"] == "turn_done"]
        run.printed = printed
        run.frames = cap.frames
        if counter:
            run.model_turns, run.model_reads = counter.turns - turns0, counter.reads - reads0
    return run


def app_of(desk: Desktop, name: str) -> App:
    return desk.apps[name]
