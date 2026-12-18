"""Independent review of "act only on a picture that is still true". Offline: nothing is posted to the system."""
import asyncio
import sys
import types

import pytest
from PIL import Image
from test_still_true import pic, push
from test_video_session import avi_frames, brain_on, live, video_provider  # noqa: F401

from freefall.capture.capturer import Capturer
from freefall.capture.clip import clip_from_frames, glimpse_of, moved_on
from freefall.clock import SessionClock
from freefall.commands import Command
from freefall.types import DisplayGeometry, Frame

CLICK = Command("click", {"x": 900, "y": 505, "button": "left", "count": 1}, "click 900 505")


def wired(live, replies=(), change=lambda brain, n: None, **cfg):
    """A brain wired to its executor as session.py does it; events only go into a list."""
    _, state = live
    state["replies"] = list(replies)
    p = video_provider()
    brain, backend, _ = brain_on(p, **{"max_turns": len(replies) + 1, "text_turns": True, "early_done_threshold": None, "verify_done": False,
                                       "app_response_timeout_s": 0.05, **cfg})
    brain.cfg.dry_run = False
    brain.executor.live = True
    brain.executor.still_true = brain._still_true
    push(brain, (100, 100))
    real, n = p.stream, 0

    async def stream(messages, **kw):
        nonlocal n
        n += 1
        change(brain, n)
        async for c in real(messages, **kw):
            yield c

    p.stream = stream
    return brain, backend


def on_event(backend, kind, count, then):
    """Call `then` right after the count-th event of that kind was posted."""
    real, seen = backend.post, 0

    def post(e):
        nonlocal seen
        real(e)
        if e.kind == kind:
            seen += 1
            if seen == count:
                then()

    backend.post = post


def go(brain):
    return asyncio.run(brain.run("press the button"))


def downs(backend):
    return [e for e in backend.posted if e.kind == "mouse_down"]


def with_pid(frame, pid):
    frame.meta["focus_pid"] = pid
    return frame


# ------------------------------------------------ 1. missing or stale captures
def test_capture_that_only_fails_is_not_proof_that_nothing_changed(live):
    brain, _ = wired(live)

    class Backend:
        name, broken = "fake", False

        def grab(self, d, max_edge):
            if self.broken:
                raise RuntimeError("no frame")
            return Image.new("RGB", (1280, 720), (9, 9, 9))

    b = Backend()
    cap = Capturer(b, DisplayGeometry(1, 0.0, 0.0, 1280.0, 720.0, 1.0), brain.clock, brain.ring)
    frame = cap.capture_once()
    b.broken = True
    brain.clock.t0_mono -= 30  # half a minute without one good grab
    with pytest.raises(RuntimeError):
        cap.capture_once()
    assert not brain._still_true(CLICK, frame)


def test_a_still_screen_that_capture_keeps_confirming_passes(live):
    brain, _ = wired(live)
    frame = brain.ring.newest()
    brain.clock.t0_mono -= 30
    frame.meta["verified_t"] = brain.clock.now()
    assert brain._still_true(CLICK, frame)


def test_the_stream_can_tell_a_still_screen_from_a_dead_stream(monkeypatch):
    """An idle sample says: alive, nothing new. Dropped without a trace, both look the same."""
    from freefall.capture.backends import SCKStreamBackend

    monkeypatch.setitem(sys.modules, "Quartz", types.ModuleType("Quartz"))
    cm, sck = types.ModuleType("CoreMedia"), types.ModuleType("ScreenCaptureKit")
    cm.CMSampleBufferGetSampleAttachmentsArray = lambda *_a: [{"status": 1}]
    sck.SCStreamFrameInfoStatus, sck.SCFrameStatusComplete = "status", 0
    monkeypatch.setitem(sys.modules, "CoreMedia", cm)
    monkeypatch.setitem(sys.modules, "ScreenCaptureKit", sck)
    b = SCKStreamBackend()
    before = dict(vars(b))
    b._on_sample(object())
    assert vars(b) != before


# -------------------------------------------------- 2. mapping, moves, windows
def test_a_window_resized_in_proportion_is_another_picture():
    """Both fit into 1280x720, so the pixels may match, but a spot in them is elsewhere on screen."""
    a, b = pic(1, (100, 100)), pic(2, (100, 100))
    b.display = DisplayGeometry(1, 0, 0, 1920, 1080, 1.0)
    assert moved_on(a, b)


def test_a_window_resized_in_proportion_is_a_new_frame():
    class Backend:
        name = "fake"

        def grab(self, d, max_edge):
            return Image.new("RGB", (3840, 2160), (9, 9, 9))

    size = [1400.0, 700.0]
    cap = Capturer(Backend(), DisplayGeometry(1, 0.0, 0.0, 1920.0, 1080.0, 2.0), SessionClock(), view=lambda d: ("Preview", (10.0, 10.0, *size)))
    assert cap.capture_once() is not None
    size[:] = [1600.0, 800.0]
    f = cap.capture_once()
    assert f is not None and f.display.width_pt == 1600.0


def test_a_window_that_keeps_moving_is_never_clicked_at_its_old_place(live):
    brain, _ = wired(live)
    passed = []
    for i in range(10):
        frame = brain.ring.push(pic(0, (100, 100), at=(40 * i, 0)))
        brain.ring.push(pic(0, (100, 100), at=(40 * i + 20, 0)))
        passed.append(brain._still_true(CLICK, frame))
    assert not any(passed)


def test_another_app_in_the_same_place_is_never_waved_through(live):
    """Two steps were held for a video; then another app's window covers it, as plain at the spot."""
    brain, _ = wired(live)
    for i in range(2):
        frame = brain.ring.push(with_pid(pic(0, (100, 100)), 7))
        brain.ring.push(with_pid(pic(0, (100, 160 + i)), 7))
        assert not brain._still_true(CLICK, frame)
    frame = brain.ring.push(with_pid(pic(0, (100, 100)), 7))
    brain.ring.push(with_pid(pic(0, (300, 300), (400, 400)), 8))
    assert not brain._still_true(CLICK, frame)


# --------------------------------------------------------- 3. spatial actions
def test_a_drag_written_as_hold_and_move_is_checked_too(live):
    brain, backend = wired(live, ["move 500 500\nhold mouse\nmove 700 700\nrelease mouse\n", 'done "ok"\n'],
                           lambda b, n: n == 1 and push(b, (640, 360)))
    go(brain)
    assert not downs(backend)


def test_a_drag_is_held_when_only_its_far_end_changed(live):
    brain, _ = wired(live)
    brain._view_moved = 2  # only the spots count now
    frame = brain.ring.newest()
    push(brain, (100, 100), (900, 500))
    drag = Command("drag", {"x1": 300, "y1": 300, "x2": 905, "y2": 505}, "drag 300 300 905 505")
    assert not brain._still_true(drag, frame)


def test_a_later_step_aimed_in_a_picture_taken_after_the_last_action_is_checked(live):
    """What `press "words read from the picture"` does: it takes a new frame, reads it, clicks there."""
    brain, _ = wired(live)
    brain._turn_mutated, brain._last_dispatch_t = True, brain.clock.now()
    frame = pic(0, (100, 100))
    frame.t = brain._last_dispatch_t + 0.5
    brain.ring.push(frame)
    push(brain, (895, 500))
    assert not brain._still_true(CLICK, frame)


# ------------------------------------ 3b. the picture the model really worked from
def test_the_picture_the_model_saw_counts_not_a_newer_one_it_was_not_sent(live):
    seen, _ = live

    def change(b, n):
        if n == 1:
            f = pic(0, (85, 160))  # a word moved: too little for the glimpse that decides about sending
            f.t = b.clock.now()
            b.ring.push(f)

    brain, backend = wired(live, ['note "x"\n', "click 78 229\n", 'done "ok"\n'], change)
    brain.ring._frames.clear()
    brain.ring.push(pic(0, (85, 92)))
    go(brain)
    second = [b for b in seen if b["stream"]][1]["messages"][-1]["content"]
    sent = any(p["type"] in ("image_url", "video_url") for p in second)
    assert sent or not downs(backend)


def test_a_picture_read_ahead_is_replaced_when_a_word_changed_since():
    """The frame that brought the change is older than the samples, the newest one is only a heartbeat."""
    p = video_provider()
    p._system = "sys"
    old, now = pic(1, (85, 92)), pic(3, (85, 160))
    now.changed = False
    p._pending, p._pending_seq, p._pending_glimpse = [[p._screen_part([old])]], 1, glimpse_of(old)
    from freefall.providers.base import Message

    _, remember, _ = p._video_request([Message("system", "sys"), Message("user", "go")], [now] * 4, 10)
    assert sum(x["type"] == "image_url" for x in remember[-1]["content"]) == 1  # the new picture is sent too


# -------------------------------------------------- 5. the user comes first
def test_a_user_who_takes_over_while_the_step_is_judged_stops_it(live):
    brain, backend = wired(live, ["click 500 500\n", 'done "ok"\n'])
    real = brain.gate.finalize

    async def finalize(cmd, v):
        out = await real(cmd, v)
        if cmd.verb == "click":
            brain.interrupt("user key_down")
        return out

    brain.gate.finalize = finalize
    go(brain)
    assert not downs(backend)


def test_a_user_who_takes_over_during_the_pointers_flight_stops_the_click(live):
    brain, backend = wired(live, ["click 500 500\n", 'done "ok"\n'])

    async def show(x, y, frame):
        brain.interrupt("user mouse_down")

    brain.executor._show = show
    go(brain)
    assert not downs(backend)


def test_a_user_who_takes_over_during_a_drag_ends_it(live):
    brain, backend = wired(live, ["drag 200 200 800 800\n", 'done "ok"\n'])
    on_event(backend, "mouse_drag", 3, lambda: brain.interrupt("user mouse_down"))
    go(brain)
    kinds = [e.kind for e in backend.posted]
    assert kinds.count("mouse_up") == 1 and kinds.count("mouse_drag") < 8


@pytest.mark.parametrize("reply, kind, count", [("drag 200 200 800 800\n", "mouse_drag", 3), ("click 500 500\n", "mouse_down", 1)])
def test_esc_twice_with_the_button_down_lets_it_go_and_ends(live, reply, kind, count):
    brain, backend = wired(live, [reply + "click 100 100\n", 'done "ok"\n'])
    on_event(backend, kind, count, lambda: brain.killswitch.trigger("Esc pressed twice"))
    assert go(brain).status == "stopped"
    kinds = [e.kind for e in backend.posted]
    assert len(downs(backend)) == kinds.count("mouse_up") == 1 and kinds.count("mouse_drag") < 8
    assert brain.executor.held.button is None


def test_steps_queued_behind_the_one_the_user_interrupted_do_not_run(live):
    brain, backend = wired(live, ["click 500 500\nclick 100 100\n", 'done "ok"\n'])
    on_event(backend, "mouse_up", 1, lambda: brain.interrupt("user key_down"))
    go(brain)
    assert len(downs(backend)) == 1


def test_a_held_back_click_does_not_leave_the_key_down_that_the_reply_lets_go(live):
    held = {}

    def change(b, n):
        held[n] = list(b.executor.held.keys)
        if n == 2:
            push(b, (640, 360))

    brain, _ = wired(live, ["hold shift\n", "click 500 500\nrelease shift\n", 'done "ok"\n'], change)
    go(brain)
    assert held[2] == ["shift"] and held[3] == []


# ------------------------------------------------------------ 6. false rejects
def test_a_spot_that_never_stands_still_is_clicked_in_the_end(live):
    """A video to pause, a spinner in the button: both checks, as `_dispatch` and the executor make them."""
    brain, backend = wired(live)

    async def tries():
        for i in range(30):
            frame = brain.ring.newest()
            push(brain, (890, 500 + 12 * (i % 2)))
            if brain._still_true(CLICK, frame):
                await brain.executor.execute(CLICK, frame)
            if downs(backend):
                return i + 1

    assert asyncio.run(tries()) is not None


# -------------------------------------------------------- 7. state and bookkeeping
def test_the_model_is_told_of_every_step_that_did_not_run(live):
    brain, _ = wired(live, ["click 500 500\ntype \"hello\"\n", 'done "ok"\n'], lambda b, n: n == 1 and push(b, (640, 360)))
    go(brain)
    assert any(x.startswith("type") for x in brain.confirmed)


def test_the_risk_question_of_a_dropped_step_is_dropped_too(live):
    ended, at_second = [], []
    brain, _ = wired(live, ["click 500 500\ntype \"hello\"\n", 'done "ok"\n'],
                     lambda b, n: push(b, (640, 360)) if n == 1 else at_second.extend(ended) if n == 2 else None)
    real = brain.gate.assess

    async def assess(cmd, *a, **k):
        if cmd.verb == "type":
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                ended.append("cancelled")
                raise
        return await real(cmd, *a, **k)

    brain.gate.assess = assess
    go(brain)
    assert at_second == ["cancelled"]


# ------------------------------------------------------ 8. later steps of a reply
def test_a_second_click_is_not_made_where_the_window_no_longer_is(live):
    brain, backend = wired(live, ["click 250 500\nclick 500 500\n", 'done "ok"\n'])
    on_event(backend, "mouse_up", 1, lambda: brain.ring.push(pic(0, (100, 100), at=(400, 0))))
    go(brain)
    assert len(downs(backend)) == 1


def test_a_second_click_still_runs_when_the_first_changed_the_same_window(live):
    brain, backend = wired(live, ["click 250 500\nclick 500 500\n", 'done "ok"\n'])
    on_event(backend, "mouse_up", 1, lambda: push(brain, (640, 360)))
    go(brain)
    assert len(downs(backend)) == 2


# -------------------------------------------------------------------- 9. clips
@pytest.mark.parametrize("have, count, want", [(1, 4, [1, 1, 1, 1]), (2, 4, [1, 1, 2, 2]), (3, 4, [1, 1, 3, 3]), (4, 4, [2, 2, 4, 4]),
                                               (6, 6, [2, 2, 4, 4, 6, 6]), (5, 5, [2, 2, 4, 4, 5])])
def test_every_pair_of_a_clip_is_one_moment_and_the_last_is_the_newest(have, count, want):
    frames = [pic(i, (100, 40 * i)) for i in range(1, have + 1)]
    data, _, _ = clip_from_frames(frames, edge=1280, count=count)
    by_jpeg = {f.jpeg: f.seq for f in frames}
    assert [by_jpeg[j] for j in avi_frames(data)] == want
