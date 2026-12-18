"""End-to-end runner tests with a fake CLI: no screen, no input events, no real freefall."""
import json
import shlex
import sys
import textwrap

import pytest

from evals import compare, run, stats

FAKE_CLI = textwrap.dedent('''\
    import sys, time
    args = sys.argv[1:]
    text = args[args.index("--text") + 1]
    assert "--dry-run" in args and "--live" not in args
    print("[  0.004] freefall 0.1.0 | mode=dry-run (nothing is injected) | session s", flush=True)
    if "sleep" in text:
        time.sleep(60)
    print("[  0.900] turn 1: frame #3 age 40 ms", flush=True)
    print('[  1.250] cmd 1.1  open "Calculator"', flush=True)
    answer = "42" if "right" in text else "41"
    print(f"[  2.500] result: done after 1 turn(s), 1 command(s): {answer}", flush=True)
''')


def _task(tid, prompt, timeout=30):
    return {"id": tid, "category": "calculator", "difficulty": "easy", "prompt": prompt, "safe": True,
            "setup": ["{helper} lines {dir}/in.txt hello"], "teardown": ["mkdir -p {dir}/torn-down"],
            "checker": {"type": "all_of", "checks": [{"type": "answer_regex", "pattern": "^42$"},
                                                     {"type": "file_exists", "path": "{dir}/in.txt"}]},
            "timeout_s": timeout, "max_turns": 4}


@pytest.fixture
def suite(tmp_path):
    tdir = tmp_path / "tasks"
    tdir.mkdir()
    for t in (_task("fake-right", "answer right"), _task("fake-wrong", "answer wrong"),
              _task("fake-slow", "sleep forever", timeout=5)):
        (tdir / f"{t['id']}.json").write_text(json.dumps(t))
    cli = tmp_path / "fake_cli.py"
    cli.write_text(FAKE_CLI)
    return tdir, cli


def test_refuses_live_without_env(suite, monkeypatch, capsys):
    tdir, cli = suite
    monkeypatch.delenv(run.LIVE_ENV, raising=False)
    rc = run.main(["--model-label", "x", "--tasks-dir", str(tdir), "--freefall-cmd", f"{shlex.quote(sys.executable)} {shlex.quote(str(cli))}"])
    assert rc == 2
    assert "refusing to run live" in capsys.readouterr().err


def test_live_argv_only_with_env(suite, monkeypatch, tmp_path):
    tdir, _ = suite
    args = run.build_parser().parse_args(["--model-label", "x", "--provider", "local:qwen4", "--freefall-arg",
                                          "--fps 4"])
    from evals.tasks import load_tasks
    (t,) = load_tasks(tdir, only=["fake-right"])
    argv = run.freefall_argv(t, args, tmp_path)
    assert argv[:3] == [sys.executable, "-m", "freefall.cli"]
    assert "--live" in argv and "--yes-live" in argv and "--dry-run" not in argv
    assert argv[argv.index("--max-turns") + 1] == "4"
    assert argv[argv.index("--provider") + 1] == "local:qwen4"
    assert argv[-2:] == ["--fps", "4"]
    assert argv[argv.index("--runs-dir") + 1] == str(tmp_path)


def test_list(suite, capsys):
    tdir, _ = suite
    assert run.main(["--list", "--tasks-dir", str(tdir)]) == 0
    assert "3 tasks" in capsys.readouterr().out


def test_dry_run_end_to_end(suite, eval_root, tmp_path):
    tdir, cli = suite
    out = tmp_path / "res"
    rc = run.main(["--model-label", "fake model", "--dry", "--with-setup", "--tasks-dir", str(tdir), "--out", str(out),
                   "--freefall-cmd", f"{shlex.quote(sys.executable)} {shlex.quote(str(cli))}", "--pause", "0", "--repeat", "2"])
    assert rc == 0
    rows = stats.load_rows(out)
    assert len(rows) == 6
    by = {(r["task_id"], r["repeat"]): r for r in rows}
    right = by[("fake-right", 1)]
    assert right["success"] and right["status"] == "done"
    assert right["first_action_s"] == 1.25 and right["time_s"] == 2.5 and right["turns"] == 1
    assert right["answer"] == "42" and right["mode"] == "dry"
    assert right["wall_first_action_s"] is not None
    assert not by[("fake-wrong", 2)]["success"]
    slow = by[("fake-slow", 1)]
    assert slow["timed_out"] and slow["status"] == "timeout_harness" and not slow["success"]
    assert (out / "summary.md").read_text().count("fake-right") == 1
    summary = json.loads((out / "summary.json").read_text())
    assert summary["overall"]["runs"] == 6 and summary["overall"]["passed"] == 2
    assert summary["overall"]["tasks_all_repeats_pass"] == 1
    meta = json.loads((out / "meta.json").read_text())
    assert meta["label"] == "fake model" and meta["n_tasks"] == 3
    assert (out / "logs" / "fake-right-r1.txt").exists()
    import os
    assert os.path.isdir(f"{eval_root}/fake-right/torn-down")  # teardown ran


def test_dry_without_setup_skips_checks(suite, eval_root, tmp_path):
    tdir, cli = suite
    out = tmp_path / "res"
    assert run.main(["--model-label", "m", "--dry", "--only", "fake-right", "--tasks-dir", str(tdir), "--out",
                     str(out), "--freefall-cmd", f"{shlex.quote(sys.executable)} {shlex.quote(str(cli))}", "--pause", "0"]) == 0
    (row,) = stats.load_rows(out)
    assert not row["success"] and "not checked" in row["check_detail"]
    assert row["first_action_s"] == 1.25


def test_setup_failure_is_recorded(tmp_path, eval_root):
    tdir = tmp_path / "tasks"
    tdir.mkdir()
    t = _task("fake-broken", "x")
    t["setup"] = ["false"]
    (tdir / "fake-broken.json").write_text(json.dumps(t))
    out = tmp_path / "res"
    assert run.main(["--model-label", "m", "--dry", "--with-setup", "--tasks-dir", str(tdir), "--out", str(out),
                     "--freefall-cmd", "false", "--pause", "0"]) == 0
    (row,) = stats.load_rows(out)
    assert row["status"] == "setup_failed" and not row["success"]


def test_stats_quantiles():
    assert stats.median([3, 1, 2]) == 2
    assert stats.p90(list(range(1, 11))) == pytest.approx(9.1)
    assert stats.median([]) is None
    assert stats.median([None, 4]) == 4


def _rows(label, results):
    return [{"task_id": t, "category": c, "difficulty": "easy", "repeat": 1, "label": label, "success": ok,
             "time_s": s, "first_action_s": 1.0, "turns": 2, "commands": 3} for t, c, ok, s in results]


def test_compare(tmp_path, capsys):
    a = _rows("base", [("t1", "finder", True, 10), ("t2", "finder", False, 30), ("t3", "web_lookup", True, 5)])
    b = _rows("cand", [("t1", "finder", True, 8), ("t2", "finder", True, 20), ("t3", "web_lookup", False, 6),
                       ("t4", "web_lookup", True, 1)])
    res = compare.compare(a, b)
    assert res["common_tasks"] == 3
    kinds = {f["task_id"]: f["kind"] for f in res["flips"]}
    assert kinds == {"t2": "fixed", "t3": "broke"}
    for name, rows, meta in (("A", a, {"label": "base", "suite_hash": "x", "mode": "live"}),
                             ("B", b, {"label": "cand", "suite_hash": "y", "mode": "live"})):
        d = tmp_path / name
        d.mkdir()
        (d / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        (d / "meta.json").write_text(json.dumps(meta))
    assert compare.main([str(tmp_path / "A"), str(tmp_path / "B")]) == 0
    text = capsys.readouterr().out
    assert "base -> cand" in text and "different task suites" in text and "| t2 |" in text
    assert compare.main([str(tmp_path / "A"), str(tmp_path / "nope")]) == 2
