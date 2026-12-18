"""python -m freefall.trainlog {export,stats,steps} ..."""
from __future__ import annotations

import argparse
import json
import sys

from . import FORMATS, FilterOptions, export, format_stats, read_runs, select, stats, task_dict
from .formats import DEFAULT_HISTORY


def _filters(p: argparse.ArgumentParser) -> None:
    p.add_argument("--runs", nargs="+", required=True, help="session log(s) or folder(s) of *.jsonl")
    p.add_argument("--keep-failures", action="store_true", help="keep tasks that did not end verified done")
    p.add_argument("--drop-rejected", action="store_true", help="drop turns with a rejected or denied command")
    p.add_argument("--dedupe", action="store_true", help="drop turns whose state (context + screenshot) was already seen")
    p.add_argument("--no-redact", action="store_true", help="do not scrub keys, passwords, emails, long numbers")


def _opts(a: argparse.Namespace) -> FilterOptions:
    return FilterOptions(keep_failures=a.keep_failures, drop_rejected=a.drop_rejected, dedupe=a.dedupe, redact=not a.no_redact)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m freefall.trainlog", description="Freefall telemetry -> training data")
    sub = ap.add_subparsers(dest="cmd", required=True)

    ex = sub.add_parser("export", help="write training records")
    ex.add_argument("--format", choices=FORMATS, default="native")
    ex.add_argument("--out", required=True)
    ex.add_argument("--history", type=int, default=DEFAULT_HISTORY, help="turns per native conversation (Freefall starts over after 16)")
    ex.add_argument("--images-dir", help="copy screenshots here, long edge 768 px, and write paths relative to --out")
    ex.add_argument("--no-mask", action="store_true", help="train on failed turns too (by default native marks them loss=false and the other formats leave them out)")
    ex.add_argument("--level", choices=("L1", "L2", "L3"), default="L2", help="opencua: target level")
    _filters(ex)

    st = sub.add_parser("stats", help="counts of tasks, turns, actions by verb, median ttft, success rate")
    st.add_argument("--json", action="store_true")
    st.add_argument("--filtered", action="store_true", help="count what export would keep, not everything read")
    _filters(st)

    dump = sub.add_parser("steps", help="print the parsed steps as JSONL (to check the reader)")
    _filters(dump)

    a = ap.parse_args(argv)
    if a.cmd == "export":
        res = export(a.runs, a.out, a.format, _opts(a), history=a.history, images_dir=a.images_dir,
                     mask_failed=not a.no_mask, level=a.level)
        print(json.dumps(res))
        return 0 if res["records"] else 1
    tasks = read_runs(a.runs)
    if a.cmd == "stats":
        if a.filtered:
            tasks = select(tasks, _opts(a))
        s = stats(tasks)
        print(json.dumps(s, indent=2) if a.json else format_stats(s))
        return 0
    for t in select(tasks, _opts(a)):
        sys.stdout.write(json.dumps(task_dict(t), ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
