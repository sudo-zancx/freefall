"""Counts over read tasks: what a training set would be made of."""
from __future__ import annotations

from collections import Counter
from statistics import median

from .reader import Task


def stats(tasks: list[Task]) -> dict:
    steps = [s for t in tasks for s in t.steps]
    verbs: Counter[str] = Counter()
    outcomes: Counter[str] = Counter()
    for s in steps:
        for a in s.actions:
            verbs[a.verb] += 1
            outcomes[a.outcome] += 1
    ttft = [s.ttft_ms for s in steps if isinstance(s.ttft_ms, (int, float))]
    out_tok = [s.output_tokens for s in steps if isinstance(s.output_tokens, int)]
    in_tok = [s.input_tokens for s in steps if isinstance(s.input_tokens, int)]
    verified = sum(1 for t in tasks if t.verified)
    return {
        "sessions": len({t.session for t in tasks}),
        "tasks": len(tasks),
        "verified_tasks": verified,
        "success_rate": round(verified / len(tasks), 4) if tasks else None,
        "status": dict(Counter(t.status for t in tasks).most_common()),
        "turns": len(steps),
        "turns_with_images": sum(1 for s in steps if s.image_paths),
        "turn_outcomes": dict(Counter(s.outcome for s in steps).most_common()),
        "actions": sum(verbs.values()),
        "actions_by_verb": dict(verbs.most_common()),
        "action_outcomes": dict(outcomes.most_common()),
        "median_ttft_ms": round(median(ttft), 1) if ttft else None,
        "median_input_tokens": median(in_tok) if in_tok else None,
        "median_output_tokens": median(out_tok) if out_tok else None,
    }


def format_stats(st: dict) -> str:
    rate = "-" if st["success_rate"] is None else f"{100 * st['success_rate']:.1f}%"
    lines = [
        f"sessions        {st['sessions']}",
        f"tasks           {st['tasks']}  (verified done {st['verified_tasks']}, success rate {rate})",
        f"status          " + ", ".join(f"{k} {v}" for k, v in st["status"].items()),
        f"turns           {st['turns']}  (with screenshots {st['turns_with_images']})",
        f"turn outcomes   " + ", ".join(f"{k} {v}" for k, v in st["turn_outcomes"].items()),
        f"actions         {st['actions']}",
        f"action outcomes " + ", ".join(f"{k} {v}" for k, v in st["action_outcomes"].items()),
        f"median ttft     {'-' if st['median_ttft_ms'] is None else str(st['median_ttft_ms']) + ' ms'}",
        f"median tokens   in {st['median_input_tokens'] or '-'}, out {st['median_output_tokens'] or '-'}",
        "actions by verb",
    ]
    lines += [f"  {k:<12}{v}" for k, v in st["actions_by_verb"].items()]
    return "\n".join(lines)
