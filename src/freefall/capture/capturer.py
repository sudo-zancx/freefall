"""Continuous change-gated capture loop on a background thread."""
from __future__ import annotations

import threading
import time
from typing import Callable

from PIL import Image

from ..clock import SessionClock
from ..types import DisplayGeometry, Frame
from .gate import ChangeGate, downscale, encode_jpeg
from .ring import FrameRing


class Capturer:
    """Grabs the chosen display at up to `fps`, keeps changed (or heartbeat)
    frames, encodes them to JPEG and pushes them into a FrameRing."""

    def __init__(
        self,
        backend,
        display: DisplayGeometry,
        clock: SessionClock,
        ring: FrameRing | None = None,
        *,
        fps: float = 4.0,
        max_edge: int = 1280,
        jpeg_quality: int = 70,
        gate: ChangeGate | None = None,
        on_frame: Callable[[Frame], None] | None = None,
        view: Callable[[DisplayGeometry], tuple | None] | None = None,
    ):
        self.backend = backend
        self.display = display
        self.clock = clock
        self.ring = ring or FrameRing()
        self.fps = fps
        self.max_edge = max_edge
        self.jpeg_quality = jpeg_quality
        self.gate = gate or ChangeGate()
        self.on_frame = on_frame
        # (name, rect in global points) of the region to send instead of the whole display
        self.view = view
        self.ring.fed = True  # from now on an old picture means trouble, not a still screen
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.stats = {"grabs": 0, "kept": 0, "errors": 0, "grab_ms": 0.0, "encode_ms": 0.0}
        self.last_error: str | None = None

    def capture_once(self) -> Frame | None:
        t = self.clock.now()
        t0 = time.monotonic()
        display, focus, focus_pid = self.display, None, 0
        found = self.view(display) if self.view else None
        if found:
            # Grab the display at its own size and keep the region, so the
            # region's pixels are not thrown away by fitting the whole screen.
            name, (x, y, w, h) = found[0], found[1]
            display = found[2] if len(found) > 2 else display  # the window's own display
            focus_pid = found[3] if len(found) > 3 else 0
            full = self.backend.grab(display, int(max(display.width_pt, display.height_pt) * display.scale))
            k = full.width / display.width_pt
            img = full.crop((round((x - display.x) * k), round((y - display.y) * k),
                             round((x - display.x + w) * k), round((y - display.y + h) * k)))
            img = downscale(img, self.max_edge)
            display, focus = DisplayGeometry(display.display_id, x, y, w, h, display.scale), name
        else:
            img: Image.Image = self.backend.grab(display, self.max_edge)
        t1 = time.monotonic()
        self.stats["grabs"] += 1
        self.stats["grab_ms"] = round((t1 - t0) * 1000, 1)
        last = self.ring.newest()
        if last is not None and last.display is not None and (
                (last.display.x, last.display.y, last.display.width_pt, last.display.height_pt) != (display.x, display.y, display.width_pt, display.height_pt)
                or last.meta.get("focus_pid", focus_pid) != focus_pid):
            self.gate.last_thumb = None  # a window that only moved may look the same, but a click there would miss
        keep, changed, score = self.gate.check(img, t)
        if not keep:
            # The screen still matches the newest kept frame: record that so the
            # observation clock measures real staleness, not gate hold time.
            newest = self.ring.newest()
            if newest is not None:
                newest.meta["verified_t"] = t
            return None
        jpeg = encode_jpeg(img, self.jpeg_quality)
        self.stats["encode_ms"] = round((time.monotonic() - t1) * 1000, 1)
        self.stats["kept"] += 1
        frame = Frame(
            jpeg=jpeg,
            width=img.width,
            height=img.height,
            t=t,
            display=display,
            changed=changed,
            diff=round(score, 2),
            meta={"grab_ms": self.stats["grab_ms"], "encode_ms": self.stats["encode_ms"], "backend": self.backend.name,
                  **({"focus": focus, "focus_pid": focus_pid} if focus is not None else {})},
        )
        self.ring.push(frame)
        if self.on_frame:
            self.on_frame(frame)
        return frame

    def _run(self) -> None:
        period = 1.0 / max(self.fps, 0.1)
        while not self._stop.is_set():
            start = time.monotonic()
            try:
                self.capture_once()
            except Exception as exc:  # keep capturing; surface the last error
                self.stats["errors"] += 1
                self.last_error = str(exc)
            elapsed = time.monotonic() - start
            self._stop.wait(max(0.0, period - elapsed))

    def start(self) -> "Capturer":
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="freefall-capture", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
        close = getattr(self.backend, "close", None)
        if close:
            close()  # a stream backend keeps capturing until told to stop
