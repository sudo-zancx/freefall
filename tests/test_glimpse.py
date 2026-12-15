"""Telling from two views whether something moved."""
import io

from PIL import Image, ImageDraw

from freefall.brain.loop import differs, glimpse_of
from freefall.types import Frame


def view(box=None):
    im = Image.new("RGB", (1280, 800), (240, 240, 240))
    if box:
        ImageDraw.Draw(im).rectangle(box, fill=(200, 80, 20))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=75)
    return glimpse_of(Frame(b.getvalue(), 1280, 800, 1.0, seq=1))


def test_a_tile_that_moves_shows_and_a_text_cursor_does_not():
    assert differs(view((100, 100, 220, 220)), view((400, 100, 520, 220)))
    assert not differs(view(), view((600, 400, 602, 418)))
    assert not differs(view((100, 100, 220, 220)), view((100, 100, 220, 220)))
