"""Score the real brain loop on the simulated desktop.

  python -m evals.sim.run --label qwen4-hq [--only id,...] [--repeat N] [--provider SPEC] [--config PATH]
  python -m evals.sim.run --label smoke --fake-model      # scripted replies, no network
  python -m evals.sim.run --list

Nothing touches this Mac's screen or input. Writes evals/sim/results/<time>-<label>/:
results.jsonl, summary.json, summary.md and logs/<task>-r<k>.txt (the model's replies
and what each step did, all of it about the made-up sim apps).
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as _dt
import json
import re
import statistics
import time
from contextlib import contextmanager
from pathlib import Path

from .harness import CallCounter, run_brain
from .tasks import SimTask, by_id

RESULTS = Path(__file__).resolve().parent / "results"


def quantile(xs, q):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    pos = (len(xs) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (pos - lo), 3)


# ---------------------------------------------------------------- fake model
def sse(text: str):
    import httpx

    events = [{"choices": [{"delta": {"content": text}}]},
              {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 9, "completion_tokens": 2}}]
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


class FakeModel:
    """A model server that answers streamed turns from a task's script and every
    other request (warm-up, read-ahead, second looks) with a plain "ok"."""

    def __init__(self) -> None:
        self.script: list[str] = []
        self.turn = 0
        self.seen: list[dict] = []

    def load(self, script: list[str]) -> None:
        self.script, self.turn = list(script), 0

    def handler(self, request):
        import httpx

        body = json.loads(request.content)
        self.seen.append(body)
        if not body.get("stream"):
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
        self.turn += 1
        reply = self.script[min(self.turn, len(self.script)) - 1] if self.script else 'done "nothing to do"\n'
        return sse(reply)


@contextmanager
def fake_server(model: FakeModel):
    import httpx

    from freefall.providers import _http

    real = _http.client
    clients: dict = {}

    def client(base_url: str = ""):
        loop = asyncio.get_running_loop()
        if clients.get("loop") is not loop:
            clients.update(loop=loop, c=httpx.AsyncClient(transport=httpx.MockTransport(model.handler)))
        return clients["c"]

    _http.client = client
    try:
        yield model
    finally:
        _http.client = real


def fake_provider():
    from freefall.config import Config
    from freefall.providers import get_provider

    cfg = Config()
    cfg.screen_input = "video"
    return get_provider("openai-compatible:sim-fake", cfg)


def brain_config(cfg, *, fake: bool, max_turns: int | None = None):
    """BrainConfig as `freefall run --live` builds it from the config (cli._run_async)."""
    from freefall.brain import BrainConfig

    video = getattr(cfg, "screen_input", "image") == "video" or fake
    return BrainConfig(
        max_turns=max_turns or cfg.max_turns, max_seconds=cfg.max_seconds, max_tokens=cfg.max_tokens,
        frames_per_turn=cfg.frames_per_turn,
        app_response_timeout_s=min(cfg.app_response_timeout_s, 0.8) if video else cfg.app_response_timeout_s,
        coordinate_space=cfg.coordinate_space, dry_run=False, show_events=True,
        done_needs_look=video, text_turns=video, read_ahead=video, first_token_s=cfg.first_token_s,
        first_words=cfg.first_words, keep_frames=False, settle_quiet_s=0.12 if video else 0.0,
        # The fake decider says every step is done: it must not end a task before its scripted done.
        **({"early_done_threshold": None} if fake else {}),
    )


# ---------------------------------------------------------------- one task
def row_for(task: SimTask, rep: int, run, ok: bool, why: str) -> dict:
    return {
        "task_id": task.id, "repeat": rep, "app": task.app, "steps_kind": task.steps, "prompt": task.prompt,
        "success": ok, "check": why, "status": run.status, "answer": run.answer[:500], "error": run.error,
        "turns": run.turns, "commands": run.commands, "time_s": run.seconds, "first_action_s": run.first_action_s,
        "first_token_ms": run.first_token_ms, "model_turns": run.model_turns, "model_reads": run.model_reads,
        "model_calls": run.model_turns + run.model_reads, "frames": run.frames, "reflex": run.reflex,
    }


def write_log(path: Path, task: SimTask, run, desk, ok: bool, why: str) -> None:
    parts = [f"task {task.id}: {task.prompt}", f"result: {run.status} {'PASS' if ok else 'FAIL'} ({why})", f"answer: {run.answer}"]
    if run.reflex:
        parts.append(f"before the model: {run.reflex}")
    for i, r in enumerate(run.replies, 1):
        parts.append(f"--- reply {i} (first token {run.first_token_ms[i - 1] if i <= len(run.first_token_ms) else '-'} ms)\n{r.rstrip()}")
    parts.append("--- steps\n" + "\n".join(run.steps))
    parts.append("--- brain\n" + "\n".join(run.printed))
    parts.append("--- final sim state\n" + json.dumps(desk.state(), indent=1, default=str))
    path.write_text("\n".join(parts) + "\n")


async def run_all(tasks: list[SimTask], args, cfg) -> list[dict]:
    from freefall.decide import get_decider
    from freefall.decide.fake import FakeDecider
    from freefall.providers import get_provider
    from freefall.providers._http import aclose_all

    out_dir: Path = args.out_dir
    logs = out_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    counter = CallCounter()
    undo = counter.install() if not args.fake_model else (lambda: None)
    model = getattr(args, "model", None) if args.fake_model else None
    rows = []
    decider_spec = args.decider or cfg.decider
    try:
        for rep in range(1, args.repeat + 1):
            for task in tasks:
                desk = task.make()
                if model is not None:
                    model.load(task.script)
                    provider, decider = fake_provider(), FakeDecider({"risk": 0, "step_done": 0.9})
                else:
                    provider = get_provider(cfg.provider, cfg)
                    try:
                        from freefall.cli import _vendor_has_key

                        spec = decider_spec if _vendor_has_key(cfg, decider_spec) else "local"
                    except Exception:
                        spec = "local"
                    decider = get_decider(spec, cfg)
                bcfg = brain_config(cfg, fake=bool(model), max_turns=args.max_turns)
                risk = {} if model else {"threshold": cfg.risk_threshold, "timeout_s": cfg.risk_timeout_s, "mode": cfg.risk_check}
                run = None
                for attempt in range(1 + (0 if model else args.retries)):
                    t_model0 = len(model.seen) if model else 0
                    run = await run_brain(desk, task.prompt, provider, decider, bcfg, max_edge=cfg.max_edge, view=args.view,
                                          risk=risk, timeout_s=args.timeout, counter=counter if not model else None)
                    if model:
                        run.model_turns = sum(1 for b in model.seen[t_model0:] if b.get("stream"))
                        run.model_reads = len(model.seen) - t_model0 - run.model_turns
                    unreachable = run.status in ("error", "harness_error") or run.status == "asked" and "connect" in (run.summary or "").lower()
                    if not unreachable or attempt == args.retries:
                        break
                    print(f"  {task.id}: model unreachable ({run.error or run.summary}); retrying in {args.retry_wait:g} s", flush=True)
                    await asyncio.sleep(args.retry_wait)
                    desk, provider = task.make(), get_provider(cfg.provider, cfg)
                ok, why = task.check(desk, run.answer)
                if run.status in ("harness_error", "harness_timeout", "error"):
                    ok = False
                row = row_for(task, rep, run, ok, why)
                rows.append(row)
                with open(out_dir / "results.jsonl", "a") as fh:
                    fh.write(json.dumps(row) + "\n")
                write_log(logs / f"{task.id}-r{rep}.txt", task, run, desk, ok, why)
                ftt = quantile(run.first_token_ms, 0.5)
                print(f"{'PASS' if ok else 'FAIL'} {task.id:<22} {run.status:<10} turns={run.turns:<2} calls={row['model_calls']:<3} "
                      f"{run.seconds:6.1f}s first-action={run.first_action_s if run.first_action_s is not None else '-'}s "
                      f"ttft~{ftt if ftt is not None else '-'}ms  {why[:70]}", flush=True)
    finally:
        undo()
        await aclose_all()
    return rows


# ---------------------------------------------------------------- summary
def summarize(rows: list[dict]) -> dict:
    ttft = [t for r in rows for t in r["first_token_ms"]]
    first_ttft = [r["first_token_ms"][0] for r in rows if r["first_token_ms"]]
    by_task: dict[str, list[dict]] = {}
    for r in rows:
        by_task.setdefault(r["task_id"], []).append(r)

    def group(rs):
        return {
            "runs": len(rs), "passed": sum(r["success"] for r in rs),
            "success_rate": round(sum(r["success"] for r in rs) / len(rs), 3) if rs else None,
            "mean_turns": round(statistics.mean(r["turns"] for r in rs), 2) if rs else None,
            "mean_model_calls": round(statistics.mean(r["model_calls"] for r in rs), 2) if rs else None,
            "median_s": quantile([r["time_s"] for r in rs], 0.5), "p90_s": quantile([r["time_s"] for r in rs], 0.9),
            "median_first_action_s": quantile([r["first_action_s"] for r in rs], 0.5),
        }

    return {
        "overall": {**group(rows), "median_first_token_ms": quantile(ttft, 0.5), "p90_first_token_ms": quantile(ttft, 0.9),
                    "median_first_turn_first_token_ms": quantile(first_ttft, 0.5)},
        "one_step": group([r for r in rows if r["steps_kind"] == "one"]),
        "multi_step": group([r for r in rows if r["steps_kind"] != "one"]),
        "by_task": {k: group(v) for k, v in by_task.items()},
    }


def markdown(summary: dict, rows: list[dict], meta: dict) -> str:
    o = summary["overall"]
    lines = [f"# Sim eval {meta['label']}", "", f"provider `{meta['provider']}`, {meta['tasks']} tasks x {meta['repeat']}, {meta['started']}", "",
             f"**Success {o['passed']}/{o['runs']} ({(o['success_rate'] or 0):.0%})**, mean turns {o['mean_turns']}, mean model calls {o['mean_model_calls']}, "
             f"median {o['median_s']} s, p90 {o['p90_s']} s, median first action {o['median_first_action_s']} s, "
             f"first token median {o['median_first_token_ms']} ms (p90 {o['p90_first_token_ms']}; first turn {o['median_first_turn_first_token_ms']})", "",
             "| task | rep | pass | status | turns | calls | s | first action s | first tokens ms |", "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['task_id']} | {r['repeat']} | {'yes' if r['success'] else 'NO'} | {r['status']} | {r['turns']} | {r['model_calls']} | "
                     f"{r['time_s']} | {r['first_action_s'] if r['first_action_s'] is not None else '-'} | {', '.join(map(str, r['first_token_ms'][:6]))} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evals.sim.run", description=__doc__.split("\n")[0])
    ap.add_argument("--label", default="sim")
    ap.add_argument("--only", default="", help="comma-separated task ids")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--provider", default=None, help="provider spec (default: the freefall config's)")
    ap.add_argument("--decider", default=None)
    ap.add_argument("--config", default=None, help="freefall config.toml (default: the usual one)")
    ap.add_argument("--fake-model", action="store_true", help="scripted replies, no network")
    ap.add_argument("--max-turns", type=int, default=None)
    ap.add_argument("--timeout", type=float, default=240.0, help="harness limit per task, seconds")
    ap.add_argument("--retries", type=int, default=3, help="when the model server cannot be reached")
    ap.add_argument("--retry-wait", type=float, default=20.0)
    ap.add_argument("--view", choices=("window", "screen"), default="window")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--out", default=None, help="results directory (default evals/sim/results/<time>-<label>)")
    args = ap.parse_args(argv)
    tasks = by_id([x for x in args.only.split(",") if x.strip()] or None)
    if args.list:
        for t in tasks:
            print(f"{t.id:<22} {t.steps:<5} {t.app:<11} {t.prompt}")
        return 0
    from freefall.config import Config, load_config

    if args.fake_model:
        cfg = Config()
        cfg.screen_input = "video"
    else:
        cfg = load_config(args.config, {"provider": args.provider, "decider": args.decider})
    started = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    args.out_dir = Path(args.out) if args.out else RESULTS / f"{started}-{re.sub(r'[^A-Za-z0-9._-]+', '-', args.label)[:60]}"
    args.out_dir.mkdir(parents=True, exist_ok=True)
    meta = {"label": args.label, "provider": "fake" if args.fake_model else cfg.provider, "screen_input": cfg.screen_input,
            "video_edge": getattr(cfg, "video_edge", None), "max_edge": cfg.max_edge, "tasks": len(tasks), "repeat": args.repeat,
            "started": started, "view": args.view}
    (args.out_dir / "meta.json").write_text(json.dumps(meta, indent=1))
    print(f"sim eval {args.label}: {len(tasks)} tasks x {args.repeat} with {meta['provider']} -> {args.out_dir}", flush=True)
    t0 = time.monotonic()
    if args.fake_model:
        with fake_server(FakeModel()) as model:
            args.model = model
            rows = asyncio.run(run_all(tasks, args, cfg))
    else:
        rows = asyncio.run(run_all(tasks, args, cfg))
    summary = summarize(rows)
    summary["wall_s"] = round(time.monotonic() - t0, 1)
    (args.out_dir / "summary.json").write_text(json.dumps(summary, indent=1))
    (args.out_dir / "summary.md").write_text(markdown(summary, rows, meta))
    o = summary["overall"]
    print(f"\nsuccess {o['passed']}/{o['runs']} ({(o['success_rate'] or 0):.0%}), median {o['median_s']} s, p90 {o['p90_s']} s, "
          f"first action {o['median_first_action_s']} s, first token {o['median_first_token_ms']} ms, calls/task {o['mean_model_calls']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
