"""expect "text": the steps after it wait for the window to show it, and a done after it stands without another turn."""
import asyncio

import pytest
from test_video_session import brain_on, live, video_provider  # noqa: F401

import freefall.brain.loop as loop
from freefall.commands import parse_line
from freefall.elements import ElementTable


def test_text_compares_without_case_quotes_or_thousands_separators():
    assert loop.shown_form("5888") in loop.shown_form("Display = 5,888")
    assert loop.shown_form("Alan Turing") in loop.shown_form("ALAN  TURING – Wikipedia")
    assert loop.shown_form("Don't Save") in loop.shown_form("Don’t Save")
    assert loop.shown_form("12,5") not in loop.shown_form("1250")  # a decimal comma is no separator


def test_expect_is_a_line_of_its_own():
    cmd = parse_line('expect "Alan Turing - Wikipedia"')
    assert cmd.verb == "expect" and cmd.args["text"] == "Alan Turing - Wikipedia"
    assert parse_line('expect ""').reason


class Window:
    """The front window as its accessibility tree reads: one text, changed by what is typed."""

    def __init__(self, text=""):
        self.text, self.reads = text, 0

    async def wait_for(self, seq, width, height, timeout=0.3):
        self.reads += 1
        return ElementTable("t", seq, width, height, {1: {"role": "AXStaticText", "value": self.text}})


def calculator(live, replies, shows="5,888", **cfg):
    _, state = live
    state["replies"] = replies
    brain, backend, show = brain_on(video_provider(), text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False,
                                    app_response_timeout_s=0.05, **cfg)
    brain.cfg.dry_run = False
    window = Window("0")
    brain.elements = window
    real = backend.post

    def post(e):
        real(e)
        if e.kind == "key_up":  # return: the sum comes up a moment later
            async def later():
                await asyncio.sleep(0.2)
                window.text = shows
                show((10, 10, 10))
            asyncio.get_running_loop().create_task(later())

    backend.post = post
    return brain, backend, window


def test_a_done_after_a_seen_expect_ends_the_task_in_one_turn(live):
    brain, _, _ = calculator(live, ['type "128*46"\npress return\nexpect "5888"\ndone "128 times 46 is 5,888."\n', 'done "again"\n'])
    result = asyncio.run(brain.run("work out 128 times 46"))
    assert result.status == "done" and result.turns == 1, (result, brain.confirmed, brain.feedback)
    assert result.summary == "128 times 46 is 5,888." and 'saw "5888"' in brain.confirmed


def test_steps_after_an_expect_wait_for_it(live):
    brain, backend, window = calculator(live, ['type "128*46"\npress return\nexpect "5888"\npress cmd+c\ndone "copied"\n', 'done "again"\n'])
    asyncio.run(brain.run("work out 128 times 46 and copy it"))
    copied = next(i for i, e in enumerate(backend.posted) if e.kind == "key_down" and "c" in e.describe())
    returned = next(i for i, e in enumerate(backend.posted) if e.kind == "key_down" and "return" in e.describe())
    assert copied > returned and window.reads >= 2  # it looked until 5,888 was there, then went on


def test_an_expect_that_never_shows_stops_the_reply_and_says_what_is_there(live, monkeypatch):
    monkeypatch.setattr(loop, "EXPECT_S", 0.6)
    monkeypatch.setattr(loop, "EXPECT_STILL_S", 0.4)
    brain, backend, _ = calculator(live, ['type "128*46"\npress return\nexpect "5888"\npress cmd+c\ndone "copied"\n', 'done "it shows 5,880"\n'], shows="5,880")
    result = asyncio.run(brain.run("work out 128 times 46 and copy it"))
    assert result.turns == 2 and result.summary == "it shows 5,880", (result, brain.confirmed)
    assert 'expect "5888" (not seen)' in brain.confirmed and any("press cmd+c" in x and "skipped" in x for x in brain.confirmed)
    assert not any(e.kind == "key_down" and "c" in e.describe() and "cmd" in e.describe() for e in backend.posted)


def test_an_expect_with_nothing_done_before_it_only_checks(live):
    brain, _, window = calculator(live, ['expect "Calculator"\ndone "it is open"\n', 'done "again"\n'])
    window.text = "Calculator"
    result = asyncio.run(brain.run("is calculator open?"))
    assert result.turns == 1 and window.reads == 2  # the turn's own read and one look: no waiting


def test_a_done_on_a_seen_expect_needs_no_second_look(live):
    seen, _ = live
    brain, _, _ = calculator(live, ['type "128*46"\npress return\nexpect "5888"\ndone "5,888"\n'])
    brain.order = True  # an order: a done after work would otherwise get fresh eyes
    asyncio.run(brain.run("work out 128 times 46"))
    assert not [b for b in seen if not b["stream"] and "about to say" in str(b["messages"])]


def test_a_lookup_after_the_expect_has_to_be_read_before_done(live):
    brain, _, _ = calculator(live, ['type "128*46"\npress return\nexpect "5888"\nfind "total"\ndone "5,888 in all"\n', 'done "5,888"\n'])
    result = asyncio.run(brain.run("work out 128 times 46"))
    assert result.turns == 2 and result.summary == "5,888"


class Page(Window):
    def __init__(self, title, page):
        super().__init__()
        self.title, self.page = title, page

    async def wait_for(self, seq, width, height, timeout=0.3):
        t = ElementTable("t", seq, width, height, {1: {"role": "AXLink", "title": "Edit"}}, page=self.page)
        t.title = self.title
        return t


def test_a_page_still_loading_pictures_is_the_page_a_done_was_written_from(live):
    brain, _, _ = calculator(live, [])
    brain.table = asyncio.run(Page("Ada Lovelace - Wikipedia", "Born 10 December 1815 in London").wait_for(1, 1280, 720))
    brain.elements = Page("Ada Lovelace - Wikipedia", "Born 10 December 1815 in London, with a picture now")
    assert asyncio.run(brain._same_page("She was born in 1815."))
    assert not asyncio.run(brain._same_page("She was born in 1816."))  # a number it does not say
    brain.elements = Page("Charles Babbage - Wikipedia", "Born 1791 ... 1815")
    assert not asyncio.run(brain._same_page("She was born in 1815."))  # another page
    brain.table.page = ""  # an app, not a page: a late change may be a step taking effect
    brain.elements = Page("Ada Lovelace - Wikipedia", "Born 1815")
    assert not asyncio.run(brain._same_page("She was born in 1815."))


def test_a_reply_the_server_cuts_off_runs_only_its_whole_lines_and_is_not_remembered(live, monkeypatch):
    import json

    import httpx
    import test_video_session as tv

    def cut(text, cached=0):  # the connection closes: no finish reason, no usage
        body = f"data: {json.dumps({'choices': [{'delta': {'content': text}}]})}\n\n"
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})

    real = tv.sse
    calls = []
    monkeypatch.setattr(tv, "sse", lambda text, cached=0: (calls.append(text), cut(text) if len(calls) == 1 else real(text))[1])
    brain, backend, _ = calculator(live, ['type "128*46"\ndone', 'press return\nexpect "5888"\ndone "5,888"\n'])
    result = asyncio.run(brain.run("work out 128 times 46"))
    assert result.turns == 2 and result.summary == "5,888", (result, brain.confirmed)
    said = [t["content"] for t in brain.provider._turns if t.get("role") == "assistant"]
    assert not any(x.rstrip().endswith("done") for x in said), said  # the half reply is not in the conversation
    assert 'done "128*46"' not in brain.confirmed and not any(x.startswith("done") for x in brain.confirmed[:2])


def test_a_reply_broken_off_for_the_user_keeps_only_what_ran(live):
    brain, _, _ = calculator(live, ['type "128*46"\npress return\nexpect "5888"\ndone "5,888"\n', 'done "5,888"\n'])
    real = brain.provider.stream

    async def stream(messages, **kw):  # line by line, and the user takes the keyboard after the first
        text = "".join([c async for c in real(messages, **kw)])
        for i, line in enumerate(text.splitlines(keepends=True)):
            if i == 1 and not brain.provider._turns[2:]:
                await asyncio.sleep(0.1)
                brain.interrupted.set()
            yield line
            await asyncio.sleep(0.05)

    brain.provider.stream = stream
    brain.user_idle = lambda: 9.0
    asyncio.run(brain.run("work out 128 times 46"))
    first = next(t["content"] for t in brain.provider._turns if t.get("role") == "assistant")
    assert first == 'type "128*46"', first


def test_a_done_without_words_after_work_is_asked_for_words(live):
    brain, _, _ = calculator(live, ['type "128*46"\npress return\nexpect "5888"\ndone\n', 'done "5,888"\n'])
    brain.order = True
    result = asyncio.run(brain.run("work out 128 times 46"))
    assert result.summary == "5,888" and result.turns == 2, result
