"""Compare two result folders: python -m evals.compare <baseline> <candidate> [--json]

Shows overall and per-category deltas (success, median/p90 time, first action),
and every task whose outcome flipped. Only tasks present in both runs are compared.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import stats


def _meta(folder: Path) -> dict:
    try:
        return json.loads((folder / "meta.json").read_text())
    except (OSError, ValueError):
        return {}


def _d(a, b, kind: str) -> str:
    if a is None or b is None:
        return "-"
    d = b - a
    if kind == "pct":
        return f"{100 * d:+.0f} pts"
    return f"{d:+.1f}s"


def compare(a_rows: list[dict], b_rows: list[dict]) -> dict:
    common = {r["task_id"] for r in a_rows} & {r["task_id"] for r in b_rows}
    a_rows = [r for r in a_rows if r["task_id"] in common]
    b_rows = [r for r in b_rows if r["task_id"] in common]
    sa, sb = stats.summarize(a_rows), stats.summarize(b_rows)
    flips = []
    for tid in sorted(common):
        ra, rb = sa["by_task"][tid]["success_rate"], sb["by_task"][tid]["success_rate"]
        if ra != rb:
            flips.append({"task_id": tid, "baseline": ra, "candidate": rb,
                          "kind": "fixed" if (rb or 0) > (ra or 0) else "broke"})
    return {"common_tasks": len(common), "baseline": sa, "candidate": sb, "flips": flips}


def render(res: dict, ma: dict, mb: dict) -> str:
    a, b = res["baseline"], res["candidate"]
    out = [f"# {ma.get('label', 'baseline')} -> {mb.get('label', 'candidate')}  ({res['common_tasks']} common tasks)\n"]
    if ma.get("suite_hash") and mb.get("suite_hash") and ma["suite_hash"] != mb["suite_hash"]:
        out.append(f"WARNING: different task suites ({ma['suite_hash']} vs {mb['suite_hash']}): "
                   "task definitions changed between the runs.\n")
    if ma.get("mode") != mb.get("mode"):
        out.append(f"WARNING: comparing a {ma.get('mode')} run with a {mb.get('mode')} run.\n")
    rows = [("success", "success_rate", "pct"), ("median time", "median_s", "s"), ("p90 time", "p90_s", "s"),
            ("median time (passed)", "median_s_success", "s"), ("median first action", "median_first_action_s", "s"),
            ("p90 first action", "p90_first_action_s", "s")]
    out.append("| metric | baseline | candidate | delta |")
    out.append("|---|---:|---:|---:|")
    for name, key, kind in rows:
        f = stats.fmt_pct if kind == "pct" else stats.fmt_s
        out.append(f"| {name} | {f(a['overall'][key])} | {f(b['overall'][key])} | "
                   f"{_d(a['overall'][key], b['overall'][key], kind)} |")
    out.append("\n| category | success A | success B | delta | median A | median B | delta | first A | first B |")
    out.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for cat in sorted(set(a["by_category"]) | set(b["by_category"])):
        x, y = a["by_category"].get(cat, {}), b["by_category"].get(cat, {})
        out.append(f"| {cat} | {stats.fmt_pct(x.get('success_rate'))} | {stats.fmt_pct(y.get('success_rate'))} | "
                   f"{_d(x.get('success_rate'), y.get('success_rate'), 'pct')} | {stats.fmt_s(x.get('median_s'))} | "
                   f"{stats.fmt_s(y.get('median_s'))} | {_d(x.get('median_s'), y.get('median_s'), 's')} | "
                   f"{stats.fmt_s(x.get('median_first_action_s'))} | {stats.fmt_s(y.get('median_first_action_s'))} |")
    if res["flips"]:
        out.append("\n| task | baseline | candidate | |")
        out.append("|---|---:|---:|---|")
        for fl in res["flips"]:
            out.append(f"| {fl['task_id']} | {stats.fmt_pct(fl['baseline'])} | {stats.fmt_pct(fl['candidate'])} | "
                       f"{fl['kind']} |")
    else:
        out.append("\nNo task changed outcome.")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m evals.compare", description=__doc__)
    p.add_argument("baseline")
    p.add_argument("candidate")
    p.add_argument("--json", action="store_true", help="print JSON instead of tables")
    args = p.parse_args(argv)
    fa, fb = Path(args.baseline), Path(args.candidate)
    for f in (fa, fb):
        if not (f / "results.jsonl").exists():
            print(f"no results.jsonl in {f}", file=sys.stderr)
            return 2
    res = compare(stats.load_rows(fa), stats.load_rows(fb))
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(render(res, _meta(fa), _meta(fb)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
