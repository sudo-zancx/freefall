"""A model that never begins to answer must not leave the task on "Thinking"."""
import asyncio
import time

import pytest

from freefall.brain.loop import Brain, BrainConfig
from freefall.providers.base import ProviderError


class _Timing:
    headers_at = None


class _Prov:
    name = "stub"
    base_url = "http://127.0.0.1:1/v1"
    timing = _Timing()


class _Overlay:
    def __init__(self):
        self.labels = []

    def label(self, text, detail=None):
        self.labels.append((text, detail))


def _brain(limit):
    b = Brain.__new__(Brain)
    b.cfg = BrainConfig(first_token_s=limit)
    b.provider, b.overlay, b.order = _Prov(), _Overlay(), None
    b.printed = []
    b.print = b.printed.append
    return b


async def _never():
    await asyncio.sleep(3600)
    yield "never"


async def _slow(first_after):
    await asyncio.sleep(first_after)
    yield "open Calculator\n"
    yield "done\n"


def test_no_first_word_stops_with_a_reason():
    b = _brain(3.2)

    async def go():
        return [c async for c in b._in_time(_never())]

    t = time.monotonic()
    with pytest.raises(ProviderError, match="did not begin to answer in 3 s"):
        asyncio.run(go())
    assert time.monotonic() - t < 5
    assert any(d and "waiting for the model" in d for _, d in b.overlay.labels)  # the wait was shown


def test_a_slow_first_word_still_comes_through_whole():
    b = _brain(10)

    async def go():
        return [c async for c in b._in_time(_slow(1.2))]

    assert asyncio.run(go()) == ["open Calculator\n", "done\n"]


def test_closing_early_closes_the_model_stream():
    b = _brain(10)
    closed = []

    async def stream():
        try:
            yield "a"
            yield "b"
        finally:
            closed.append(True)

    async def go():
        s = b._in_time(stream())
        async for c in s:
            break
        await s.aclose()

    asyncio.run(go())
    assert closed == [True]
