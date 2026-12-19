"""OpenAI-compatible Chat Completions streaming: Ollama, LM Studio, vLLM, any
server that speaks /v1/chat/completions. OpenRouter subclasses this."""
from __future__ import annotations

import asyncio
import base64
import re
import secrets
import time
from typing import AsyncIterator, Sequence

from ..capture import clip as clips
from ..commands import NORM1000, model_space
from ..redact import redact
from ._http import post_json, sse_json
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec


def build_payload(model: str, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
    out: list[dict] = [{"role": m.role, "content": m.content} for m in messages]
    if images:
        if not out or out[-1]["role"] != "user":
            out.append({"role": "user", "content": ""})
        text = out[-1]["content"]
        parts: list[dict] = [{"type": "image_url", "image_url": {"url": f.data_url()}} for f in images]
        if text:
            parts.append({"type": "text", "text": text})
        out[-1]["content"] = parts
    return {
        "model": model,
        "messages": out,
        "stream": True,
        "max_tokens": max_tokens,
        "temperature": 0.2,
        "stream_options": {"include_usage": True},
    }


# What a read-ahead picture is answered with in the conversation (see `observe`).
ACK = "ok"
STOP = ("<tool_call>", "<function")


def clean_reply(text: str) -> str:
    """The reply as remembered: without markup the model would imitate next turn."""
    for mark in (*STOP, "</tool_call>", "</function>", "<parameter"):
        cut = text.find(mark)
        if cut >= 0:
            text = text[:cut]
    lines = text.strip().splitlines()
    # Waiting after the last step is the harness's job. Left in, it becomes a habit.
    while len(lines) > 1 and re.fullmatch(r"\s*wait\s+\d+\s*", lines[-1]):
        lines.pop()
    return "\n".join(lines).strip() + "\n" if lines else ""


class OpenAICompatibleProvider:
    supports_images = True
    supports_audio_in = False
    hear_audio = False  # config: the model takes the spoken clip itself
    pending_sound: bytes | None = None  # a WAV of what was said, for the next turn only
    vendor = "openai-compatible"

    def __init__(
        self,
        model: str,
        api_key: str | None,
        base_url: str,
        vendor: str | None = None,
        *,
        screen_input: str = "image",
        video_edge: int = 768,
        video_frames: int = 4,
        video_history: int = 16,
        reasoning_effort: str = "",
        turn_body: dict | None = None,
    ):
        if screen_input not in ("image", "video"):
            raise ValueError(f"unknown screen_input {screen_input!r}; use image or video")
        if vendor:
            self.vendor = vendor
        self.model = model
        self.name = f"{self.vendor}:{model}"
        self._key = api_key
        self.base_url = base_url
        self.timing = StreamTiming()
        self.cached_tokens: int | None = None  # prompt tokens the server reused on the last request, when it says
        # One endpoint, many vendors' models: Gemini models (e.g. OpenRouter's
        # google/gemini-*) point on a 0-1000 grid, the rest in pixels.
        self.coordinate_space = model_space(model)
        self.reasoning_effort = reasoning_effort
        self.turn_body = dict(turn_body or {})
        # screen_input = "video": the screen goes to the model as short clips
        # in one running conversation instead of one screenshot in a fresh
        # prompt. Every turn appends a clip of the frames since the last one
        # and never rewrites an earlier turn, so a server with a prefix (KV)
        # cache reads only the new clip. Measured on Basalt 0.7.3 with
        # Qwen4-35B-A3B: replacing a clip with a longer one re-reads all of
        # it, appending re-reads none of it.
        self.screen_input = screen_input
        self.video_edge = video_edge
        self.video_frames = max(4, video_frames)  # video readers sample at least 4 frames
        self.video_history = max(1, video_history)
        self.still_only = False  # one picture per look instead of a clip (set after a slow look)
        self.video_fps = 2
        self._name = f"freefall-{secrets.token_hex(6)}"
        self._system: str | None = None
        self._turns: list[dict] = []
        self._base: list[dict] = []  # the opening every conversation shares once `warm` has run
        self._last_seq = 0
        # Pictures read into the server's cache ahead of the next turn (`observe`).
        # Each is a finished message of its own, answered with ACK, so the turn
        # that follows extends that request exactly and the server reuses all of it.
        # (Obsidian 0.9 and Basalt reuse a cache only from the exact end of an
        # earlier request: a picture opening the next message was read again,
        # 1.86 s to the first word, against 0.16 s this way.)
        self.observe_max = 3  # read-aheads one turn may build on
        self._pending: list[list[dict]] = []  # the content of each read-ahead message
        self._pending_seq = 0
        self._pending_frame: Frame | None = None  # what the last of them shows
        self._observing: asyncio.Future | None = None
        self._streaming = False
        self.observed = 0  # clips read ahead so far
        self.observe_ms: float | None = None  # how long the last read-ahead took
        self.read_ahead_used = 0  # clips the last turn found already read
        if screen_input == "video":
            # The clip is smaller than the captured frame, so the model must
            # not answer in clip pixels: a 0-1000 grid is size-independent.
            self.coordinate_space = NORM1000
            # The brain reads this many newest frames from the ring per turn.
            self.frames_wanted = self.video_frames

    def reset_session(self) -> None:
        """Forget the running video conversation (a new one starts on the next turn)."""
        self._system = None
        self._turns = list(self._base)
        self._last_seq = 0
        self._pending = []
        self._pending_seq = 0

    async def ask(self, messages: list[dict], timeout: float = 4.0, max_tokens: int = 8, effort: str = "") -> str:
        """One short question beside the conversation, answered in a word or two."""
        payload = {"model": self.model, "max_tokens": max_tokens, "temperature": 0, "stream": False, "messages": messages}
        if effort or self.reasoning_effort:
            payload["reasoning_effort"] = effort or self.reasoning_effort
        if max_tokens > 48:
            # A yes/no of a few words goes as it is: a router puts those in its fast lane.
            payload.update(self.turn_body)
        reply = await post_json(f"{self.base_url}/chat/completions", headers=self.headers(aside=True), payload=payload,
                                base_url=self.base_url, timeout=timeout)
        return str(reply["choices"][0]["message"].get("content") or "")

    async def warm(self, system: str) -> float | None:
        """Have the server read the system prompt before a task needs it.

        Every task then branches off this one short exchange, whose end the
        server keeps a checkpoint of. Sharing only the system prompt is not
        enough for that (Basalt 0.7.3: first token after 0.2 s against 2.2 s).
        Also wakes a server that unloaded the model. Milliseconds, or None.
        """
        if self.screen_input != "video" or self._streaming:
            return None
        # The model keeps to the shape of its own earlier replies for a whole
        # conversation: opened with a one-line reply, it wrote one step a turn
        # ever after (measured on 12 jobs, 69 turns). So it opens with what it
        # should go on doing: a thought and steps, noticing that they did not
        # work and why, an answer, and a bit of talk.
        base = [{"role": r, "content": c} for r, c in (
            ("user", 'An example, not the real screen. The user says: "Look up otters in the Field Guide."\n'
                     'Front window: Field Guide, titled "Birds"\nsearchfield "Search"\nbutton "Filter"'),
            ("assistant", 'think "Field Guide is open on birds. Its search field should find any animal."\ntype in "Search" "otters"\npress return\n'),
            ("user", 'Steps ran: all ok\nFront window: Field Guide, titled "Birds"\nsearchfield "Search" = "otters"\nbutton "Filter"\ntext "No birds match otters"'),
            ("assistant", 'think "The word went in, but it only looks through birds, so searching again would not help. The filter should change the kind of animal."\n'
                          'press "Filter"\npress "Mammals"\n'),
            ("user", 'Steps ran: all ok\nFront window: Field Guide, titled "Mammals"\nrow "Otter, up to 1.4 m, rivers and coasts"'),
            ("assistant", 'done "Otters grow up to 1.4 metres and live along rivers and coasts."\n'),
            ("user", 'Still the example. The user says: "I saw one once, up in Scotland."'),
            ("assistant", 'done "Lucky you, most people only get the ripples. River or sea?"\n'),
            ("user", "The example ends here, and none of it happened: no otters, no Field Guide, no Scotland. From now on it is the real screen and the real user."),
            ("assistant", 'done ""\n'))]
        payload = self._base_payload(base[0], 1, stream=False)
        payload["messages"] = [{"role": "system", "content": system}, *base[:-1]]
        started = time.monotonic()
        try:
            await post_json(f"{self.base_url}/chat/completions", headers=self.headers(), payload=payload,
                            base_url=self.base_url, timeout=120)
        except Exception:
            return None
        self._base = base
        self.reset_session()
        self._system = system
        return round((time.monotonic() - started) * 1000, 1)

    def _screen_part(self, screen: Sequence[Frame]) -> dict:
        """What is on screen: one picture, or a clip when it has not stopped
        moving. A still costs half a clip to read (Basalt 0.7.3, 640 px:
        590 ms against 1,095 ms to the first token)."""
        seen = list({f.seq: f for f in screen}.values())
        if not self.still_only and len(seen) >= len(screen) > 1:  # another picture at every sample time: something plays
            return self._clip_part(screen)
        last = screen[-1]
        jpeg = clips._scaled_jpeg(last, clips._fit(last.width, last.height, self.video_edge), 75)
        return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")}}

    def _clip_part(self, screen: Sequence[Frame]) -> dict:
        data, _w, _h = clips.clip_from_frames(screen, edge=self.video_edge, count=self.video_frames, fps=self.video_fps)
        url = f"data:{clips.MIME};base64," + base64.b64encode(data).decode("ascii")
        return {"type": "video_url", "video_url": {"url": url}, "fps": self.video_fps, "max_frames": self.video_frames}

    def compact(self, keep: int = 0) -> int:
        """Auto-compaction: every screen in the conversation but the newest `keep` (default
        KEEP_SCREENS) becomes a few words. What was said and done stays; the pictures, which the
        server holds in memory for as long as the conversation runs, go. Returns how many went."""
        keep = keep or KEEP_SCREENS
        seen, gone = 0, 0
        for m in reversed(self._turns):
            if m.get("role") != "user" or not isinstance(m.get("content"), list):
                continue
            parts = []
            for p in m["content"]:
                if p.get("type") in ("image_url", "video_url"):
                    seen += 1
                    if seen > keep:
                        gone += 1
                        p = {"type": "text", "text": "(an earlier screen, no longer shown)"}
                parts.append(p)
            m["content"] = parts
        return gone

    def screens_held(self) -> int:
        return sum(1 for m in self._turns if m.get("role") == "user" and isinstance(m.get("content"), list)
                   for p in m["content"] if p.get("type") in ("image_url", "video_url"))

    def _ahead_messages(self) -> list[dict]:
        """The read-aheads as the conversation holds them: each picture, then ACK."""
        out: list[dict] = []
        for content in self._pending:
            out += [{"role": "user", "content": content}, {"role": "assistant", "content": ACK}]
        return out

    def _base_payload(self, user: dict, max_tokens: int, stream: bool, before: list[dict] | None = None) -> dict:
        system = [{"role": "system", "content": self._system}] if self._system else []
        payload = {
            "model": self.model,
            "messages": system + self._turns + (before or []) + [user],
            "stream": stream,
            "max_tokens": max_tokens,
            "temperature": 0.2,
        }
        if stream:
            payload["stream_options"] = {"include_usage": True}
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        payload.update(self.turn_body)
        if stream:
            # Some local chat models slip into their tool-call markup after a
            # line or two; nothing after that is a command.
            payload["stop"] = list(STOP)
        return payload

    async def read_ahead(self, text: str, screen: Sequence[Frame]) -> bool:
        """Have the server read what is in front now, before anyone asks for
        anything: the next turn's message opens with it. Adds to what was read
        ahead before, so only what is new costs time."""
        if self._system is None or self._streaming or self._observing is not None:
            return False
        parts = [{"type": "text", "text": text}] + ([self._screen_part(screen)] if screen else [])
        payload = self._base_payload({"role": "user", "content": parts}, 1, stream=False, before=self._ahead_messages())
        done = asyncio.get_running_loop().create_future()
        self._observing = done
        started = time.monotonic()
        try:
            if not await self._read(payload, 20):
                return False
        finally:
            self._observing = None
            done.set_result(None)
        self._pending.append(parts)
        if screen:
            self._pending_seq = screen[-1].seq
            self._pending_frame = screen[-1]
        self.observed += 1
        self.observe_ms = round((time.monotonic() - started) * 1000, 1)
        return True

    _reading: asyncio.Task | None = None

    async def _read(self, payload: dict, timeout: float | None = None) -> bool:
        more = {} if timeout is None else {"timeout": timeout}
        task = self._reading = asyncio.create_task(post_json(f"{self.base_url}/chat/completions", headers=self.headers(), payload=payload, base_url=self.base_url, **more))
        try:
            await asyncio.wait({task})
        finally:
            task.cancel()  # does nothing once it has ended; ends it when we are cancelled
            self._reading = None
        return not task.cancelled() and task.exception() is None

    def drop_ahead(self) -> None:
        """Stop reading: something that cannot wait comes first."""
        if self._reading is not None:
            self._reading.cancel()

    def forget_ahead(self) -> None:
        self._pending, self._pending_seq = [], 0

    async def observe(self, frames: Sequence[Frame]) -> bool:
        """Read the newest clip into the server's cache before anyone asks.

        Sends the conversation so far plus the clips of the coming turn and
        asks for one token. The reply is thrown away; what stays is the
        server's cache, so the turn that follows opens with clips it has
        already read (Basalt 0.7.3: first token after about 0.1 s against
        about 1.1 s). Each call adds one clip, so a screen that keeps changing
        while Freefall acts is watched as a sequence of clips, not skipped.
        Returns False when there is nothing new to read or a request is running.
        """
        if self.screen_input != "video" or self._system is None or self._streaming or self._observing is not None:
            return False
        screen = [f for f in frames if f.seq > 0]
        if not screen or screen[-1].seq <= self._pending_seq or len(self._pending) >= self.observe_max:
            return False
        part = self._screen_part(screen)
        payload = self._base_payload({"role": "user", "content": [part]}, 1, stream=False, before=self._ahead_messages())
        done = asyncio.get_running_loop().create_future()
        self._observing = done
        started = time.monotonic()
        try:
            if not await self._read(payload):
                return False  # reading ahead is best effort; the turn reads the clip itself
            self._pending.append([part])
            self._pending_seq = screen[-1].seq
            self._pending_frame = screen[-1]
            self.observed += 1
            self.observe_ms = round((time.monotonic() - started) * 1000, 1)
            return True
        finally:
            self._observing = None
            done.set_result(None)

    def _video_request(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> tuple[dict, list[dict], int]:
        """The request for one video turn, the messages to remember if it
        succeeds (the read-aheads it built on, then its own), and the newest
        frame seq it covers."""
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        text = "\n\n".join(m.content for m in messages if m.role == "user")
        turns = sum(1 for m in self._turns if m.get("role") == "assistant" and m.get("content") != ACK)
        if system != self._system or turns >= self.video_history:
            # Dropping only the oldest turns would shift every later one and
            # make the server re-read them all; starting over re-reads one clip.
            self.reset_session()
            self._system = system
        screen = [f for f in images if f.seq > 0]  # what was on screen at each sample time
        extras = [f for f in images if f.seq <= 0]  # crops the brain attached
        ahead = self._ahead_messages()  # pictures `observe` already had the server read
        # What was read ahead still shows the screen unless something changed since, be it one word.
        known = bool(ahead) and bool(screen) and (screen[-1].seq <= self._pending_seq or self._pending_frame is not None and not any(
            f.seq > self._pending_seq and f.changed for f in screen) and not clips.moved_on(self._pending_frame, screen[-1]))
        fresh = [] if not screen or known else [self._screen_part(screen)]
        image_parts = [{"type": "image_url", "image_url": {"url": f.data_url()}} for f in extras]
        text_part = [{"type": "text", "text": text}] if text else []
        # Text first and an unread clip last, because text after an unread clip
        # costs the server one more read pass (Basalt 0.7.3: about 950 ms
        # against 1,400 ms for 811 tokens). What was read ahead comes before,
        # as the messages the server already holds.
        parts = text_part + self._sound_part() + image_parts + fresh
        self.read_ahead_used = len(self._pending)
        user = {"role": "user", "content": parts}
        payload = self._base_payload(user, max_tokens, stream=True, before=ahead)
        return payload, ahead + [user], screen[-1].seq if screen else self._last_seq

    def _sound_part(self) -> list[dict]:
        """The spoken request as sound, once: the model hears how it was said, not
        only the words recognised from it (Obsidian 0.14: about 6 tokens a second)."""
        sound, self.pending_sound = self.pending_sound, None
        if not (sound and self.hear_audio):
            return []
        return [{"type": "input_audio", "input_audio": {"data": base64.b64encode(sound).decode("ascii"), "format": "wav"}}]

    def headers(self, aside: bool = False) -> dict[str, str]:
        h = {"content-type": "application/json"}
        if self.screen_input == "video":
            # Two names, so that a short question beside the conversation never takes its place in
            # the server's cache (Basalt 0.7.3, seven turns: first word after 0.33 s each time
            # against 1.0 to 1.5 s, more with every turn). Servers that do not know it ignore it.
            h["x-session-id"] = self._name + ("-aside" if aside else "")
        if self._key:
            h["authorization"] = f"Bearer {self._key}"
        return h

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        return build_payload(self.model, messages, images, max_tokens)

    def _request(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> tuple[dict, list[dict] | None, int]:
        if self.screen_input == "video" and (any(f.seq > 0 for f in images) or (not images and (self._turns or any(m.role == "system" for m in messages)))):
            # No screen frames inside a running session: a text-only turn (the
            # brain read the app's controls instead of its pixels).
            payload, user, seq = self._video_request(messages, images, max_tokens)
        else:
            payload, user, seq = self.payload(messages, images, max_tokens), None, 0
            if self.reasoning_effort:
                payload["reasoning_effort"] = self.reasoning_effort
            payload.update(self.turn_body)
        return payload, user, seq

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        if not self.base_url:
            raise ProviderError(f"no base URL for {self.vendor}")
        if self._observing is not None:
            await self._observing  # the clip being read ahead is the one this turn needs
        self.timing = StreamTiming()
        payload, video_turn, video_seq = self._request(messages, images, max_tokens)
        reply: list[str] = []
        self._streaming = True
        over = False  # the server said the reply ended (a finish reason or the usage)
        try:
            async for ev in sse_json(
                f"{self.base_url}/chat/completions",
                headers=self.headers(),
                payload=payload,
                timing=self.timing,
                base_url=self.base_url,
            ):
                if "error" in ev:
                    err = ev["error"]
                    msg = err.get("message", "") if isinstance(err, dict) else str(err)
                    raise ProviderError(f"{self.vendor} error: {redact(msg)[:200]}")
                for choice in ev.get("choices") or []:
                    over = over or bool(choice.get("finish_reason"))
                    text = (choice.get("delta") or {}).get("content")
                    if text:
                        self.timing.mark_token()
                        reply.append(text)
                        yield text
                usage = ev.get("usage")
                if usage:
                    over = True
                    self.timing.input_tokens = usage.get("prompt_tokens")
                    self.timing.output_tokens = usage.get("completion_tokens")
                    details = usage.get("prompt_tokens_details") or {}
                    self.cached_tokens = details.get("cached_tokens")
            # The connection closed in the middle of a reply: what came is not what the model meant to
            # say, and remembered it would be copied (a bare "done" turn after turn).
            self.timing.cut = bool(reply) and not over
        finally:
            # Remember the turn once the model has answered any of it, also
            # when the brain stops reading early (a replan): the server has
            # the clip in its cache either way, and the next turn builds on it.
            self._streaming = False
            said = clean_reply("".join(reply))
            if video_turn is not None and said and not self.timing.cut:
                self._turns += video_turn + [{"role": "assistant", "content": said}]
                if self.screens_held() > 2 * KEEP_SCREENS:
                    # Compacting rewrites the conversation, so the server reads it again once:
                    # done in batches, not every turn, that read is rare and the memory stays bounded.
                    self.compact()
                ft, st = self.timing.first_token_at, self.timing.request_start
                if ft and st and ft - st > SLOW_LOOK_S and not self.still_only:
                    self.still_only = True  # the server is struggling: one picture per look from now on
                self._last_seq = max(self._last_seq, video_seq)
                self._pending = []
                self._pending_seq = max(self._pending_seq, video_seq)
        self.timing.mark_done()


KEEP_SCREENS = 3  # screens the running conversation keeps; older ones become a few words (see compact)
SLOW_LOOK_S = 8.0  # a look whose first word took longer than this switches to one picture per look


def create(model: str, config, vendor: str = "openai-compatible") -> OpenAICompatibleProvider:
    key_vendor = vendor if vendor in config.key_envs else "openai-compatible"
    p = OpenAICompatibleProvider(
        model,
        config.api_key(key_vendor),
        config.base_url(vendor),
        vendor=vendor,
        screen_input=getattr(config, "screen_input", "image"),
        video_edge=getattr(config, "video_edge", 768),
        video_frames=getattr(config, "video_frames", 4),
        reasoning_effort=getattr(config, "reasoning_effort", ""),
        turn_body=getattr(config, "turn_body", None),
    )
    p.hear_audio = bool(getattr(config, "hear_audio", False))
    p.still_only = bool(getattr(config, "stills", False))  # one picture per look: a fraction of a clip's tokens
    return p
