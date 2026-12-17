"""Begun while the user still speaks: only what does no harm happens before the whole sentence."""
import asyncio

import pytest
from test_still_true_review import wired
from test_video_session import live  # noqa: F401

from freefall.brain.loop import STILL
from freefall.commands import Command


def run(brain, words, after, whole, until=2.0):
    async def both():
        brain.early = True
        job = asyncio.create_task(brain.run(words + STILL))
        await asyncio.sleep(after)
        before = [e.kind for e in brain.executor.backend.posted]
        if whole:
            brain.whole(whole)
        else:
            brain.killswitch.trigger("called off")
        return before, await asyncio.wait_for(job, until)

    return asyncio.run(both())


def test_clicks_and_typing_wait_for_the_whole_sentence(live):
    brain, backend = wired(live, ["click 500 500\n", 'done "ok"\n'])
    before, result = run(brain, "press the button", 0.4, "press the button")
    assert "mouse_down" not in before
    assert sum(e.kind == "mouse_down" for e in backend.posted) == 1 and result.status == "done"


def test_what_was_guessed_is_not_done_when_the_sentence_goes_on_differently(live):
    brain, backend = wired(live, ["click 500 500\n", 'done "ok"\n'])
    run(brain, "press the", 0.4, "press the other one instead")
    assert not [e for e in backend.posted if e.kind == "mouse_down"]
    assert brain.task == "press the other one instead"


def test_called_off_nothing_happens(live):
    brain, backend = wired(live, ["click 500 500\n", 'done "ok"\n'])
    _, result = run(brain, "press the", 0.3, None)
    assert result.status == "stopped" and not [e for e in backend.posted if e.kind == "mouse_down"]


@pytest.mark.parametrize("cmd, waits", [
    (Command("open", {"text": "Notes"}, 'open "Notes"'), False), (Command("think", {"text": "x"}, "think"), False),
    (Command("open", {"text": "volume: 90"}, "v"), True), (Command("type", {"text": "x"}, "type"), True),
    (Command("done", {"text": "x"}, "done"), True), (Command("say", {"text": "x"}, "say"), True), (Command("press", {"keys": ["return"]}, "press"), True),
])
def test_what_may_happen_before_the_sentence_is_over(live, cmd, waits):
    brain, _ = wired(live)
    brain.early = True

    async def go():
        try:
            await asyncio.wait_for(brain._their_words(cmd), 0.1)
            return False
        except asyncio.TimeoutError:
            return True

    assert asyncio.run(go()) is waits

