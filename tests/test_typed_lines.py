"""Text to type that holds real line breaks."""
from freefall.commands import LineParser, Rejected


def read(text, size=7):
    p, out = LineParser(width=1000, height=1000), []
    for i in range(0, len(text), size):
        out += p.feed(text[i:i + size])
    return out + p.flush()


def test_a_text_over_several_lines_is_one_step():
    got = read('type "Tent\nStove\n\nTorch"\npress return\n')
    assert [c.verb for c in got] == ["type", "press"] and got[0].args["text"] == "Tent\nStove\n\nTorch"


def test_a_forgotten_quote_does_not_swallow_the_next_steps():
    got = read('type "hello\npress "OK"\npress return\n')
    assert isinstance(got[0], Rejected) and got[-1].verb == "press" and len(got) == 3


def test_a_quote_that_never_closes_is_still_refused():
    got = read('type "hello\nworld')
    assert isinstance(got[0], Rejected)


def test_names_after_open_are_looked_up_in_the_app_that_opens():
    from freefall.elements import ElementTable

    seen = ElementTable("t", 1, 1000, 1000, {1: {"role": "AXTextField", "title": "Search", "x": 1, "y": 1, "w": 9, "h": 9}}, late=True)
    p = LineParser(width=1000, height=1000, elements=seen)
    before, _, after = p.feed('type in "Search" "a"\nopen "Maps"\ntype in "Search" "Eiffel Tower"\n')
    assert before.args["el"] == 1 and after.args["el"] == 0


def page(*els):
    from freefall.elements import ElementTable

    return ElementTable("t", 1, 1000, 1000, {i: {"x": 1, "y": 1, "w": 9, "h": 9, "page": True, **e} for i, e in enumerate(els, 1)}, late=True)


def test_a_line_copied_from_the_list_is_accepted_when_the_name_fits():
    t = page({"role": "AXLink", "title": "Mac"}, {"role": "AXButton", "title": "Delete"})
    ok, wrong = LineParser(width=1000, height=1000, elements=t).feed('press #1 link "Mac"\npress #2 button "Keep"\n')
    assert ok.args["el"] == 1 and isinstance(wrong, Rejected)


def test_same_named_links_take_the_first_in_view_but_buttons_stay_ambiguous():
    t = page({"role": "AXLink", "title": "Mac", "off": True}, {"role": "AXLink", "title": "Mac"},
             {"role": "AXButton", "title": "Delete"}, {"role": "AXButton", "title": "Delete"})
    link, button = LineParser(width=1000, height=1000, elements=t).feed('press "Mac"\npress "Delete"\n')
    assert link.args["el"] == 2 and isinstance(button, Rejected)


def test_select_and_place_are_read():
    sel, place, other, bad = LineParser(width=1000, height=1000).feed(
        'select "Sunglasses\\n"\nplace "Notes" left\nplace "Safari" full on second screen\nplace "Notes" sideways\n')
    assert sel.args["text"] == "Sunglasses\n"
    assert (place.args["where"], place.args["screen"]) == ("left", "") and (other.args["where"], other.args["screen"]) == ("full", "second")
    assert isinstance(bad, Rejected)


def test_the_first_turn_says_what_day_and_time_it_is():
    from freefall.brain.prompt import native_context

    said = native_context(task="x", turn=1, window="w", elements=["a"], picture=False, steps=[], feedback=[], hints=[], held="none")
    assert "\nNow: " in said


def test_the_tally_counts_repeats_and_leaves_out_what_failed():
    from freefall.brain.prompt import tally

    assert tally(["press left (ok)", "press left (ok)", "press up (failed)", "wait 5 (ok)", "press down (ok)"]) == "press left x2, press down"
