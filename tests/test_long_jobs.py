"""Long jobs: the plan he keeps, what survives a new conversation, and telling rows apart (offline)."""
from types import SimpleNamespace

from freefall.brain.loop import Brain
from freefall.brain.prompt import native_context
from freefall.commands import parse_line
from freefall.elements import ElementTable


def line(text):
    return parse_line(text, width=1000, height=1000)


def test_a_plan_is_kept_ticked_and_rewritten_without_losing_what_is_done():
    b = SimpleNamespace(plan=[], feedback=[])
    Brain._plan_cmd(b, line('plan "1. read the heights; 2. write the table; check it"'))
    assert [x for x, _ in b.plan] == ["read the heights", "write the table", "check it"]
    Brain._plan_cmd(b, line("tick 1"))
    Brain._plan_cmd(b, line('plan "read the heights; write the list"'))
    assert b.plan == [["read the heights", True], ["write the list", False]]
    Brain._plan_cmd(b, line("tick 9"))
    assert "no such step" in b.feedback[0]
    assert "2 [open] write the list" in Brain._plan_line(b)


def test_the_plan_is_in_every_turn():
    text = native_context(task="t", turn=30, window="Notes", elements=["x"], picture=True, steps=[], feedback=[], hints=[], held="", plan="1 [open] a")
    assert "Your plan: 1 [open] a" in text


def test_what_matters_survives_a_new_conversation():
    b = SimpleNamespace(provider=SimpleNamespace(_turns=[0] * 80, video_history=40), _notes=lambda: ["The Shard: 310 m"], said=["Two found"],
                        confirmed=[f'open "App {i}" (ok)' for i in range(50)], _listed=1, _pages=1, _made_line=lambda: [])
    out = "\n".join(Brain._recap(b))
    assert "310 m" in out and "Two found" in out and "App 0" in out and "App 49" in out


def test_buttons_of_one_name_say_whose_row_they_are_in():
    def el(role, name, x, y, w=40, h=40):
        return {"role": role, "title": name, "value": name if role == "AXStaticText" else "", "x": x, "y": y, "w": w, "h": h}
    rows = {1: el("AXButton", "Play", 50, 100), 2: el("AXStaticText", "Legends", 100, 105, 300, 18), 3: el("AXStaticText", "Juice WRLD", 420, 100, 170, 40),
            4: el("AXButton", "Play", 50, 156), 5: el("AXStaticText", "Contact", 100, 161, 300, 18), 6: el("AXStaticText", "Daft Punk", 420, 156, 170, 40)}
    table = ElementTable("t", 0, 1000, 1000, rows)
    assert table.named_lines() == ['row "Legends" (Juice WRLD): Play', 'row "Contact" (Daft Punk): Play']
    got = parse_line('press "Play" of "Contact"', width=1000, height=1000, elements=table)
    assert got.verb == "el_press" and got.args["el"] == 4


def test_in_the_same_window_only_what_changed_is_sent():
    b = SimpleNamespace(cfg=SimpleNamespace(text_turns=True), space="pixels", _listed=None)
    def table(lines):
        return SimpleNamespace(named_lines=lambda space: lines, elements={1: {}}, __len__=lambda s: 1)
    first = [f"button {i}" for i in range(30)]
    assert Brain._control_lines(b, table(first), True) == first
    out = Brain._control_lines(b, table(["button new"] + first[1:]), True)
    assert out == ["button new", "(gone or changed: button 0)", "(everything else is as last listed)"]


def test_a_row_goes_by_the_apps_own_name_also_out_of_view():
    off = {"x": 0, "y": 0, "w": 1, "h": 1, "off": "below"}
    els = {1: {"role": "AXRow", "title": "Contact ￼", "x": 0, "y": 100, "w": 700, "h": 56}, 2: {"role": "AXButton", "title": "Play", "x": 50, "y": 108, "w": 40, "h": 40},
           3: {"role": "AXStaticText", "value": "Random Access Memories", "x": 100, "y": 130, "w": 300, "h": 18},
           4: {"role": "AXRow", "title": "Water", "at": (0, 900, 700, 56), **off}, 5: {"role": "AXButton", "title": "Play", "at": (50, 908, 40, 40), **off},
           6: {"role": "AXStaticText", "value": "9 songs", "at": (50, 1100, 300, 18), **off}}
    table = ElementTable("t", 0, 1000, 1000, els)
    assert table.named_lines()[:2] == ['row "Contact" (Random Access Memories): Play', 'row "Water": Play (below)']
    assert table.find("Play of Water", "el_press") == [5] and table.find("Play of Contact", "el_press") == [2]
    assert table.in_row("Play", "el_press", "Water") == 5 and table.whose(2) == "Contact"
    wrong = parse_line('press "Play"', width=1000, height=1000, elements=table)
    assert 'press "Play" of "Contact"' in wrong.reason
    parse_line('press "Contact"', width=1000, height=1000, elements=table)  # goes to the row ...
    assert parse_line('press "Play"', width=1000, height=1000, elements=table).args["el"] == 2  # ... and Play means the one in it


def test_something_floating_over_a_row_does_not_confuse_it():
    els = {1: {"role": "AXRow", "title": "Pools", "x": 0, "y": 100, "w": 700, "h": 56}, 2: {"role": "AXButton", "title": "Play", "x": 50, "y": 108, "w": 40, "h": 40},
           3: {"role": "AXRow", "title": "Fever", "x": 0, "y": 156, "w": 700, "h": 56}, 4: {"role": "AXButton", "title": "Play", "x": 50, "y": 164, "w": 40, "h": 40},
           5: {"role": "AXStaticText", "value": "Pools", "x": 200, "y": 170, "w": 90, "h": 18}}
    assert ElementTable("t", 0, 1000, 1000, els).find("Play of Pools", "el_press") == [2]


def test_pressing_a_row_of_a_list_is_told_as_what_it_is():
    els = {1: {"role": "AXRow", "title": "Contact", "x": 0, "y": 100, "w": 700, "h": 56, "in_table": True}, 2: {"role": "AXButton", "title": "More", "x": 600, "y": 108, "w": 40, "h": 40},
           3: {"role": "AXButton", "title": "Play", "x": 50, "y": 108, "w": 40, "h": 40}, 4: {"role": "AXRow", "title": "Home", "x": 0, "y": 300, "w": 100, "h": 30},
           5: {"role": "AXRow", "title": "report.pdf", "x": 0, "y": 400, "w": 700, "h": 20, "in_table": True}}
    t = ElementTable("t", 0, 1000, 1000, els)
    assert 'only selected' in t.only_selects(1) and 'press "Play" of "Contact"' in t.only_selects(1)
    assert t.only_selects(4) == "" and t.only_selects(3) == "" and "double 350 410" in t.only_selects(5)


def test_a_line_break_never_takes_the_words_after_it_along():
    from freefall.act.events import HeldState, plan_events
    text = "Worth the premium if budget allows.\n\n3. Bose QuietComfort Ultra Headphones\nPrice: 279"
    evs = plan_events(line('type "' + text.replace("\n", "\\n") + '"'), None, HeldState())
    parts = [e.text for e in evs if e.kind == "unicode"]
    assert "".join(parts) == text and all(p == "\n" or "\n" not in p for p in parts)


def test_money_is_read_with_ranges_and_cents():
    from freefall.brain.loop import amounts

    assert set(amounts("Price: ~£350-400, was £1,299.00 or $20")) == {"£350", "£400", "£1299", "$20"}


def test_a_price_nobody_saw_is_found_in_what_was_written():
    from types import SimpleNamespace

    from freefall.brain.loop import Brain

    b = SimpleNamespace(_amounts={"£298", "£249.99"}, transcript=[], task="headphones under 300 pounds", _wrote="A £298, B £250, C ~£350-400, all under £300")
    assert Brain._unseen_amounts(b) == ["£350", "£400"]


def test_scroll_as_the_history_tells_it_is_understood():
    from freefall.commands import Command, parse_line

    c = parse_line("scroll down x3", width=1000, height=1000)
    assert isinstance(c, Command) and c.verb == "glide" and c.args["way"] == "down"


def test_a_weekday_in_the_request_is_the_next_one():
    import datetime

    from freefall.brain.prompt import the_time

    d = datetime.datetime.now() + datetime.timedelta(days=3)
    assert f"{d:%A} is {d.day} {d:%B}, 3 days from now" in the_time(f"weather on {d:%A}")
    assert "days from now" not in the_time("what is the weather")
