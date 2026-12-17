"""Waits that were cut: after speech, after a step nothing answers, and before a click on words in the picture."""
import asyncio
import time
from types import SimpleNamespace

import pytest
from test_still_true import push
from test_still_true_review import go, wired
from test_video_session import live  # noqa: F401

from freefall.act import see_text
from freefall.act.ax_table import LocalElements
from freefall.commands import Command
from freefall.companion import PAUSE, Ears


def test_the_silence_that_ended_a_voice_counts_as_silence():
    now = [10.0]
    ears = Ears(lambda: now[0])
    ears.voice(True)
    ears.voice(False)
    assert ears.quiet == 0.0  # its words are still on their way
    ears.said()
    assert ears.quiet == pytest.approx(PAUSE)
    now[0] += 0.1
    ears.voice(True)
    assert ears.quiet == 0.0  # they go on


def settle_time(brain, verb):
    brain.cfg.app_response_timeout_s = 0.8
    brain._last_dispatch_t = brain.clock.now()
    brain._turn_verbs = {verb}

    async def run():
        t = time.monotonic()
        await brain._settle()
        return time.monotonic() - t

    return asyncio.run(run())


def test_a_step_nothing_answers_is_not_waited_for_long(live):
    brain, _ = wired(live)
    brain.ring.newest().t = -1.0
    assert settle_time(brain, "type") < 0.6 and brain._unanswered


def test_opening_something_may_take_its_time(live):
    brain, _ = wired(live)
    brain.ring.newest().t = -1.0
    assert settle_time(brain, "open") >= 0.75


def test_an_answer_that_comes_late_holds_the_next_typing(live):
    brain, _ = wired(live)
    typing = Command("type", {"text": "again"}, 'type "again"')
    frame = brain.ring.newest()
    brain._unanswered = True
    assert brain._still_true(typing, frame)  # still no answer: go on
    push(brain, (400, 400))
    assert not brain._still_true(typing, frame)
    assert brain._still_true(typing, brain.ring.newest())


def test_typing_is_not_held_when_the_last_step_was_answered(live):
    brain, _ = wired(live)
    frame = brain.ring.newest()
    push(brain, (400, 400))
    assert brain._still_true(Command("type", {"text": "x"}, 'type "x"'), frame)


def test_late_answer_end_to_end(live):
    def change(brain, n):
        if n == 2:
            push(brain, (400, 400))

    brain, backend = wired(live, ['type "one"\n', 'type "two"\n', 'done "ok"\n'], change)
    go(brain)
    assert any(x.startswith('type "two"') and "not done" in x for x in brain.confirmed)


@pytest.mark.parametrize("lines, waited, clicks", [
    ([("Saffron", (100, 100, 80, 20))], False, 1),  # there to read: clicked at once
    ([("Saffron", (100, 100, 80, 20)), ("Saffron", (300, 300, 80, 20))], True, 0),  # which one?
    ([("Saffron Walden guide", (100, 100, 200, 20))], True, 1),  # not word for word: the list gets its time first
])
def test_words_in_the_picture_are_clicked_without_waiting_for_the_list(live, monkeypatch, lines, waited, clicks):
    brain, backend = wired(live)
    brain.executor.still_true = None
    frame = brain.ring.newest()
    frame.meta["focus_pid"] = 7
    asked = []

    async def resolve(name, verb, timeout=1.5, number=0, patience=0.4):
        asked.append(patience)
        return "no such control in the front window"

    brain.executor.local_elements = SimpleNamespace(resolve=resolve, _latest=lambda: frame, _pid=7, menu_called=lambda n: ("", ""))
    monkeypatch.setattr(see_text, "read", lambda *a: lines)
    press = Command("el_press", {"el": 0, "element": {"role": "AXButton", "title": "Saffron", "x": 0, "y": 0, "w": 1, "h": 1}}, 'press "Saffron"')
    asyncio.run(brain.executor.execute(press, frame))
    assert asked == ([0.0, 0.4] if waited else [0.0])
    assert sum(e.kind == "mouse_down" for e in backend.posted) == clicks


def test_no_patience_means_one_look():
    e = LocalElements.__new__(LocalElements)
    frame = SimpleNamespace(meta={"focus_pid": 7})
    e._latest, e._pid = (lambda: frame), 7
    e.reader = lambda f, pid: SimpleNamespace(get=lambda n: None, find=lambda n, v: [], own=lambda h: h, near=lambda n: ["Other"], elements={})
    t = time.monotonic()
    assert "no such control" in asyncio.run(e.resolve("Saffron", "el_press", patience=0.0))
    assert time.monotonic() - t < 0.15
