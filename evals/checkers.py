"""Checkers: decide success from real state after a run. All of them are read-only.

A checker is a dict with a "type"; see README.md for the list. check() returns
(ok, detail). Shell commands go through Ctx.sh and screen reads (AppKit and Accessibility,
see macos.py) through Ctx.mac, so tests can stub both. Nothing scripts another app.
"""
from __future__ import annotations

import glob as _glob
import importlib
import re
import subprocess
from dataclasses import dataclass, field
from typing import Any, Callable

from .tasks import in_eval_root

ShellFn = Callable[[str, float], "tuple[int, str]"]


def real_sh(cmd: str, timeout: float = 15.0) -> tuple[int, str]:
    try:
        p = subprocess.run(["/bin/sh", "-c", cmd], capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr if p.returncode else "")
    except subprocess.TimeoutExpired:
        return 124, "timed out"


@dataclass
class Ctx:
    answer: str = ""
    stdout: str = ""
    task_dir: str = ""
    sh: ShellFn = field(default=real_sh)
    mac: Any = None  # defaults to evals.macos.Mac

    def screen(self):
        if self.mac is None:
            from .macos import Mac

            self.mac = Mac
        return self.mac


def _flags(c: dict) -> int:
    return 0 if c.get("case_sensitive") else re.I


def _files(path: str) -> list[str]:
    paths = sorted(_glob.glob(path)) if any(ch in path for ch in "*?[") else [path]
    bad = [p for p in paths if not in_eval_root(p)]
    if bad:
        raise PermissionError(f"checker may only read inside /tmp/ffeval: {bad[0]}")
    return paths


def _read(path: str) -> str | None:
    for p in _files(path):
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                return f.read()
        except (FileNotFoundError, IsADirectoryError):
            continue
    return None


def read_text(path: str) -> str | None:
    """File text, with RTF control words stripped so TextEdit's default format also checks."""
    text = _read(path)
    if text is not None and text.lstrip().startswith("{\\rtf"):
        text = rtf_to_text(text)
    return text


def rtf_to_text(rtf: str) -> str:
    out = re.sub(r"\\par[d]?\b ?|\\line\b ?", "\n", rtf)
    out = re.sub(r"\{\\\*[^{}]*\}", "", out)
    out = re.sub(r"\{\\(fonttbl|colortbl|expandedcolortbl|info|stylesheet)[^{}]*(\{[^{}]*\}[^{}]*)*\}", "", out)
    out = re.sub(r"\\'([0-9a-f]{2})", lambda m: bytes.fromhex(m.group(1)).decode("latin-1"), out)
    out = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", out)
    out = out.replace("\\\n", "\n").replace("{", "").replace("}", "")
    return out.strip()


def check(c: dict, ctx: Ctx) -> tuple[bool, str]:
    try:
        return _check(c, ctx)
    except Exception as exc:  # a broken checker fails the task, never the suite
        return False, f"{c.get('type')}: checker error: {type(exc).__name__}: {exc}"


def _check(c: dict, ctx: Ctx) -> tuple[bool, str]:
    t = c["type"]
    if t == "answer_regex":
        src = ctx.stdout if c.get("source") == "stdout" else ctx.answer
        ok = re.search(c["pattern"], src or "", _flags(c)) is not None
        return ok, f"answer {'matches' if ok else 'does not match'} /{c['pattern']}/ (answer: {_short(ctx.answer)})"
    if t == "answer_matches_cmd":
        code, out = ctx.sh(c["cmd"], 15)
        truth = out.strip().splitlines()[0].strip() if out.strip() else ""
        if code != 0 or not truth:
            return False, f"truth command failed ({code}): {_short(out)}"
        if "map" in c:  # truth value -> regex the answer must match
            if truth not in c["map"]:
                return False, f"truth {truth!r} not in map {sorted(c['map'])}"
            pattern = c["map"][truth]
        else:
            pattern = c.get("pattern", r"(?<![\w.]){truth}(?![\w])").replace("{truth}", re.escape(truth))
        ok = re.search(pattern, ctx.answer or "", _flags(c)) is not None
        return ok, f"truth {truth!r}; answer {'matches' if ok else 'does not match'} (answer: {_short(ctx.answer)})"
    if t == "file_exists":
        hits = [p for p in _files(c["path"]) if _exists(p)]
        return bool(hits), f"{c['path']}: {'exists' if hits else 'missing'}"
    if t == "file_absent":
        hits = [p for p in _files(c["path"]) if _exists(p)]
        return not hits, f"{c['path']}: {'still there' if hits else 'absent'}"
    if t in ("file_regex", "file_not_regex"):
        text = read_text(c["path"])
        if text is None:
            return False, f"{c['path']}: missing"
        n = len(re.findall(c["pattern"], text, _flags(c) | re.M))
        if t == "file_not_regex":
            return n == 0, f"{c['path']}: /{c['pattern']}/ found {n}x"
        want = c.get("count")
        ok = n == want if want is not None else n > 0
        return ok, f"{c['path']}: /{c['pattern']}/ found {n}x" + (f" (want {want})" if want is not None else "")
    if t == "file_lines":
        text = read_text(c["path"])
        if text is None:
            return False, f"{c['path']}: missing"
        got = [ln.strip() for ln in text.splitlines() if ln.strip()]
        ok = got == [ln.strip() for ln in c["lines"]]
        return ok, f"{c['path']}: lines {'match' if ok else 'differ'}: {got[:8]}"
    if t == "dir_count":
        import os
        (path,) = _files(c["path"])
        if not os.path.isdir(path):
            return False, f"{path}: not a folder"
        names = [n for n in os.listdir(path) if not n.startswith(".")]
        if c.get("glob"):
            import fnmatch
            names = [n for n in names if fnmatch.fnmatch(n, c["glob"])]
        return len(names) == c["count"], f"{path}: {len(names)} entries (want {c['count']})"
    if t == "app_running":
        ok = bool(ctx.screen().running(c["app"]))
        return ok, f"{c['app']}: {'running' if ok else 'not running'}"
    if t == "frontmost_app":
        front = ctx.screen().frontmost() or ""
        return front == c["app"], f"frontmost: {front!r} (want {c['app']!r})"
    if t == "window_title":
        titles = ctx.screen().window_titles(c["app"]) or []
        ok = any(re.search(c["pattern"], t_ or "", _flags(c)) for t_ in titles)
        return ok, f"{c['app']} windows: {_short(', '.join(titles))}"
    if t == "ax_text":
        text = ctx.screen().window_text(c["app"]) or ""
        ok = re.search(c["pattern"], text, _flags(c)) is not None
        return ok, f"{c['app']} text {'matches' if ok else 'does not match'} /{c['pattern']}/: {_short(text)}"
    if t == "safari_url":
        urls = ctx.screen().safari_urls() or []
        ok = any(re.search(c["pattern"], u, _flags(c)) for u in urls)
        return ok, f"Safari pages {'include' if ok else 'lack'} /{c['pattern']}/: {_short(', '.join(urls))}"
    if t == "shell":
        code, out = ctx.sh(c["cmd"], float(c.get("timeout_s", 15)))
        ok = code == int(c.get("exit", 0))
        if ok and c.get("stdout_regex"):
            ok = re.search(c["stdout_regex"], out, _flags(c)) is not None
        return ok, f"shell exit {code}: {_short(out)}"
    if t == "python":
        mod, _, fn = c["func"].partition(":")
        func = getattr(importlib.import_module(mod), fn)
        res = func(ctx, **c.get("args", {}))
        return (res, c["func"]) if isinstance(res, bool) else (bool(res[0]), str(res[1]))
    if t == "all_of":
        details = []
        for sub in c["checks"]:
            ok, d = check(sub, ctx)
            details.append(("ok " if ok else "FAIL ") + d)
            if not ok:
                return False, "; ".join(details)
        return True, "; ".join(details)
    if t == "any_of":
        details = []
        for sub in c["checks"]:
            ok, d = check(sub, ctx)
            details.append(("ok " if ok else "no ") + d)
            if ok:
                return True, "; ".join(details)
        return False, "; ".join(details)
    if t == "not":
        ok, d = check(c["check"], ctx)
        return not ok, f"not({d})"
    raise ValueError(f"unknown checker type {t}")


def _exists(p: str) -> bool:
    import os
    return os.path.exists(p)


def _q(s: str) -> str:
    import shlex
    return shlex.quote(s)


def _short(s: str, n: int = 160) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"
