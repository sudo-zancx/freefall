"""A busy model answers in tens of seconds. Its answers are waited for, never taken as silence."""
import asyncio

from test_companion import ORDER, mate, speak  # noqa: F401
from test_video_session import live  # noqa: F401


def slow(st, needs: float):
    """A model that answers only a question given at least `needs` seconds (the waiting itself is skipped)."""
    real = st.make

    def make():
        m = real()
        inner = m.talk.ask

        async def ask(messages, timeout=4.0, max_tokens=8, effort=""):
            if timeout < needs:
                raise TimeoutError
            return await inner(messages, timeout, max_tokens, effort)

        m.talk.ask = ask
        return m

    st.make = make


def test_an_order_is_carried_out_when_the_model_takes_half_a_minute(mate):
    async def go():
        mate.judge["Open Safari and go to the BBC."] = ORDER
        slow(mate, 30.0)
        m = mate.make()
        speak(m, "Open Safari and go to the BBC.")
        await asyncio.sleep(0.4)
        assert mate.ran and mate.ran[0][0].startswith("Open Safari and go to the BBC."), (mate.ran, mate.shown)

    asyncio.run(go())


def test_no_answer_at_all_is_said_and_the_words_are_kept(mate):
    async def go():
        mate.judge["Open Safari and go to the BBC."] = ORDER
        slow(mate, 1e9)  # nothing ever comes back
        m = mate.make()
        speak(m, "Open Safari and go to the BBC.")
        await asyncio.sleep(0.4)
        assert not mate.ran and any("did not answer" in x for x in mate.shown), mate.shown
        assert "Open Safari and go to the BBC." in m.talk.words  # read with whatever they say next

    asyncio.run(go())


def test_the_safety_look_and_the_connection_wait_for_a_busy_model():
    from freefall import session
    from freefall.providers import _http

    assert session.PATIENCE_S >= 60 and _http.DEFAULT_TIMEOUT.read >= 180


def test_turns_and_long_questions_carry_the_turn_body_short_ones_go_as_they_are(live):  # noqa: F811
    import asyncio as aio

    from test_video_session import brain_on, video_provider

    seen, state = live
    state["replies"] = ['done "ok"\n']
    p = video_provider()
    p.turn_body = {"x_router_passthrough": True}
    brain, _, _ = brain_on(p)
    aio.run(brain.run("say ok"))
    aio.run(p.ask([{"role": "user", "content": "order?"}], 5.0, 24))
    aio.run(p.ask([{"role": "user", "content": "write an answer"}], 5.0, 400))
    streamed = [b for b in seen if b["stream"]]
    asked = [b for b in seen if not b["stream"] and b["max_tokens"] in (24, 400)]
    assert streamed and all(b.get("x_router_passthrough") for b in streamed)
    assert [b.get("x_router_passthrough") for b in asked] == [None, True]


def test_an_event_tap_slow_to_start_on_a_busy_mac_is_waited_for(monkeypatch):
    import time

    from freefall.act import interrupt
    from freefall.safety.killswitch import KillSwitch

    mon = interrupt.UserInputMonitor(KillSwitch(), on_user_input=lambda _k: None, on_kill=lambda: None)
    monkeypatch.setattr(mon, "_run", lambda: (time.sleep(2.5), mon._ready.set()))
    assert mon.start().error is None


def test_qwen_points_on_the_grid_and_grid_prompts_carry_no_pixel_size():
    from freefall.brain.prompt import build_context
    from freefall.commands import NORM1000, PIXELS, model_space
    from freefall.types import DisplayGeometry, Frame

    assert model_space("qwen4-hq") == model_space("Qwen4-35B-A3B") == model_space("gemini-2.5") == NORM1000
    assert model_space("gpt-5") == PIXELS
    f = Frame(b"", 1512, 982, 1.0, seq=1, display=DisplayGeometry(1, 0, 0, 1512, 982, 2.0))
    ctx = dict(task="click OK", frame=f, turn=1, max_turns=5, held="", confirmed=[], feedback=[])
    grid = build_context(**ctx, space="norm1000")
    assert "1512" not in grid and "982" not in grid and "0-1000 grid" in grid
    assert "1512x982 px" in build_context(**ctx, space="pixels")


def test_older_qwen_still_answers_in_pixels():
    from freefall.commands import NORM1000, PIXELS, model_space

    assert [model_space(m) for m in ("qwen2.5vl", "Qwen2-VL-7B", "qwen3-vl-8b", "qwen4-fast")] == [PIXELS, PIXELS, NORM1000, NORM1000]


def test_read_ahead_can_be_switched_off_for_a_one_request_server(tmp_path):
    from freefall.config import Config, load_config

    p = tmp_path / "c.toml"
    p.write_text("read_ahead = false\n")
    assert load_config(p).read_ahead is False and Config().read_ahead is True
