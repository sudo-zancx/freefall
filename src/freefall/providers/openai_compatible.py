"""OpenAI-compatible Chat Completions streaming: Ollama, LM Studio, vLLM, any
server that speaks /v1/chat/completions. OpenRouter subclasses this."""
from __future__ import annotations

import base64
from typing import AsyncIterator, Sequence

from ..capture import clip as clips
from ..commands import NORM1000, model_space
from ..redact import redact
from ._http import sse_json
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


class OpenAICompatibleProvider:
    supports_images = True
    supports_audio_in = False
    vendor = "openai-compatible"

    def __init__(
        self,
        model: str,
        api_key: str | None,
        base_url: str,
        vendor: str | None = None,
        *,
        screen_input: str = "image",
        video_edge: int = 640,
        video_frames: int = 4,
        video_history: int = 16,
        reasoning_effort: str = "",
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
        self.video_fps = 2
        self._system: str | None = None
        self._turns: list[dict] = []
        self._last_seq = 0
        if screen_input == "video":
            # The clip is smaller than the captured frame, so the model must
            # not answer in clip pixels: a 0-1000 grid is size-independent.
            self.coordinate_space = NORM1000
            # The brain reads this many newest frames from the ring per turn.
            self.frames_wanted = self.video_frames

    def reset_session(self) -> None:
        """Forget the running video conversation (a new one starts on the next turn)."""
        self._system = None
        self._turns = []
        self._last_seq = 0

    def _video_request(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> tuple[dict, dict, int]:
        """The request for one video turn, the user message to remember if it
        succeeds, and the newest frame seq it covers."""
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        text = "\n\n".join(m.content for m in messages if m.role == "user")
        if system != self._system or len(self._turns) >= 2 * self.video_history:
            # Dropping only the oldest turns would shift every later one and
            # make the server re-read them all; starting over re-reads one clip.
            self.reset_session()
            self._system = system
        screen = [f for f in images if f.seq > 0]  # what was on screen at each sample time
        extras = [f for f in images if f.seq <= 0]  # crops the brain attached
        data, _w, _h = clips.clip_from_frames(screen, edge=self.video_edge, count=self.video_frames, fps=self.video_fps)
        url = f"data:{clips.MIME};base64," + base64.b64encode(data).decode("ascii")
        # Text first, clip last, nothing after it: text after a clip makes the
        # server read the turn in one more pass (Basalt 0.7.3: about 950 ms
        # against 1,400 ms for the same 811 tokens).
        parts: list[dict] = [{"type": "text", "text": text}] if text else []
        parts += [{"type": "image_url", "image_url": {"url": f.data_url()}} for f in extras]
        parts.append({"type": "video_url", "video_url": {"url": url}, "fps": self.video_fps, "max_frames": self.video_frames})
        user = {"role": "user", "content": parts}
        out = ([{"role": "system", "content": system}] if system else []) + self._turns + [user]
        payload = {
            "model": self.model,
            "messages": out,
            "stream": True,
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "stream_options": {"include_usage": True},
        }
        return payload, user, screen[-1].seq

    def headers(self) -> dict[str, str]:
        h = {"content-type": "application/json"}
        if self._key:
            h["authorization"] = f"Bearer {self._key}"
        return h

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        return build_payload(self.model, messages, images, max_tokens)

    def _request(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> tuple[dict, dict | None, int]:
        if self.screen_input == "video" and any(f.seq > 0 for f in images):
            payload, user, seq = self._video_request(messages, images, max_tokens)
        else:
            payload, user, seq = self.payload(messages, images, max_tokens), None, 0
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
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
        self.timing = StreamTiming()
        payload, video_turn, video_seq = self._request(messages, images, max_tokens)
        reply: list[str] = []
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
                    text = (choice.get("delta") or {}).get("content")
                    if text:
                        self.timing.mark_token()
                        reply.append(text)
                        yield text
                usage = ev.get("usage")
                if usage:
                    self.timing.input_tokens = usage.get("prompt_tokens")
                    self.timing.output_tokens = usage.get("completion_tokens")
                    details = usage.get("prompt_tokens_details") or {}
                    self.cached_tokens = details.get("cached_tokens")
        finally:
            # Remember the turn once the model has answered any of it, also
            # when the brain stops reading early (a replan): the server has
            # the clip in its cache either way, and the next turn builds on it.
            if video_turn is not None and reply:
                self._turns += [video_turn, {"role": "assistant", "content": "".join(reply)}]
                self._last_seq = max(self._last_seq, video_seq)
        self.timing.mark_done()


def create(model: str, config, vendor: str = "openai-compatible") -> OpenAICompatibleProvider:
    key_vendor = vendor if vendor in config.key_envs else "openai-compatible"
    return OpenAICompatibleProvider(
        model,
        config.api_key(key_vendor),
        config.base_url(vendor),
        vendor=vendor,
        screen_input=getattr(config, "screen_input", "image"),
        video_edge=getattr(config, "video_edge", 640),
        video_frames=getattr(config, "video_frames", 4),
        reasoning_effort=getattr(config, "reasoning_effort", ""),
    )
