"""What makes it a mind and not a script: it notices, remembers, checks and owns up (offline)."""
import asyncio
from types import SimpleNamespace

import pytest

from freefall.act import executor as ex
from freefall.act import see_text
from freefall.act.mapping import Mapping  # noqa: F401  (imported before the fakes below)
from freefall.brain.loop import Brain
from freefall.commands import _clean
from freefall.elements import ElementTable


def table(*els) -> ElementTable:
    out = {}
    for i, (role, title, x, y) in enumerate(els, 1):
        out[i] = {"role": role, "title": title, "x": x, "y": y, "w": 60, "h": 20}
    return ElementTable("t", 1, 1000, 800, out)


def mind(answer="yes", **over) -> SimpleNamespace:
    asked = []

    async def ask(messages, timeout=4.0, max_tokens=8, effort=""):
        asked.append(messages)
        return answer

    base = dict(provider=SimpleNamespace(ask=ask), order=True, cfg=SimpleNamespace(dry_run=False), _recalled=False, _page_read=False,
                table=None, task="the last three World Cup winners", transcript=[], asked=asked)
    return SimpleNamespace(**{**base, **over})


def stale(m, text="2022 Argentina, 2018 France, 2014 Germany") -> bool:
    return asyncio.run(Brain._out_of_date(m, text))


def test_what_may_have_changed_is_looked_up_and_not_remembered():
    m = mind("**yes.**")
    assert stale(m)
    assert not stale(m)  # asked once for a request
    assert "World Cup" in m.asked[0][1]["content"] and "{now}" not in m.asked[0][0]["content"]


def test_a_greeting_or_something_just_read_is_written_at_once():
    assert not stale(mind("no"))
    assert not stale(mind("yes", _page_read=True))
    assert not stale(mind("yes", order=False))


def test_the_same_news_is_told_once():
    m = SimpleNamespace(_told_them=["Found the BBC Good Food recipe, rated 4.5 stars."])
    assert Brain.heard(m, "The BBC Good Food recipe, rated 4.5 stars.")
    assert not Brain.heard(m, "It takes 50 minutes in the oven.")


@pytest.mark.parametrize("line, means", [
    ('type in #43 "20"', 'type in "#43" "20"'),
    ("set #43 20", 'type in "#43" "20"'),
    ('set "Output volume" 20%', 'open "volume: 20"'),
    ('set "Mac volume" 60', 'open "volume: 60"'),
    ('set "Brightness" 30', 'type in "Brightness" "30"'),
    ("press cmd+`", "press cmd+`"),
    ("press cmd+`<|im", "press cmd+`"),
    ('press "Play', 'press "Play"'),
    ('type "it is cut', 'type "it is cut'),  # text to type with no end may be half of it
])
def test_what_it_writes_is_taken_as_meant(line, means):
    assert _clean(line) == means


def test_things_of_one_name_are_told_apart_by_place():
    t = table(("AXButton", "Play", 10, 10), ("AXButton", "Play", 900, 750))
    assert t.places([1, 2]) == "#1 button at the top left, #2 button at the bottom right"


def test_a_slider_without_a_name_goes_by_the_label_beside_it():
    t = table(("AXStaticText", "Output volume", 10, 100), ("AXSlider", "", 300, 100))
    t.name_by_label()
    assert t.elements[2]["title"] == "Output volume"


def test_a_cut_value_says_that_it_goes_on():
    t = table(("AXTextArea", "", 10, 10))
    t.elements[1]["value"] = "word " * 40
    assert "(goes on)" in t.state_text()
    assert "(goes on)" not in t.state_text(long=1500)


def test_text_in_the_picture_is_found_by_what_it_says():
    lines = [("Start game", (10, 10, 80, 20)), ("Settings", (10, 60, 80, 20))]
    hits = see_text.match(lines, "start game")
    assert len(hits) == 1 and hits[0][0] == "Start game"
    assert not see_text.match(lines, "Quit")


def test_a_place_by_name_is_looked_for_where_it_is():
    assert "sll=59.9870,30.1770" in ex.maps_address("map: Lakhta Center, Saint Petersburg", (59.987, 30.177))
    assert "sll" not in ex.maps_address("map: Tower Bridge")


def test_no_answer_in_time_is_no_judgment():
    from freefall.brain.talk import DO, Conversation

    said = iter(["", "complete=yes me=yes order=yes screen=no"])

    async def ask(messages, timeout, room):
        return next(said)

    talk = Conversation(ask)
    talk.heard("Find me that recipe.")
    assert asyncio.run(talk.judge(1.0)).kind == DO
