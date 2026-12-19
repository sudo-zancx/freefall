"""One live session with the user, from the first word to the last.

Nothing is set up or torn down per request: the screen stays captured, the
conversation goes on, and while nobody is asking anything the model already
reads what is in front (`Brain.attend`). When words arrive only the words are
new to it. Measured with Qwen 4 35B on Basalt over the LAN, same screen: the
first step was written after 130 ms, against 960 ms when the screen had to be
read after the words.
"""
from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path

from .act.shell import OwnShells
from .brain.loop import STILL, RunResult, timing_table

PATIENCE_S = 90.0  # how long a safety look may take on a busy model before keywords decide
FORGET_TOKENS = 16_000  # a conversation longer than this starts over before the next request
CALL_HINT = ("You are on a call: the user speaks and their words reach you as text, "
             "sometimes misheard: a word that makes no sense here is one that sounds like it (\"quit the fine dog\" is \"quit the Finder\"). "
             "After (or: ...) stands what else a short one may have been: take the one that makes sense with what is on screen and what they said before. "
             ""
             "They hear nothing: they watch what you do and read what you write.")


def _silent(*_a, **_k) -> None:
    pass


class LiveSession:
    def __init__(self, cfg, overlay, provider, out=print, log: bool = True):
        self.cfg, self.overlay, self.provider, self.out = cfg, overlay, provider, out
        self.log = log  # keep what was said, read and done: in runs/ and in the terminal
        self.call = False
        self.unheard = ""
        self.talk: list[tuple[float, str, str]] = []  # when, what was asked, what came of it
        self.brain = None
        self._watch: asyncio.Task | None = None
        self._opened = self._told_call = False
        self.half()
        self.stuck = False  # the last request ended going in circles

    # ------------------------------------------------------------------ life
    async def open(self) -> str | None:
        """Start capture and the input tap. None, or why it cannot work."""
        from .act.ax import element_chain, is_trusted
        from .act.ax_table import LocalElements
        from .act.backend import make_input_backend
        from .act.executor import Executor
        from .act.interrupt import UserInputMonitor
        from .brain import Brain, BrainConfig, Printer
        from .capture.backends import make_backend
        from .capture.capturer import Capturer
        from .capture.desk import desk
        from .capture.displays import cursor_position, pick_display
        from .capture.focus import front_window, system_prompt
        from .capture.gate import ChangeGate
        from .capture.ring import FrameRing
        from .clock import SessionClock
        from .act import see_text
        from .safety import KillSwitch, SafetyGate
        from .safety.guard import SafetyGuard
        from .tasks import TaskStore
        from .telemetry import Telemetry

        cfg = self.cfg
        if not is_trusted():
            return "Accessibility is off for the app this runs in"
        self.clock = clock = SessionClock()
        out = Printer(clock) if self.log else _silent
        ring = FrameRing(cfg.ring_size)
        self.capturer = Capturer(make_backend("sck-stream", cfg.exclude_bundle_ids), pick_display(cfg.display), clock, ring, fps=20.0,
                                 max_edge=cfg.max_edge, jpeg_quality=cfg.jpeg_quality, gate=ChangeGate(cfg.change_threshold, cfg.heartbeat_s),
                                 view=front_window)
        self.capturer.start()
        threading.Thread(target=see_text.warm, daemon=True).start()
        self.killswitch = KillSwitch()
        self.executor = Executor(make_input_backend(True), clock, self.killswitch, live=True)
        self.executor.local_open = True
        self.executor.local_elements = LocalElements(ring)
        self.executor.system_prompt = system_prompt
        # A busy model takes many seconds for the safety look; given up on, a step ends up judged by keywords.
        guard = SafetyGuard(self.provider.ask, printer=out, timeout_s=max(cfg.risk_timeout_s, PATIENCE_S))
        self.executor.shells = guard.shells = OwnShells()
        gate = SafetyGate(guard, threshold=cfg.risk_threshold, timeout_s=max(cfg.risk_timeout_s, PATIENCE_S), mode=cfg.risk_check, confirm=guard.confirm, live=True,
                          confirmations=cfg.confirmations)
        self._telemetry = lambda: Telemetry(cfg.runs_dir, clock, enabled=self.log)
        self.tasks = TaskStore(Path(cfg.data_dir) / "tasks.sqlite" if self.log else ":memory:", session=time.strftime("live-%Y%m%d-%H%M%S"))
        from .decide import get_decider

        brain = self.brain = Brain(
            provider=self.provider, decider=get_decider("local", cfg), ring=ring, executor=self.executor, gate=gate, clock=clock,
            tasks=self.tasks, killswitch=self.killswitch, printer=out, cursor=cursor_position, ax_chain=element_chain,
            elements=self.executor.local_elements,
            config=BrainConfig(max_turns=0, max_seconds=0, max_tokens=cfg.max_tokens, frames_per_turn=cfg.frames_per_turn,
                               app_response_timeout_s=min(cfg.app_response_timeout_s, 0.8), coordinate_space=cfg.coordinate_space,
                               dry_run=False, done_needs_look=True, text_turns=True, read_ahead=cfg.read_ahead, first_token_s=cfg.first_token_s, first_words=cfg.first_words, page_words=cfg.page_words, keep_frames=cfg.keep_frames, guide=getattr(cfg, "guide", False), settle_quiet_s=0.12, settle_most_s=0.45,
                               # The model itself looks at the result before it says done; the local
                               # decider has no opinion and only costs a second.
                               verify_done=False, early_done_threshold=None))
        brain.guard = guard
        self.executor.still_true = brain._still_true
        brain.opening, brain.reopen = self._opening, self.fresh
        brain.overlay = self.executor.overlay = self.overlay
        own = {self.overlay._proc.pid} if getattr(self.overlay, "_proc", None) else set()
        brain.desk = lambda: desk(own)
        loop = asyncio.get_running_loop()
        self.monitor = UserInputMonitor(
            self.killswitch,
            on_user_input=lambda kind: None if self.overlay.asking else loop.call_soon_threadsafe(brain.interrupt, f"user {kind}"),
            on_kill=lambda: loop.call_soon_threadsafe(out, "KILL SWITCH: Esc x2, stopping"),
        ).start()
        self.monitor.ignore = frozenset({"mouse_move", "scroll"})  # it has a pointer of its own
        brain.user_idle = self.monitor.idle_for
        if self.monitor.error:
            return f"{self.monitor.error}; without it Esc twice could not stop anything"
        return None

    def close(self) -> None:
        if self._watch is not None:
            self._watch.cancel()
        if self.brain is not None:
            self.executor.release_all()
            self.monitor.stop()
            self.capturer.stop()
            self.tasks.close()

    # ---------------------------------------------------------------- between
    def _opening(self) -> list[str]:
        """What a conversation needs to know once: the apps here, what came
        before it in a few lines, and that this is a call."""
        out = []
        if not self._opened:
            from .act.executor import apps_here

            now = time.monotonic()
            out = [apps_here()] + [f'Earlier the user asked: "{a[:300]}" and you ended with: "{b[:500]}"' for t, a, b in self.talk[-4:] if now - t < 1200]
        if self.call and not self._told_call:
            out.append(CALL_HINT)
        self._opened, self._told_call = True, self.call
        return out

    def fresh(self) -> None:
        """The conversation has started over: nothing in it has been shown or said."""
        self._opened = self._told_call = self.stuck = False
        if self.brain is not None:
            self.brain._listed, self.brain._pages, self.brain._seen_view = None, ([], 0), None

    def watch(self, on: bool) -> None:
        """Keep the model up to date with the screen while nothing runs."""
        if on and (self._watch is None or self._watch.done()):
            self._watch = asyncio.create_task(self.brain.attend())
            self._watch.add_done_callback(lambda t: t.cancelled() or t.exception() is None or self.out(f"reading ahead stopped: {t.exception()!r}"))
        elif not on and self._watch is not None:
            self._watch.cancel()
            self._watch = None

    # ------------------------------------------------------------------- work
    def stop(self, why: str = "Stop pressed") -> None:
        self.killswitch.trigger(why)

    def half(self) -> None:
        """A job is about to begin on half a sentence: nothing is known of the rest."""
        self._begun = self._dropped = False
        self._rest: str | None = None

    def whole(self, text: str) -> None:
        """The rest of the sentence a job was begun on has come."""
        if self._begun:
            self.brain.whole(text)
        else:
            self._rest = text

    def drop(self) -> None:
        """It was begun on half a sentence, and the whole one asks for something else."""
        self._dropped = True
        self.stop("the whole sentence asked for something else")

    async def glance(self) -> tuple[dict | None, str]:
        """The front window for a conversation about it: a picture and its words."""
        from .act.ax_table import LocalElements
        from .commands import quote

        for _ in range(40):  # the first look after a while: capture has only just begun
            if (f := self.brain.ring.newest()) is not None:
                break
            await asyncio.sleep(0.05)
        if f is None:
            return None, ""
        table = await LocalElements(self.brain.ring).wait_for(f.seq, f.width, f.height)
        words = (table.page or table.state_text(limit=200))[:6000] if table is not None else ""
        title = getattr(table, "title", "")
        return self.provider._screen_part([f]), (f"On their screen now (the picture): {f.meta.get('focus') or 'an app'}" + (f", titled {quote(title)}" if title else "")
                                                 + (f". What it says:\n{words}" if words else "") + "\n\n")

    async def run(self, text: str, before: list[str] | None = None, order: bool | None = True, early: bool = False) -> RunResult:
        """`before`: the conversation that led to this, as background. `order`: what
        a quick judgment took the words for. False: talk. Then nothing shows on
        screen and nothing on the Mac moves; the answer is in the result, and
        status "act" means that Freefall, asked twice, sees an order in it."""
        brain, overlay = self.brain, self.overlay
        if self._watch is not None:  # one reader at a time; what it has read stays read
            while brain._reading and not self._watch.done():
                await asyncio.sleep(0.005)  # nearly there, and it is just what this request needs
            self._watch.cancel()
            await asyncio.gather(self._watch, return_exceptions=True)
            self._watch, brain._reading = None, False
        if early and self._dropped:
            return RunResult("stopped")
        if early and self._rest:
            text, early = self._rest, False
        self._dropped = False
        tele = self._telemetry()
        brain.telemetry = tele
        brain.begin()
        self._begun = True
        brain.order, brain.early = order, early
        brain.hints = self._opening()
        if before:
            brain.hints.append("What was said before:\n" + "\n".join(x[:400] for x in before))
        overlay.on_stop = self.stop
        if order is not False:
            overlay.clear()
            overlay.label("Thinking")
        brain.print(f"task: {text}")
        result = RunResult("error")
        try:
            result = await brain.run(text + STILL if early else text)
        finally:
            self._begun = brain.early = False
            self.executor.release_all()
            overlay.on_stop = None
            if not self._dropped:
                self.talk.append((time.monotonic(), brain.task.split(STILL)[0] if early else text, result.summary or result.status))
            if brain.tasks.active() is not None:
                brain.tasks.done(brain.tasks.active().id)
            tele.close()
        if order is False:
            pass  # the companion shows it when they have stopped speaking
        elif self._dropped:
            overlay.done()
        elif result.status in ("done", "asked"):
            overlay.done()
            if result.summary and result.summary != "done" and not brain.heard(result.summary):
                overlay.say(result.summary)
        else:
            overlay.error("Stopped" if result.status == "stopped" else "Couldn't finish")
            if result.status != "stopped":
                overlay.say(str(result.error or result.summary)[:300])
        brain.print(f"result: {result.status} after {result.turns} turn(s), {len(result.timings)} command(s)"
                    + (f": {result.summary}" if result.summary else "") + (f" [{result.error}]" if result.error else ""))
        if self.log:
            self.out(timing_table(result.timings))
        self.stuck = result.status in ("asked", "error", "timeout") and str(result.summary).startswith("Stopped") or result.status in ("error", "timeout") or getattr(brain, "_ruts", 0) > 0
        self.unheard = " ".join(brain.transcript[brain._hears:])  # said as it was finishing: still to do
        return result

    def long(self) -> bool:
        """The conversation has grown long enough to slow replies and blur what matters."""
        t = getattr(self.provider, "timing", None)
        turns = len(getattr(self.provider, "_turns", ()))
        if self.stuck:
            return True  # the next request must not go on with what led nowhere
        return (getattr(t, "input_tokens", None) or 0) > FORGET_TOKENS or turns >= 2 * getattr(self.provider, "video_history", 16) - 12
