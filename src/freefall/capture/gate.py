"""Pure-Pillow image helpers: downscale, JPEG encode and change gating."""
from __future__ import annotations

import io

from PIL import Image, ImageChops, ImageStat

THUMB = (96, 60)


def fit_size(width: int, height: int, max_edge: int) -> tuple[int, int]:
    """Size with the long edge capped at max_edge, aspect kept, never upscaled."""
    long_edge = max(width, height)
    if long_edge <= max_edge:
        return width, height
    s = max_edge / long_edge
    return max(1, round(width * s)), max(1, round(height * s))


def downscale(img: Image.Image, max_edge: int) -> Image.Image:
    size = fit_size(img.width, img.height, max_edge)
    if size == img.size:
        return img
    return img.resize(size, Image.Resampling.BILINEAR)


def encode_jpeg(img: Image.Image, quality: int = 70) -> bytes:
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=False)
    return buf.getvalue()


def thumbnail(img: Image.Image) -> Image.Image:
    return img.convert("L").resize(THUMB, Image.Resampling.BILINEAR)


def diff_score(a: Image.Image | None, b: Image.Image) -> float:
    """Mean absolute difference of two gray thumbnails, 0..255. None -> 255."""
    if a is None:
        return 255.0
    return float(ImageStat.Stat(ImageChops.difference(a, b)).mean[0])


class ChangeGate:
    """Keep a frame when it differs enough from the last kept frame, or when
    `heartbeat_s` has passed so the model never works from a stale view."""

    def __init__(self, threshold: float = 1.5, heartbeat_s: float = 2.0, fine_pixels: int = 60):
        self.threshold = threshold
        self.heartbeat_s = heartbeat_s
        # A small change (a typed word, a label that changed) moves the
        # thumbnail score by far less than `threshold`, so it also counts as a
        # change when at least this many full-size pixels differ. A blinking
        # text caret is about 35 pixels; one typed letter with the caret's
        # move is over 100. 0 turns the fine check off.
        self.fine_pixels = fine_pixels
        self.last_thumb: Image.Image | None = None
        self.last_gray: Image.Image | None = None
        self.last_kept_t: float | None = None

    def _fine_change(self, gray: Image.Image) -> bool:
        last = self.last_gray
        if not self.fine_pixels or last is None or last.size != gray.size:
            return False
        differing = ImageChops.difference(last, gray).point(lambda v: 255 if v > 24 else 0).histogram()[255]
        return differing >= self.fine_pixels

    def check(self, img: Image.Image, t: float) -> tuple[bool, bool, float]:
        """Return (keep, changed, score)."""
        th = thumbnail(img)
        score = diff_score(self.last_thumb, th)
        changed = score >= self.threshold
        gray = None
        if not changed and self.fine_pixels:
            gray = img.convert("L")
            changed = self._fine_change(gray)
        heartbeat = self.last_kept_t is None or (t - self.last_kept_t) >= self.heartbeat_s
        keep = changed or heartbeat
        if keep:
            self.last_thumb = th
            self.last_gray = (gray if gray is not None else img.convert("L")) if self.fine_pixels else None
            self.last_kept_t = t
        return keep, changed, score
