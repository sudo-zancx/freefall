"""Who speaks, who listens and who works, while the user is there.

One loop for calls and typed messages. Words come in as they are said; after
each pause `Conversation.judge` says what they call for. Nothing starts while
the user is still speaking, and new words throw away whatever was about to be
said or done about the old ones. A job and a chat go on side by side: talk
does not disturb the work, an order reaches it at once.
"""
from __future__ import annotations

import asyncio
import re
import time

from .brain.talk import DO, LONG, LOOK, TALK, WAIT, Conversation
from .overlay import Said

_HALT = re.compile(r"(?<!don't )(?<!never )(?<!not )\b(?:stop|cancel)(?: (?:it|that|now|please|doing that))?(?=[\s.,!?]*(?:$|[.,!?]|stop\b))", re.I)

SOON = 0.8  # silence before an answer they wait for
GO = 0.2  # silence before an order is started: the recogniser has already heard them stop
UNSURE = 1.2  # silence before an unfinished-sounding order is judged again (was 3 s)
PAUSE = 0.8  # the app says a voice has stopped after this much silence (VoiceCall.pause), so that much is over by then
READING = 1.5  # the words of a voice come within this after it, or it was a noise


def after_stop(text: str) -> str | None:
    """Saying stop, anywhere in a sentence, is as good as the Stop button.
    None when nobody said it, else the words that came after the last one.
    "Stop the music" is a task, not a stop."""
    said = list(_HALT.finditer(text.replace("’", "'")))
    if not said:
        return None
    rest = text[said[-1].end():].strip(" .!,?-")
    return rest if len(rest.split()) > 2 else ""


class Ears:
    """Is the user speaking, and since when are they silent?"""

    def __init__(self, clock=time.monotonic):
        self._clock, self._on, self._off, self._due = clock, False, -1e9, False
        self.voices = 0  # how many have started

    def voice(self, on: bool) -> None:
        """The app hears a voice start, or pause."""
        self.voices += on and not self._on
        self._on = on
        if not on:
            self._off, self._due = self._clock() - PAUSE, True

    def said(self) -> None:
        """The words of the last voice have come."""
        self._due = False

    @property
    def hearing(self) -> bool:
        """There is a voice right now."""
        return self._on

    @property
    def speaking(self) -> bool:
        """Also just after a voice: its words are on their way and may change everything.
        A noise has none, so that does not last."""
        return self._on or self._due and self._clock() - self._off < PAUSE + READING

    @property
    def quiet(self) -> float:
        return 0.0 if self.speaking else self._clock() - self._off

    async def silence(self, seconds: float) -> None:
        while self.quiet < seconds:
            await asyncio.sleep(0.04)


class Companion:
    """`here` gives the open LiveSession (or None), `ready` gets it fit for the
    next job, `show` puts Freefall's words on screen."""

    def __init__(self, ask, here, ready, show, out=print, label=None):
        self.talk, self.ears = Conversation(ask), Ears()
        self.here, self.ready, self.show, self.out = here, ready, show, out
        self.label = label or (lambda *_a: None)  # "Thinking" on screen while the model works out what they meant
        self.job: asyncio.Task | None = None
        self.doing = ""  # what the job was asked
        self._mind: asyncio.Task | None = None
        self._stopped = -1e9
        self.early = False  # the job was begun on half a sentence, and waits for the rest
        self._halted = False  # ... and was called off before it had really begun
        self._waiting = False  # what was judged waits for silence, and nothing has come of it yet
        self._over: asyncio.Task | None = None  # judging the words so far
        self._heard = ""  # what they have said so far in this breath
        self._overheard = ""  # the words last judged that way
        self._told = 0.0  # up to when a job has been told the conversation

    # ------------------------------------------------------------- what comes in
    @property
    def working(self) -> bool:
        return self.job is not None and not self.job.done()

    def hears(self, text: str) -> bool:
        """Words as they are spoken. A stop does not wait for the end of the sentence: True."""
        if self.working and after_stop(text) is not None:
            self._stopped = time.monotonic()
            return True
        self._overhear(text)
        return False

    def _idle(self) -> bool:
        return not self.working and (self._mind is None or self._mind.done() or self._waiting)

    def _overhear(self, text: str) -> None:
        """They are still speaking. As soon as it is certain what it starts with, it starts."""
        said = text.split()[:-1]  # the last word may still be growing
        self._heard = " ".join(said)
        if self.direct or not self._idle() or len(said) < 2 or self._over is not None and not self._over.done():
            return  # direct: the model hears the whole request the moment they stop; two judging calls per word cost the engine
        words = " ".join([self.talk.words, *said]).strip()
        if words != self._overheard:
            self._overheard = words
            self._over = asyncio.create_task(self._begin(words))
            self._over.add_done_callback(lambda t: t.cancelled() or t.exception() is None or self.out(f"early start failed: {type(t.exception()).__name__}: {t.exception()}"))

    async def _begin(self, words: str) -> None:
        voice = self.ears.voices
        free = lambda: self.ears.hearing and self.ears.voices == voice and self._idle()  # noqa: E731
        if not await self.talk.can_begin(words):
            return
        # A few words can sound like an order ("she said open Notes"): the next ones have to bear it out.
        first, sounded = self.talk.words, words
        while free() and len(words) <= len(sounded):
            await asyncio.sleep(0.02)
            words = self._overheard = " ".join([first, self._heard]).strip()
        if not free() or not await self.talk.can_begin(words) or not free():
            return
        s = await self.here()
        if s is None or not free():
            return
        self._session, self.doing, self.early, self._halted = s, words, True, False
        s.half()
        before, self._told = self._before(), time.monotonic()
        self.job = asyncio.create_task(self._work(s, words, before, early=True))
        while self.early and self.working:
            await asyncio.sleep(0.05)
            if self.ears.quiet > LONG + 1 and (self._mind is None or self._mind.done()):
                await self._drop()  # the rest never came: it was no speech, or could not be made out

    async def _drop(self) -> None:
        """What was begun on half a sentence is not what they want."""
        if self.early:
            self.early, self._halted = False, True
            if self.working:
                self._session.drop()
                await asyncio.wait({self.job})

    def says(self, words: str) -> None:
        """A finished piece of speech, or a typed message."""
        typed = not isinstance(words, Said)
        if not typed:
            self.ears.said()
            halt = after_stop(words)
            if halt is not None and (self.working or time.monotonic() - self._stopped < 4):
                self._stopped = -1e9
                self.stop()
                self.talk.pending = []
                if self._mind is not None:
                    self._mind.cancel()
                if not halt:
                    self.talk.add("User", str(words))
                    return
                words = Said(halt)
        self._sound = getattr(words, "sound", None)  # a typed message has none
        self.talk.heard(words.full() if isinstance(words, Said) else str(words))
        self._think(typed)

    def stop(self) -> None:
        self._halted, self.early = self._halted or self.early, False
        if self.working and (s := self._session) is not None:
            s.stop()

    def close(self) -> None:
        for t in (self._over, self._mind, self.job):
            if t is not None:
                t.cancel()

    # ------------------------------------------------------------------ judgment
    _session = None
    direct = False  # True: spoken requests go straight to work, unjudged (words for others would be acted on)

    def _think(self, typed: bool = False) -> None:
        before = self._mind
        if before is not None:
            before.cancel()  # about words that are no longer the newest
        self._mind = asyncio.create_task(self._answer(typed, before))
        self._mind.add_done_callback(lambda t: t.cancelled() or t.exception() is None or self.out(f"talk failed: {type(t.exception()).__name__}: {t.exception()}"))

    async def _answer(self, typed: bool, before: asyncio.Task | None = None) -> None:
        if before is not None and not before.done():
            await asyncio.wait({before})  # one thought at a time: it lets go of the screen first
        talk, ears = self.talk, self.ears
        hush = getattr(getattr(self._session, "brain", None), "hush", None)
        if hush:
            hush()  # working out what they mean comes before reading what is on screen
        if not typed and not self.working and self.direct:
            # Spoken, and the speech recogniser has already heard them stop: go straight to the mind
            # that works, as a typed task does. It sees the screen and answers in words when it was
            # not an order. Judging first cost a model call, up to 3 s more of silence when unsure,
            # then 0.8 s before any step.
            await self._do(False)
            return
        if typed and not self.working:
            # Typed into Freefall's own box: meant for it, and complete. Whether it is a job or a
            # question, the mind that works answers it with the screen in view, as one model does in
            # Skydive. Judging it first only made them wait (measured: 0.8 s before any step).
            await self._do(typed)
            return
        task = self.doing if self.working and not self.early else ""
        busy = asyncio.get_running_loop().call_later(1.0, self.label, "Thinking")
        try:
            m = await talk.judge(0.0, task, typed)
            if m.kind == WAIT and not m.lost:
                await self._hush(UNSURE)  # with the silence known, is it still that?
                m = await talk.judge(ears.quiet, task, typed)
        finally:
            busy.cancel()
        if m.lost:
            # Nothing came back however long it was given. Their words stay: what they say
            # next is read together with them. Saying so beats a silence that looks like forgetting.
            self.out("talk: the model gave no answer; the words are kept")
            self.show("The model did not answer in time. I kept what you said: say it again or add to it.")
            return
        if not m.mine or m.kind != DO:
            await self._drop()
        if not m.mine:
            if not await talk.to_me():
                talk.aside()
                return
            m.kind = TALK  # in doubt whether it was for him: words, never work
        if m.kind == WAIT:
            return  # more will come, and then all of it counts
        if self.working and m.kind != DO:
            answer = await self._beside(task, m.kind == LOOK)
        elif m.kind == DO:
            if not typed:
                await self._hush(GO)  # the recogniser already waited for them to stop
            await self._do(typed)
            return
        else:
            # The same mind that works also talks: it sees the screen, knows what was
            # said and done, and may find that this was an order after all.
            s = self._session = await self.here()
            if s is None:
                answer = await talk.reply(talk.words)
            else:
                await self.ready(s)
                r = await s.run(talk.words, self._before(), order=False)
                if r.status == "act":
                    if not typed:
                        await ears.silence(SOON)
                    await self._do(typed)
                    return
                answer = "" if r.summary == "done" or r.status not in ("done", "asked") else r.summary
        if not typed:
            turn = bool(answer) and (ears.quiet >= LONG or await talk.my_turn(ears.quiet))
            await ears.silence(SOON if turn else LONG)
        # From here to the end nothing waits: no new words can come in between.
        said = talk.take()
        if answer:
            talk.add("Freefall", answer)
            self.show(answer)
        if not self.working and self._session is not None:
            self._told = time.monotonic()  # it was the working mind that answered: it knows
        if not self.working and self._session is not None and said:
            self._session.watch(True)

    async def _hush(self, seconds: float) -> None:
        self._waiting = True
        try:
            await self.ears.silence(seconds)
        finally:
            self._waiting = False

    async def _beside(self, task: str, look: bool) -> str:
        """A word while the work goes on."""
        picture, about = await self._look() if look else (None, "")
        about += f'(You are working on this for them meanwhile: "{task[:300]}". It goes on by itself.)\n'
        return await self.talk.reply(self.talk.words, picture, about)

    def _before(self) -> list[str]:
        """The conversation since the mind that works was last told."""
        return [f"{who}: {text}" for t, who, text in self.talk.lines if t > self._told][-16:]

    async def _look(self) -> tuple[dict | None, str]:
        s = self._session = await self.here()
        return await s.glance() if s is not None else (None, "")

    # ---------------------------------------------------------------------- work
    async def _do(self, typed: bool) -> None:
        if self.working and not typed:
            words = self.talk.take()
            if self.early:
                self.early, self.doing = False, words
                self._session.whole(words)
            else:
                self._session.brain.hear(words)
            return
        self.early = False
        if self.working:  # typed: a new job replaces the running one
            self.stop()
            await asyncio.wait({self.job})
        s = self._session = await self.here()
        # Taken only now: new words during the waits above cancel this, and then
        # the order must still be there to be judged with them.
        offer, before = self.talk.offer(), self._before()
        offer = offer if offer.rstrip().endswith("?") else ""  # only a question of Freefall's is what a bare "yes" answers
        words = self.talk.take()
        if s is None:
            self.talk.add("Freefall", "(That did not work just then: the screen was asleep or locked. It may be on again by now.)")
            return
        # A bare "yes, do that" means nothing without what it answers.
        self.doing = words + (f' (you had just said to them: "{offer[:400]}")' if offer else "")
        sound, self._sound = getattr(self, "_sound", None), None
        if sound and getattr(s.provider, "hear_audio", False):
            s.provider.pending_sound = sound
        self._told = time.monotonic()
        self.job = asyncio.create_task(self._work(s, self.doing, before))

    async def _work(self, s, task: str, before: list[str], early: bool = False) -> None:
        while task:
            await self.ready(s)
            if early and self._halted:
                return
            if early and not self.early:
                task = self.doing  # the whole sentence was there before it had begun
            try:
                result = await s.run(task, before, **({"early": True} if early and self.early else {}))
            except Exception as exc:
                self.out(f"task failed: {type(exc).__name__}: {exc}")
                s.overlay.error("Something went wrong")
                s.stuck = True
                return
            if result.summary and not getattr(s, "_dropped", False):
                self.talk.add("Freefall", result.summary)
            early = False
            task, before = s.unheard, []  # an order that came as it was finishing
            s.unheard = ""
            self.doing = task or self.doing
        s.watch(True)
