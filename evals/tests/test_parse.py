from evals.parse import parse_output

MODEL_RUN = """\
[  0.004] freefall 0.1.0 | mode=LIVE | session 20261218-101010
[  0.010] provider=local:qwen4 decider=local
[  0.020] capture: sck display 1 1512x982 pt @2x, <= 1280 px, 20 fps max, change-gated
[  0.031] task: what is 6 times 7
[  0.900] turn 1: frame #3 age 40 ms, 1 frame(s)
[  1.513] cmd 1.1  open "Calculator"
[  2.200] turn 2: frame #9 age 30 ms, 1 frame(s)
[  2.640] cmd 2.1  type "6*7="
[  2.700] cmd 2.2  press return
[  4.020] result: done after 3 turn(s), 3 command(s): 42

Per-action clocks (ms): obs=observation net=transport inf=inference line=writing the line disp=dispatch app=app response fb=feedback
  1.1 ...
capture: 80 grabs, 12 kept by change gate, last grab 9 ms, encode 4 ms
log: runs/x.jsonl
"""


def test_model_run():
    r = parse_output(MODEL_RUN)
    assert r.status == "done"
    assert (r.turns, r.commands) == (3, 3)
    assert r.answer == "42"
    assert r.first_action_s == 1.513
    assert r.first_model_cmd_s == 1.513
    assert r.first_turn_s == 0.9
    assert r.total_s == 4.02
    assert [c.text for c in r.cmds] == ['open "Calculator"', 'type "6*7="', "press return"]
    assert r.cmds[1].turn == 2 and r.cmds[1].index == 1


def test_reflex_without_model():
    out = """\
[  0.004] freefall 0.1.0 | mode=LIVE | session s
[  0.031] task: open calculator
[  0.420] open "Calculator" without the model: ok
[  0.500] result: done without the model: Calculator is open
"""
    r = parse_output(out)
    assert r.status == "done" and r.no_model
    assert r.first_action_s == 0.42 and r.first_model_cmd_s is None
    assert r.commands == 1 and r.turns == 0
    assert r.answer == "Calculator is open"
    assert r.cmds[0].model is False


def test_reflex_then_model():
    out = """\
[  0.420] open "Safari" without the model: ok
[  0.600] model ready after 300 ms
[  1.200] cmd 1.1  open "example.com"
[  3.000] result: done after 1 turn(s), 1 command(s): Example Domain
"""
    r = parse_output(out)
    assert r.first_action_s == 0.42
    assert r.first_model_cmd_s == 1.2
    assert r.answer == "Example Domain"


def test_failed_reflex_does_not_count_as_first_action():
    out = """\
[  0.420] open "Nope" without the model: no app named Nope
[  1.000] cmd 1.1  open "Calculator"
[  2.000] result: done after 1 turn(s), 1 command(s)
"""
    r = parse_output(out)
    assert r.first_action_s == 1.0
    assert r.answer == ""


def test_unverified_with_why():
    out = """\
[  1.000] cmd 1.1  open "Calculator"
[  9.000] result: unverified after 4 turn(s), 6 command(s); model claimed: the total is 249.74
  why: the screen did not change after the last step
"""
    r = parse_output(out)
    assert r.status == "unverified"
    assert (r.turns, r.commands) == (4, 6)
    assert r.answer == "the total is 249.74"
    assert r.error == "the screen did not change after the last step"


def test_error_bracket_and_summary():
    r = parse_output("[ 30.000] result: max_turns after 15 turn(s), 22 command(s): partial [turn limit]\n")
    assert r.status == "max_turns" and r.answer == "partial" and r.error == "turn limit"
    r = parse_output("[ 30.000] result: error after 2 turn(s), 0 command(s) [HTTP 500 from provider]\n")
    assert r.status == "error" and r.answer == "" and r.error == "HTTP 500 from provider"
    r = parse_output("[ 30.000] result: done after 2 turn(s), 1 command(s): list is [a, b]\n")
    assert r.status == "done" and r.answer == "list is" and r.error == "a, b"  # ambiguous: a trailing [..] reads as the error


def test_multiline_answer():
    out = """\
[  5.000] result: done after 2 turn(s), 2 command(s): Alan Turing was born in 1912.
Grace Hopper was born in 1906, so Hopper was born first.

Per-action clocks (ms): ...
"""
    r = parse_output(out)
    assert "1912" in r.answer and "Hopper was born first" in r.answer
    assert "Per-action" not in r.answer


def test_harness_errors():
    r = parse_output("refusing --live: fake:demo is a scripted model that does not look at the screen\n")
    assert r.status == "harness_error" and "refusing" in r.harness_error
    r = parse_output("[  0.004] freefall 0.1.0 | mode=LIVE | session s\n[  0.100] capture unavailable: no permission\n")
    assert r.status == "harness_error"


def test_killed_mid_run():
    out = "[  0.900] turn 1: frame #3\n[  1.500] cmd 1.1  click 10 10\n[  2.900] turn 2: frame #5\n"
    r = parse_output(out)
    assert r.status == "no_result"
    assert r.turns == 2 and r.commands == 1
    assert r.total_s == 2.9


def test_empty():
    r = parse_output("")
    assert r.status == "no_result" and r.total_s is None and r.first_action_s is None
    assert r.to_dict()["cmds"] == []
