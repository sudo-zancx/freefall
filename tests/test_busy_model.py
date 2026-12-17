"""A busy model answers in tens of seconds. Its answers are waited for, never taken as silence."""
import asyncio

from test_companion import ORDER, mate, speak  # noqa: F401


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
