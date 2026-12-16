"""Acting through accessibility by name, steps planned ahead, and the overlay link."""
from pathlib import Path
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
    ("hey can you open finder", ['open "Finder"']),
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


def test_no_clicking_about_without_a_picture():
    from freefall.brain.loop import Brain, BrainConfig

    b = Brain.__new__(Brain)
    b.cfg, b.elements, b._look = BrainConfig(text_turns=True), object(), False
    assert "no picture" in b._blind(parse("click 5 5"))
    assert b._blind(parse('press "7"')) is None
    b._look = True
    assert b._blind(parse("click 5 5")) is None


def test_marks_name_what_they_are_drawn_around():
    cmd = parse('circle "From $3,999" "this one"')
    assert (cmd.verb, cmd.args) == ("mark", {"kind": "circle", "find": "From $3,999", "label": "this one"})
    assert parse('sticky "a\\nb"').args["text"] == "a\nb"
    assert parse("circle 100 100 20").verb == "circle"  # Guide's own form is unchanged


def test_scroll_goes_to_things_not_to_the_middle():
    for line, args in {'scroll to "Tech Specs"': {"way": "to", "px": 0, "find": "Tech Specs"},
                       "scroll down": {"way": "down", "px": 0, "find": ""},
                       "scroll up 300": {"way": "up", "px": 300, "find": ""},
                       'scroll right "Accessories"': {"way": "right", "px": 0, "find": "Accessories"}}.items():
        cmd = parse(line)
        assert (cmd.verb, cmd.args) == ("glide", args)
    assert parse("scroll 5 5 0 300").verb == "scroll"


def test_words_spoken_during_a_task_reach_the_next_turn_once():
    from freefall.brain.loop import Brain

    b = Brain.__new__(Brain)
    b.transcript, b._hears, b._spoke, stops = [], 0, False, []
    b.interrupt = stops.append
    b.hear("no, the cheaper one")
    assert b._spoke and stops and b._new_words() == ["no, the cheaper one"] and b._new_words() == []


def test_a_page_says_which_choice_is_open_and_only_what_changed():
    from freefall.act.webpage import changes, document, open_choices

    def opt(title, **k):
        return {"role": "AXRadioButton", "title": title, "chosen": False, **k}

    c = {1: opt("16-inch", chosen=True), 2: opt("Space Black"), 3: opt("Silver"), 4: opt("M5 Max", enabled=False), 5: opt("M5 Pro", enabled=False)}
    lines = [("## Size", None), ("", 1), ("## Color", None), ("", 2), ("", 3), ("## Chip", None), ("", 4), ("", 5), ("From $3,399", None)]
    before = document(lines, c)
    assert before[1] == 'option "16-inch" (chosen)' and before[6] == 'option "M5 Max" (greyed out)'
    assert open_choices(before)[0].startswith('"Color" (option "Space Black"')
    c[2]["chosen"] = True
    now = document(lines, c)
    assert open_choices(now) == [] and changes(before, now) == ["## Color", 'option "Space Black" (chosen)']
    assert changes(before, ["another page"]) is None and changes(now, now) == []


def test_a_name_inside_a_longer_one_opens_the_longer_one(monkeypatch):
    from freefall.act import executor

    apps = [Path(f"/Applications/{n}.app") for n in ("Phone", "iPhone Mirroring", "Notes")]
    monkeypatch.setattr(executor.Path, "iterdir", lambda self: iter(apps))
    assert executor.reflex("Open the phone mirroring tab.") == ['open "iPhone Mirroring"']
    assert executor.reflex("open phone") == ['open "Phone"']
    assert executor.named_app("open the phone book") is None
    assert executor.named_app("in Notes write hello") == "Notes"


def test_he_waits_for_a_macos_prompt_and_carries_on():
    from types import SimpleNamespace

    from freefall.brain.loop import Brain

    up, said = iter(["UserNotificationCenter", "UserNotificationCenter", None]), []
    me = SimpleNamespace(executor=SimpleNamespace(system_prompt=lambda: next(up), live=True), cfg=SimpleNamespace(text_turns=True), feedback=[],
                         overlay=SimpleNamespace(label=said.append, say=said.append), killswitch=SimpleNamespace(stopped=False), print=lambda *_: None)
    assert asyncio.run(Brain._wait_for_the_user(me)) is True
    assert len(said) == 2 and len(me.feedback) == 1


def test_a_route_opens_in_maps_and_nothing_else_does():
    assert ex.maps_address("directions: Bristol to Cardiff") == "maps://?saddr=Bristol&daddr=Cardiff&dirflg=d"
    assert ex.maps_address("map: a&b=c") == "maps://?q=a%26b%3Dc"
    assert ex.maps_address("https://x.com") is None and ex.open_locally("file:///tmp/x") == "open takes an app name, a folder or a web address"


def test_the_desk_says_what_shows_and_where_the_mouse_is():
    from freefall.capture.desk import describe, windows_seen
    from freefall.types import DisplayGeometry

    screens = [DisplayGeometry(1, 0, 0, 1920, 1080, 1.0, True), DisplayGeometry(2, -1080, 0, 1080, 1920, 1.0, False)]
    windows = windows_seen([
        {"pid": 1, "app": "Safari", "title": "Christmas", "rect": (0, 0, 1000, 1000)},
        {"pid": 2, "app": "Notes", "title": "Notes", "rect": (100, 100, 500, 500)},
        {"pid": 3, "app": "Claude", "title": "Claude", "rect": (-1080, 0, 1080, 1920)}])
    text = describe(screens, windows, (500, 500), 'link "Gifts"')
    assert "Notes" not in text and 'Safari "Christmas"' in text
    assert 'mouse is on the main screen, over Safari "Christmas", at link "Gifts"' in text


def test_pace_is_one_of_three():
    assert parse_line("pace fast").args["text"] == "fast"
    assert isinstance(parse_line("pace warp"), Rejected)


def test_close_shortcut_never_lands_on_another_app(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from freefall.act import executor as ex
    from freefall.clock import SessionClock

    def press(front):
        posted = []
        e = ex.Executor(SimpleNamespace(post=posted.append), SessionClock(), live=True)
        e.local_elements = SimpleNamespace(_pid=11)
        monkeypatch.setattr(ex, "active_pid", lambda: front)
        return asyncio.run(e.execute(parse_line("press cmd+w"), None)), posted

    res, posted = press(22)
    assert "another app" in res.error and not posted
    res, posted = press(11)
    assert res.error is None and posted


def test_return_waits_for_the_typed_text(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from freefall.act import executor as ex
    from freefall.clock import SessionClock

    def run(values):
        posted, left = [], list(values)
        e = ex.Executor(SimpleNamespace(post=posted.append), SessionClock(), live=True)
        e.local_elements = SimpleNamespace(_pid=11, line_typed=lambda: left.pop(0) if len(left) > 1 else left[0])
        monkeypatch.setattr(ex, "active_pid", lambda: 11)
        monkeypatch.setattr(ex, "keyboard_to", lambda pid: None)

        async def go():
            await e.execute(parse_line('type "Weather in Bristol"'), None)
            before = len(posted)
            res = await e.execute(parse_line("press return"), None)
            return res.error, len(posted) > before

        return asyncio.run(go())

    assert run(["", "weather", "weather in bristol tomorrow"]) == (None, True)
    assert run([None]) == (None, True)  # not a one-line field: nothing to compare
    error, pressed = run(["youtube.com"])
    assert "youtube.com" in error and not pressed


def test_a_curly_apostrophe_is_the_same_name():
    from freefall.elements import ElementTable

    table = ElementTable("t", 0, 1, 1, {1: {"role": "AXButton", "title": "Don\u2019t Allow"}, 2: {"role": "AXButton", "title": "Allow"}})
    assert table.find("Don't Allow", "el_press") == [1]
