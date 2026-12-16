"""Place searches aim at the town that was named (offline: the geocoder is given)."""
from freefall.act import places
from freefall.act.executor import maps_address

WORLD = {"York, United Kingdom": (53.96, -1.08, "York"), "York": (39.96, -76.73, "York"), "Paris": (48.86, 2.35, "Paris"),
         "Paris, United Kingdom": (54.0, -2.0, "Silsden")}


def test_the_users_own_country_comes_first_and_the_world_after_it():
    at = lambda town: places.where(town, geocode=WORLD.get, country=lambda: "United Kingdom")  # noqa: E731
    assert at("York") == (53.96, -1.08) and at("Paris") == (48.86, 2.35) and at("Nowhere") is None


def test_the_link_searches_in_that_town():
    assert maps_address("map: cafe in York", (53.96, -1.08)) == "maps://?q=cafe&sll=53.9600,-1.0800&z=13"
    assert maps_address("map: Forth Bridge") == "maps://?q=Forth%20Bridge"
    assert maps_address("map: cafe in Nowhere") == "maps://?q=cafe%20in%20Nowhere"


def test_open_asks_where_the_town_is_on_the_main_thread_and_says_when_it_is_unknown(monkeypatch):
    """The geocoder answers only there. From a worker thread it never did, and Maps searched around the user."""
    import asyncio
    import threading
    from types import SimpleNamespace

    from freefall.act import executor
    from freefall.act.quartz import DryRunBackend
    from freefall.clock import SessionClock

    asked, opened = [], []

    async def locate(town):
        asked.append((town, threading.current_thread() is threading.main_thread()))
        places.LAST = "York, England"
        return (53.96, -1.08) if town == "York" else None

    async def in_front(*_a, **_k):
        return None

    monkeypatch.setattr(places, "locate", locate)
    monkeypatch.setattr(executor, "open_locally", lambda name, at=None: opened.append(executor.maps_address(name, at)))
    ex = executor.Executor(DryRunBackend(), SessionClock(), live=True)
    ex.local_open, ex.local_elements = True, SimpleNamespace(app_in_front=in_front)
    notes = [asyncio.run(_open(ex, name)).note for name in ("map: cafe in York", "map: cafe in Nowhere")]
    assert asked == [("York", True), ("Nowhere", True)]
    assert opened == ["maps://?q=cafe&sll=53.9600,-1.0800&z=13", "maps://?q=cafe%20in%20Nowhere"]
    assert "York, England" in notes[0] and "could not be found out" in notes[1]


async def _open(ex, name):
    from freefall.commands import parse_line

    return await ex.execute(parse_line(f'open "{name}"', width=1000, height=1000), None)
