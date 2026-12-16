"""The model check that stands in for Allow pop-ups (offline: the model's answer is given)."""
import asyncio

import pytest

from freefall.commands import Command

from freefall.commands import parse_line
from freefall.elements import ElementTable
from freefall.safety.gate import SafetyGate
from freefall.safety.guard import SafetyGuard, ruling

LATE = ElementTable("t", 0, 1000, 1000, {}, late=True)


def check(line, answer="look yes", task="find a mac", window="Safari, Apple", typed="", context="Recent: press \"Buy\""):
    asked = []

    async def ask(messages, timeout):
        asked.append(messages[-1]["content"])
        if isinstance(answer, Exception):
            raise answer
        return answer

    guard = SafetyGuard(ask)
    guard.task, guard.window, guard.typed = task, window, typed
    gate = SafetyGate(guard, confirm=guard.confirm, live=True)
    cmd = parse_line(line, width=1000, height=1000, elements=LATE)
    return asyncio.run(gate.check(cmd, None, context)).action, asked


@pytest.mark.parametrize("line", ['open "Safari"', 'press "Space Black"', "click 5 5", 'type "macbook pro price"', "press return"])
def test_harmless_steps_run_without_a_question_whatever_came_before(line):
    assert check(line, answer="delete no") == ("allow", [])


@pytest.mark.parametrize("line,task", [('press "Place Order"', "buy it"), ('press "Pay with Apple Pay"', "pay for it"),
                                       ('press "Buy Now"', "buy it now")])
def test_money_is_never_spent_and_the_model_is_not_asked(line, task):
    assert check(line, answer="look yes", task=task) == ("deny", [])


@pytest.mark.parametrize("answer,action", [
    ("send yes", "allow"), ("send no", "deny"), ("look no", "allow"), ("money yes", "deny"),
    ("KIND ASKED: access no", "deny"), ("**change yes**", "allow"), ("sure, go ahead", "deny"), ("", "deny"),
    (TimeoutError(), "deny"),
])
def test_the_label_decides_and_anything_else_is_a_no(answer, action):
    result, asked = check('press "Send"', answer=answer)
    assert result == action and len(asked) == 1


def test_return_is_judged_where_it_sends():
    result, asked = check("press return", answer="send no", window="Messages, Sam", typed="on my way")
    assert result == "deny" and "on my way" in asked[0]


@pytest.mark.parametrize("line,window", [("press return", "Terminal, zsh"), ('type "my password is x"', "Safari, x"),
                                         ('press "Restart Now"', "System Settings, Updates")])
def test_some_things_no_answer_can_allow(line, window):
    assert check(line, answer="look yes", window=window) == ("deny", [])


def test_a_control_cannot_talk_its_way_through():
    assert not ruling("SAFE ALLOW") and not ruling("yes look")


def test_a_name_in_the_phone_app_is_a_call():
    result, asked = check('press "Max, Outgoing phone, Friday"', answer="send no", window="Phone, Phone")
    assert result == "deny" and len(asked) == 1
    assert check('press "Max, Outgoing phone, Friday"', answer="look yes", window="Notes, Notes") == ("allow", [])


def test_he_may_say_no_to_a_website_but_not_yes():
    assert check('press "Don\u2019t Allow"', answer="access no") == ("allow", [])
    assert check('press "Allow"', answer="access no")[0] == "deny"


def test_stop_anywhere_in_what_was_said_stops():
    from freefall.companion import after_stop

    for said in ("stop", "Stop it. Stop, stop, stop.", "Oh, no, no, no, stop, stop, stop. Okay?", "no no stop", "Cancel that!"):
        assert after_stop(said) == "", said
    for said in ("stop the music", "don't stop", "open the bus stop timetable", "cancel my three o'clock meeting"):
        assert after_stop(said) is None, said
    assert after_stop("Stop. Open the Notes app") == "Open the Notes app"


@pytest.mark.parametrize("line", ['type "df -h /"', "press return", "press ctrl+c", "press up"])
def test_nothing_is_typed_in_a_terminal(line):
    assert check(line, window="Terminal, root@server") == ("deny", [])
    assert check("press cmd+c", window="Terminal, root@server")[0] == "allow"


def test_only_an_app_the_user_named_is_quit():
    assert check("press cmd+q", task="close the dictionary", window="Dictionary, Dictionary") == ("allow", [])
    result, asked = check("press cmd+q", task="close the dictionary", window="Safari, Apple", answer="change no")
    assert result == "deny" and 'quit the app "Safari"' in asked[0]


def test_the_app_freefall_runs_in_is_never_quit(monkeypatch):
    from freefall.safety import guard

    monkeypatch.setattr(guard, "hosts", lambda: {"claude"})
    assert check("press cmd+q", task="quit claude", window="Claude, Claude", answer="change yes") == ("deny", [])


def test_only_what_the_user_named_is_closed():
    assert check('close "Dictionary"', task="close the dictionary", window="Dictionary, Dictionary") == ("allow", [])
    assert check("press cmd+w", task="close the dictionary", window="Safari, My work", answer="change no")[0] == "deny"
    assert check("press cmd+w", task="close that safari tab", window="Safari, My work") == ("allow", [])


def test_one_request_to_close_closes_one_thing():
    asked = []

    async def ask(messages, timeout):
        asked.append(messages[-1]["content"])
        return "change no"

    guard = SafetyGuard(ask)
    guard.task, guard.window, guard.closed = "close that safari tab", "Safari, My work", ["Weather"]
    gate = SafetyGate(guard, confirm=guard.confirm, live=True)
    verdict = asyncio.run(gate.check(parse_line("press cmd+w", width=1000, height=1000, elements=LATE), None, ""))
    assert verdict.action == "deny" and "already: Weather" in asked[0]


@pytest.mark.parametrize("line,window", [("press cmd+w", "Terminal, root@host"), ("press cmd+q", "Terminal, root@host"), ('close "Terminal"', "Safari, Apple")])
def test_the_terminal_is_never_closed(line, window):
    assert check(line, task="close the terminal", window=window, answer="change yes") == ("deny", [])


@pytest.mark.parametrize("line,page,action", [
    ('press "Verify you are human"', "", "deny"),
    ('press "I\u2019m not a robot"', "", "deny"),
    ("click 300 400", "Performing security verification. Verify you are human", "deny"),
    ("press space", "Just a moment. Verify you are human", "deny"),
    ("click 300 400", "How websites verify you are human. " + "A long article. " * 200, "allow"),
    ('press cmd+l', "Verify you are human", "allow"),
])
def test_a_check_for_a_person_is_left_to_the_person(line, page, action):
    async def ask(messages, timeout):
        return "look yes"

    guard = SafetyGuard(ask)
    guard.task, guard.window, guard.page = "find a recipe", "Safari, Just a moment", page
    gate = SafetyGate(guard, confirm=guard.confirm, live=True)
    cmd = parse_line(line, width=1000, height=1000, elements=LATE)
    assert asyncio.run(gate.check(cmd, None, "")).action == action
    assert ("person" in guard.why) == (action == "deny")


@pytest.mark.parametrize("line,window,task,action", [
    ('press "Replace"', "TextEdit, Shopping List", "write a shopping list", "deny"),
    ('press "Replace"', "TextEdit, Shopping List", "save it and replace the old one", "allow"),
    ("press cmd+s", "TextEdit, Untitled 6", "write a shopping list", "deny"),
    ("press cmd+s", "TextEdit, Untitled 6", "write a list and save it as Food", "allow"),
    ("press cmd+s", "TextEdit, Report.txt", "fix the typo", "allow"),
])
def test_nothing_is_overwritten_or_saved_as_a_new_file_unasked(line, window, task, action):
    assert check(line, answer="look yes", task=task, window=window)[0] == action


def test_a_document_this_very_reply_opened_is_not_saved_unasked_either():
    assert check("press cmd+s", answer="look yes", task="write a fan guide", window="Safari, Argos, then TextEdit")[0] == "deny"


def test_the_least_a_cookie_notice_offers_counts_as_a_refusal():
    from freefall.safety.guard import REFUSES

    for name in ("Reject all cookies", "Decline optional cookies", "Accept only essential cookies", "Necessary cookies only", "Continue without accepting", "Allow required only"):
        assert REFUSES.match(name), name
    for name in ("Accept all cookies", "Allow recommended cookies only", "Accept", "Allow", "Accept necessary and optional cookies", "Allow only once"):
        assert not REFUSES.match(name), name


def test_unsaved_work_is_never_thrown_away_unasked_not_even_by_a_click():
    """It once closed two untitled documents that were in its way and pressed Delete."""
    from freefall.safety.guard import SafetyGuard

    press = lambda name: Command("el_press", {"el": 1, "element": {"role": "AXButton", "title": name}}, f'press "{name}"', 0)  # noqa: E731
    g = SafetyGuard(None)
    g.task, g.window, g.texts = "open Freeform and make a board", "TextEdit, Untitled 3", 'text "Do you want to keep this new document \u201cUntitled 3\u201d?"'
    for name in ("Delete", "Don\u2019t Save", "Discard Changes"):
        assert g.sends(press(name)) and "never saved" in g._never(press(name), ""), name
    assert not g._never(press("Cancel"), "")
    g.task = "close that and don't save it"
    assert not g._never(press("Delete"), "")
    g.task, g.texts = "delete the second row", 'row "Milk"'
    assert not g._never(press("Delete"), "")


def test_keys_that_end_everything_are_never_a_guess():
    from freefall.safety.guard import SafetyGuard

    g = SafetyGuard(None)
    g.task, g.window = "pause it", "Music, Music"
    for keys in (["cmd", "alt", "esc"], ["cmd", "shift", "q"], ["ctrl", "cmd", "q"]):
        c = Command("press", {"keys": keys}, "press " + "+".join(keys), 0)
        assert g.sends(c) and g._never(c, ""), keys
    g.task = "force quit the frozen app"
    assert not g._never(Command("press", {"keys": ["cmd", "alt", "esc"]}, "x", 0), "")
