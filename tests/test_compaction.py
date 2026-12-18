"""Auto-compaction keeps the running conversation's screens bounded; a slow look switches to stills."""
from freefall.providers.openai_compatible import KEEP_SCREENS, OpenAICompatibleProvider


def provider() -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(model="m", api_key="x", base_url="http://127.0.0.1:1/v1", screen_input="video")


def screen_turn(i: int) -> list[dict]:
    return [{"role": "user", "content": [{"type": "text", "text": f"turn {i}"}, {"type": "video_url", "video_url": {"url": "data:x"}}]},
            {"role": "assistant", "content": f"click {i}"}]


def test_only_the_newest_screens_stay_and_the_words_do_too():
    p = provider()
    for i in range(10):
        p._turns += screen_turn(i)
    gone = p.compact()
    assert gone == 10 - KEEP_SCREENS and p.screens_held() == KEEP_SCREENS
    texts = [part["text"] for m in p._turns if isinstance(m["content"], list) for part in m["content"] if part["type"] == "text"]
    assert "turn 0" in texts and "(an earlier screen, no longer shown)" in texts  # what was said stays
    last = p._turns[-2]["content"]
    assert any(part["type"] == "video_url" for part in last)  # the newest screen is kept


def test_a_still_replaces_the_clip_once_looks_are_slow():
    from freefall.types import Frame

    p = provider()
    import io

    from PIL import Image

    buf = io.BytesIO(); Image.new("RGB", (64, 40), "white").save(buf, "JPEG")
    frames = [Frame(jpeg=buf.getvalue(), width=64, height=40, t=i * 0.1, seq=i + 1) for i in range(4)]
    p.still_only = True
    assert p._screen_part(frames)["type"] == "image_url"
