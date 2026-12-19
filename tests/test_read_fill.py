"""{read "Label"} in a done: filled from the page when the line runs, so a lookup ends in the reply that opens the page."""
import asyncio

from test_video_session import brain_on, live, video_provider  # noqa: F401

import freefall.brain.loop as loop
from freefall.commands import parse_line
from freefall.elements import ElementTable

TURING = "\n".join([
    "## Alan Turing", "From Wikipedia, the free encyclopedia",
    "Born", "Alan Mathison Turing 23 June 1912 Maida Vale, London, England",
    "Died", "7 June 1954[b] (aged 41) Wilmslow, Cheshire, England",
    "Alan Mathison Turing was an English mathematician, computer scientist, logician and cryptanalyst.",
])


class Browser:
    """A browser window: a new tab at first, the page once a step has been taken."""

    def __init__(self, title, page):
        self.title, self.page, self.reads = title, page, 0

    async def wait_for(self, seq, width, height, timeout=0.3):
        self.reads += 1
        loaded = self.reads > 1  # the turn's own read sees the tab before the page came up
        t = ElementTable("t", seq, width, height, {1: {"role": "AXTextField", "title": "Address", "value": "en.wikipedia.org/wiki/Alan_Turing" if loaded else ""}},
                         page=self.page if loaded else "")
        t.title = self.title if loaded else "New Tab"
        return t


def lookup(live, replies, page=TURING):
    _, state = live
    state["replies"] = replies
    brain, _, _ = brain_on(video_provider(), text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    brain.order = True  # an order: a done after work would otherwise get fresh eyes
    brain.elements = Browser("Alan Turing - Wikipedia", page)
    return brain


ONE = 'open "en.wikipedia.org/wiki/Alan_Turing"\nexpect "Alan Turing"\ndone "Alan Turing died on {read "Died"}."\n'


def test_the_placeholder_is_kept_through_parsing():
    cmd = parse_line('done "Alan Turing died on {read "Died"}."')
    assert cmd.verb == "done" and cmd.args["text"] == 'Alan Turing died on {read "Died"}.' and cmd.args["reads"] == ["Died"]
    assert parse_line('say "Born {read \'Born\'}"').args["reads"] == ["Born"]
    assert parse_line('done "died {read Died}"').reason  # the label goes in quotes
    assert "reads" not in parse_line('done "plain"').args


def test_a_value_is_read_after_its_label():
    lines = loop.read_lines(ElementTable("t", 1, 10, 10, {2: {"role": "AXTextField", "title": "Total", "value": "5,888"}}, page=TURING))
    assert loop.read_value(lines, "Died") == "7 June 1954 (aged 41) Wilmslow, Cheshire, England"
    assert loop.read_value(lines, "born").startswith("Alan Mathison Turing 23 June 1912")
    assert loop.read_value(lines, "Total") == "5,888"
    assert loop.read_value(lines, "Spouse") == ""
    assert loop.read_value(["Known for Cryptanalysis of the Enigma. Turing machine and more."], "Known for") == "Cryptanalysis of the Enigma."
    assert len(loop.read_value(["Note " + "word " * 60], "Note")) <= loop.READ_CHARS + 1


def test_a_lookup_ends_in_one_turn_with_the_value_from_the_page(live):
    seen, _ = live
    brain = lookup(live, [ONE, 'done "again"\n'])
    result = asyncio.run(brain.run("when did Alan Turing die?"))
    assert result.status == "done" and result.turns == 1, (result, brain.confirmed, brain.feedback)
    assert result.summary == "Alan Turing died on 7 June 1954 (aged 41) Wilmslow, Cheshire, England."
    assert not [b for b in seen if not b["stream"] and "about to say" in str(b["messages"])]  # no fresh-eyes call either


def test_a_label_the_page_does_not_have_runs_another_turn(live, monkeypatch):
    monkeypatch.setattr(loop, "READ_S", 0.3)
    brain = lookup(live, ['open "en.wikipedia.org/wiki/Alan_Turing"\nexpect "Alan Turing"\ndone "He died on {read "Date of death"}."\n',
                          'done "Alan Turing died on 7 June 1954."\n'])
    result = asyncio.run(brain.run("when did Alan Turing die?"))
    assert result.turns == 2 and result.summary == "Alan Turing died on 7 June 1954.", (result, brain.confirmed)
    told = "\n".join(t["content"] if isinstance(t["content"], str) else str(t["content"]) for t in brain.provider._turns if t.get("role") == "user")
    assert '{read "Date of death"} found nothing on this page' in told and "Died" in told  # with what the page does show


def test_an_unfilled_placeholder_never_reaches_the_user(live, monkeypatch):
    monkeypatch.setattr(loop, "READ_S", 0.3)
    brain = lookup(live, ['open "en.wikipedia.org/wiki/Alan_Turing"\nexpect "Alan Turing"\nsay "He was born {read "Birthplace"}"\ndone "{read "Resting place"}"\n'] * 3)
    told = []

    class Overlay:
        def __getattr__(self, name):
            return lambda *a, **k: told.append(" ".join(map(str, a)))

    brain.overlay = Overlay()
    result = asyncio.run(brain.run("where was Alan Turing born?"))
    assert "{read" not in (result.summary or "") and not any("{read" in x for x in [*told, *brain.said, *brain._answers]), (result, told)
