"""Listening, talking and working, offline: the model's judgments are given."""
import asyncio
from types import SimpleNamespace

import pytest

from freefall import companion
from freefall.brain import talk
from freefall.overlay import Said

CHAT_ = "complete=yes me=yes order=no screen=no"
ORDER = "complete=yes me=yes order=yes screen=no"
BROKEN = "complete=no me=yes order=no screen=no"
BROKEN_ORDER = "complete=no me=yes order=yes screen=no"
OTHER = "complete=yes me=no order=yes screen=no"


@pytest.fixture
def mate(monkeypatch):
    monkeypatch.setattr(companion, "SOON", 0.05)
    monkeypatch.setattr(companion, "PAUSE", 0.05)  # the app ends a voice after as long as he waits
    monkeypatch.setattr(companion, "LONG", 0.8)
    monkeypatch.setattr(talk, "LONG", 0.8)
    monkeypatch.setattr(companion, "READING", 0.2)
    st = SimpleNamespace(judge={}, turn="freefall", act=False, who="calling=yes telling=no", answer="Tell me more.", shown=[], ran=[], heard=[], stops=0, hold=None, asked=[], begins=[], over=[], whole=[], drops=0, early=[], kind="command")

    async def ask(messages, timeout=4.0, max_tokens=8, effort=""):
        system, user = messages[0]["content"], messages[1]["content"]
        if system == talk.JUDGE:
            newest = user.split("\nUser: ")[-1].removeprefix("User: ").split("\n\nYour judgment")[0].split("\n(silent")[0]
            return st.judge.get(newest, CHAT_)
        if system == talk.WHO:
            return st.who
        if system == talk.EARLY:
            st.over.append(user.split("(still speaking): ")[-1].removesuffix(" ..."))
            return "order=yes start=yes" if any(x in user for x in st.begins) else "order=yes start=no"
        if system == talk.KIND:
            return st.kind
        if system == talk.TURN:
            return st.turn
        st.asked.append(user)
        return st.answer

    class Session:
        unheard, stuck = "", False
        brain = SimpleNamespace(hear=st.heard.append)
        overlay = SimpleNamespace(error=lambda _t: None)

        def stop(self):
            st.stops += 1
            st.hold and st.hold.set()

        def half(self):
            pass

        def whole(self, words):
            st.whole.append(words)

        def drop(self):
            st.drops += 1
            st.hold and st.hold.set()

        def watch(self, _on):
            pass

        async def glance(self):
            return {"type": "image_url"}, "a window\n"

        async def run(self, task, before=None, order=True, early=False):
            st.early.append(early)
            if order is False:  # talk: nothing may move, and it can find that it was an order
                st.asked.append(task)
                return SimpleNamespace(status="act" if st.act else "done", summary="" if st.act else st.answer)
            st.ran.append((task, before))
            if st.hold:
                await st.hold.wait()
            return SimpleNamespace(status="done", summary="It is open.")

    s = Session()

    async def here():
        return s

    async def ready(_s):
        pass

    async def asks(*a):
        return await ask(*a)

    st.make = lambda: companion.Companion(asks, here, ready, st.shown.append, out=lambda m: st.shown.append(f"!! {m}"))
    return st


def speak(m, text, other=()):
    m.ears.voice(True)
    m.hears(text)
    m.ears.voice(False)
    m.says(Said(text, other))


def test_talk_gets_words_back_and_never_touches_the_mac(mate):
    async def go():
        m = mate.make()
        speak(m, "I keep opening Safari and wasting hours.")
        await asyncio.sleep(0.3)
        assert mate.shown == ["Tell me more."] and not mate.ran

    asyncio.run(go())


def test_what_is_written_as_talk_is_never_run_as_a_command(mate):
    async def go():
        mate.answer = 'open "Terminal"\npress return'
        m = mate.make()
        speak(m, "Say something odd.")
        await asyncio.sleep(0.3)
        assert mate.shown and not mate.ran

    asyncio.run(go())


def test_a_thought_in_pieces_is_answered_once_and_whole(mate):
    async def go():
        mate.judge["So my boss comes in"] = BROKEN
        m = mate.make()
        speak(m, "So my boss comes in")
        await asyncio.sleep(0.1)
        speak(m, "and says we are moving.")
        await asyncio.sleep(0.4)
        assert mate.shown == ["Tell me more."] and not mate.ran
        assert "So my boss comes in and says we are moving." in str(mate.asked[-1])

    asyncio.run(go())


def test_he_lets_them_go_on_when_it_is_not_his_turn(mate):
    async def go():
        mate.turn = "user"
        m = mate.make()
        speak(m, "I went to the sea.")
        await asyncio.sleep(0.2)
        assert not mate.shown
        await asyncio.sleep(1.0)
        assert mate.shown == ["Tell me more."]

    asyncio.run(go())


def test_nothing_is_said_or_started_while_they_speak(mate):
    async def go():
        mate.judge["Open Notes."] = ORDER
        m = mate.make()
        speak(m, "Open Notes.")
        m.ears.voice(True)  # they go on, and no word of it is recognised yet
        await asyncio.sleep(0.5)
        assert not mate.ran and not mate.shown
        m.ears.voice(False)
        await asyncio.sleep(0.1)
        assert not mate.ran
        m.says(Said("actually never mind."))
        await asyncio.sleep(0.3)
        assert not mate.ran and mate.shown == ["Tell me more."]

    asyncio.run(go())


def test_an_order_is_done_and_a_yes_carries_the_offer(mate):
    async def go():
        mate.answer = "York is lovely. Shall I check the weather?"
        mate.judge["Yeah go on."] = ORDER
        m = mate.make()
        speak(m, "I might go to York.")
        await asyncio.sleep(0.3)
        speak(m, "Yeah go on.")
        await asyncio.sleep(0.3)
        (task, before), = mate.ran
        assert task.startswith("Yeah go on.") and "Shall I check the weather?" in task
        assert mate.asked == ["I might go to York."]  # the same mind heard that before

    asyncio.run(go())


def test_an_order_that_breaks_off_is_asked_about_not_guessed(mate):
    async def go():
        mate.judge["Email Sam and tell him"] = BROKEN_ORDER
        mate.answer = "Tell him what?"
        m = mate.make()
        speak(m, "Email Sam and tell him")
        await asyncio.sleep(1.2)
        assert mate.shown == ["Tell him what?"] and not mate.ran

    asyncio.run(go())


def test_words_for_somebody_else_are_left_alone(mate):
    async def go():
        mate.judge["Mum, open the door."] = OTHER
        m = mate.make()
        speak(m, "Mum, open the door.")
        await asyncio.sleep(1.2)
        assert not mate.shown and not mate.ran and not m.talk.pending

    asyncio.run(go())


def test_talk_leaves_the_work_alone_and_an_order_reaches_it(mate):
    async def go():
        mate.hold = asyncio.Event()
        mate.judge.update({"Find two hotels.": ORDER, "Make it three.": ORDER})
        m = mate.make()
        speak(m, "Find two hotels.")
        await asyncio.sleep(0.2)
        speak(m, "I was there as a child.")
        await asyncio.sleep(0.3)
        assert mate.shown == ["Tell me more."] and not mate.heard and not mate.stops
        speak(m, "Make it three.")
        await asyncio.sleep(0.2)
        assert mate.heard == ["Make it three."] and len(mate.ran) == 1
        assert m.hears("no stop") and not mate.stops  # the caller presses stop at once
        m.says(Said("No stop."))
        await asyncio.sleep(0.1)
        assert mate.stops == 1 and not m.working

    asyncio.run(go())


def test_the_word_stop_in_a_story_is_only_a_word(mate):
    async def go():
        m = mate.make()
        speak(m, "And then I told him to stop.")
        await asyncio.sleep(0.3)
        assert mate.shown == ["Tell me more."] and "told him to stop" in str(mate.asked[-1])

    asyncio.run(go())


def test_a_model_that_does_not_answer_does_nothing():
    for said in ("", "Sure! Opening it now.", "order=yes"):
        assert talk.read_moment(said).kind == talk.WAIT
    assert talk.read_moment(BROKEN_ORDER, over=True).kind == talk.TALK
    assert talk.read_moment(BROKEN_ORDER, typed=True).kind == talk.DO


def test_nothing_is_kept_unless_asked(tmp_path):
    from freefall.clock import SessionClock
    from freefall.telemetry import Telemetry

    t = Telemetry(tmp_path / "runs", SessionClock(), enabled=False)
    t.event("turn", text="private")
    t.close()
    assert not (tmp_path / "runs").exists()


def test_a_cough_does_not_keep_him_from_answering(mate):
    async def go():
        m = mate.make()
        speak(m, "What do you think?")
        m.ears.voice(True)
        m.ears.voice(False)  # no words follow
        await asyncio.sleep(0.6)
        assert mate.shown == ["Tell me more."]

    asyncio.run(go())


def test_an_order_is_not_lost_when_more_is_said_as_the_screen_opens(mate):
    async def go():
        mate.judge.update({"Open Notes.": ORDER, "Open Notes the blue one.": ORDER})
        m = mate.make()
        here = m.here

        async def slowly():
            await asyncio.sleep(0.3)
            return await here()

        m.here = slowly
        speak(m, "Open Notes.")
        await asyncio.sleep(0.2)  # it is opening
        speak(m, "The blue one.")
        await asyncio.sleep(0.8)
        assert [t for t, _b in mate.ran] == ["Open Notes the blue one."]

    asyncio.run(go())


def test_stop_also_drops_what_he_was_about_to_say(mate):
    async def go():
        mate.hold = asyncio.Event()
        mate.judge["Find two hotels."] = ORDER
        mate.turn = "user"
        m = mate.make()
        speak(m, "Find two hotels.")
        await asyncio.sleep(0.2)
        speak(m, "I was there as a child.")
        await asyncio.sleep(0.1)
        m.says(Said("Stop."))
        await asyncio.sleep(1.2)
        assert mate.stops == 1 and not mate.shown

    asyncio.run(go())


def test_a_story_about_somebody_is_answered_and_never_worked_on(mate):
    async def go():
        mate.judge["She told me to open the window."] = OTHER
        mate.who = "calling=no telling=yes"
        m = mate.make()
        speak(m, "She told me to open the window.")
        await asyncio.sleep(1.3)
        assert mate.shown == ["Tell me more."] and not mate.ran

    asyncio.run(go())


def test_an_order_taken_for_talk_is_done_after_all(mate):
    async def go():
        mate.act = True
        m = mate.make()
        speak(m, "Play a song from my favourites.")
        await asyncio.sleep(0.4)
        assert [t for t, _b in mate.ran] == ["Play a song from my favourites."] and not mate.shown

    asyncio.run(go())


# ------------------------------------------------------------ while they speak
async def begin(m, *growing):
    if not m.ears.hearing:
        m.ears.voice(True)
    for text in growing:
        m.hears(text)
        await asyncio.sleep(0.06)


def test_it_begins_while_they_are_still_speaking(mate):
    async def go():
        mate.begins, mate.hold = ["open Notes"], asyncio.Event()
        mate.judge["Open Notes and write a list."] = ORDER
        m = mate.make()
        await begin(m, "open")
        await asyncio.sleep(0.05)
        assert not mate.over  # one word says nothing, and the last one may still grow
        await begin(m, "open Notes and")
        assert not mate.ran  # the next words have to bear it out
        await begin(m, "open Notes and write")
        assert mate.ran == [("open Notes and", [])] and mate.early == [True] and m.ears.hearing
        await begin(m, "open Notes and write a list")
        m.ears.voice(False)
        m.says(Said("Open Notes and write a list."))
        await asyncio.sleep(0.3)
        assert mate.whole == ["Open Notes and write a list."] and len(mate.ran) == 1 and not mate.drops
        assert m.doing == "Open Notes and write a list." and not m.early

    asyncio.run(go())


def test_what_is_not_certain_yet_is_not_begun(mate):
    async def go():
        m = mate.make()
        await begin(m, "can you look up the")
        await asyncio.sleep(0.1)
        assert mate.over == ["can you look up"] and not mate.ran

    asyncio.run(go())


def test_a_sentence_that_ends_as_something_else_calls_it_off_quietly(mate):
    async def go():
        mate.begins, mate.hold = ["open Safari"], asyncio.Event()
        m = mate.make()  # the whole sentence is judged as talk
        await begin(m, "open Safari is", "open Safari is what")
        await asyncio.sleep(0.05)
        assert len(mate.ran) == 1
        m.ears.voice(False)
        m.says(Said("Open Safari is what she always says."))
        await asyncio.sleep(0.4)
        assert mate.drops == 1 and not m.working and mate.shown == ["Tell me more."] and not mate.whole

    asyncio.run(go())


def test_stop_while_it_has_only_begun(mate):
    async def go():
        mate.begins, mate.hold = ["open Notes"], asyncio.Event()
        m = mate.make()
        await begin(m, "open Notes and", "open Notes and then")
        await asyncio.sleep(0.05)
        assert m.hears("open Notes no stop")
        m.ears.voice(False)
        m.says(Said("Open Notes, no, stop."))
        await asyncio.sleep(0.2)
        assert mate.stops == 1 and not m.working and not m.early

    asyncio.run(go())


def test_words_that_never_come_call_it_off(mate):
    async def go():
        mate.begins, mate.hold = ["open Notes"], asyncio.Event()
        m = mate.make()
        await begin(m, "open Notes and", "open Notes and then")
        assert m.working
        m.ears.voice(False)
        await asyncio.sleep(2.2)
        assert mate.drops == 1 and not m.working

    asyncio.run(go())


def test_the_whole_sentence_before_it_had_begun(mate):
    async def go():
        mate.begins = ["open Notes"]
        mate.judge["Open Notes now please."] = ORDER
        m = mate.make()
        gate = asyncio.Event()

        async def ready(_s):
            await gate.wait()

        m.ready = ready
        await begin(m, "open Notes now", "open Notes now please")
        await asyncio.sleep(0.05)
        assert m.working and not mate.ran
        m.ears.voice(False)
        m.says(Said("Open Notes now please."))
        await asyncio.sleep(0.2)
        gate.set()
        await asyncio.sleep(0.1)
        assert [t for t, _b in mate.ran] == ["Open Notes now please."] and mate.early == [False]

    asyncio.run(go())


def test_the_second_piece_of_a_sentence_can_begin_too(mate):
    async def go():
        mate.begins, mate.hold = ["open Notes"], asyncio.Event()
        mate.judge["Hey Freefall"] = BROKEN
        m = mate.make()
        speak(m, "Hey Freefall")
        await asyncio.sleep(0.1)
        await begin(m, "open Notes and", "open Notes and write")
        await asyncio.sleep(0.1)
        assert [t for t, _b in mate.ran] == ["Hey Freefall open Notes and"]

    asyncio.run(go())


def test_an_order_the_next_words_do_not_bear_out_is_not_begun(mate):
    async def go():
        mate.begins = ["open Notes"]
        m = mate.make()
        m.ears.voice(True)
        m.hears("she said open Notes and")
        await asyncio.sleep(0.02)
        mate.kind = "telling"
        await begin(m, "she said open Notes and then", "she said open Notes and then nothing")
        assert len(mate.over) >= 2 and not mate.ran

    asyncio.run(go())


def test_a_story_is_not_begun_on(mate):
    async def go():
        mate.begins, mate.kind = ["open Notes"], "telling"
        m = mate.make()
        await begin(m, "I always open Notes when")
        await asyncio.sleep(0.1)
        assert mate.over and not mate.ran

    asyncio.run(go())


def test_typed_words_go_straight_to_work_without_a_judgment(mate):
    """Typed into Freefall's own box it is meant for it and complete: no question first."""
    async def go():
        judged = []
        m = mate.make()
        real = m.talk.judge

        async def judge(*a, **k):
            judged.append(a)
            return await real(*a, **k)

        m.talk.judge = judge
        m.says("open Calculator and work out 12 times 7")
        await asyncio.sleep(0.2)
        (task, _before), = mate.ran
        assert task.startswith("open Calculator and work out 12 times 7")
        assert judged == []

    asyncio.run(go())


def test_the_panel_switches_reach_python():
    from freefall import overlay as ov

    got = []
    o = ov.Overlay.__new__(ov.Overlay)
    o.on_stop = o.on_task = o.on_gone = o.on_said = o.on_call = o.on_hearing = o.on_voice = o.on_compose = None
    o.on_mode, o.on_pace = (lambda m: got.append(("mode", m))), (lambda p: got.append(("pace", p)))
    o._asked = {}
    o._proc = SimpleNamespace(stdout=iter(["mode guide\n", "pace fast\n", "pace warp\n", "mode act\n"]))
    o._listen()
    assert got == [("mode", "guide"), ("pace", "fast"), ("mode", "act")]
    assert ov.PANEL_PACES["deliberate"] == "careful"
