import asyncio, base64, io, json, wave
from types import SimpleNamespace

from freefall.overlay import Overlay, Said
from freefall.providers.openai_compatible import OpenAICompatibleProvider


def _wav() -> bytes:
    b = io.BytesIO()
    w = wave.open(b, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\0\0" * 1600); w.close()
    return b.getvalue()


def test_said_keeps_its_sound():
    s = Said("open Safari", (), b"x")
    assert Said(s).sound == b"x" and Said("hi").sound is None


def test_overlay_reads_the_clip_then_deletes_it(tmp_path):
    clip = tmp_path / "said-1.wav"; clip.write_bytes(_wav())
    got = []
    o = Overlay(argv=None, on_said=got.append)
    o._proc = SimpleNamespace(stdout=[f"sound {json.dumps([str(clip)])}\n", f"said {json.dumps(['open Safari'])}\n", f"said {json.dumps(['again'])}\n"])
    o._listen()
    assert got[0] == "open Safari" and got[0].sound == _wav() and not clip.exists()
    assert got[1].sound is None  # a clip belongs to one request only


def test_sound_goes_with_one_turn_only_and_only_when_on():
    p = OpenAICompatibleProvider.__new__(OpenAICompatibleProvider)
    p.hear_audio, p.pending_sound = False, _wav()
    assert p._sound_part() == [] and p.pending_sound is None
    p.hear_audio, p.pending_sound = True, _wav()
    part = p._sound_part()
    assert part[0]["type"] == "input_audio" and base64.b64decode(part[0]["input_audio"]["data"]) == _wav()
    assert p._sound_part() == []
