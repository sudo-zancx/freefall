"""All the text an app offers reaches the model, whole."""
from freefall.commands import Command, parse_line
from freefall.elements import ElementTable


def table(*els):
    return ElementTable("t", 1, 1000, 1000, {n: {"x": 1, "y": 1, "w": 9, "h": 9, **e} for n, e in enumerate(els, 1)}, late=True)


def test_the_end_of_a_long_row_is_there():
    name = "Sample Cafe, Coffee · 3 km, Closed till Wednesday at eight in the morning · Like 100%"
    t = table({"role": "AXButton", "title": name})
    assert "Like 100%" in t.named_lines()[0]
    assert t.find(name[:62], "el_press") == [1]


def test_a_text_out_of_view_is_listed_with_its_direction():
    t = table({"role": "AXStaticText", "value": "Thursday, 80% chance of rain, high of 15, low of 9", "off": "below"})
    assert t.named_lines() == ['shows "Thursday, 80% chance of rain, high of 15, low of 9" (below)']


def test_typing_in_a_named_field_before_anything_was_read_never_types_the_quotes():
    got = parse_line('type in "Location" "Oslo"', width=1000, height=1000, elements=None)
    assert isinstance(got, Command) and got.verb == "el_type" and got.args["text"] == "Oslo"


def test_search_finds_the_one_search_field_whatever_it_is_called():
    t = table({"role": "AXSearchField", "title": "Apple Maps"}, {"role": "AXButton", "title": "Clear text"})
    assert t.find("Search", "el_type") == [1] and t.find("Search", "el_press") == []


def test_find_prefers_the_phrase_and_shows_what_stands_around_it():
    from freefall.act.ax_table import matching

    page = ["A bridge.", "x" * 400 + " The height is 110 metres above high water. " + "y" * 400, "Water is wet."]
    got = matching(page, "high water")
    assert len(got) == 1 and "110 metres" in got[0] and len(got[0]) < 260
    assert matching(page, "zebra") == []


def test_find_is_a_command_that_changes_nothing():
    from freefall.commands import MUTATING

    got = parse_line('find "height"', width=1000, height=1000)
    assert isinstance(got, Command) and got.args["text"] == "height" and "find" not in MUTATING


def test_directions_may_name_only_the_place_to_go():
    from freefall.act.executor import maps_address

    assert maps_address("directions: Edinburgh") == "maps://?daddr=Edinburgh&dirflg=d"
    assert "saddr=Leeds&daddr=York" in maps_address("directions: Leeds to York")
