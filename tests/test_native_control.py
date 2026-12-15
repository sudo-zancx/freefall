"""Acting through accessibility by name, steps planned ahead, and the overlay link."""
import asyncio
import sys

import pytest

from freefall.act import executor as ex
from freefall.act.ax_table import LocalElements
from freefall.act.executor import Executor, named_app
from freefall.clock import SessionClock
from freefall.commands import Command, Rejected, parse_line
from freefall.elements import ElementTable
from freefall.overlay import Overlay


def table(late=True, **extra):
    els = {
        1: {"role": "AXButton", "title": "7", "x": 0, "y": 0, "w": 50, "h": 50},
        2: {"role": "AXButton", "title": "Search", "x": 60, "y": 0, "w": 50, "h": 50},
        3: {"role": "AXTextField", "title": "Search", "x": 0, "y": 60, "w": 100, "h": 20, "value": "old"},
        4: {"role": "AXButton", "title": "More", "x": 0, "y": 90, "w": 10, "h": 10},
        5: {"role": "AXButton", "title": "More", "x": 20, "y": 90, "w": 10, "h": 10},
        6: {"role": "AXTextField", "x": 0, "y": 120, "w": 100, "h": 20},
        7: {"role": "AXStaticText", "x": 0, "y": 150, "w": 50, "h": 10, "value": "144"},
    }
    return ElementTable("t", 1, 200, 200, els, late=late, **extra)


def parse(line, t=None):
    return parse_line(line, width=200, height=200, elements=t or table())


def test_names_pick_the_control_made_for_the_action():
    assert (parse('press "7"').verb, parse('press "7"').args["el"]) == ("el_press", 1)
    assert parse('press "search"').args["el"] == 2
    cmd = parse('type in "Search" "tea"')
    assert (cmd.verb, cmd.args["el"], cmd.args["text"]) == ("el_type", 3, "tea")
    assert parse('type in "#6" "tea"').args["el"] == 6


def test_shared_names_and_half_written_lines_are_refused():
    assert isinstance(parse('press "More"'), Rejected)
    # Must never type the words `in "1"` into the app.
    assert isinstance(parse('type in "1"'), Rejected)


def test_unknown_name_waits_only_where_it_can_be_looked_up():
    assert isinstance(parse('press "Equals"', table(late=False)), Rejected)
    cmd = parse('press "Equals"')
    assert cmd.verb == "el_press" and cmd.args["el"] == 0
    # The gate judges the name as written, so a late "Delete" is still a delete.
    assert cmd.args["element"]["title"] == "Equals"


def test_plain_type_and_key_lines_are_unchanged():
    assert parse('type "hello"').verb == "type"
    assert parse("press cmd+n").verb == "press"


def test_list_uses_names_and_numbers_only_where_needed():
    lines = table().named_lines()
    assert lines[0] == 'button "7"'
    assert lines[2] == 'textfield "Search" = "old"'
    assert lines[3].startswith('#4 button "More" @')
    assert lines[5].startswith("#6 textfield @")
    assert lines[6] == 'shows "144"'


class FakeElements:
    def __init__(self):
        self.acts = []

    def act(self, n, verb):
        self.acts.append((n, verb))
        return None


def live(prompt=None):
    e = Executor(None, SessionClock(), live=True)
    e.local_elements = FakeElements()
    e.system_prompt = lambda: prompt
    return e


def test_press_goes_to_the_control_and_posts_no_mouse_events():
    e = live()
    res = asyncio.run(e.execute(parse('press "7"'), None))
    assert res.error is None and res.injected and not res.events
    assert e.local_elements.acts == [(1, "el_press")]


@pytest.mark.parametrize("line", ['type in "Search" "x"', 'type "x"', "press return", "click 5 5"])
def test_no_input_while_macos_asks_the_user(line):
    e = live(prompt="SecurityAgent")
    res = asyncio.run(e.execute(parse(line), None))
    assert "only they may answer" in res.error and not res.injected and not res.events


def test_named_presses_run_only_beside_a_prompt_that_is_its_own_window():
    e = live(prompt="UserNotificationCenter")
    assert asyncio.run(e.execute(parse('press "7"'), None)).error is None
    for owner in ("SecurityAgent", "LocalAuthenticationRemoteService", "coreautha"):
        e = live(prompt=owner)  # a password sheet can be inside the app's window
        assert "only they may answer" in asyncio.run(e.execute(parse('press "7"'), None)).error
        assert e.local_elements.acts == []


def test_the_prompt_itself_is_never_pressed():
    from types import SimpleNamespace

    e = live(prompt="UserNotificationCenter")
    frame = SimpleNamespace(meta={"focus": "UserNotificationCenter"})
    assert "only they may answer" in asyncio.run(e.execute(parse('press "7"'), frame)).error
    assert e.local_elements.acts == []


@pytest.mark.parametrize("task,lines", [
    ("Open the Downloads folder in Finder.", ['open "~/Downloads"']),
    ("Open Finder", ['open "Finder"']),
    ("Open Finder and show Recents", ['open "Finder"', 'press "Recents"']),
    ("Open Finder and delete the last file", None),
    ("Open Finder and show the first file and the last", None),
    ("In Finder", None),
    ("What is in Finder?", None),
])
def test_only_fully_understood_requests_skip_the_model(task, lines):
    assert ex.reflex(task) == lines


def test_late_names_are_looked_up_only_in_the_app_of_this_reply():
    class Ring:
        frame = type("F", (), {"meta": {"focus_pid": 2}})()

        def latest(self, n):
            return [self.frame]

    store = LocalElements(Ring(), reader=lambda f, pid: table())
    store._pid = 1
    assert "no such control" in asyncio.run(store.resolve("7", "el_press", timeout=0.05))
    store._pid = 2
    n, el, _ = asyncio.run(store.resolve("7", "el_press", timeout=0.05))
    assert (n, el["title"]) == (1, "7")


def test_task_names_its_app(monkeypatch):
    class Dir:
        def __init__(self, *a):
            pass

        def __truediv__(self, o):
            return self

        def iterdir(self):
            return [ex_path("Calculator.app"), ex_path("Notes.app")]

        home = classmethod(lambda cls: cls())

    from pathlib import PurePosixPath as ex_path

    monkeypatch.setattr(ex, "Path", Dir)
    assert named_app("Open Calculator and work out 3 times 4") == "Calculator"
    assert named_app("Open the Downloads folder in Finder") == "~/Downloads"
    assert named_app("Do not open Notes") is None
    assert named_app("What do my Notes say?") is None


def run_confirm(script):
    async def go():
        o = Overlay(argv=[sys.executable, "-c", script])
        return await o.confirm(Command("el_press", {"element": {"title": "Send"}}, 'press "Send"', 1), None, seconds=0.3)

    return asyncio.run(go())


def test_only_a_yes_from_the_panel_is_a_yes():
    ask = "import sys,json; d=json.loads(sys.stdin.readline()); "
    assert run_confirm(ask + "print('answer', d['confirm'], 'yes', flush=True); sys.stdin.read()") is True
    assert run_confirm(ask + "print('answer', d['confirm'], 'no', flush=True); sys.stdin.read()") is False
    assert run_confirm(ask) is False  # the panel went away
    assert asyncio.run(Overlay(argv=["/nonexistent"]).confirm(Command("type", {}, "x", 1), None)) is False
