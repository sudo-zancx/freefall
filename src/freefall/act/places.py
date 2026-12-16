"""Where a town is, from the Mac's own geocoder (the service Maps uses).

Maps searches around the user whatever the words say: "cafe in York" typed in
London finds cafes in London. With the town's place on the map in the link it
searches there.
"""
from __future__ import annotations

import asyncio
import re
import time

IN_TOWN = re.compile(r"\s*(.+?)\s+(?:in|near|around)\s+(.+?)\s*", re.I)
_REGISTERED = False
_KEEP: list = []
_KNOWN: dict[str, tuple[tuple[float, float] | None, str]] = {}


def _ask(text: str) -> list:
    """Ask the geocoder. The list gets its first match, or None, when it answers.
    It answers on the main thread only, and only while that runs its run loop."""
    global _REGISTERED
    import objc
    from Foundation import NSBundle

    if not _REGISTERED:
        NSBundle.bundleWithPath_("/System/Library/Frameworks/CoreLocation.framework").load()
        objc.registerMetaDataForSelector(b"CLGeocoder", b"geocodeAddressString:completionHandler:", {"arguments": {3: {"callable": {
            "retval": {"type": b"v"}, "arguments": {0: {"type": b"^v"}, 1: {"type": b"@"}, 2: {"type": b"@"}}}}}})
        _REGISTERED = True
    got: list = []
    coder = objc.lookUpClass("CLGeocoder").alloc().init()
    coder.geocodeAddressString_completionHandler_(text, lambda marks, _err: got.append(marks[0] if marks else None))
    _KEEP[:] = [*_KEEP[-3:], coder]  # it must outlive this call
    return got


def _read(got: list):
    """(latitude, longitude, the town it is in, its full name) or None."""
    if not got or got[0] is None:
        return None
    at = re.search(r"<([+-][\d.]+),([+-][\d.]+)>", str(got[0].location().description()))
    return (float(at[1]), float(at[2]), str(got[0].locality() or ""), ", ".join(str(x) for x in (got[0].name(), got[0].administrativeArea(), got[0].country()) if x)) if at else None


def _country() -> str:
    from Foundation import NSLocale

    here = NSLocale.currentLocale()
    return str(here.localizedStringForCountryCode_(here.countryCode()) or "") if here.countryCode() else ""


LAST = ""  # the place the last search went to, in full


def where(town: str, geocode, country=_country) -> tuple[float, float] | None:
    """The town of that name in the user's own country, else the best known one."""
    global LAST
    LAST = ""
    try:
        home = country() if "," not in town else ""
        near = geocode(f"{town}, {home}") if home else None
        if near and near[2].casefold() == town.casefold():  # a town, not a hamlet or a street called Paris
            LAST = near[3] if len(near) > 3 else ""
            return near[0], near[1]
        best = geocode(town)
        LAST = best[3] if best and len(best) > 3 else ""
        return (best[0], best[1]) if best else None
    except Exception:
        return None


async def locate(town: str, timeout: float = 2.0) -> tuple[float, float] | None:
    """`where` for the running app. Call it on the main thread: both questions
    go out at once and the run loop turns in short steps in between."""
    global LAST
    key = town.casefold()
    if key not in _KNOWN:
        try:
            from Foundation import NSDate, NSRunLoop

            home = _country()
            asked = {text: _ask(text) for text in dict.fromkeys([f"{town}, {home}" if home and "," not in town else town, town])}
            end = time.monotonic() + timeout
            while not all(asked.values()) and time.monotonic() < end:
                NSRunLoop.mainRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.002))
                await asyncio.sleep(0.01)
        except Exception:
            return None
        at = where(town, lambda text: _read(asked.get(text) or []))
        if at is None:
            return None  # perhaps only offline: ask again next time
        _KNOWN[key] = (at, LAST)
    at, LAST = _KNOWN[key]
    return at
