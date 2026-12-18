"""Read Freefall telemetry logs (one JSONL per session) into tasks and steps.

A session log holds one or more tasks. A task runs from `task_start` (or its
first `turn`) to `run_done`. Each planner turn is a step: the `turn` event
(the text the model got), what happened while its reply streamed
(`rejected`, `expect`, `provider_error`, `done_check`), and `turn_done` (the
raw reply, first-token time, tokens). The `timing` events written at the end
of the task give each command that ran its turn, index and error, which is
how an action's outcome is known.

Screenshots are found, in this order: the `images` field of the `turn`
event (paths relative to the log's folder), then `<log stem>/frames/<frame_seq>.jpg`,
`<log stem>.frames/<frame_seq>.jpg`.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .actions import Action, parse_reply, unescape

VERIFIED = {"done"}  # run_done statuses that mean the done claim was checked and held


@dataclass
class Step:
    session: str
    task_index: int
    turn: int
    task: str = ""
    system_prompt_id: str = "native"
    context_text: str = ""
    image_paths: list[str] = field(default_factory=list)
    reply_text: str = ""
    actions: list[Action] = field(default_factory=list)
    expects: list[dict] = field(default_factory=list)  # {"text", "seen", "ms"}
    rejected: list[dict] = field(default_factory=list)  # {"raw", "reason"}
    done_check: dict | None = None  # {"ok": False, "reason": ...} when a done was refused
    provider_error: str = ""
    frame_seq: int | None = None
    frame_t: float | None = None
    request_t: float | None = None
    t_start: float | None = None  # session clock of the turn event
    t_done: float | None = None  # session clock of turn_done
    ttft_ms: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
    elements: int | None = None
    verified_done: bool = False  # this step wrote done and the task ended verified
    extra: dict = field(default_factory=dict)  # unknown turn fields, kept for later hooks

    @property
    def outcome(self) -> str:
        """ok when every action that ran was ok; else the worst seen."""
        seen = {a.outcome for a in self.actions}
        if self.provider_error and not self.reply_text:
            return "error"
        for worst in ("rejected", "denied", "failed"):
            if worst in seen:
                return worst
        if self.done_check is not None or any(e.get("seen") is False for e in self.expects):
            return "failed"
        return "ok"

    @property
    def wall_ms(self) -> float | None:
        if self.t_start is None or self.t_done is None:
            return None
        return round(1000 * (self.t_done - self.t_start), 1)

    def to_dict(self) -> dict:
        return {
            "session": self.session, "task_index": self.task_index, "task": self.task, "turn": self.turn,
            "system_prompt_id": self.system_prompt_id, "context_text": self.context_text,
            "image_paths": self.image_paths, "reply_text": self.reply_text,
            "actions": [a.to_dict() for a in self.actions], "expect": self.expects, "outcome": self.outcome,
            "verified_done": self.verified_done, "ttft_ms": self.ttft_ms,
            "tokens": {"input": self.input_tokens, "output": self.output_tokens, "cached": self.cached_tokens},
            "wall": {"frame_t": self.frame_t, "request_t": self.request_t, "turn_t": self.t_start,
                     "done_t": self.t_done, "turn_ms": self.wall_ms},
        }


@dataclass
class Task:
    session: str
    index: int
    source: str
    text: str = ""
    status: str = "incomplete"  # run_done status: done | unverified | asked | max_turns | error | stopped | ...
    summary: str = ""
    verified_p: float | None = None
    steps: list[Step] = field(default_factory=list)

    @property
    def verified(self) -> bool:
        return self.status in VERIFIED

    @property
    def id(self) -> str:
        return f"{self.session}#{self.index}"


# ------------------------------------------------------------------ helpers
def _events(path: Path) -> list[dict]:
    """Events in order. A torn last line (interrupted write) ends the log;
    another bad line is skipped."""
    out: list[dict] = []
    with path.open("rb") as fh:
        rows = fh.read().split(b"\n")
    for i, row in enumerate(rows):
        if not row.strip():
            continue
        try:
            rec = json.loads(row.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            if i == len(rows) - 1:
                break
            continue
        if isinstance(rec, dict) and isinstance(rec.get("type"), str):
            out.append(rec)
    return out


_TASK_LINE = re.compile(r"^Task: (.+)$", re.M)
_SAYS = re.compile(r'^The user (?:says|said): "((?:[^"\\]|\\.)*)"', re.M)


def task_from_context(context: str) -> str:
    """The request as the first turn's context states it."""
    m = _SAYS.search(context or "")
    if m:
        return unescape(m.group(1))
    m = _TASK_LINE.search(context or "")
    if m:
        return m.group(1).strip()
    return (context or "").strip().splitlines()[0][:500] if (context or "").strip() else ""


def _frames_dirs(path: Path) -> list[Path]:
    return [d for d in (path.parent / path.stem / "frames", path.parent / f"{path.stem}.frames") if d.is_dir()]


def _images_for(ev: dict, path: Path, dirs: list[Path]) -> list[str]:
    listed = ev.get("images")
    if isinstance(listed, list):
        found = []
        for p in listed:
            q = Path(str(p))
            q = q if q.is_absolute() else path.parent / q
            if q.exists():
                found.append(str(q))
        return found
    if ev.get("look") is False:
        return []
    seq = ev.get("frame_seq")
    for d in dirs:
        for name in (f"{seq}.jpg", f"{seq}.jpeg", f"frame-{seq}.jpg", f"turn-{ev.get('turn')}.jpg"):
            if (d / name).exists():
                return [str(d / name)]
    return []


def _same_line(a: Action, timing_cmd: str) -> bool:
    t = timing_cmd.strip()
    if a.line == t:
        return True
    first = t.split(" ", 1)[0].lower()
    if a.coords and first in {a.verb, "click", "double", "move", "drag", "scroll", "inspect", "point", "circle", "arrow", "highlight"}:
        return True  # grid numbers were rewritten to pixels before timing saw them
    return False


def _outcomes(step: Step, timings: list[dict]) -> None:
    """Give each action of the step its outcome."""
    rejected = [dict(r) for r in step.rejected]
    j = 0
    expects = list(step.expects)
    for a in step.actions:
        hit = next((r for r in rejected if r.get("raw", "").strip() == a.line), None)
        if hit is None and a.coords:  # rejected after its grid numbers became pixels
            hit = next((r for r in rejected if r.get("raw", "").strip().split(" ", 1)[0].lower() == a.verb), None)
        if hit is not None:
            a.outcome, a.reason = "rejected", str(hit.get("reason", ""))
            rejected.remove(hit)
            continue
        if j < len(timings) and _same_line(a, str(timings[j].get("command", ""))):
            t = timings[j]
            j += 1
            extra = t.get("extra") or {}
            if extra.get("verdict") == "deny":
                a.outcome, a.reason = "denied", "safety check"
            elif extra.get("error"):
                a.outcome, a.reason = "failed", str(extra["error"])[:300]
            else:
                a.outcome = "ok"
            for k in ("box", "el_box"):  # hook: the element's frame on the 0-1000 grid
                if isinstance(extra.get(k), (list, tuple)) and len(extra[k]) == 4:
                    a.args["box"] = [int(v) for v in extra[k]]
            if a.verb == "expect" and expects:
                e = expects.pop(0)
                if e.get("seen") is False:
                    a.outcome, a.reason = "failed", "expected text never showed"
        else:
            a.outcome = "not_run"
    if step.done_check is not None:
        for a in step.actions:
            if a.verb == "done" and a.outcome == "ok":
                a.outcome, a.reason = "failed", str(step.done_check.get("reason") or "done refused")


_TURN_KNOWN = {"t", "type", "turn", "frame_seq", "frame_t", "request_t", "context", "elements", "images", "prompt", "prompt_id"}


def read_run(path: str | Path) -> list[Task]:
    """All tasks of one session log."""
    path = Path(path)
    session = path.stem
    dirs = _frames_dirs(path)
    tasks: list[Task] = []
    cur: Task | None = None
    step: Step | None = None
    timings: dict[int, list[dict]] = {}
    given_text = ""

    def close() -> None:
        nonlocal cur, step, timings
        if cur is None:
            return
        if cur.steps or cur.status != "incomplete":
            for s in cur.steps:
                _outcomes(s, sorted(timings.get(s.turn, []), key=lambda t: t.get("index", 0)))
                if cur.verified and s is cur.steps[-1] and any(a.verb == "done" and a.outcome == "ok" for a in s.actions):
                    s.verified_done = True
            if not cur.text and cur.steps:
                cur.text = task_from_context(cur.steps[0].context_text)
            for s in cur.steps:
                s.task = cur.text
            tasks.append(cur)
        cur, step, timings = None, None, {}

    def ensure() -> Task:
        nonlocal cur, given_text
        if cur is None:
            cur = Task(session=session, index=len(tasks), source=str(path), text=given_text)
            given_text = ""
        return cur

    for ev in _events(path):
        kind = ev["type"]
        if kind == "task_start":
            close()
            given_text = str(ev.get("task") or ev.get("text") or "")
            ensure()
        elif kind == "task" and isinstance(ev.get("text"), str):  # hook: the request, word for word
            if cur is not None and not cur.steps:
                cur.text = ev["text"]
            else:
                close()
                given_text = ev["text"]
                ensure()
        elif kind == "turn":
            if cur is not None and (cur.status != "incomplete" or (ev.get("turn") == 1 and cur.steps)):
                close()
            t = ensure()
            step = Step(session=session, task_index=t.index, turn=int(ev.get("turn") or len(t.steps) + 1),
                        context_text=str(ev.get("context") or ""), frame_seq=ev.get("frame_seq"),
                        frame_t=ev.get("frame_t"), request_t=ev.get("request_t"), t_start=ev.get("t"),
                        elements=ev.get("elements"), image_paths=_images_for(ev, path, dirs),
                        system_prompt_id=str(ev.get("prompt_id") or ev.get("prompt") or "native"),
                        extra={k: v for k, v in ev.items() if k not in _TURN_KNOWN})
            t.steps.append(step)
        elif kind == "turn_done" and step is not None:
            step.reply_text = str(ev.get("text") or "")
            step.actions = parse_reply(step.reply_text)
            step.t_done = ev.get("t")
            step.ttft_ms = ev.get("ttft_ms")
            step.input_tokens = ev.get("input_tokens")
            step.output_tokens = ev.get("output_tokens")
            step.cached_tokens = ev.get("cached")
        elif kind == "rejected" and step is not None:
            step.rejected.append({"raw": str(ev.get("raw") or ""), "reason": str(ev.get("reason") or "")})
        elif kind == "expect" and step is not None:
            step.expects.append({"text": ev.get("text"), "seen": ev.get("seen"), "ms": ev.get("ms")})
        elif kind == "done_check" and step is not None and ev.get("ok") is False:
            step.done_check = {"ok": False, "reason": ev.get("reason")}
        elif kind == "provider_error" and step is not None:
            step.provider_error = str(ev.get("error") or "")
        elif kind == "timing" and cur is not None:
            timings.setdefault(int(ev.get("turn") or 0), []).append(ev)
        elif kind == "run_done":
            t = ensure()
            t.status = str(ev.get("status") or "unknown")
            t.summary = str(ev.get("summary") or "")
            t.verified_p = ev.get("verified_p")
            close()
    close()
    return tasks


def run_files(runs: str | Path | Iterable[str | Path]) -> list[Path]:
    """The session logs under `runs`: a file, a folder (its *.jsonl and one level down), or several."""
    if isinstance(runs, (str, Path)):
        runs = [runs]
    out: list[Path] = []
    for r in runs:
        p = Path(r)
        if p.is_file():
            out.append(p)
        elif p.is_dir():
            out += sorted(p.glob("*.jsonl")) + sorted(p.glob("*/*.jsonl"))
    return out


def read_runs(runs: str | Path | Iterable[str | Path]) -> list[Task]:
    tasks: list[Task] = []
    for f in run_files(runs):
        tasks += read_run(f)
    return tasks


def task_dict(task: Task) -> dict[str, Any]:
    return {"id": task.id, "session": task.session, "task": task.text, "status": task.status,
            "verified": task.verified, "summary": task.summary, "steps": [s.to_dict() for s in task.steps]}
