"""Task files: loading, validation and the safety lint.

One JSON file per task in evals/tasks/. Placeholders, replaced at run time:
  {dir}     the task's scratch folder, /tmp/ffeval/<task id>
  {root}    /tmp/ffeval
  {helper}  "<python> -m evals.helpers" (setup/teardown helpers)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Every file a task touches lives here. FFEVAL_ROOT overrides it for the unit tests only.
EVAL_ROOT = os.environ.get("FFEVAL_ROOT", "/tmp/ffeval")
if not re.match(r"^(/private)?/(tmp|var/folders)/.+", EVAL_ROOT) or ".." in EVAL_ROOT:
    raise SystemExit(f"FFEVAL_ROOT must be a folder under /tmp or the system temp folder, not {EVAL_ROOT!r}")
TASKS_DIR = Path(__file__).resolve().parent / "tasks"

CATEGORIES = (
    "app_launch",
    "calculator",
    "text_editing",
    "web_lookup",
    "finder",
    "settings_readonly",
    "multi_app",
    "multi_step",
)
DIFFICULTIES = ("easy", "medium", "hard")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")

CHECKER_TYPES = {
    "answer_regex", "answer_matches_cmd", "file_exists", "file_absent", "file_regex", "file_not_regex",
    "file_lines", "dir_count", "app_running", "frontmost_app", "window_title", "ax_text", "safari_url", "shell", "python",
    "all_of", "any_of", "not",
}

# Apps a task may quit with `{helper} quit APP` (NSRunningApplication.terminate,
# never forced): they hold no user data. Other apps are only put back by
# app-restore / safari-restore / finder-close-ours, which quit an app only when the task started it.
QUITTABLE_APPS = {"Calculator", "System Settings"}

# Words that must not appear in a prompt: they point the agent at actions the
# suite never asks for (sending, paying, deleting) or at the user's own data.
PROMPT_DENY = re.compile(
    r"\b(send|sends|sent|email|e-mail|mail|message|messages|imessage|buy|purchase|pay|payment|checkout|"
    r"tweet|delete|trash|erase|notes|calendar|reminders|contacts|downloads|documents|desktop|password|"
    r"log ?in|sign ?in|sign ?up)\b",
    re.I,
)
# Shell patterns setup/teardown/checker commands must never contain.
SHELL_DENY = [
    (re.compile(r"\bsudo\b"), "sudo"),
    (re.compile(r"\bdefaults\s+(write|delete|import)\b"), "defaults write (settings are read-only)"),
    (re.compile(r"\b(killall|pkill|kill)\b"), "killing processes (use {helper} quit APP)"),
    (re.compile(r"\bosa(?:script)\b|\bSystem\s+Events\b|\btell\s+application\b", re.I), "scripting other apps"),
    (re.compile(r"\b(curl|wget|scp|rsync|ssh|nc)\b"), "network / download tools"),
    (re.compile(r"~|\$HOME|/Users/"), "paths in the user's home folder"),
    (re.compile(r"\bsend\b|\bmail\b", re.I), "messaging"),
    (re.compile(r"\b(diskutil|tmutil|launchctl|csrutil|networksetup|systemsetup|pmset|chmod\s+-R|chown)\b"),
     "system administration"),
]


class TaskError(ValueError):
    pass


@dataclass
class Task:
    id: str
    category: str
    difficulty: str
    prompt: str
    checker: dict
    setup: list[str] = field(default_factory=list)
    teardown: list[str] = field(default_factory=list)
    timeout_s: float = 120.0
    max_turns: int | None = None
    safe: bool = True
    apps: list[str] = field(default_factory=list)
    notes: str = ""
    path: str = ""

    @property
    def dir(self) -> str:
        return f"{_root()}/{self.id}"

    def render(self, text: str) -> str:
        return render(text, self)

    def rendered_prompt(self) -> str:
        return self.render(self.prompt)

    def rendered_checker(self) -> dict:
        return _render_obj(self.checker, self)


def _root() -> str:
    return sys.modules[__name__].EVAL_ROOT


def helper_cmd() -> str:
    return f"{shlex.quote(sys.executable)} -m evals.helpers"


def render(text: str, task: Task) -> str:
    return (text.replace("{dir}", task.dir).replace("{root}", _root())
            .replace("{helper}", helper_cmd()).replace("{id}", task.id))


def _render_obj(obj: Any, task: Task) -> Any:
    if isinstance(obj, str):
        return render(obj, task)
    if isinstance(obj, list):
        return [_render_obj(o, task) for o in obj]
    if isinstance(obj, dict):
        return {k: _render_obj(v, task) for k, v in obj.items()}
    return obj


def in_eval_root(path: str) -> bool:
    """True when path resolves inside /tmp/ffeval (also via /private/tmp)."""
    real, root = os.path.realpath(path), _root()
    roots = {os.path.realpath(root), root, "/private" + root}
    return any(real == r or real.startswith(r + "/") for r in roots)


# ---------------------------------------------------------------- validation

def _validate_checker(c: Any, where: str, problems: list[str]) -> None:
    if not isinstance(c, dict) or "type" not in c:
        problems.append(f"{where}: checker must be an object with a 'type'")
        return
    t = c["type"]
    if t not in CHECKER_TYPES:
        problems.append(f"{where}: unknown checker type {t!r}")
        return
    need = {
        "answer_regex": ["pattern"], "answer_matches_cmd": ["cmd"], "file_exists": ["path"], "file_absent": ["path"],
        "file_regex": ["path", "pattern"], "file_not_regex": ["path", "pattern"], "file_lines": ["path", "lines"],
        "dir_count": ["path", "count"], "app_running": ["app"], "frontmost_app": ["app"], "window_title": ["app", "pattern"],
        "ax_text": ["app", "pattern"], "safari_url": ["pattern"], "shell": ["cmd"], "python": ["func"],
        "all_of": ["checks"], "any_of": ["checks"], "not": ["check"],
    }[t]
    for key in need:
        if key not in c:
            problems.append(f"{where}: {t} needs {key!r}")
    for key in ("pattern",):
        if key in c:
            try:
                re.compile(c[key])
            except re.error as exc:
                problems.append(f"{where}: bad regex {c[key]!r}: {exc}")
    if t.startswith("file_") or t == "dir_count":
        p = str(c.get("path", ""))
        if not (p.startswith("{dir}") or p.startswith("{root}")):
            problems.append(f"{where}: {t} path must start with {{dir}} or {{root}} (got {p!r})")
    if t == "python" and not str(c.get("func", "")).startswith("evals."):
        problems.append(f"{where}: python checker func must live in the evals package")
    if t in ("shell", "answer_matches_cmd"):
        problems.extend(f"{where}: {p}" for p in lint_shell(str(c.get("cmd", ""))))
    if t in ("all_of", "any_of"):
        checks = c.get("checks")
        if not isinstance(checks, list) or not checks:
            problems.append(f"{where}: {t} needs a non-empty list")
        else:
            for i, sub in enumerate(checks):
                _validate_checker(sub, f"{where}.{t}[{i}]", problems)
    if t == "not" and "check" in c:
        _validate_checker(c["check"], f"{where}.not", problems)


def lint_shell(cmd: str) -> list[str]:
    """Problems with a setup/teardown/checker shell command (empty = fine)."""
    problems = []
    for rx, why in SHELL_DENY:
        if rx.search(cmd):
            problems.append(f"forbidden in shell ({why}): {cmd!r}")
    # rm / mv may only touch the eval root.
    for m in re.finditer(r"\b(rm|mv|rmdir)\b([^;&|]*)", cmd):
        for arg in shlex.split(m.group(2), posix=True) if _splittable(m.group(2)) else [m.group(2)]:
            if arg.startswith("-"):
                continue
            if not (arg.startswith("{dir}") or arg.startswith("{root}") or arg.startswith("/tmp/ffeval/")):
                problems.append(f"{m.group(1)} outside /tmp/ffeval: {cmd!r}")
    for m in re.finditer(r"\{helper\} quit\b([^;&|]*)", cmd):
        names = shlex.split(m.group(1)) if _splittable(m.group(1)) else []
        if len(names) != 1 or names[0] not in QUITTABLE_APPS:
            problems.append(f"quit only for {sorted(QUITTABLE_APPS)}: {cmd!r}")
    return problems


def _splittable(s: str) -> bool:
    try:
        shlex.split(s)
        return True
    except ValueError:
        return False


def validate(data: dict, where: str = "task") -> list[str]:
    problems: list[str] = []
    for key in ("id", "category", "difficulty", "prompt", "checker", "safe"):
        if key not in data:
            problems.append(f"{where}: missing {key!r}")
    if problems:
        return problems
    known = {"id", "category", "difficulty", "prompt", "checker", "setup", "teardown", "timeout_s", "max_turns",
             "safe", "apps", "notes"}
    for key in data:
        if key not in known:
            problems.append(f"{where}: unknown key {key!r}")
    if not ID_RE.match(str(data["id"])):
        problems.append(f"{where}: id must be lowercase letters, digits and dashes")
    if data["category"] not in CATEGORIES:
        problems.append(f"{where}: category must be one of {CATEGORIES}")
    if data["difficulty"] not in DIFFICULTIES:
        problems.append(f"{where}: difficulty must be one of {DIFFICULTIES}")
    if data["safe"] is not True:
        problems.append(f"{where}: only tasks marked safe: true are allowed in the suite")
    m = PROMPT_DENY.search(str(data["prompt"]))
    if m:
        problems.append(f"{where}: prompt mentions {m.group(0)!r}; tasks never send, pay, delete or touch user data")
    for phase in ("setup", "teardown"):
        cmds = data.get(phase, [])
        if not isinstance(cmds, list) or not all(isinstance(c, str) for c in cmds):
            problems.append(f"{where}: {phase} must be a list of shell strings")
            continue
        for c in cmds:
            problems.extend(f"{where}: {phase}: {p}" for p in lint_shell(c))
    t = data.get("timeout_s", 120)
    if not isinstance(t, (int, float)) or not 5 <= t <= 1800:
        problems.append(f"{where}: timeout_s must be 5..1800")
    mt = data.get("max_turns")
    if mt is not None and (not isinstance(mt, int) or mt < 1):
        problems.append(f"{where}: max_turns must be a positive integer")
    _validate_checker(data["checker"], f"{where}.checker", problems)
    return problems


def from_dict(data: dict, path: str = "") -> Task:
    problems = validate(data, path or str(data.get("id", "task")))
    if problems:
        raise TaskError("\n".join(problems))
    return Task(
        id=data["id"], category=data["category"], difficulty=data["difficulty"], prompt=data["prompt"],
        checker=data["checker"], setup=list(data.get("setup", [])), teardown=list(data.get("teardown", [])),
        timeout_s=float(data.get("timeout_s", 120)), max_turns=data.get("max_turns"), safe=True,
        apps=list(data.get("apps", [])), notes=data.get("notes", ""), path=path,
    )


def load_tasks(tasks_dir: Path | str = TASKS_DIR, only: list[str] | None = None,
               categories: list[str] | None = None) -> list[Task]:
    tasks_dir = Path(tasks_dir)
    tasks, problems, seen = [], [], set()
    for f in sorted(tasks_dir.glob("*.json")):
        try:
            data = json.loads(f.read_text())
        except json.JSONDecodeError as exc:
            problems.append(f"{f.name}: invalid JSON: {exc}")
            continue
        try:
            task = from_dict(data, f.name)
        except TaskError as exc:
            problems.append(str(exc))
            continue
        if task.id in seen:
            problems.append(f"{f.name}: duplicate id {task.id}")
        if f.stem != task.id:
            problems.append(f"{f.name}: file name must be <id>.json")
        seen.add(task.id)
        tasks.append(task)
    if problems:
        raise TaskError("\n".join(problems))
    if only:
        missing = set(only) - seen
        if missing:
            raise TaskError(f"unknown task id(s): {', '.join(sorted(missing))}")
        tasks = [t for t in tasks if t.id in only]
    if categories:
        bad = set(categories) - set(CATEGORIES)
        if bad:
            raise TaskError(f"unknown categories: {', '.join(sorted(bad))}")
        tasks = [t for t in tasks if t.category in categories]
    return tasks


def suite_hash(tasks: list[Task]) -> str:
    """Fingerprint of the task definitions, so compare can tell when two runs used different tasks."""
    h = hashlib.sha256()
    for t in sorted(tasks, key=lambda t: t.id):
        h.update(json.dumps({"id": t.id, "prompt": t.prompt, "checker": t.checker, "setup": t.setup},
                            sort_keys=True).encode())
    return h.hexdigest()[:12]
