"""Words as they stand in a picture of the window, read on this Mac.

Many apps draw things no accessibility list names: tiles, covers, maps, games,
canvas pages. What can be read can be pressed: `find` says where a text is.
Uses the text recogniser macOS has built in (Vision); nothing leaves the Mac.
"""
from __future__ import annotations

import functools
import re
import sys
from difflib import SequenceMatcher


@functools.lru_cache(1)
def _vision() -> dict:
    if sys.platform != "darwin":
        return {}
    try:
        import objc

        names: dict = {}
        objc.loadBundle("Vision", names, "/System/Library/Frameworks/Vision.framework")
        return names
    except Exception:
        return {}


def read(jpeg: bytes, width: int, height: int) -> list[tuple[str, tuple[int, int, int, int]]]:
    """(text, (x, y, w, h) in pixels) for every line of text in the picture."""
    v = _vision()
    if "VNRecognizeTextRequest" not in v:
        return []
    try:
        import objc
        from Foundation import NSData

        with objc.autorelease_pool():
            data = NSData.dataWithBytes_length_(jpeg, len(jpeg))
            handler = v["VNImageRequestHandler"].alloc().initWithData_options_(data, {})
            ask = v["VNRecognizeTextRequest"].alloc().init()
            ask.setRecognitionLevel_(0)  # accurate
            ask.setUsesLanguageCorrection_(False)
            handler.performRequests_error_([ask], None)
            out = []
            for seen in ask.results() or []:
                best = seen.topCandidates_(1)
                if not best:
                    continue
                b = seen.boundingBox()  # 0-1, from the bottom left
                out.append((str(best[0].string()), (round(b.origin.x * width), round((1 - b.origin.y - b.size.height) * height),
                                                    round(b.size.width * width), round(b.size.height * height))))
            return out
    except Exception:
        return []


def warm() -> None:
    """The first reading loads the recogniser (about 0.4 s instead of 0.05 s): have that behind us."""
    import io

    from PIL import Image, ImageDraw

    picture = Image.new("RGB", (240, 80), "white")
    ImageDraw.Draw(picture).text((20, 30), "Freefall", fill="black")
    out = io.BytesIO()
    picture.save(out, "JPEG")
    read(out.getvalue(), 240, 80)


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", text.casefold()).split())


def match(lines: list[tuple[str, tuple[int, int, int, int]]], name: str) -> list[tuple[str, tuple[int, int, int, int]]]:
    """The lines that say `name`: exactly, else as whole words in a short line,
    else cut off or with a letter misread. The best kind of match only."""
    want = _plain(name)
    if not want:
        return []
    said = [(x, _plain(x[0])) for x in lines]
    if hits := [x for x, p in said if p == want]:
        return hits
    if hits := [x for x, p in said if f" {want} " in f" {p} " and len(p) <= 3 * len(want) + 12]:
        return hits
    if len(want) < 5:
        return []
    if hits := [x for x, p in said if len(p) >= 8 and want.startswith(p)]:
        return hits
    return [x for x, p in said if SequenceMatcher(None, want, p).ratio() >= 0.86]
