"""Training-data exporter over made-up telemetry fixtures (tests/fixtures/trainlog)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from freefall.brain.prompt import NATIVE_PROMPT
from freefall.trainlog import (FilterOptions, export, parse_line, parse_reply, read_run, read_runs, redact_text,
                               select, stats)
from freefall.trainlog.__main__ import main
from freefall.trainlog.formats import primitives, records

RUNS = Path(__file__).parent / "fixtures" / "trainlog" / "runs"
A = RUNS / "20261201-100000-aaaaaa.jsonl"
B = RUNS / "20261202-090000-bbbbbb.jsonl"


# ------------------------------------------------------------------ parser
def test_parse_lines():
    assert parse_line('open "Notes"').args == {"text": "Notes"}
    c = parse_line("click 512 300 right x2")
    assert c.verb == "click" and c.coords == [(512, 300)] and c.args == {"button": "right", "count": 2}
    assert parse_line("drag 10 20 30 40").coords == [(10, 20), (30, 40)]
    assert parse_line("press cmd+n").args == {"keys": ["cmd", "n"]}
    assert parse_line('press "File > New Note"').args["menu"] == ["File", "New Note"]
    assert parse_line('type in "Search" "otters"').args == {"target": "Search", "text": "otters"}
    assert parse_line("type #12 \"tea\"").args == {"el": 12, "target": "#12", "text": "tea"}
    assert parse_line('scroll down "Accessories"').args == {"direction": "down", "target": "Accessories"}
    assert parse_line("scroll 500 500 0 300").args == {"dx": 0, "dy": 300}
    assert parse_line('set "Brightness" 30').args == {"target": "Brightness", "value": 30}
    assert parse_line("wait 400").args == {"ms": 400}
    assert parse_line('done ""').args == {"text": ""}
    assert parse_line("- think \"plain\"").verb == "think"
    assert parse_line("Type the query into the box") is None  # prose
    assert parse_line("Hello there") is None


def test_parse_reply_keeps_multiline_type_together():
    acts = parse_reply('type "line one\nline two"\npress return\n```\nclick 1 2\n```')
    assert [a.verb for a in acts] == ["type", "press", "click"]
    assert acts[0].args["text"] == "line one\nline two"


# ------------------------------------------------------------------ reader
def test_reader_tasks_steps_and_outcomes():
    tasks = read_run(A)
    assert [t.status for t in tasks] == ["done", "error"]
    ok, bad = tasks
    assert ok.text == "Write hello in a new note" and ok.verified
    s1, s2 = ok.steps
    assert s1.turn == 1 and s1.frame_seq == 12 and s1.ttft_ms == 410.0 and s1.input_tokens == 3100
    assert s1.image_paths and s1.image_paths[0].endswith("frames/12.jpg")
    assert [a.verb for a in s1.actions] == ["open", "think", "expect", "press"]
    assert all(a.outcome == "ok" for a in s1.actions)
    assert s1.expects == [{"text": "Notes", "seen": True, "ms": 240}]
    # The click's grid numbers were rewritten to pixels in the timing log: still matched.
    assert [a.outcome for a in s2.actions] == ["ok", "ok", "ok"]
    assert s2.verified_done and not s1.verified_done
    assert s2.wall_ms == 600.0
    # Second task: a rejected line, then a provider error with no reply.
    assert bad.text == "Open the calculator" and not bad.verified
    assert [(a.verb, a.outcome) for a in bad.steps[0].actions] == [("click", "rejected"), ("open", "ok")]
    assert bad.steps[0].actions[0].reason.startswith("point 2000,10")
    assert bad.steps[1].provider_error and bad.steps[1].outcome == "error"


def test_reader_failed_action_box_and_torn_last_line():
    (task,) = read_run(B)  # the log ends in a half-written line
    assert task.verified and len(task.steps) == 4
    s1 = task.steps[0]
    assert [a.outcome for a in s1.actions] == ["ok", "ok", "ok", "failed"]
    assert s1.actions[-1].reason == "no window there" and s1.outcome == "failed"
    assert s1.actions[1].args["box"] == [300, 400, 400, 40]
    d = s1.to_dict()
    assert {"task", "turn", "system_prompt_id", "context_text", "image_paths", "reply_text", "actions", "expect",
            "outcome", "verified_done", "ttft_ms", "tokens", "wall"} <= set(d)


# ------------------------------------------------------------------ filters
def test_default_keeps_only_verified_tasks():
    tasks = read_runs(RUNS)
    assert len(tasks) == 3
    kept = select(tasks, FilterOptions())
    assert [t.text for t in kept] == ["Write hello in a new note", "Log in to the demo site"]
    assert len(select(tasks, FilterOptions(keep_failures=True))) == 3


def test_drop_rejected_and_dedupe():
    tasks = read_runs(RUNS)
    kept = select(tasks, FilterOptions(keep_failures=True, drop_rejected=True))
    assert "Open the calculator" not in [t.text for t in kept]  # its only turn with a reply had a rejected line
    login = next(t for t in select(tasks, FilterOptions(dedupe=True)) if t.text.startswith("Log in"))
    assert [s.turn for s in login.steps] == [1, 2, 4]  # turn 3 saw what turn 2 saw


def test_redaction():
    out = redact_text('mail jane.doe@example.com, card 4111 1111 1111 1111, key sk-abcdefghijklmnop1234, password: hunter2, click 512 300')
    assert "jane.doe" not in out and "4111" not in out and "sk-abc" not in out and "hunter2" not in out
    assert "click 512 300" in out
    assert redact_text('type in "Password" "hunter2"') == 'type in "Password" "[redacted]"'
    assert redact_text('type in "Search" "otters"') == 'type in "Search" "otters"'
    (task,) = select(read_run(B), FilterOptions())
    text = json.dumps([s.to_dict() for s in task.steps])
    for secret in ("hunter2-secret", "test.user@example.org", "sk-test1234567890"):
        assert secret not in text
    # Outcomes survive the re-parse of the scrubbed reply.
    assert [a.outcome for a in task.steps[0].actions] == ["ok", "ok", "ok", "failed"]
    raw = read_run(B)[0]
    assert "hunter2-secret" in raw.steps[0].reply_text  # reading alone never scrubs


# ------------------------------------------------------------------ formats
def _lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines()]


def test_native_export_shape(tmp_path):
    out = tmp_path / "native.jsonl"
    res = export(RUNS, out, "native")
    assert res["records"] == 2 and res["tasks_read"] == 3 and res["tasks_kept"] == 2
    recs = _lines(out)
    msgs = recs[0]["messages"]
    assert msgs[0] == {"role": "system", "content": NATIVE_PROMPT}
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user", "assistant"]
    user = msgs[1]["content"]
    assert user[0]["type"] == "text" and user[0]["text"].startswith('The user says: "Write hello')
    assert user[1]["type"] == "image" and Path(user[1]["image"]).exists()
    assert msgs[2]["content"].startswith('open "Notes"\nthink')
    assert "[email]" in msgs[4]["content"] and "jane.doe" not in json.dumps(recs)
    assert recs[0]["images"] == [user[1]["image"], msgs[3]["content"][1]["image"]]
    # The failed turn stays as context but is not learned from.
    login = recs[1]["messages"]
    assert login[2]["loss"] is False and login[4]["loss"] is True


def test_native_history_split(tmp_path):
    recs = list(records("native", select(read_run(B), FilterOptions()), history=2))
    assert [r["id"] for r in recs] == ["20261202-090000-bbbbbb#0:0", "20261202-090000-bbbbbb#0:1"]
    assert all(r["messages"][0]["role"] == "system" and len(r["messages"]) == 5 for r in recs)


def test_dpo_pairs(tmp_path):
    out = tmp_path / "dpo.jsonl"
    export(RUNS, out, "dpo")
    (rec,) = _lines(out)
    assert rec["prompt"][0]["content"] == NATIVE_PROMPT and rec["prompt"][-1]["role"] == "user"
    assert rec["rejected"][0]["content"].endswith("click 400 600")
    assert rec["chosen"][0]["content"] == 'press "Sign In"\nexpect "Welcome"'
    assert rec["meta"]["why"] == ["click 400 600 -> failed: no window there"]


def test_qwen_tool_export(tmp_path):
    out = tmp_path / "q.jsonl"
    res = export(RUNS, out, "qwen-tool")
    recs = _lines(out)
    # The first notes turn opens an app: no tool call for that, so it is left out.
    assert res["turns_skipped"] >= 1 and recs
    first = recs[0]
    assert "computer_use" in first["messages"][0]["content"] and "0-1000" in first["messages"][0]["content"]
    calls = [json.loads(b.split("</tool_call>")[0]) for b in first["messages"][2]["content"].split("<tool_call>\n")[1:]]
    assert calls[0]["arguments"] == {"action": "type", "text": "hello, reach me at [email] or [number]"}
    assert calls[1]["arguments"] == {"action": "left_click", "coordinate": [512, 300]}
    assert calls[-1]["arguments"] == {"action": "terminate", "status": "success"}
    sign_in = next(r for r in recs if r["id"].endswith(":t2") and "bbbbbb" in r["id"])
    assert '"coordinate": [500, 600]' in sign_in["messages"][2]["content"]  # press "Sign In" via its logged box


def test_uitars_export(tmp_path):
    out = tmp_path / "u.jsonl"
    export(RUNS, out, "uitars")
    recs = _lines(out)
    resp = recs[0]["messages"][-1]["content"]
    assert resp.startswith("Thought: ") and "click(start_box='(512,300)')" in resp
    assert "finished(content='Wrote hello in a new note.')" in resp
    last = recs[-1]["messages"]
    assert last[0]["content"].endswith("Log in to the demo site")
    assert sum(1 for m in last if m["role"] == "assistant") >= 2  # earlier turns as history


def test_opencua_export(tmp_path):
    out = tmp_path / "o.jsonl"
    export(RUNS, out, "opencua", level="L3")
    rec = _lines(out)[0]
    assert "pyautogui.click(x=512, y=300)" in rec["code"]
    assert rec["L3"].startswith("## Observation:\nFront window: Notes")
    assert "## Thought:" in rec["L2"] and rec["L1"].startswith("## Action:")
    assert rec["messages"][-1]["content"] == rec["L3"]


def test_unmappable_actions():
    assert primitives(parse_line('open "Notes"')) is None
    assert primitives(parse_line('press "Send"')) is None  # no box logged
    assert primitives(parse_line('think "x"')) == []
    assert primitives(parse_line("press return")) == [{"op": "key", "keys": ["return"]}]


def test_images_dir_resizes_to_inference_size(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image

    out = tmp_path / "set" / "native.jsonl"
    export(RUNS, out, "native", images_dir=tmp_path / "set" / "images")
    rec = _lines(out)[0]
    rel = rec["images"][0]
    assert not Path(rel).is_absolute()
    with Image.open(out.parent / rel) as im:
        assert max(im.size) == 768


# ------------------------------------------------------------------ stats + CLI
def test_stats():
    st = stats(read_runs(RUNS))
    assert st["tasks"] == 3 and st["verified_tasks"] == 2 and st["success_rate"] == pytest.approx(0.6667, abs=1e-3)
    assert st["turns"] == 8 and st["actions_by_verb"]["press"] == 3
    assert st["action_outcomes"]["rejected"] == 1 and st["action_outcomes"]["failed"] == 1
    assert st["median_ttft_ms"] == 470.0


def test_cli(tmp_path, capsys):
    out = tmp_path / "n.jsonl"
    assert main(["export", "--format", "native", "--runs", str(RUNS), "--out", str(out), "--dedupe"]) == 0
    assert json.loads(capsys.readouterr().out)["records"] == 2
    assert main(["stats", "--runs", str(RUNS), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["tasks"] == 3
    assert main(["stats", "--runs", str(A)]) == 0
    assert "success rate 50.0%" in capsys.readouterr().out
    assert main(["export", "--format", "uitars", "--runs", str(A), "--out", str(tmp_path / "x.jsonl"), "--keep-failures"]) == 0
