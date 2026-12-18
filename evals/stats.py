"""Summary numbers from results.jsonl rows."""
from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path


def quantile(xs: list[float], q: float) -> float | None:
    """Linear-interpolated quantile (q in 0..1); None for no data."""
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    pos = (len(xs) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def median(xs):
    return quantile(xs, 0.5)


def p90(xs):
    return quantile(xs, 0.9)


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def group_stats(rows: list[dict]) -> dict:
    ok = [r for r in rows if r.get("success")]
    times = [r.get("time_s") for r in rows]
    ok_times = [r.get("time_s") for r in ok]
    ttfa = [r.get("first_action_s") for r in rows]
    return {
        "runs": len(rows),
        "passed": len(ok),
        "success_rate": len(ok) / len(rows) if rows else None,
        "median_s": median(times),
        "p90_s": p90(times),
        "median_s_success": median(ok_times),
        "p90_s_success": p90(ok_times),
        "median_first_action_s": median(ttfa),
        "p90_first_action_s": p90(ttfa),
        "mean_turns": _mean([r.get("turns") for r in rows]),
        "mean_commands": _mean([r.get("commands") for r in rows]),
        "timeouts": sum(1 for r in rows if r.get("timed_out")),
        "harness_errors": sum(1 for r in rows if r.get("status") in ("harness_error", "no_result", "setup_failed")),
    }


def summarize(rows: list[dict]) -> dict:
    by_cat, by_diff, by_task = defaultdict(list), defaultdict(list), defaultdict(list)
    for r in rows:
        by_cat[r["category"]].append(r)
        by_diff[r.get("difficulty", "?")].append(r)
        by_task[r["task_id"]].append(r)
    tasks = {tid: group_stats(rs) for tid, rs in sorted(by_task.items())}
    all_pass = sum(1 for rs in by_task.values() if all(r.get("success") for r in rs))
    any_pass = sum(1 for rs in by_task.values() if any(r.get("success") for r in rs))
    overall = group_stats(rows)
    overall["tasks"] = len(by_task)
    overall["tasks_all_repeats_pass"] = all_pass  # pass^k: solved on every repeat
    overall["tasks_any_repeat_pass"] = any_pass  # pass@k: solved at least once
    return {
        "overall": overall,
        "by_category": {k: group_stats(v) for k, v in sorted(by_cat.items())},
        "by_difficulty": {k: group_stats(v) for k, v in sorted(by_diff.items())},
        "by_task": tasks,
    }


def load_rows(folder: Path | str) -> list[dict]:
    path = Path(folder) / "results.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def fmt_s(x) -> str:
    return "-" if x is None else f"{x:.1f}s"


def fmt_pct(x) -> str:
    return "-" if x is None else f"{100 * x:.0f}%"


def render_table(summary: dict, meta: dict | None = None) -> str:
    out = []
    if meta:
        out.append(f"# Freefall eval: {meta.get('label')}  ({meta.get('mode')}, {meta.get('started_at')})\n")
        out.append(f"suite {meta.get('suite_hash')}, {meta.get('n_tasks')} tasks x {meta.get('repeat')} repeat(s), "
                   f"freefall {meta.get('freefall_commit') or '?'}\n")
    o = summary["overall"]
    out.append(f"**Success {fmt_pct(o['success_rate'])}** ({o['passed']}/{o['runs']} runs; "
               f"{o['tasks_all_repeats_pass']}/{o['tasks']} tasks pass every repeat, "
               f"{o['tasks_any_repeat_pass']}/{o['tasks']} pass at least once)  \n")
    out.append(f"time median {fmt_s(o['median_s'])}, p90 {fmt_s(o['p90_s'])} | successful runs median "
               f"{fmt_s(o['median_s_success'])}, p90 {fmt_s(o['p90_s_success'])} | first action median "
               f"{fmt_s(o['median_first_action_s'])}, p90 {fmt_s(o['p90_first_action_s'])} | "
               f"timeouts {o['timeouts']}, harness errors {o['harness_errors']}\n")
    for title, key in (("Category", "by_category"), ("Difficulty", "by_difficulty")):
        out.append(f"\n| {title} | runs | success | median | p90 | first action | turns | cmds |")
        out.append("|---|---:|---:|---:|---:|---:|---:|---:|")
        for name, s in summary[key].items():
            out.append(f"| {name} | {s['runs']} | {fmt_pct(s['success_rate'])} | {fmt_s(s['median_s'])} | "
                       f"{fmt_s(s['p90_s'])} | {fmt_s(s['median_first_action_s'])} | "
                       f"{_n(s['mean_turns'])} | {_n(s['mean_commands'])} |")
    out.append("\n| Task | runs | success | median | first action |")
    out.append("|---|---:|---:|---:|---:|")
    for name, s in summary["by_task"].items():
        out.append(f"| {name} | {s['runs']} | {fmt_pct(s['success_rate'])} | {fmt_s(s['median_s'])} | "
                   f"{fmt_s(s['median_first_action_s'])} |")
    return "\n".join(out) + "\n"


def _n(x) -> str:
    return "-" if x is None else f"{x:.1f}"
