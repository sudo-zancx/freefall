"""Short video clips from captured frames, for models that read video.

The frames are already JPEG, so the clip is Motion JPEG in an AVI container:
the JPEGs are wrapped, not re-encoded. That needs no encoder, no new
dependency, and works the same on every OS. A local video-reading server
(tested: Basalt with FFmpeg) decodes it like any other video file. The clips
are a few hundred KB, which is fine on a LAN or loopback, where they go.
"""
from __future__ import annotations

import io
import struct
from typing import Sequence

from ..types import Frame

MIME = "video/x-msvideo"


def _chunk(tag: bytes, data: bytes) -> bytes:
    return tag + struct.pack("<I", len(data)) + data + (b"\x00" if len(data) & 1 else b"")


def _list(kind: bytes, data: bytes) -> bytes:
    return b"LIST" + struct.pack("<I", len(data) + 4) + kind + data


def mjpeg_avi(jpegs: Sequence[bytes], width: int, height: int, fps: int = 2) -> bytes:
    """Wrap same-sized JPEG frames as one MJPEG AVI file."""
    if not jpegs:
        raise ValueError("a clip needs at least one frame")
    if fps < 1:
        raise ValueError("fps must be at least 1")
    n = len(jpegs)
    biggest = max(len(j) for j in jpegs)
    avih = struct.pack("<14I", 1_000_000 // fps, biggest * fps, 0, 0x10, n, 0, 1, biggest, width, height, 0, 0, 0, 0)
    strh = b"vids" + b"MJPG" + struct.pack(
        "<IHHIIIIIIIIHHHH", 0, 0, 0, 0, 1, fps, 0, n, biggest, 0xFFFFFFFF, 0, 0, 0, width, height
    )
    strf = struct.pack("<IiiHH4sIiiII", 40, width, height, 1, 24, b"MJPG", width * height * 3, 0, 0, 0, 0)
    hdrl = _list(b"hdrl", _chunk(b"avih", avih) + _list(b"strl", _chunk(b"strh", strh) + _chunk(b"strf", strf)))
    movi = b""
    index = b""
    offset = 4  # idx1 offsets count from the 'movi' tag
    for j in jpegs:
        c = _chunk(b"00dc", j)
        index += b"00dc" + struct.pack("<III", 0x10, offset, len(j))
        offset += len(c)
        movi += c
    body = b"AVI " + hdrl + _list(b"movi", movi) + _chunk(b"idx1", index)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _fit(width: int, height: int, edge: int) -> tuple[int, int]:
    """Size with the long edge at most `edge`, both sides even, aspect kept."""
    scale = min(1.0, edge / max(width, height))
    return max(2, round(width * scale / 2) * 2), max(2, round(height * scale / 2) * 2)


def _scaled_jpeg(frame: Frame, size: tuple[int, int], quality: int) -> bytes:
    if (frame.width, frame.height) == size:
        return frame.jpeg
    from PIL import Image

    with Image.open(io.BytesIO(frame.jpeg)) as im:
        out = io.BytesIO()
        im.convert("RGB").resize(size, Image.BILINEAR).save(out, "JPEG", quality=quality)
        return out.getvalue()


def sample_window(frames: Sequence[Frame], now: float, *, count: int = 4, fps: int = 2) -> list[Frame]:
    """The frame that was on screen at each of `count` evenly spaced times
    ending at `now` (session-clock seconds), oldest first.

    Captured frames arrive when the screen changes, not on a clock. A clip
    plays them at a fixed rate, so each sample time takes the newest frame
    captured at or before it: the picture that was showing then. A screen that
    did not change gives the same frame at several sample times, as it would
    in any recording. Times before the oldest frame take the oldest.
    """
    if not frames:
        return []
    ordered = sorted(frames, key=lambda f: f.t)
    out = []
    for k in range(count):
        t = now - (count - 1 - k) / fps
        shown = ordered[0]
        for f in ordered:
            if f.t <= t:
                shown = f
            else:
                break
        out.append(shown)
    out[-1] = ordered[-1]  # the clip always ends on the newest picture
    return out


def clip_from_frames(
    frames: Sequence[Frame], *, edge: int = 640, count: int = 4, fps: int = 2, quality: int = 75
) -> tuple[bytes, int, int]:
    """Build one clip of exactly `count` frames, oldest first, ending on the
    newest frame. Returns (avi bytes, width, height).

    Frames of another size than the newest (a display change mid-clip) are
    left out. With fewer than `count` frames the oldest is repeated at the
    front: a still screen is then a still clip, and the newest frame stays last.
    """
    if not frames:
        raise ValueError("a clip needs at least one frame")
    newest = frames[-1]
    same = [f for f in frames if (f.width, f.height) == (newest.width, newest.height)][-count:]
    same = [same[0]] * (count - len(same)) + same
    size = _fit(newest.width, newest.height, edge)
    # A model that reads video takes two frames as one picture. Two that differ come out as a
    # blend nobody can read, so both frames of a pair show the later one (measured with Qwen4 35B
    # on Basalt 0.7.3, text changing in every frame: the newest number right 13 of 14 times against 0).
    same = [same[min(i | 1, len(same) - 1)] for i in range(len(same))]
    cache: dict[int, bytes] = {}
    jpegs = []
    for f in same:
        if id(f) not in cache:
            cache[id(f)] = _scaled_jpeg(f, size, quality)
        jpegs.append(cache[id(f)])
    return mjpeg_avi(jpegs, size[0], size[1], fps), size[0], size[1]


def glimpse_of(frame: Frame) -> bytes:
    """The view as 32 by 32 greys: enough to tell that something moved (about 3 ms)."""
    try:
        import io

        from PIL import Image

        im = Image.open(io.BytesIO(frame.jpeg))
        im.draft("L", (128, 128))
        return im.convert("L").resize((32, 32)).tobytes()
    except Exception:
        return b""


def elsewhere(shown: Frame, now: Frame) -> bool:
    """Is it another window, or the same one in another place or size? Then no spot of `shown` can be trusted."""
    a, b = shown.display, now.display
    where = lambda d: d and (d.x, d.y, d.width_pt, d.height_pt)  # noqa: E731
    return ((shown.width, shown.height) != (now.width, now.height) or a is not None and b is not None and where(a) != where(b)
            or shown.meta.get("focus_pid") != now.meta.get("focus_pid"))


def moved_on(shown: Frame, now: Frame, at: tuple[float, float] | None = None, pixels: int = 60) -> bool:
    """Is `now` another picture than `shown`? With `at` (pixels of `shown`), only around that spot.
    Counted in full-size pixels, so one changed word is seen and a blinking caret is not."""
    if now.seq <= shown.seq:
        return False
    if elsewhere(shown, now):
        return True
    if now.jpeg == shown.jpeg:
        return False
    from PIL import Image, ImageChops

    with Image.open(io.BytesIO(shown.jpeg)) as x, Image.open(io.BytesIO(now.jpeg)) as y:
        d = ImageChops.difference(x.convert("L"), y.convert("L"))
    if at is not None:
        d = d.crop((int(at[0]) - 60, int(at[1]) - 30, int(at[0]) + 60, int(at[1]) + 30))
    return sum(d.histogram()[25:]) >= pixels


def differs(a: bytes, b: bytes, by: int = 10, cells: int = 4) -> bool:
    """Did more than a cursor or a clock change between two glimpses?"""
    return len(a) != len(b) or sum(abs(x - y) > by for x, y in zip(a, b)) >= cells
