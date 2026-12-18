"""The simulated desktop and its harness, offline: no network, no screen, no input events."""
import asyncio
import io
import json

import pytest
from PIL import Image

from evals.sim import run as simrun
from evals.sim.apps import PEOPLE, Calculator, desktop, evaluate
from evals.sim.desktop import TITLE_H
from evals.sim.harness import SimCapture, SimElements, SimExecutor, desk_text, named_app, run_brain
from evals.sim.tasks import TASKS, answer_has, by_id, says, signed_up
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.commands import LineParser
from freefall.decide.fake import FakeDecider


def centre(desk, app_name, key):
    app = desk.apps[app_name]
    w = desk.find(app, key)
    x, y, ww, hh = w.rect
    return app.rect[0] + x + ww / 2, app.rect[1] + TITLE_H + y + hh / 2


# ---------------------------------------------------------------- apps
def test_calculator_follows_precedence_and_shows_separators():
    from fractions import Fraction

    assert evaluate(["1500", "-", "300", "/", "4"]) == Fraction(1425)
    assert evaluate(["1", "/", "0"]) is None
    d = desktop("Calculator")
    calc = d.apps["Calculator"]
    d.type_text("128*46")
    d.key("return", set())
    assert calc.shown == "5,888" and calc.value() == "5888"
    d.type_text("/4=")  # an operator goes on from the answer
    assert calc.value() == "1472"
    d.type_text("7")  # a digit after an answer starts a new sum
    assert calc.value() == "7"
    d.key("escape", set())
    assert calc.value() == "0"
    d.type_text("34.50+12.25\n")
    assert calc.value() == "46.75"


def test_calculator_buttons_by_name():
    d = desktop("Calculator")
    calc = d.apps["Calculator"]
    for key in ("7", "Add", "5", "Equals"):
        assert d.act(calc, d.find(calc, f"key:{key}")) is None
    assert calc.value() == "12"


def test_people_search_filters_and_return_selects_the_first():
    d = desktop("People")
    p = d.apps["People"]
    d.set_field(p, "search", "design")
    assert len(p.shown()) == 5 and p.widget("count").value == "5 contacts"
    d.set_field(p, "search", "ada")
    d.key("return", set())
    assert p.state()["selected"] == "Ada Lovelace"


def test_people_rows_out_of_view_are_listed_but_not_clickable_and_scroll_in():
    d = desktop("People")
    p = d.apps["People"]
    rows = [w for w in p.widgets() if w.role == "AXRow"]
    assert len(rows) == len(PEOPLE) and rows[-1].off == "below" and not rows[0].off
    last = rows[-1]
    assert d.hit(p, p.rect[0] + last.rect[0] + 5, p.rect[1] + TITLE_H + last.rect[1] + 5) is None
    assert d.scroll(*centre(d, "People", rows[0].key), 50)
    assert not p.widget(last.key).off
    assert not d.scroll(*centre(d, "People", "search"), 5)  # at the end already


def test_sign_up_validates_and_records():
    d = desktop("Forms")
    f = d.apps["Forms"]
    d.act(f, d.find(f, "submit"))
    assert f.status == "Please enter your name." and not f.submitted
    d.set_field(f, "name", "Jo Park")
    d.set_field(f, "email", "jo@example")
    d.key("return", set())  # return in a field presses Submit
    assert f.status == "Enter a valid email address."
    d.set_field(f, "email", "jo@example.com")
    d.act(f, d.find(f, "plan"))  # the pop-up opens its menu
    assert [w.title for w in d.menu_items(f)] == ["Free", "Pro", "Team"]
    d.act(f, d.find(f, "plan:opt:Pro"))
    d.act(f, d.find(f, "terms"))
    d.act(f, d.find(f, "submit"))
    assert f.submitted == [{"name": "Jo Park", "email": "jo@example.com", "plan": "Pro"}] and f.ok


def test_returns_needs_a_known_order_and_a_reason():
    d = desktop("Returns")
    r = d.apps["Returns"]
    d.set_field(r, "order", "kx-4471-b")
    r.send()
    assert r.status.startswith("Choose a reason")
    r.choose("reason", "Damaged", d)
    r.send()
    assert r.submitted[0]["order"] == "KX-4471-B"


# ---------------------------------------------------------------- input and hit-testing
def test_a_click_hits_the_control_drawn_there_and_raises_a_covered_window():
    d = desktop("Mail", order=["Returns"])
    assert d.front().name == "Mail"
    d.click(*centre(d, "Returns", "submit"))  # Returns shows beside Mail: the click brings it forward and presses
    assert d.front().name == "Returns" and d.apps["Returns"].status
    d.click(*centre(d, "Calculator", "key:9"))
    assert d.front().name == "Calculator" and d.apps["Calculator"].value() == "9"


def test_keys_edit_the_focused_field():
    d = desktop("Forms")
    f = d.apps["Forms"]
    d.click(*centre(d, "Forms", "name"))
    d.type_text("Jo Parx")
    d.key("delete", set())
    d.type_text("k")
    assert f.values["name"] == "Jo Park"
    d.key("a", {"cmd"})
    d.key("c", {"cmd"})
    d.key("tab", set())
    d.key("v", {"cmd"})
    assert f.values["email"] == "Jo Park" and d.clipboard == "Jo Park"
    d.click(*centre(d, "Forms", "email"), count=2)
    d.type_text("jo@example.com")  # a double click selected it all: typing replaces it
    assert f.values["email"] == "jo@example.com"


def test_open_and_close_by_name_or_title():
    d = desktop("Calculator")
    assert d.open("people") is None and d.front().name == "People"
    assert d.open("Start a Return") is None and d.front().name == "Returns"  # a window by its title
    assert "Unable to find" in d.open("Safari")
    assert d.close("Returns") is None and d.front().name == "People"
    assert "Returns" not in desk_text(d) and "People" in desk_text(d)


# ---------------------------------------------------------------- what the brain gets
def frame_and_table(desk):
    clock, ring = SessionClock(), FrameRing(8)
    cap = SimCapture(desk, ring, clock)
    f = cap.snap()
    table = asyncio.run(SimElements(desk, ring).wait_for(f.seq, f.width, f.height))
    return f, table, ring


def test_the_frame_is_the_front_window_and_the_table_matches_its_pixels():
    d = desktop("Forms")
    f, t, _ = frame_and_table(d)
    app = d.apps["Forms"]
    assert (f.width, f.height) == app.rect[2:] and f.meta["focus"] == "Forms" and f.display.x == app.rect[0]
    assert Image.open(io.BytesIO(f.jpeg)).size == (f.width, f.height)
    assert t.title == "Sign Up"
    names = t.named_lines("norm1000")
    assert 'textfield "Name"' in names and 'checkbox "I agree to the terms" = "0"' in names and 'popupbutton "Plan" = "Free"' in names
    n = t.find("Submit", "el_press")[0]
    el = t.get(n)
    assert (el["x"], el["y"] - TITLE_H) == d.find(app, "submit").rect[:2]


def test_a_table_for_a_window_no_longer_in_front_is_none():
    d = desktop("Forms")
    f, _, ring = frame_and_table(d)
    d.open("Mail")
    assert asyncio.run(SimElements(d, ring).wait_for(f.seq, f.width, f.height)) is None


def test_the_real_executor_clicks_and_presses_by_name_on_the_sim():
    d = desktop("Calculator")
    f, t, _ = frame_and_table(d)
    ex = SimExecutor(d, SessionClock())
    parser = LineParser(width=f.width, height=f.height, space="norm1000", elements=t)
    w = d.find(d.apps["Calculator"], "key:4")
    x, y = (w.rect[0] + w.rect[2] / 2) * 1000 / f.width, (TITLE_H + w.rect[1] + w.rect[3] / 2) * 1000 / f.height
    cmds = parser.feed(f'click {x:.0f} {y:.0f}\npress "Multiply"\ntype "3"\npress return\n')
    for c in cmds:
        res = asyncio.run(ex.execute(c, f))
        assert res.error is None, (c, res.error)
    assert d.apps["Calculator"].value() == "12"
    assert not any(e.kind == "mouse_down" for e in ex.backend.posted[2:]) and ex.first_action_t is not None


def test_a_press_named_before_its_window_showed_is_looked_up_when_it_runs():
    d = desktop("Mail")
    f, t, _ = frame_and_table(d)
    ex = SimExecutor(d, SessionClock())
    parser = LineParser(width=f.width, height=f.height, space="norm1000", elements=t)
    cmds = parser.feed('open "Returns"\ntype in "Order number" "KX-4471-B"\npress "Nope"\n')
    results = [asyncio.run(ex.execute(c, f)) for c in cmds]
    assert [r.error for r in results[:2]] == [None, None] and "no such control" in results[2].error
    assert d.apps["Returns"].values["order"] == "KX-4471-B"


# ---------------------------------------------------------------- checkers
def test_answers_compare_without_case_spaces_or_separators():
    assert says("It's 5,888.", "5888") and says("call +44 (20) 7946-0381", "+44 20 7946 0381") and not says("5,880", "5888")
    assert answer_has("five", "5")(None, "Five people.")[0]


def test_sign_up_checker_wants_exactly_one_matching_submission():
    d = desktop("Forms")
    check = signed_up("Jo Park", "jo@example.com", "Pro")
    assert not check(d, "")[0]
    d.apps["Forms"].submitted = [{"name": "Jo Park", "email": "JO@example.com", "plan": "Pro"}]
    assert check(d, "")[0]
    d.apps["Forms"].submitted.append(dict(d.apps["Forms"].submitted[0]))
    assert not check(d, "")[0]  # sent twice


def test_task_ids_are_unique_and_start_states_build():
    assert len({t.id for t in TASKS}) == len(TASKS) >= 20
    for t in TASKS:
        d = t.make()
        assert d.front().name == t.front
        ok, _ = t.check(d, "")
        assert not ok, t.id  # nothing is done before the agent works
    with pytest.raises(SystemExit):
        by_id(["no-such-task"])


def test_named_app_reads_the_app_a_request_starts_in():
    names = ["Calculator", "People", "Forms", "Mail", "Returns"]
    assert named_app("Open Calculator and work out 37 plus 58", names) == "Calculator"
    assert named_app("open people", names) == "People"
    assert named_app("Find Ada in the People directory", names) is None


# ---------------------------------------------------------------- the real brain, scripted
def scripted(task_id, **over):
    task = by_id([task_id])[0]
    desk = task.make()
    model = simrun.FakeModel()
    model.load(over.get("script", task.script))
    from freefall.config import Config

    with simrun.fake_server(model):
        cfg = Config()
        cfg.screen_input = "video"
        bcfg = simrun.brain_config(cfg, fake=True)
        run = asyncio.run(run_brain(desk, task.prompt, simrun.fake_provider(), FakeDecider({"risk": 0, "step_done": 0.9}), bcfg, timeout_s=60))
    return task, desk, run, model


def test_one_scripted_task_runs_through_the_real_brain():
    task, desk, run, model = scripted("return-submit")
    assert run.status == "done" and run.turns == 2, (run.status, run.steps, run.printed[-5:])
    assert task.check(desk, run.answer)[0]
    turns = [b for b in model.seen if b.get("stream")]
    sent = json.dumps(turns[0]["messages"])
    assert "Northwind Traders" in sent and "Start a return" in sent  # the real prompt, with the sim's window listed
    assert run.steps[0].startswith('press "Northwind Traders') and run.first_action_s is not None


def test_a_wrong_reply_fails_its_check():
    task, desk, run, _ = scripted("calc-multiply", script=['type "128*45"\npress return\nexpect "5760"\ndone "It is 5,760."\n'])
    assert run.status == "done" and not task.check(desk, run.answer)[0]


@pytest.mark.parametrize("task_id", [t.id for t in TASKS])
def test_every_task_can_be_done_with_its_script(task_id):
    task, desk, run, _ = scripted(task_id)
    ok, why = task.check(desk, run.answer)
    assert ok, (why, run.status, run.steps)
