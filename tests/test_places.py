"""Place searches aim at the town that was named (offline: the geocoder is given)."""
from freefall.act import places
from freefall.act.executor import maps_address

WORLD = {"York, United Kingdom": (53.96, -1.08, "York"), "York": (39.96, -76.73, "York"), "Paris": (48.86, 2.35, "Paris"),
         "Paris, United Kingdom": (54.0, -2.0, "Silsden")}


def test_the_users_own_country_comes_first_and_the_world_after_it():
    at = lambda town: places.where(town, geocode=WORLD.get, country=lambda: "United Kingdom")  # noqa: E731
    assert at("York") == (53.96, -1.08) and at("Paris") == (48.86, 2.35) and at("Nowhere") is None


def test_the_link_searches_in_that_town(monkeypatch):
    monkeypatch.setattr(places, "where", lambda town: (53.96, -1.08) if town == "York" else None)
    assert maps_address("map: cafe in York") == "maps://?q=cafe&sll=53.9600,-1.0800&z=13"
    assert maps_address("map: Forth Bridge") == "maps://?q=Forth%20Bridge"
    assert maps_address("map: cafe in Nowhere") == "maps://?q=cafe%20in%20Nowhere"
