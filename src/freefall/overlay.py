"""Freefall's own pointer and status panel for a run without the Mac app.

The drawing is the app's (`freefall-client overlay`); this starts it and sends
one JSON line per change. Best effort: with no client built, or after it goes
away, every call does nothing and the task runs on.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import os
import subprocess
import sys
import threading

from pathlib import Path
from typing import Callable

from .capture.focus import COMPOSING, OWN


class Said(str):
    """Words from a call, not typed ones. `other`: what a short one may also have been."""

    other: tuple[str, ...] = ()
    sound: bytes | None = None  # the clip it was heard from, as a WAV

    def __new__(cls, text: str, other=(), sound: bytes | None = None):
        s = super().__new__(cls, text)
        s.other = tuple(other) or tuple(getattr(text, "other", ()))
        s.sound = sound or getattr(text, "sound", None)
        return s

    def full(self) -> str:
        return f"{self} (or: {' / '.join(self.other)})" if self.other else str(self)


def client_path() -> Path | None:
    p = Path(__file__).resolve().parents[2] / "app" / "build" / "freefall-client"
    return p if p.is_file() else None


# The panel's speed setting and the executor's pace for it (commands.PACES).
PANEL_PACES = {"deliberate": "careful", "balanced": "normal", "fast": "fast"}


class Overlay:
    def __init__(self, on_stop: Callable[[], None] | None = None, argv: list[str] | None = None,
                 on_task: Callable[[str], None] | None = None, on_gone: Callable[[], None] | None = None,
                 on_said: Callable[[str], None] | None = None, on_call: Callable[[bool], None] | None = None):
        self.on_stop = on_stop
        self.on_task = on_task  # with it, a shortcut opens a text field in the panel
        self.on_gone = on_gone
        self.on_hearing: Callable[[str], None] | None = None
        self.on_voice: Callable[[bool], None] | None = None  # somebody starts to speak, and pauses
        self._sound: bytes | None = None  # the clip of the next words said
        self.on_compose: Callable[[bool], None] | None = None  # the typing field opened or closed
        self.on_mode: Callable[[str], None] | None = None  # the panel's Act / Guide switch: "act" | "guide"
        self.on_pace: Callable[[str], None] | None = None  # the panel's speed: "deliberate" | "balanced" | "fast"
        self.on_said, self.on_call = on_said, on_call  # a call: each finished thought, and its start and end
        self._proc: subprocess.Popen | None = None
        self._ids = itertools.count(1)
        self._asked: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Future]] = {}
        if argv is None:
            path = client_path() if sys.platform == "darwin" else None
            # FREEFALL_SHOW_IN_RECORDINGS=1: the island shows in screen recordings (for filming a demo).
            show = os.environ.get("FREEFALL_SHOW_IN_RECORDINGS") == "1"
            argv = [str(path), "overlay", *(["--hotkey"] if on_task else []), *(["--recordable"] if show else [])] if path else None
        if argv is None:
            return
        try:
            self._proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL, text=True, bufsize=1)
        except OSError:
            return
        OWN.add(self._proc.pid)  # its panel must never get Freefall's own keys
        threading.Thread(target=self._listen, name="freefall-overlay", daemon=True).start()

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _listen(self) -> None:
        for line in self._proc.stdout:
            word, *rest = line.split() or [""]
            if word == "stop" and self.on_stop:
                self.on_stop()
            elif word == "task" and self.on_task:
                try:
                    self.on_task(str(json.loads(line[5:])[0]))
                except (ValueError, IndexError):
                    pass
            elif word == "sound":
                try:  # the clip of the words that follow, in a file the client wrote
                    p = Path(str(json.loads(line[6:])[0]))
                    self._sound = p.read_bytes() if p.suffix == ".wav" and p.stat().st_size < 8_000_000 else None
                    p.unlink(missing_ok=True)
                except (ValueError, IndexError, OSError):
                    self._sound = None
            elif word == "said" and self.on_said:
                try:
                    text, *other = str(json.loads(line[5:])[0]).split("\x1f")
                    sound, self._sound = self._sound, None
                    self.on_said(Said(text, other, sound))
                except (ValueError, IndexError):
                    pass
            elif word == "hearing" and self.on_hearing:
                try:
                    self.on_hearing(str(json.loads(line[8:])[0]))
                except (ValueError, IndexError):
                    pass
            elif word == "voice" and self.on_voice:
                self.on_voice(rest == ["on"])
            elif word == "compose":
                (COMPOSING.set if rest == ["on"] else COMPOSING.clear)()
                if self.on_compose:
                    self.on_compose(rest == ["on"])
            elif word == "mode" and rest and rest[0] in ("act", "guide") and self.on_mode:
                self.on_mode(rest[0])
            elif word == "pace" and rest and rest[0] in PANEL_PACES and self.on_pace:
                self.on_pace(rest[0])
            elif word == "call" and self.on_call:
                self.on_call(rest == ["on"])
            elif word == "answer" and len(rest) == 2:
                self._answer(rest[0], rest[1] == "yes")
        COMPOSING.clear()
        for key in list(self._asked):  # the panel is gone: nobody said yes
            self._answer(key, False)
        if self.on_gone:
            self.on_gone()

    def _answer(self, key: str, yes: bool) -> None:
        loop, fut = self._asked.pop(key, (None, None))
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(lambda: fut.done() or fut.set_result(yes))

    @property
    def asking(self) -> bool:
        return bool(self._asked)

    async def confirm(self, cmd, verdict, seconds: float = 30.0) -> bool:
        """Ask in the status panel. Only a click on Allow is a yes: no answer,
        a closed panel and any failure are a no."""
        from .commands import element_name

        if not self.running:
            return False
        key = str(next(self._ids))
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self._asked[key] = (loop, fut)
        el = cmd.args.get("element")
        what = f"Press “{element_name(el)}”?" if cmd.verb == "el_press" and el else f"Run: {cmd.as_written}"
        self._send(confirm=key, summary=what[:160], seconds=seconds)
        try:
            return await asyncio.wait_for(fut, seconds + 2)
        except asyncio.TimeoutError:
            return False
        finally:
            self._asked.pop(key, None)

    def _send(self, **msg) -> None:
        if not self.running:
            return
        try:
            self._proc.stdin.write(json.dumps(msg) + "\n")
            self._proc.stdin.flush()
        except (OSError, ValueError):
            self._proc = None

    def state(self, mode: str | None = None, pace: str | None = None) -> None:
        """Show the panel's switches as they are (an older client ignores the fields)."""
        self._send(**({"mode": mode} if mode else {}), **({"pace": pace} if pace else {}))

    def label(self, label: str, detail: str | None = None) -> None:
        self._send(label=label, **({"detail": detail} if detail else {}))

    def fly(self, x: float, y: float, seconds: float | None = None, click: bool = True) -> None:
        self._send(fly=[float(x), float(y)], click=click, **({"seconds": round(seconds, 3)} if seconds else {}))

    def mark(self, kind: str, rect, label: str = "") -> None:
        """Draw around something, the pointer tracing the line as a hand would."""
        self._send(mark=kind, rect=[float(v) for v in rect], text=label)

    def sticky(self, text: str) -> None:
        self._send(sticky=text)

    def clear(self) -> None:
        self._send(clear=True)

    def say(self, text: str) -> None:
        self._send(say=text)

    def error(self, text: str) -> None:
        self._send(error=text)

    def done(self) -> None:
        self._send(done=True)

    def close(self) -> None:
        """Close the pipe; the panel leaves by itself once its text was readable."""
        if self._proc is not None:
            try:
                self._proc.stdin.close()
            except OSError:
                pass
