"""Run the Freefall eval suite against one model build.

  FREEFALL_EVAL_LIVE=1 python -m evals.run --model-label qwen4-lora-v7 [--only id,...] [--repeat N]
  python -m evals.run --model-label smoke --dry          # dry-run: nothing is injected
  python -m evals.run --list

Writes evals/results/<timestamp>-<label>/: results.jsonl, summary.json, summary.md,
meta.json and logs/<task>-r<k>.txt (the CLI's stdout).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import checkers, stats
from .parse import CMD_RE, LINE_RE, REFLEX_RE, parse_output
from . import tasks as _tasks
from .tasks import CATEGORIES, TASKS_DIR, Task, TaskError, in_eval_root, load_tasks, suite_hash

PROJECT = Path(__file__).resolve().parent.parent
RESULTS = Path(__file__).resolve().parent / "results"
LIVE_ENV = "FREEFALL_EVAL_LIVE"


def default_freefall_cmd() -> list[str]:
    return [sys.executable, "-m", "freefall.cli"]


def slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", s).strip("-")[:60] or "model"


def shell_env(task: Task) -> dict:
    env = dict(os.environ)
    env.update(FFEVAL_DIR=task.dir, FFEVAL_ROOT=_tasks.EVAL_ROOT, FFEVAL_TASK=task.id, FFEVAL_PY=sys.executable)
    return env


def run_shell(cmds: list[str], task: Task, timeout: float = 60.0) -> tuple[bool, str]:
    log = []
    for raw in cmds:
        cmd = task.render(raw)
        try:
            p = subprocess.run(["/bin/sh", "-c", cmd], cwd=PROJECT, env=shell_env(task), capture_output=True,
                               text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return False, "\n".join(log + [f"$ {raw}\n  timed out"])
        log.append(f"$ {raw}\n{p.stdout}{p.stderr}".rstrip())
        if p.returncode != 0:
            return False, "\n".join(log + [f"  exit {p.returncode}"])
    return True, "\n".join(log)


def reset_dir(task: Task) -> None:
    if not in_eval_root(task.dir) or task.dir.rstrip("/") == _tasks.EVAL_ROOT.rstrip("/"):
        raise RuntimeError(f"refusing to reset {task.dir}")
    shutil.rmtree(task.dir, ignore_errors=True)
    os.makedirs(task.dir, exist_ok=True)


def freefall_argv(task: Task, args, runs_dir: Path) -> list[str]:
    base = shlex.split(args.freefall_cmd) if args.freefall_cmd else default_freefall_cmd()
    argv = base + ["run", "--text", task.rendered_prompt(), "--runs-dir", str(runs_dir)]
    argv += ["--dry-run"] if args.dry else ["--live", "--yes-live"]
    max_turns = args.max_turns or task.max_turns
    if max_turns:
        argv += ["--max-turns", str(max_turns)]
    for flag in ("provider", "decider", "config"):
        if getattr(args, flag):
            argv += [f"--{flag}", getattr(args, flag)]
    for extra in args.freefall_arg or []:
        argv += shlex.split(extra)
    return argv


def run_agent(argv: list[str], timeout: float, log_path: Path) -> dict:
    """Run the CLI, stream its output to log_path, stop it politely on timeout."""
    t0 = time.monotonic()
    lines: list[tuple[float, str]] = []
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    proc = subprocess.Popen(argv, cwd=PROJECT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, text=True, bufsize=1, env=env, start_new_session=True)

    def pump():
        with open(log_path, "w") as log:
            for line in proc.stdout:  # type: ignore[union-attr]
                lines.append((time.monotonic() - t0, line.rstrip("\n")))
                log.write(line)
                log.flush()

    th = threading.Thread(target=pump, daemon=True)
    th.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        stop(proc)
    except KeyboardInterrupt:
        stop(proc)
        raise
    th.join(timeout=5)
    wall = time.monotonic() - t0
    wall_first = None
    for t, line in lines:
        m = LINE_RE.match(line)
        if m and (CMD_RE.match(m.group(2)) or (REFLEX_RE.match(m.group(2)) and not m.group(2).startswith("result:"))):
            wall_first = t
            break
    return {"stdout": "\n".join(l for _, l in lines), "exit_code": proc.returncode, "timed_out": timed_out,
            "wall_s": round(wall, 3), "wall_first_action_s": None if wall_first is None else round(wall_first, 3)}


def stop(proc: subprocess.Popen) -> None:
    """Ctrl+C first (Freefall releases held keys on it), then SIGTERM, then SIGKILL."""
    for sig, wait in ((signal.SIGINT, 10), (signal.SIGTERM, 5), (signal.SIGKILL, 5)):
        if proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def run_task(task: Task, k: int, args, out: Path) -> dict:
    row = {"task_id": task.id, "category": task.category, "difficulty": task.difficulty, "repeat": k,
           "label": args.model_label, "mode": "dry" if args.dry else "live",
           "started_at": _dt.datetime.now().isoformat(timespec="seconds")}
    with_setup = not args.dry or args.with_setup
    setup_log = ""
    try:
        reset_dir(task)
        if with_setup:
            ok, setup_log = run_shell(task.setup, task)
            if not ok:
                row.update(status="setup_failed", success=False, check_detail="setup failed", setup_log=setup_log,
                           time_s=None, wall_s=None, first_action_s=None, turns=0, commands=0)
                return row
        log_path = out / "logs" / f"{task.id}-r{k}.txt"
        agent = run_agent(freefall_argv(task, args, out / "runs"), task.timeout_s, log_path)
        p = parse_output(agent["stdout"])
        status = "timeout_harness" if agent["timed_out"] and p.status in ("no_result", "harness_error") else p.status
        row.update(status=status, exit_code=agent["exit_code"], timed_out=agent["timed_out"],
                   wall_s=agent["wall_s"], wall_first_action_s=agent["wall_first_action_s"],
                   time_s=p.total_s if p.total_s is not None else agent["wall_s"],
                   first_action_s=p.first_action_s, first_model_cmd_s=p.first_model_cmd_s,
                   first_turn_s=p.first_turn_s, turns=p.turns, commands=p.commands, no_model=p.no_model,
                   answer=p.answer, error=p.error or p.harness_error,
                   cmds=[{"t": c.t, "id": f"{c.turn}.{c.index}", "text": c.text, "model": c.model} for c in p.cmds],
                   log=str(log_path.relative_to(out)))
        if with_setup:
            ctx = checkers.Ctx(answer=p.answer, stdout=agent["stdout"], task_dir=task.dir)
            ok, detail = checkers.check(task.rendered_checker(), ctx)
        else:
            ok, detail = False, "not checked (dry run without --with-setup)"
        row.update(success=bool(ok) and status not in ("harness_error", "timeout_harness"), check_detail=detail)
        return row
    finally:
        if with_setup and task.teardown:
            ok, log = run_shell(task.teardown, task)
            if not ok:
                row["teardown_error"] = log[-500:]
            left = [ln.split("LEFT_OPEN:", 1)[1].strip() for ln in log.splitlines() if "LEFT_OPEN:" in ln]
            if left:
                row["left_open"] = left  # windows teardown could not close without input events


def git_commit() -> str | None:
    try:
        p = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=PROJECT, capture_output=True, text=True,
                           timeout=5)
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "src"], cwd=PROJECT, capture_output=True,
                               text=True, timeout=5).stdout.strip()
        return (p.stdout.strip() + ("+dirty" if dirty else "")) if p.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m evals.run", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model-label", help="name of the model build under test (goes in the results folder name)")
    p.add_argument("--only", help="comma list of task ids")
    p.add_argument("--category", help=f"comma list of categories: {', '.join(CATEGORIES)}")
    p.add_argument("--repeat", type=int, default=1, help="runs per task (default 1)")
    p.add_argument("--dry", action="store_true", help="run freefall with --dry-run: nothing is injected")
    p.add_argument("--with-setup", action="store_true", help="with --dry: still run setup, checkers and teardown")
    p.add_argument("--provider", help="passed to freefall run --provider (e.g. a local OpenAI-compatible server)")
    p.add_argument("--decider", help="passed to freefall run --decider")
    p.add_argument("--config", help="passed to freefall run --config (TOML)")
    p.add_argument("--max-turns", type=int, help="override every task's max_turns")
    p.add_argument("--freefall-arg", action="append", help="extra argument string for freefall run (repeatable)")
    p.add_argument("--freefall-cmd", help="command that runs the CLI (default: this python -m freefall.cli)")
    p.add_argument("--tasks-dir", default=str(TASKS_DIR))
    p.add_argument("--out", help="results folder (default evals/results/<timestamp>-<label>)")
    p.add_argument("--pause", type=float, default=2.0, help="seconds between tasks (default 2)")
    p.add_argument("--list", action="store_true", help="list tasks and exit")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        tasks = load_tasks(args.tasks_dir, only=args.only.split(",") if args.only else None,
                           categories=args.category.split(",") if args.category else None)
    except TaskError as exc:
        print(f"task errors:\n{exc}", file=sys.stderr)
        return 2
    if args.list:
        for t in tasks:
            print(f"{t.id:<32} {t.category:<18} {t.difficulty:<7} {t.rendered_prompt()}")
        print(f"\n{len(tasks)} tasks")
        return 0
    if not args.model_label:
        print("--model-label is required", file=sys.stderr)
        return 2
    if not tasks:
        print("no tasks selected", file=sys.stderr)
        return 2
    if not args.dry and os.environ.get(LIVE_ENV) != "1":
        print(f"refusing to run live: the suite takes over the screen, mouse and keyboard for "
              f"~{sum(t.timeout_s for t in tasks) * args.repeat / 60:.0f} min at most.\n"
              f"Set {LIVE_ENV}=1 to confirm, or pass --dry for a dry run. Esc twice stops the current task.",
              file=sys.stderr)
        return 2

    started = _dt.datetime.now()
    out = Path(args.out) if args.out else RESULTS / f"{started:%Y%m%d-%H%M%S}-{slug(args.model_label)}"
    (out / "logs").mkdir(parents=True, exist_ok=True)
    (out / "runs").mkdir(exist_ok=True)
    meta = {"label": args.model_label, "mode": "dry" if args.dry else "live",
            "started_at": started.isoformat(timespec="seconds"), "suite_hash": suite_hash(tasks),
            "n_tasks": len(tasks), "repeat": args.repeat, "task_ids": [t.id for t in tasks],
            "freefall_commit": git_commit(), "provider": args.provider, "decider": args.decider,
            "config": args.config, "freefall_args": args.freefall_arg or [], "max_turns": args.max_turns,
            "macos": platform.mac_ver()[0], "python": platform.python_version()}
    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    print(f"results -> {out}")

    rows: list[dict] = []
    total = len(tasks) * args.repeat
    interrupted = False
    with open(out / "results.jsonl", "a") as f:
        try:
            for k in range(1, args.repeat + 1):
                for t in tasks:
                    n = len(rows) + 1
                    print(f"[{n}/{total}] {t.id} (r{k}) ...", end=" ", flush=True)
                    row = run_task(t, k, args, out)
                    rows.append(row)
                    f.write(json.dumps(row) + "\n")
                    f.flush()
                    mark = "PASS" if row.get("success") else "FAIL"
                    print(f"{mark} {row.get('status')} {stats.fmt_s(row.get('time_s'))} "
                          f"first {stats.fmt_s(row.get('first_action_s'))} | {row.get('check_detail', '')[:100]}")
                    if n < total and args.pause > 0:
                        time.sleep(args.pause)
        except KeyboardInterrupt:
            interrupted = True
            print("\ninterrupted; writing the summary of the runs so far")
    meta["finished_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    meta["interrupted"] = interrupted
    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    summary = stats.summarize(rows) if rows else {}
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    if rows:
        table = stats.render_table(summary, meta)
        (out / "summary.md").write_text(table)
        print("\n" + table)
    print(f"results: {out}")
    return 130 if interrupted else 0


if __name__ == "__main__":
    sys.exit(main())
