"""Parse what `freefall run` prints into numbers.

Lines of interest (times are seconds on the session clock, from Printer):
  [  0.012] freefall 0.1.0 | mode=LIVE | session ...
  [  0.420] open "Calculator" without the model: ok        (reflex step, no model)
  [  1.513] cmd 1.1  open "Calculator"                       (a model command: turn.index)
  [  0.900] turn 1: frame #3 age 40 ms, ...
  [  5.100] result: done after 2 turn(s), 3 command(s): 42
  [  5.100] result: done without the model: Calculator is open
  [  9.000] result: unverified after 4 turn(s), 6 command(s); model claimed: 42
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

LINE_RE = re.compile(r"^\[\s*(\d+(?:\.\d+)?)\]\s?(.*)$")
CMD_RE = re.compile(r"^cmd (\d+)\.(\d+)\s+(.*)$")
REFLEX_RE = re.compile(r"^(.+?) without the model: (.+)$")
TURN_RE = re.compile(r"^turn (\d+):")
RESULT_NOMODEL_RE = re.compile(r"^result: done without the model: ?(.*)$")
RESULT_UNVERIFIED_RE = re.compile(r"^result: unverified after (\d+) turn\(s\), (\d+) command\(s\); model claimed: ?(.*)$")
RESULT_RE = re.compile(r"^result: (\w+) after (\d+) turn\(s\), (\d+) command\(s\)(.*)$")
WHY_RE = re.compile(r"^\s+why: (.*)$")
HARNESS_FAIL_RE = re.compile(r"^(refusing --live|aborted|capture unavailable|nothing to do|voice input unavailable|"
                             r"cannot work|Traceback)")
# Lines after the result line that end the summary text.
SUMMARY_END_RE = re.compile(r"^(Per-action clocks|capture: |log: |\s*$)")


@dataclass
class Command:
    t: float
    turn: int
    index: int
    text: str
    model: bool = True  # False for reflex steps done without the model


@dataclass
class RunParse:
    status: str = "no_result"  # done|asked|unverified|max_turns|timeout|stopped|error|no_result|harness_error
    turns: int = 0
    commands: int = 0
    answer: str = ""  # the model's summary / final answer text
    error: str = ""
    first_action_s: float | None = None  # first command of any kind (reflex or model)
    first_model_cmd_s: float | None = None
    first_turn_s: float | None = None
    total_s: float | None = None  # session clock at the result line (else last timestamp)
    no_model: bool = False
    cmds: list[Command] = field(default_factory=list)
    harness_error: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["cmds"] = [{"t": c.t, "id": f"{c.turn}.{c.index}", "text": c.text, "model": c.model} for c in self.cmds]
        return d


def _split_summary(rest: str) -> tuple[str, str]:
    """rest is what follows 'N command(s)': optional ': summary' then optional ' [error]'."""
    summary, error = rest, ""
    if summary.endswith("]"):
        i = summary.rfind(" [")
        if i >= 0:
            summary, error = summary[:i], summary[i + 2:-1]
        elif summary.startswith("[") or summary.startswith(" ["):
            summary, error = "", summary.strip()[1:-1]
    if summary.startswith(":"):
        summary = summary[1:]
    return summary.strip(), error.strip()


def parse_output(text: str) -> RunParse:
    r = RunParse()
    last_t = None
    in_summary = False
    reflex_n = 0
    for raw in text.splitlines():
        m = LINE_RE.match(raw)
        if not m:
            if in_summary:
                if SUMMARY_END_RE.match(raw):
                    in_summary = False
                    continue
                w = WHY_RE.match(raw)
                if w:
                    r.error = w.group(1).strip()
                else:
                    r.answer += "\n" + raw
                continue
            if HARNESS_FAIL_RE.match(raw) and r.status == "no_result":
                r.harness_error = raw.strip()
            continue
        in_summary = False
        t, msg = float(m.group(1)), m.group(2)
        last_t = t
        if (c := CMD_RE.match(msg)):
            cmd = Command(t, int(c.group(1)), int(c.group(2)), c.group(3).strip())
            r.cmds.append(cmd)
            if r.first_model_cmd_s is None:
                r.first_model_cmd_s = t
            if r.first_action_s is None:
                r.first_action_s = t
            continue
        if msg.startswith("result:"):
            r.total_s = t
            if (x := RESULT_NOMODEL_RE.match(msg)):
                r.status, r.answer, r.no_model = "done", x.group(1).strip(), True
                r.commands = reflex_n
            elif (x := RESULT_UNVERIFIED_RE.match(msg)):
                r.status, r.turns, r.commands = "unverified", int(x.group(1)), int(x.group(2))
                r.answer = x.group(3).strip()
            elif (x := RESULT_RE.match(msg)):
                r.status, r.turns, r.commands = x.group(1), int(x.group(2)), int(x.group(3))
                r.answer, r.error = _split_summary(x.group(4))
            else:
                r.status = "error"
                r.error = msg
            in_summary = True
            continue
        if (x := REFLEX_RE.match(msg)) and not msg.startswith("result:"):
            reflex_n += 1
            r.cmds.append(Command(t, 0, reflex_n, x.group(1).strip(), model=False))
            if r.first_action_s is None and x.group(2).strip() == "ok":
                r.first_action_s = t
            continue
        if (x := TURN_RE.match(msg)):
            if r.first_turn_s is None:
                r.first_turn_s = t
            r.turns = max(r.turns, int(x.group(1))) if r.status == "no_result" else r.turns
            continue
        if HARNESS_FAIL_RE.match(msg) and r.status == "no_result":
            r.harness_error = msg.strip()
    if r.total_s is None:
        r.total_s = last_t
    if r.status == "no_result":
        r.commands = len(r.cmds)
        if r.harness_error:
            r.status = "harness_error"
    r.answer = r.answer.strip()
    return r
