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
    return get_provider("openai-compatible:test-model", cfg)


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
    assert reds == [True, True, False, False]  # read in pairs: each pair shows one moment, the last one the newest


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
    assert kinds == ["text", "image_url", "image_url"]  # a still screen goes as one picture, not a clip


def test_image_mode_is_unchanged(server):
    seen, _ = server
    p = get_provider("openai-compatible:test-model", Config())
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
        get_provider("openai-compatible:test-model", cfg)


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


# ------------------------------------------------- reading ahead (observe)
@pytest.fixture
def live(monkeypatch):
    """A server that answers streamed turns from a script and one-token reads with JSON."""
    seen: list[dict] = []
    state = {"fail_reads": False, "replies": []}

    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        if not body["stream"]:
            if state["fail_reads"]:
                return httpx.Response(500, content=b"boom")
            return httpx.Response(200, json={"choices": [{"message": {"content": "o"}}]})
        turns = sum(1 for b in seen if b["stream"])
        replies = state["replies"]
        return sse(replies[min(turns, len(replies)) - 1] if replies else f"click {turns} 2\n")

    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(_http, "client", lambda base_url="": c)
    return seen, state


def kinds(body: dict) -> list[str]:
    return [p["type"] for p in body["messages"][-1]["content"]]


def test_a_clip_read_ahead_opens_the_next_turn_unchanged(live):
    seen, _ = live
    p = video_provider()

    async def go():
        msgs = [Message("system", "sys"), Message("user", "turn one")]
        assert not await p.observe([frame(1)])  # no conversation yet: the first turn reads its own clip
        [c async for c in p.stream(msgs, images=[frame(1), frame(2)])]
        assert await p.observe([frame(2), frame(3)])
        assert not await p.observe([frame(2), frame(3)])  # nothing newer to read
        still = [frame(3), Frame(frame(4).jpeg, 1280, 720, 4.0, seq=4, changed=False)]
        [c async for c in p.stream([Message("system", "sys"), Message("user", "turn two")], images=still)]

    asyncio.run(go())
    first, read, second = seen
    assert kinds(first) == ["text", "video_url"]  # nothing read ahead: text first, clip last
    assert read["stream"] is False and read["max_tokens"] == 1 and kinds(read) == ["video_url"]
    assert read["messages"][:-1] == first["messages"] + [{"role": "assistant", "content": "click 1 2\n"}]
    # The turn extends the very request the server already read, so it reuses all of it:
    # the read clip stays a message of its own, answered "ok", and only text is new.
    assert kinds(second) == ["text"]
    assert second["messages"][:-1] == read["messages"] + [{"role": "assistant", "content": "ok"}]
    assert p.read_ahead_used == 1 and p.observed == 1 and p._pending == []


def test_a_change_after_the_read_ahead_adds_a_clip_and_reads_are_capped(live):
    seen, _ = live
    p = video_provider()

    async def go():
        [c async for c in p.stream([Message("system", "sys"), Message("user", "one")], images=[frame(1)])]
        got = [await p.observe([frame(n)]) for n in (2, 3, 4, 5)]
        assert got == [True, True, True, False]  # observe_max clips, then the turn has to come
        [c async for c in p.stream([Message("system", "sys"), Message("user", "two")], images=[frame(5), frame(6)])]

    asyncio.run(go())
    reads = [b for b in seen if not b["stream"]]
    ok = {"role": "assistant", "content": "ok"}
    assert [kinds(b) for b in reads] == [["image_url"]] * 3
    assert reads[1]["messages"][:-1] == reads[0]["messages"] + [ok]  # each read extends the last exactly
    assert reads[2]["messages"][:-1] == reads[1]["messages"] + [ok]
    assert seen[-1]["messages"][:-1] == reads[2]["messages"] + [ok]
    assert kinds(seen[-1]) == ["text", "video_url"]  # three read ahead, one clip for the change since


def test_a_failed_read_ahead_costs_nothing(live):
    seen, state = live
    state["fail_reads"] = True
    p = video_provider()

    async def go():
        [c async for c in p.stream([Message("system", "sys"), Message("user", "one")], images=[frame(1)])]
        assert not await p.observe([frame(2)])
        [c async for c in p.stream([Message("system", "sys"), Message("user", "two")], images=[frame(2)])]

    asyncio.run(go())
    assert kinds(seen[-1]) == ["text", "image_url"] and p.read_ahead_used == 0


def test_screenshot_mode_never_reads_ahead(live):
    seen, _ = live
    cfg = Config()
    p = get_provider("openai-compatible:test-model", cfg)
    run(p, [frame(1)])
    assert asyncio.run(p.observe([frame(2)])) is False and len(seen) == 1


# ------------------------------------------- the planner loop, end to end
def brain_on(provider, **cfg):
    from freefall.act.executor import Executor
    from freefall.act.quartz import DryRunBackend
    from freefall.brain import Brain, BrainConfig
    from freefall.capture.ring import FrameRing
    from freefall.clock import SessionClock
    from freefall.decide.fake import FakeDecider
    from freefall.safety.gate import SafetyGate
    from freefall.safety.killswitch import KillSwitch
    from freefall.types import DisplayGeometry

    clock, ring, backend, ks = SessionClock(), FrameRing(64), DryRunBackend(), KillSwitch()
    display = DisplayGeometry(1, 0, 0, 1280, 720, 1.0)

    def show(color):
        f = frame(0, color=color)
        return ring.push(Frame(f.jpeg, 1280, 720, clock.now(), display=display))

    show((200, 200, 200))
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(provider=provider, decider=decider, ring=ring, executor=Executor(backend, clock, ks),
                  gate=SafetyGate(decider), clock=clock, killswitch=ks,
                  config=BrainConfig(**{"max_turns": 3, **cfg}), printer=lambda msg: None)
    return brain, backend, show


def test_a_dry_run_through_the_loop_clicks_where_the_model_pointed(live):
    seen, state = live
    state["replies"] = ["click 250 500\n", 'done "ok"\n']
    brain, backend, _ = brain_on(video_provider())
    result = asyncio.run(brain.run("press the button"))
    assert result.status == "done" and result.turns == 2
    turns = [b for b in seen if b["stream"]]
    assert "image_url" in kinds(turns[0]) and "press the button" in turns[0]["messages"][-1]["content"][0]["text"]
    assert turns[1]["messages"][: len(turns[0]["messages"])] == turns[0]["messages"]  # one growing conversation
    # 0-1000 grid over a 1280x720 frame on a 1280x720 pt display
    down = next(e for e in backend.posted if e.kind == "mouse_down")
    assert (round(down.x), round(down.y)) == (320, 360)


def test_a_runaway_reply_is_cut_and_a_repeating_run_ends(live):
    from freefall.brain.loop import MAX_STEPS

    _, state = live
    state["replies"] = ["".join(f"press {'a' if i % 2 else 'b'}\n" for i in range(150))] * 40
    brain, backend, _ = brain_on(video_provider(), max_turns=40, text_turns=True, done_needs_look=True)
    brain.decider.answers["step_done"] = 0.1
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("count"))
    assert result.status == "asked" and "repeating" in result.summary, (result, brain.confirmed[-3:])
    # Three times the same, twice over with fresh eyes, then one turn to answer with what it has.
    assert result.turns <= 12 and result.commands == result.turns * MAX_STEPS


def test_a_run_going_in_circles_may_still_answer(live):
    seen, state = live
    state["replies"] = ["press a\n"] * 7 + ['done "Open till nine."\n']
    brain, _backend, _ = brain_on(video_provider(), max_turns=14, text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("find one that is open"))
    assert result.status == "done" and "nine" in result.summary, result
    assert "write done with it now" in str(seen[-1]["messages"][-1]["content"])


def test_the_loop_reads_a_screen_change_ahead_while_it_waits(live):
    seen, _ = live
    p = video_provider()
    brain, _backend, show = brain_on(p)

    async def go():
        [c async for c in p.stream([Message("system", "sys"), Message("user", "one")], images=brain.ring.latest(1))]
        watcher = asyncio.create_task(brain._observe_loop())
        await asyncio.sleep(0.15)
        assert all(b["stream"] for b in seen)  # a still screen is not re-read
        show((20, 20, 20))
        await asyncio.sleep(0.6)
        watcher.cancel()

    asyncio.run(go())
    reads = [b for b in seen if not b["stream"]]
    assert len(reads) == 1 and kinds(reads[0]) == ["image_url"] and p.observed == 1


# ------------------------------------------------ front-window capture
def test_a_window_frame_carries_the_windows_own_geometry():
    from freefall.act.mapping import Mapping
    from freefall.capture.capturer import Capturer
    from freefall.capture.ring import FrameRing
    from freefall.clock import SessionClock
    from freefall.types import DisplayGeometry

    display = DisplayGeometry(1, 0.0, 0.0, 1920.0, 1080.0, 1.0)
    asked = []

    class Backend:
        name = "fake"

        def grab(self, d, max_edge):
            asked.append(max_edge)
            w = min(max_edge, 1920)
            return Image.new("RGB", (w, w * 1080 // 1920), (9, 9, 9))

    view = lambda d: ("Notes", (1460.0, 585.0, 420.0, 372.0))
    f = Capturer(Backend(), display, SessionClock(), FrameRing(), max_edge=1280, view=view).capture_once()
    assert asked == [1920]  # the display at its own size, not fitted to 1280 first
    assert (f.width, f.height) == (420, 372) and f.meta["focus"] == "Notes"
    # A point in the frame lands inside the window on screen.
    assert Mapping.for_frame(f).to_global(365, 100) == (1825.5, 685.5)
    # No window to follow: the whole display, as before.
    g = Capturer(Backend(), display, SessionClock(), FrameRing(), max_edge=1280, view=lambda d: None).capture_once()
    assert (g.width, g.height) == (1280, 720) and g.display == display and "focus" not in g.meta


def test_a_window_is_clipped_to_its_display_and_slivers_are_ignored():
    from freefall.capture.focus import clamp
    from freefall.types import DisplayGeometry

    d = DisplayGeometry(1, 0.0, 0.0, 1920.0, 1080.0, 1.0)
    assert clamp((1800.0, 900.0, 400.0, 400.0), d) is None  # 120 x 180 left on screen: too narrow
    assert clamp((1500.0, 800.0, 600.0, 400.0), d) == (1500.0, 800.0, 420.0, 280.0)
    assert clamp((-2000.0, 0.0, 500.0, 500.0), d) is None  # on another display


def test_the_view_follows_a_window_to_another_display():
    from freefall.capture.capturer import Capturer
    from freefall.capture.focus import on_display
    from freefall.capture.ring import FrameRing
    from freefall.clock import SessionClock
    from freefall.types import DisplayGeometry

    main = DisplayGeometry(1, 0.0, 0.0, 1920.0, 1080.0, 1.0)
    side = DisplayGeometry(3, -1080.0, -424.0, 1080.0, 1920.0, 1.0)
    rect, d = on_display((510.0, 494.0, 230.0, 408.0), [side, main])
    assert d is main and rect == (510.0, 494.0, 230.0, 408.0)
    assert on_display((5000.0, 0.0, 300.0, 300.0), [side, main]) is None
    grabbed = []

    class Backend:
        name = "fake"

        def grab(self, disp, max_edge):
            grabbed.append(disp.display_id)
            return Image.new("RGB", (int(disp.width_pt), int(disp.height_pt)), (9, 9, 9))

    view = lambda _d: ("Calculator", rect, main)
    f = Capturer(Backend(), side, SessionClock(), FrameRing(), view=view).capture_once()  # started on the side display
    assert grabbed == [1] and (f.width, f.height) == (230, 408) and f.display.x == 510.0


def test_only_video_input_follows_the_front_window():
    from freefall.cli import _capture_view

    cfg = Config()
    assert _capture_view(cfg) is None
    cfg.screen_input = "video"
    assert _capture_view(cfg) is not None
    cfg.video_focus = "screen"
    assert _capture_view(cfg) is None


# ------------------------------------------------- acting in batches, live
def test_small_changes_count_but_a_blinking_caret_does_not():
    from PIL import ImageDraw

    from freefall.capture.gate import ChangeGate

    base = Image.new("RGB", (420, 372), (255, 255, 255))
    gate = ChangeGate()
    assert gate.check(base, 0.0)[:2] == (True, True)
    caret = base.copy()
    ImageDraw.Draw(caret).rectangle([30, 95, 31, 111], fill=(0, 0, 0))  # 2 x 17 px
    assert gate.check(caret, 0.1)[:2] == (False, False)
    typed = base.copy()
    ImageDraw.Draw(typed).rectangle([30, 97, 52, 108], fill=(0, 0, 0))  # a short word
    keep, changed, score = gate.check(typed, 0.2)
    assert (keep, changed) == (True, True) and score < gate.threshold  # the thumbnail alone would miss it
    assert ChangeGate(fine_pixels=0).check(base, 0.0)[1] and not ChangeGate(fine_pixels=0).last_gray


def test_done_in_the_same_reply_as_an_action_waits_for_one_more_look(live):
    seen, state = live
    state["replies"] = ['click 250 500\ndone "clicked"\n', 'done "clicked, and the view shows it"\n']
    brain, backend, _ = brain_on(video_provider(), dry_run=False, done_needs_look=True, app_response_timeout_s=0.05, early_done_threshold=None)
    result = asyncio.run(brain.run("press the button"))
    assert result.turns == 2 and result.summary == "clicked, and the view shows it"
    turns = [b for b in seen if b["stream"]]
    assert "before seeing its result" in turns[1]["messages"][-1]["content"][0]["text"]
    assert sum(e.kind == "mouse_down" for e in backend.posted) == 1  # the click is not repeated


def test_done_on_its_own_is_taken_at_once(live):
    seen, state = live
    state["replies"] = ['done "nothing to do"\n']
    brain, _, _ = brain_on(video_provider(), dry_run=False, done_needs_look=True)
    result = asyncio.run(brain.run("check"))
    assert result.turns == 1 and len([b for b in seen if b["stream"]]) == 1


def test_settle_waits_for_the_screen_to_go_quiet(live):
    brain, _, show = brain_on(video_provider(), dry_run=False, settle_quiet_s=0.15, app_response_timeout_s=0.5)

    async def go():
        brain._last_dispatch_t = brain.clock.now()
        await asyncio.sleep(0.01)
        show((10, 10, 10))  # the reaction to the first action
        t0 = brain.clock.now()

        async def more():
            await asyncio.sleep(0.08)
            show((90, 90, 90))  # the reaction to the second

        later = asyncio.create_task(more())
        await brain._settle()
        await later
        return brain.clock.now() - t0

    waited = asyncio.run(go())
    assert 0.2 <= waited < 0.6  # past the second change plus the quiet time, well short of the 1 s bound


def test_a_shortcut_written_again_and_again_is_stopped_after_a_few(live):
    _, state = live
    state["replies"] = ["press cmd+down\n" * 30, 'done "ok"\n', 'done "ok"\n']
    brain, _backend, _ = brain_on(video_provider(), max_turns=3, text_turns=True)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("open it"))
    assert result.commands <= 4 + 2, result


def test_a_request_after_the_screen_was_read_ahead_is_only_the_words(live):
    """The path a call takes: the screen is read between requests, then just the words go out."""
    from freefall.elements import ElementTable

    seen, state = live
    state["replies"] = ['done "ok"\n']
    brain, _backend, _ = brain_on(video_provider(), max_turns=2, text_turns=True)

    class Table:
        received = 1

        async def wait_for(self, seq, width, height, **_):
            return ElementTable("t", seq, width, height, {1: {"role": "AXButton", "title": "Go", "x": 1, "y": 1, "w": 9, "h": 9}}, late=True)

        def for_frame(self, width, height):
            return None

    brain.elements = Table()

    async def go():
        await brain.provider.warm("sys")
        watch = asyncio.create_task(brain.attend())
        for _ in range(100):
            await asyncio.sleep(0.02)
            if any(not b["stream"] and "On screen now" in str(b["messages"][-1]["content"]) for b in seen):
                break
        await asyncio.sleep(0.1)
        watch.cancel()
        await asyncio.gather(watch, return_exceptions=True)
        brain.begin()
        return await brain.run("press go")

    result = asyncio.run(go())
    assert result.status == "done", result
    said = [p["text"] for p in [b for b in seen if b["stream"]][0]["messages"][-1]["content"] if p["type"] == "text"]
    assert said[-1].startswith("The user says: press go") and "Now: " in said[-1]


def test_an_answer_held_once_and_given_again_stands(live):
    _seen, state = live
    state["replies"] = ['press a\ndone "Tomorrow is Thursday."\n', 'press b\ndone "Tomorrow is Thursday."\n', 'press c\ndone "Tomorrow is Thursday."\n', 'press d\ndone "Tomorrow is Thursday."\n']
    brain, _backend, _ = brain_on(video_provider(), max_turns=8, text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("what day is it tomorrow"))
    assert result.status == "done" and result.turns == 4 and "Thursday" in result.summary, result


def test_a_claim_repeated_with_another_action_is_not_taken_on_trust(live):
    _seen, state = live
    state["replies"] = ['press a\ndone "Playing Legends."\n', 'press a\ndone "Playing Legends."\n', 'done "Playing Contact."\n']
    brain, _backend, _ = brain_on(video_provider(), max_turns=8, text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("play Legends"))
    assert result.turns == 3 and "Contact" in result.summary, result


def test_a_long_job_is_looked_over_once_before_it_ends(live):
    seen, state = live
    state["replies"] = ['plan "a; b; c"\npress a\n', 'tick 1\ntick 2\ntick 3\ndone "All written."\n', 'done "All written, but the cafe is from memory."\n']
    brain, _backend, _ = brain_on(video_provider(), max_turns=8, text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("plan a day"))
    assert result.status == "done" and result.turns == 3 and "from memory" in result.summary, result


def test_nothing_is_noted_or_written_up_before_what_it_rests_on_was_read(live):
    seen, state = live
    state["replies"] = ['find "champion"\nnote "2024: Verstappen"\ntype "a guide"\n', 'note "2026: read on the page"\ndone "Read."\n']
    brain, _backend, _ = brain_on(video_provider(), max_turns=4, text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("who won"))
    notes = brain._notes()
    assert result.status == "done" and "2026: read on the page" in notes and "2024: Verstappen" not in notes, (result, notes)


def test_going_in_circles_starts_the_conversation_over_with_what_is_known(live):
    seen, state = live
    state["replies"] = ['plan "find the champion"\nnote "site: wiki"\npress a\n'] + ['find "champion"\nscroll down\n'] * 3 + ['tick 1\ndone "Found it."\n']
    brain, _backend, _ = brain_on(video_provider(), max_turns=9, text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("who won"))
    assert result.status == "done" and brain._ruts == 1, result
    last = seen[-1]["messages"]
    assert len(last) <= 3 and "led nowhere" in str(last) and "site: wiki" in str(last) and "find the champion" in str(last)


def test_a_reply_ends_where_the_model_starts_writing_the_users_next_message(live):
    seen, state = live
    state["replies"] = ["press a\npress b<|im_end|>\n<|im_start|>user\npress c\nok\n", 'done "Pressed."\n']
    brain, backend, _ = brain_on(video_provider(), max_turns=4, text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("press a and b"))
    assert result.status == "done" and result.turns == 2, result
    ran = " ".join(brain.confirmed)
    assert "press a" in ran and "press b" in ran and "press c" not in ran, ran


def test_no_click_at_a_place_in_a_window_that_was_only_just_opened(live):
    seen, state = live
    state["replies"] = ['open "~/Downloads"\nclick 500 500\npress a\n', 'done "There."\n']
    brain, backend, _ = brain_on(video_provider(), max_turns=4, text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False)
    brain.cfg.dry_run = False
    asyncio.run(brain.run("open downloads"))
    ran = " ".join(brain.confirmed)
    assert "open" in ran and "click" not in ran, ran
    assert "Look at the new one first" in str(seen[-1]["messages"][-1]["content"])


def test_nothing_is_said_aloud_about_a_window_not_seen_yet(live):
    seen, state = live
    state["replies"] = ['say "One moment."\nopen "Weather"\nfind "Friday"\nsay "Friday is 15 degrees and sunny."\n', 'done "Friday is 10 degrees."\n']
    brain, _backend, _ = brain_on(video_provider(), max_turns=4, text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False)
    brain.cfg.dry_run = False
    asyncio.run(brain.run("weather on friday"))
    assert "One moment." in brain.said and not any("sunny" in x for x in brain.said), brain.said
    assert "Not said aloud" in str(seen[-1]["messages"][-1]["content"])


def test_a_town_typed_into_maps_is_searched_in_that_town(live):
    _seen, state = live
    state["replies"] = ['open "Maps"\ntype "hotel in York"\npress return\n', 'done "Found."\n']
    brain, _backend, _ = brain_on(video_provider(), max_turns=4, text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False)
    brain.cfg.dry_run = False
    asyncio.run(brain.run("find a hotel in York"))
    ran = " ".join(brain.confirmed)
    assert 'open "map: hotel in York"' in ran and "type " not in ran, ran


def test_the_same_words_said_twice_are_the_answer(live):
    _seen, state = live
    state["replies"] = ['press a\nsay "The newest file is b.txt"\n'] * 6
    brain, _backend, _ = brain_on(video_provider(), max_turns=6, text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("which file is newest"))
    assert result.status == "done" and "b.txt" in result.summary and result.turns <= 5, result
    assert brain.said.count("The newest file is b.txt") == 1


def test_a_bare_done_before_anything_was_done_is_not_taken(live):
    _seen, state = live
    state["replies"] = ["done\n", "press a\n", 'done "Found it."\n']
    brain, _backend, _ = brain_on(video_provider(), max_turns=5, text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("find a hotel"))
    assert result.status == "done" and result.summary == "Found it.", result


def test_a_change_between_two_samples_is_not_missed(live):
    """The sampled frames say "unchanged", but the newest one shows something else."""
    seen, _ = live
    p = video_provider()

    async def go():
        [c async for c in p.stream([Message("system", "sys"), Message("user", "one")], images=[frame(1)])]
        assert await p.observe([frame(2)])
        other = Frame(frame(9, color=(20, 20, 20)).jpeg, 1280, 720, 9.0, seq=9, changed=False)
        [c async for c in p.stream([Message("system", "sys"), Message("user", "two")], images=[other])]

    asyncio.run(go())
    assert kinds(seen[-1]) == ["text", "image_url"]  # the change is sent; the read-ahead stays before it


def test_done_is_checked_once_against_what_the_last_action_led_to(monkeypatch):
    from types import SimpleNamespace as N

    from freefall.brain import loop

    monkeypatch.setattr(loop, "OUTCOME_S", 0.0)
    Loop = next(k for k in vars(loop).values() if isinstance(k, type) and "_moved_on" in vars(k))
    table = lambda text: N(state_text=lambda limit: text)  # noqa: E731

    def check(after):
        async def wait_for(*_a):
            return table(after)

        me = N(_last_dispatch_t=1.0, _done_checked=None, elements=N(wait_for=wait_for), table=table("text \"Redbone\"\nslider 10"), _spoke=False,
               killswitch=N(stopped=False), clock=N(now=lambda: 5.0), ring=N(newest=lambda: frame(3)))
        return [asyncio.run(Loop._moved_on(me, frame(2))) for _ in range(2)]

    assert check("text \"Relax\"\nslider 11") == [True, False]  # one more look, not one after the other
    assert check("text \"Redbone\"\nslider 12") == [False, False]


def test_in_a_conversation_nothing_on_the_mac_moves(live):
    """Words that turn out to be an order are asked about once; until then no step runs."""
    _seen, state = live
    state["replies"] = ["press a\n", 'done "Nice, enjoy it."\n']
    brain, backend, _ = brain_on(video_provider(), max_turns=4, text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False)
    brain.cfg.dry_run = False
    brain.begin()
    brain.order = False
    result = asyncio.run(brain.run("I might have a coffee"))
    assert result.status == "done" and "enjoy" in result.summary, result
    assert not any(x.startswith("press") and x.endswith("(ok)") for x in brain.confirmed), brain.confirmed


def test_a_thought_over_two_lines_holds_back_nothing(live):
    _seen, state = live
    state["replies"] = ['think "the answer is\nThursday"\ndone "Tomorrow is Thursday."\n']
    brain, _backend, _ = brain_on(video_provider(), max_turns=4, text_turns=True, early_done_threshold=None, verify_done=False)
    result = asyncio.run(brain.run("what day is it tomorrow"))
    assert result.status == "done" and result.turns == 1 and "Thursday" in result.summary, result


def test_open_plan_steps_are_the_look_over_the_job_not_one_more_turn(live):
    _seen, state = live
    state["replies"] = ['plan "a; b; c"\npress a\n', 'done "All written."\n', 'done "All written."\n', 'done "All written."\n']
    brain, _backend, _ = brain_on(video_provider(), max_turns=8, text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("write it all"))
    assert result.status == "done" and result.turns == 3 and result.summary == "All written.", result
