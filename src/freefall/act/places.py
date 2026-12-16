"""Where a town is, from the Mac's own geocoder (the service Maps uses).

Maps searches around the user whatever the words say: "cafe in York" typed in
London finds cafes in London. With the town's place on the map in the link it
searches there.
"""
from __future__ import annotations

import re
import time

IN_TOWN = re.compile(r"\s*(.+?)\s+(?:in|near|around)\s+(.+?)\s*", re.I)
_REGISTERED = False


def _geocode(text: str, timeout: float = 2.0):
    """(latitude, longitude, the town it is in) or None."""
    global _REGISTERED
    import objc
    from Foundation import NSBundle, NSDate, NSRunLoop

    if not _REGISTERED:
        NSBundle.bundleWithPath_("/System/Library/Frameworks/CoreLocation.framework").load()
        objc.registerMetaDataForSelector(b"CLGeocoder", b"geocodeAddressString:completionHandler:", {"arguments": {3: {"callable": {
            "retval": {"type": b"v"}, "arguments": {0: {"type": b"^v"}, 1: {"type": b"@"}, 2: {"type": b"@"}}}}}})
        _REGISTERED = True
    got: list = []
    coder = objc.lookUpClass("CLGeocoder").alloc().init()
    coder.geocodeAddressString_completionHandler_(text, lambda marks, _err: got.append(marks[0] if marks else None))
    end = time.monotonic() + timeout
    while not got and time.monotonic() < end:
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.02))
    if not got or got[0] is None:
        return None
    at = re.search(r"<([+-][\d.]+),([+-][\d.]+)>", str(got[0].location().description()))
    return (float(at[1]), float(at[2]), str(got[0].locality() or ""), ", ".join(str(x) for x in (got[0].name(), got[0].administrativeArea(), got[0].country()) if x)) if at else None


def _country() -> str:
    from Foundation import NSLocale

    here = NSLocale.currentLocale()
    return str(here.localizedStringForCountryCode_(here.countryCode()) or "") if here.countryCode() else ""


LAST = ""  # the place the last search went to, in full


def where(town: str, geocode=_geocode, country=_country) -> tuple[float, float] | None:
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
