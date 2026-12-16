"""Opening a website by its address, and rounds written again in one reply."""
import pytest

from freefall.act.executor import web_address
from freefall.brain.loop import round_again, same_app


@pytest.mark.parametrize("said, address", [
    ("github.com", "https://github.com"),
    ("https://www.bbc.co.uk/news", "https://www.bbc.co.uk/news"),
    ("http://example.org/a?b=c", "https://example.org/a?b=c"),
])
def test_a_web_address_is_opened_as_one(said, address):
    assert web_address(said) == address


@pytest.mark.parametrize("said", ["Safari", "~/Downloads", "file:///etc/passwd", "javascript:alert(1)", "ssh://host.com", "https://me:pw@host.com",
                                  "Notes.app", "printer.local", "localhost", "-a Terminal", "map: hotel in Bath", "github.com evil", "x-apple.systempreferences:a", "../a.b"])
def test_nothing_else_passes_for_one(said):
    assert web_address(said) is None


def test_the_same_thing_is_not_typed_into_the_same_place_again():
    go = ["press cmd+l", 'type "github.com"', "press return"]
    assert round_again(go) == 0 and round_again([*go, *go[:2]]) == 0
    assert round_again([*go, *go]) == 3
    assert round_again(['open "Safari"', *go, *go]) == 3


def test_rounds_that_lead_on_are_left_alone():
    assert round_again(["press up", "press left"] * 6) == 0
    assert round_again(['type "5"', "press tab"] * 4) == 0
    assert round_again(["press cmd+v", "press return"] * 3) == 0
    assert round_again(["press up", "press left"] * 12) == 2


def test_a_site_is_in_front_in_any_browser():
    assert same_app("github.com", "Google Chrome") and not same_app("github.com", "Notes")
