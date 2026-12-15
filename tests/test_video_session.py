"""screen_input = "video": clips appended to one running conversation (offline)."""
import asyncio
import base64
import io
import json
import struct

import httpx
import pytest
from PIL import Image

from freefall.capture.clip import MIME, clip_from_frames, mjpeg_avi, sample_window
from freefall.commands import NORM1000, PIXELS
from freefall.config import Config
from freefall.providers import _http, get_provider
from freefall.providers.base import Message
from freefall.types import Frame


def frame(seq: int, size=(1280, 720), color=(200, 200, 200)) -> Frame:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG", quality=60)
    return Frame(buf.getvalue(), size[0], size[1], float(seq), seq=seq)


def sse(text: str, cached: int = 0) -> httpx.Response:
    events = [{"choices": [{"delta": {"content": text}}]},
              {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2,
                                        "prompt_tokens_details": {"cached_tokens": cached}}}]
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


@pytest.fixture
def server(monkeypatch):
    seen: list[dict] = []
    state = {"fail": False}

    def handler(request):
        seen.append(json.loads(request.content))
        if state["fail"]:
            return httpx.Response(500, content=b"boom")
        return sse(f"click {len(seen)} 2\n", cached=7)

    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(_http, "client", lambda base_url="": c)
    return seen, state


def run(provider, frames, user="context", system="sys"):
    async def go():
        msgs = [Message("system", system), Message("user", user)]
        return "".join([c async for c in provider.stream(msgs, images=frames, max_tokens=50)])

    return asyncio.run(go())


def video_provider(**over):
    cfg = Config()
    cfg.screen_input = "video"
    for k, v in over.items():
        setattr(cfg, k, v)
    return get_provider("openai-compatible:qwen4-hq", cfg)


def decode(part: dict) -> bytes:
    url = part["video_url"]["url"]
    assert url.startswith(f"data:{MIME};base64,")
    return base64.b64decode(url.split(",", 1)[1])


def avi_frames(data: bytes) -> list[bytes]:
    """The JPEGs inside an MJPEG AVI, read back through its idx1 index."""
    assert data[:4] == b"RIFF" and data[8:12] == b"AVI "
    assert struct.unpack("<I", data[4:8])[0] == len(data) - 8
    movi = data.index(b"movi")
    idx = data.rindex(b"idx1")
    n = struct.unpack("<I", data[idx + 4:idx + 8])[0] // 16
    out = []
    for i in range(n):
        tag, _flags, off, size = struct.unpack("<4sIII", data[idx + 8 + 16 * i:idx + 24 + 16 * i])
        assert tag == b"00dc" and data[movi + off:movi + off + 4] == b"00dc"
        out.append(data[movi + off + 8:movi + off + 8 + size])
    return out


def test_mjpeg_avi_holds_every_frame_in_order():
    jpegs = [frame(i, (64, 36), (i * 40, 0, 0)).jpeg for i in range(1, 5)]
    assert avi_frames(mjpeg_avi(jpegs, 64, 36, fps=2)) == jpegs
    with pytest.raises(ValueError):
        mjpeg_avi([], 64, 36)


def test_clip_is_scaled_padded_and_ends_on_the_newest_frame():
    frames = [frame(1, color=(255, 0, 0)), frame(2, color=(0, 0, 255))]
    data, w, h = clip_from_frames(frames, edge=640, count=4)
    assert (w, h) == (640, 360)
    inside = [Image.open(io.BytesIO(j)) for j in avi_frames(data)]
    assert [im.size for im in inside] == [(640, 360)] * 4
    reds = [im.getpixel((5, 5))[0] > 128 for im in inside]
    assert reds == [True, True, True, False]  # oldest repeated at the front, newest last


def test_clip_leaves_out_frames_of_another_size():
    data, w, h = clip_from_frames([frame(1, (800, 600)), frame(2, (1280, 720))], edge=640, count=4)
    assert (w, h) == (640, 360) and len(avi_frames(data)) == 4


def test_video_turns_append_and_never_rewrite_earlier_ones(server):
    seen, _ = server
    p = video_provider(reasoning_effort="none")
    assert p.coordinate_space == NORM1000 and p.frames_wanted == 4
    assert run(p, [frame(i) for i in range(1, 5)], user="turn one") == "click 1 2\n"
    assert run(p, [frame(i) for i in range(3, 7)], user="turn two") == "click 2 2\n"
    first, second = seen[0]["messages"], seen[1]["messages"]
    assert [m["role"] for m in first] == ["system", "user"]
    assert [m["role"] for m in second] == ["system", "user", "assistant", "user"]
    assert second[:2] == first  # the cached prefix is byte-identical
    assert second[2] == {"role": "assistant", "content": "click 1 2\n"}
    # text first, the clip last with nothing after it: one fewer read pass on the server
    assert second[3]["content"][0] == {"type": "text", "text": "turn two"}
    part = second[3]["content"][-1]
    assert part["type"] == "video_url" and part["fps"] == 2 and part["max_frames"] == 4
    assert len(avi_frames(decode(part))) == 4
    assert seen[0]["reasoning_effort"] == "none" and seen[0]["stream"] is True
    assert p.cached_tokens == 7


def test_video_session_restarts_on_a_new_system_prompt_and_at_the_history_cap(server):
    seen, _ = server
    p = video_provider()
    p.video_history = 2
    run(p, [frame(1)])
    run(p, [frame(2)], system="other rules")
    assert [m["role"] for m in seen[1]["messages"]] == ["system", "user"]
    run(p, [frame(3)], system="other rules")
    assert len(seen[2]["messages"]) == 4
    run(p, [frame(4)], system="other rules")  # two turns held: start over
    assert [m["role"] for m in seen[3]["messages"]] == ["system", "user"]


def test_a_failed_video_turn_is_not_remembered(server):
    seen, state = server
    p = video_provider()
    state["fail"] = True
    with pytest.raises(Exception):
        run(p, [frame(1)])
    state["fail"] = False
    run(p, [frame(2)])
    assert [m["role"] for m in seen[1]["messages"]] == ["system", "user"]


def test_attached_crops_stay_images_beside_the_clip(server):
    seen, _ = server
    crop = frame(0, (64, 64))  # seq 0: not from the capture ring
    run(video_provider(), [frame(1), crop])
    kinds = [part["type"] for part in seen[0]["messages"][1]["content"]]
    assert kinds == ["text", "image_url", "video_url"]


def test_image_mode_is_unchanged(server):
    seen, _ = server
    p = get_provider("openai-compatible:qwen4-hq", Config())
    assert p.coordinate_space == PIXELS and not hasattr(p, "frames_wanted")
    run(p, [frame(1)])
    run(p, [frame(2)])
    assert [m["role"] for m in seen[1]["messages"]] == ["system", "user"]
    assert seen[1]["messages"][1]["content"][0]["type"] == "image_url"
    assert "reasoning_effort" not in seen[1]


def test_unknown_screen_input_is_refused():
    cfg = Config()
    cfg.screen_input = "hologram"
    with pytest.raises(ValueError):
        get_provider("openai-compatible:qwen4-hq", cfg)


def at(t: float, seq: int) -> Frame:
    return Frame(b"j%d" % seq, 4, 2, t, seq=seq)


def test_sample_window_takes_what_was_on_screen_at_each_time():
    frames = [at(10.0, 1), at(10.6, 2), at(11.4, 3), at(11.5, 4)]
    picked = sample_window(frames, now=11.5, count=4, fps=2)  # times 10.0, 10.5, 11.0, 11.5
    assert [f.seq for f in picked] == [1, 1, 2, 4]


def test_sample_window_holds_a_still_screen_and_ends_on_the_newest_frame():
    assert [f.seq for f in sample_window([at(3.0, 7)], now=9.0, count=4, fps=2)] == [7, 7, 7, 7]
    late = sample_window([at(1.0, 1), at(9.2, 2)], now=9.0, count=4, fps=2)  # a frame landed after `now` was read
    assert [f.seq for f in late] == [1, 1, 1, 2]
    assert sample_window([], now=1.0) == []


def test_video_input_captures_from_a_stream_unless_a_backend_is_named():
    from freefall.cli import _capture_choice

    video, image = Config(), Config()
    video.screen_input = "video"
    assert _capture_choice("auto", video) == "sck-stream"
    assert _capture_choice("mss", video) == "mss"
    assert _capture_choice("auto", image) == "auto"
