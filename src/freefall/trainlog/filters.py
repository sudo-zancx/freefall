"""Which tasks and steps go into a training set, and scrubbing what they say."""
from __future__ import annotations

import copy
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from .actions import parse_reply
from .reader import Step, Task

try:  # read-only reuse of Freefall's own key scrubber
    from ..redact import redact as _freefall_redact
except Exception:  # pragma: no cover
    _freefall_redact = None

MARK = "[redacted]"
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
# 9 or more digits, spaces or dashes between allowed: cards, phones, accounts, IDs.
# Coordinates (at most 4 digits) and short numbers survive.
_LONG_NUMBER = re.compile(r"(?<![\w.])\+?\d(?:[ \-]?\d){8,}(?![\w.])")
_SECRET_FIELD = re.compile(r"(?i)\b(pass(?:word|code|phrase)?|passwd|pwd|pin|secret|token|api[ _-]?key|otp|cvv|cvc)\b")
_KV_SECRET = re.compile(r"(?i)\b(pass(?:word|code)?|passwd|pwd|pin|secret|token|api[_-]?key)(\s*[:=]\s*)(\"?)[^\s\"',;]+")
# Long mixed letter+digit runs look like keys and tokens.
_KEYLIKE = re.compile(r"\b(?=[A-Za-z0-9_\-]{24,}\b)(?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{24,}\b")
# `type in "Password" "hunter2"`: what goes into a secret field.
_TYPE_IN = re.compile(r'(type\s+(?:in|into)\s+"([^"]*)"\s*:?\s*")((?:[^"\\]|\\.)*)(")', re.I)


def redact_text(text: str) -> str:
    if not text:
        return text
    if _freefall_redact is not None:
        text = _freefall_redact(text)
    text = _TYPE_IN.sub(lambda m: m.group(1) + (MARK if _SECRET_FIELD.search(m.group(2)) else m.group(3)) + m.group(4), text)
    text = _KV_SECRET.sub(lambda m: m.group(1) + m.group(2) + m.group(3) + MARK, text)
    text = _EMAIL.sub("[email]", text)
    text = _LONG_NUMBER.sub("[number]", text)
    text = _KEYLIKE.sub(MARK, text)
    return text


def _redact_typed_secrets(step: Step) -> None:
    """A plain `type "..."` right after focusing a secret field is a secret too."""
    lines = step.reply_text.splitlines()
    secret_next = False
    for i, line in enumerate(lines):
        low = line.strip().lower()
        if low.startswith(("focus ", "press ", "click ")) and _SECRET_FIELD.search(line):
            secret_next = True
            continue
        if secret_next and low.startswith("type ") and not low.startswith(("type in", "type into")):
            lines[i] = re.sub(r'"((?:[^"\\]|\\.)*)"', f'"{MARK}"', line, count=1)
        secret_next = False
    step.reply_text = "\n".join(lines) + ("\n" if step.reply_text.endswith("\n") else "")


def redact_task(task: Task) -> Task:
    """A copy with keys, passwords, email addresses and long numbers scrubbed
    from the request, every context and every reply. Actions are parsed again
    from the scrubbed reply; outcomes are kept."""
    t = copy.deepcopy(task)
    t.text = redact_text(t.text)
    t.summary = redact_text(t.summary)
    for s in t.steps:
        s.task = t.text
        s.context_text = redact_text(s.context_text)
        _redact_typed_secrets(s)
        s.reply_text = redact_text(s.reply_text)
        fresh = parse_reply(s.reply_text)
        if len(fresh) == len(s.actions):
            for new, old in zip(fresh, s.actions):
                new.outcome, new.reason = old.outcome, old.reason
                if "box" in old.args:
                    new.args["box"] = old.args["box"]
            s.actions = fresh
        else:  # should not happen: scrubbing keeps the lines
            for a in s.actions:
                a.line = redact_text(a.line)
                a.args = {k: redact_text(v) if isinstance(v, str) else v for k, v in a.args.items()}
        s.rejected = [{"raw": redact_text(r["raw"]), "reason": redact_text(r["reason"])} for r in s.rejected]
    return t


@dataclass
class FilterOptions:
    keep_failures: bool = False  # keep tasks that did not end verified done
    drop_rejected: bool = False  # drop steps with a rejected (or denied) command
    dedupe: bool = False  # drop steps whose state (context + picture) was already seen
    redact: bool = True
    drop_empty: bool = True  # steps with no reply (provider errors, interrupted)


_VOLATILE = re.compile(r"^(Now: .*|It is .*\d{1,2}:\d\d.*)$", re.M)


def state_key(step: Step) -> str:
    """What the model was shown: its context without clock lines, and the pictures' bytes."""
    h = hashlib.sha1(_VOLATILE.sub("", step.context_text).encode("utf-8"))
    for p in step.image_paths:
        try:
            h.update(Path(p).read_bytes())
        except OSError:
            h.update(p.encode())
    return h.hexdigest()


def select(tasks: list[Task], opts: FilterOptions) -> list[Task]:
    """Tasks and steps that pass, redacted when asked. Tasks keep their order;
    a task whose steps all go is dropped."""
    out: list[Task] = []
    seen: set[str] = set()
    for task in tasks:
        if not opts.keep_failures and not task.verified:
            continue
        t = redact_task(task) if opts.redact else copy.deepcopy(task)
        kept: list[Step] = []
        for s in t.steps:
            if opts.drop_empty and not s.reply_text.strip():
                continue
            if opts.drop_rejected and (s.rejected or any(a.outcome in ("rejected", "denied") for a in s.actions)):
                continue
            if opts.dedupe:
                k = state_key(s)
                if k in seen:
                    continue
                seen.add(k)
            kept.append(s)
        if kept:
            t.steps = kept
            out.append(t)
    return out
