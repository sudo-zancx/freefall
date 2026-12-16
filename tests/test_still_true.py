"""A step aimed at a spot runs only while the picture it was aimed at is still on screen."""
import asyncio
import io

from PIL import Image
from test_video_session import brain_on, live, video_provider  # noqa: F401

from freefall.capture.clip import moved_on
from freefall.types import DisplayGeometry, Frame


def pic(seq, *marks, at=(0, 0), size=(1280, 720)):
    """A grey window with dark marks of the size of a short word."""
    im = Image.new("RGB", size, (200, 200, 200))
    for x, y in marks:
        im.paste((20, 20, 20), (x, y, x + 30, y + 10))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=70)
    return Frame(buf.getvalue(), *size, float(seq), seq=seq, display=DisplayGeometry(1, *at, *size, 1.0))


def test_one_changed_word_counts_and_the_same_picture_does_not():
    a = pic(1, (100, 100))
    assert not moved_on(a, a)
    assert not moved_on(a, pic(2, (100, 100)))
    assert moved_on(a, pic(2, (100, 160)))
    assert not moved_on(a, pic(2, (100, 160)), at=(800, 500))  # not where it is aimed
    assert moved_on(a, pic(2, (100, 160)), at=(110, 165))
    assert moved_on(a, pic(2, (100, 100), at=(40, 0)))  # the window itself went somewhere else


def run(live, replies, change, **cfg):
    """`change(brain, n)` runs after the picture went out with request n and before its reply is read."""
    _, state = live
    state["replies"] = replies
    p = video_provider()
    brain, backend, _ = brain_on(p, max_turns=len(replies) + 1, text_turns=True, early_done_threshold=None, verify_done=False,
                                 app_response_timeout_s=0.05, **cfg)
    brain.cfg.dry_run = False
    brain.ring.push(pic(0, (100, 100)))
    real, n = p.stream, 0

    async def stream(messages, **kw):
        nonlocal n
        n += 1
        change(brain, n)
        async for c in real(messages, **kw):
            yield c

    p.stream = stream
    result = asyncio.run(brain.run("press the button"))
    return brain, [e for e in backend.posted if e.kind == "mouse_down"], result


def push(brain, *marks):
    f = pic(0, *marks)
    f.t = brain.clock.now()
    brain.ring.push(f)


def test_a_click_on_a_picture_that_is_no_longer_true_is_not_made(live):
    def change(brain, n):
        if n == 1:
            push(brain, (100, 160))

    brain, clicks, _ = run(live, ["click 500 500\ntype \"into the wrong place\"\n", "click 250 500\n", 'done "ok"\n'], change)
    assert [round(c.x) for c in clicks] == [320]  # only the second, chosen from the new picture
    assert not any("wrong place" in x and "(ok)" in x for x in brain.confirmed)  # nor what followed it


def test_a_window_that_moves_by_itself_does_not_hold_everything_up(live):
    def change(brain, n):
        push(brain, (100, 100 + 20 * n))  # a timer, far from the target

    brain, clicks, _ = run(live, ["click 700 700\n"] * 4 + ['done "ok"\n'], change)
    assert len(clicks) >= 2


def test_where_the_target_itself_changed_it_is_still_held(live):
    def change(brain, n):
        push(brain, (900, 500 + 12 * (n % 2)) if n < 4 else (900, 500))  # right under the target

    brain, clicks, _ = run(live, ["click 710 702\n"] * 4 + ['done "ok"\n'], change)
    held = sum("not done" in x for x in brain.confirmed)
    assert held >= 3


def test_the_second_step_of_a_reply_expects_the_first_ones_effect(live):
    _, state = live
    state["replies"] = ["click 250 500\nclick 500 500\n", 'done "ok"\n']
    p = video_provider()
    brain, backend, _ = brain_on(p, text_turns=True, early_done_threshold=None, verify_done=False, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    real = brain.executor.execute

    async def execute(cmd, frame):
        r = await real(cmd, frame)
        push(brain, (100, 300))
        return r

    brain.executor.execute = execute
    asyncio.run(brain.run("press both"))
    assert len([e for e in backend.posted if e.kind == "mouse_down"]) == 2


def test_a_window_that_only_moved_is_a_new_frame():
    from freefall.capture.capturer import Capturer
    from freefall.clock import SessionClock

    class Backend:
        name = "fake"

        def grab(self, d, max_edge):
            return Image.new("RGB", (1920, 1080), (9, 9, 9))

    at = [100.0]
    cap = Capturer(Backend(), DisplayGeometry(1, 0.0, 0.0, 1920.0, 1080.0, 1.0), SessionClock(), view=lambda d: ("Notes", (at[0], 50.0, 420.0, 372.0)))
    assert cap.capture_once() is not None and cap.capture_once() is None
    at[0] = 160.0
    f = cap.capture_once()
    assert f is not None and f.changed and f.display.x == 160.0
