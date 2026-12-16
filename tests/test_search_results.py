"""A list that is still filling is not the result of a search."""
import asyncio
from types import SimpleNamespace

from freefall.brain.loop import Brain
from freefall.elements import ElementTable


def listing(*names):
    els = {n: {"role": "AXButton", "title": t, "x": 1, "y": 1, "w": 9, "h": 9} for n, t in enumerate(names, 1)}
    els[99] = {"role": "AXSearchField", "title": "Search", "value": "Glasgow", "x": 1, "y": 1, "w": 9, "h": 9}
    t = ElementTable("t", 1, 100, 100, els, late=True)
    t.page = ""
    return t


def reads(*tables, within=1.2):
    seen = []

    async def wait_for(*_a):
        seen.append(1)
        return tables[min(len(seen), len(tables)) - 1]

    import time

    brain = SimpleNamespace(clock=SimpleNamespace(now=time.monotonic), _spoke=False, killswitch=SimpleNamespace(stopped=False),
                            ring=SimpleNamespace(newest=lambda: SimpleNamespace(seq=1, width=100, height=100)),
                            elements=SimpleNamespace(wait_for=wait_for))
    asyncio.run(Brain._results(brain, "Glasgow", within))
    return len(seen)


def test_matches_for_the_first_letter_are_waited_out():
    early, full = listing("Georgia", "Guangzhou"), listing("Glasgow Scotland", "Glasgow, KY")
    assert reads(early, early, full, full) == 4


def test_a_search_without_matches_does_not_hold_him_up_for_long():
    assert 2 <= reads(listing("No Results"), within=0.3) <= 6


def test_a_number_the_page_does_not_have_is_noticed():
    table = listing("Eiffel Tower")
    table.page = "The climb is over 300 steps, making the entire ascent a 600-step climb."
    brain = SimpleNamespace(cfg=SimpleNamespace(text_turns=True), _shown=None, table=table, said=[], _reports=[], _answers=["It opened in 1889."], task="how many steps")
    assert Brain._unseen_numbers(brain, "It has 674 steps.") == ["674"]
    assert Brain._unseen_numbers(brain, "About 600 steps; it opened in 1889.") == []
