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


def test_a_plan_numbered_in_one_line_is_several_steps():
    from freefall.commands import Command

    m = SimpleNamespace(plan=[], feedback=[])
    Brain._plan_cmd(m, Command("plan", {"text": "1. Find two hotels. 2. Find the weather in March. 3. Write it up."}, "", 0))
    assert [x for x, _ in m.plan] == ["Find two hotels.", "Find the weather in March.", "Write it up."]


def test_a_month_without_a_year_is_the_next_one():
    import datetime

    from freefall.brain.prompt import the_time

    now = datetime.datetime.now()
    assert now.month == 1 or f"{now.year + 1} for January" in the_time()


def test_a_judgment_that_turns_into_chatter_is_asked_for_again():
    from freefall.brain.talk import DO, Conversation

    said = iter(["I'll search for octopus documentaries for you.", "complete=yes me=yes order=yes screen=no"])

    async def ask(messages, timeout, room):
        return next(said)

    talk = Conversation(ask)
    talk.heard("Search for octopus documentaries.")
    assert asyncio.run(talk.judge(1.0)).kind == DO


def test_a_music_search_opens_as_one(monkeypatch):
    import subprocess

    ran = []
    monkeypatch.setattr("sys.platform", "darwin")
    monkeypatch.setattr(subprocess, "run", lambda argv, **_k: ran.append(argv) or SimpleNamespace(returncode=0, stderr=""))
    assert ex.open_locally("music: calm piano & rain") is None
    assert ran == [["/usr/bin/open", "music://music.apple.com/search?term=calm%20piano%20%26%20rain"]]


class Window:
    """An app with nothing holding the cursor, and one field that takes `type in`."""

    _pid, _table = None, None

    def __init__(self, fields=("Search",)):
        self.fields, self.typed = fields, []

    def takes_typing(self):
        return False

    def in_list(self):
        return False


def typing(window, pressed, text="teardrop"):
    """What `type TEXT` does right after `pressed` was pressed: the letters it posted."""
    import time

    from freefall.clock import SessionClock
    from freefall.commands import Command

    posted = []
    e = ex.Executor(SimpleNamespace(post=posted.append), SessionClock(), live=True)
    e.local_elements, e.system_prompt, e._pressed = window, None, (pressed, time.monotonic())
    real = e.execute

    async def execute(cmd, frame):
        if cmd.verb != "el_type":
            return await real(cmd, frame)
        name = cmd.args["element"]["title"]
        if name in window.fields:
            window.typed.append((name, cmd.args["text"]))
        return ex.ExecResult(cmd, error=None if name in window.fields else "no such control")

    e.execute = execute
    res = asyncio.run(execute(Command("type", {"text": text}, f'type "{text}"', 0), None))
    return res, "".join(ev.text or "" for ev in posted if getattr(ev, "text", None))


def test_typing_after_pressing_search_goes_into_the_search_field():
    w = Window()
    res, letters = typing(w, "Search")
    assert res.error is None and w.typed == [("Search", "teardrop")] and not letters


def test_typing_on_a_fresh_sticky_note_reaches_the_note_whole():
    w = Window()
    res, letters = typing(w, "Sticky Note", "Film day")
    assert res.error is None and not w.typed and letters == "Film day"


def test_select_takes_straight_quotes_for_the_curly_ones_an_editor_made(monkeypatch):
    from freefall.act import ax_table

    AS = pytest.importorskip("ApplicationServices")
    whole = "Thank you.\nI’ll bring cake on Sunday."
    got = {}
    doc = object()
    attrs = {"AXFocusedUIElement": doc, "AXRole": "AXTextArea", "AXValue": whole}

    def attr(_as, _e, name):
        if name == "AXSelectedText":
            at, n = got["range"]
            return whole[at:at + n]
        return attrs.get(name)

    monkeypatch.setattr(ax_table, "_attr", attr)
    monkeypatch.setattr(AS, "AXUIElementCreateApplication", lambda _pid: object())
    monkeypatch.setattr(AS, "AXUIElementSetMessagingTimeout", lambda *_a: 0)
    monkeypatch.setattr(AS, "AXValueCreate", lambda _kind, r: r)
    monkeypatch.setattr(AS, "AXUIElementSetAttributeValue", lambda _e, _n, r: got.update(range=r))
    me = SimpleNamespace(_pid=1, _table=None)
    assert ax_table.LocalElements.select(me, "I'll bring cake") == (None, "")
    assert got["range"] == (11, 15)


def test_a_sentence_with_a_pause_in_it_is_one_sentence():
    from freefall.brain.talk import Conversation

    talk = Conversation(None)
    for piece in ("I always.", "Play music when I cook.", "I really do."):
        talk.heard(piece)
    assert talk.words == "I always play music when I cook I really do."
