"""The screen stream when macOS does not answer. No screen is captured here."""
import time

import pytest
from PIL import Image

from freefall.capture import backends
from freefall.capture.backends import CaptureError, SCKBackend, SCKStreamBackend
from freefall.types import DisplayGeometry

D = DisplayGeometry(1, 0.0, 0.0, 100.0, 100.0, 1.0)


def running(monkeypatch):
    b, starts = SCKStreamBackend(), []

    def start(display, max_edge):
        starts.append(1)
        b._stream, b._key, b.alive_at = object(), (display.display_id, max_edge), time.monotonic()
        b._latest = Image.new("RGB", (4, 4), (len(starts), 0, 0))

    monkeypatch.setattr(b, "_start", start)
    b.grab(D, 100)
    return b, starts


def test_a_stream_that_went_silent_is_started_again(monkeypatch):
    b, starts = running(monkeypatch)
    b.alive_at -= backends.SILENT_S + 0.1
    assert b.grab(D, 100).getpixel((0, 0)) == (2, 0, 0) and len(starts) == 2


def test_a_still_screen_keeps_its_stream(monkeypatch):
    b, starts = running(monkeypatch)
    b.last_frame_at = time.monotonic() - 60  # no new pixels for a minute, but the stream still speaks
    b.grab(D, 100)
    assert len(starts) == 1


@pytest.mark.parametrize("lost, ok", [(0, True), (2, True), (3, False)])
def test_a_lost_answer_is_asked_for_again(monkeypatch, lost, ok):
    asked = []

    def wait(fn, timeout=5.0):
        asked.append(timeout)
        if len(asked) <= lost:
            raise CaptureError("ScreenCaptureKit timed out")
        return "content", None

    monkeypatch.setattr(backends, "_wait", wait)
    if ok:
        assert SCKBackend()._content() == "content"
    else:
        with pytest.raises(CaptureError):
            SCKBackend()._content()
    assert len(asked) == min(lost + 1, 3)
