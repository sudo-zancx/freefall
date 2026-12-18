"""Turn Freefall telemetry logs (`--runs-dir`) into training data.

    python -m freefall.trainlog export --format native --runs runs/ --out train.jsonl
    python -m freefall.trainlog stats --runs runs/

See docs/TRAINING_DATA.md.
"""
from __future__ import annotations

import json
from pathlib import Path

from .actions import Action, parse_line, parse_reply
from .filters import FilterOptions, redact_task, redact_text, select
from .formats import DEFAULT_HISTORY, FORMATS, Images, records
from .reader import Step, Task, read_run, read_runs, run_files, task_dict
from .stats import format_stats, stats

__all__ = [
    "Action", "Step", "Task", "FilterOptions", "Images", "FORMATS", "export", "parse_line", "parse_reply",
    "read_run", "read_runs", "run_files", "redact_task", "redact_text", "records", "select", "stats",
    "format_stats", "task_dict",
]


def export(runs, out: str | Path, fmt: str = "native", opts: FilterOptions | None = None, *,
           history: int = DEFAULT_HISTORY, images_dir: str | Path | None = None, mask_failed: bool = True,
           level: str = "L2") -> dict:
    """Read `runs`, filter, write `fmt` records to `out` (JSONL). Returns counts."""
    opts = opts or FilterOptions()
    tasks = read_runs(runs)
    kept = select(tasks, opts)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    images = Images(out_dir=Path(images_dir), relative_to=out.parent) if images_dir else Images()
    skipped: list[str] = []
    n = 0
    with out.open("w", encoding="utf-8") as fh:
        for rec in records(fmt, kept, images=images, history=history, skipped=skipped, mask_failed=mask_failed, level=level):
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
    return {"format": fmt, "tasks_read": len(tasks), "tasks_kept": len(kept),
            "turns_kept": sum(len(t.steps) for t in kept), "records": n, "turns_skipped": len(skipped), "out": str(out)}
