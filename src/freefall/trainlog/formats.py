"""Training records from read (and filtered) tasks.

native     Freefall's own conversation: system NATIVE_PROMPT, one user message
           per turn (its context text, then its pictures), the reply as the
           assistant message. Multi-turn, split where Freefall itself starts
           the conversation over (every `history` turns).
dpo        Native-shaped preference pairs: a turn whose step failed (rejected,
           denied, failed, expect not seen) as `rejected`, the next turn that
           went right as `chosen`, on the failed turn's prompt.
qwen-tool  Qwen-VL `computer_use` tool calls, 0-1000 coordinates.
uitars     UI-TARS `Thought: ... / Action: click(start_box='(x,y)')`.
opencua    OpenCUA observation / thought / action levels with pyautogui code.

The last three need a point for every action. Named lines (`press "Send"`)
have one only when the log carries the element's box (see TRAINING_DATA.md);
a step with an action that cannot be expressed is left out of those formats.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from .actions import Action
from .reader import Step, Task

GRID = 1000
DEFAULT_HISTORY = 16  # OpenAICompatibleProvider.video_history: the conversation starts over after this many turns
IMAGE_EDGE = 768  # Config.video_edge: long edge of the JPEG the local model reads
BAD = {"rejected", "denied", "failed", "error"}


def native_system_prompt() -> str:
    from ..brain.prompt import NATIVE_PROMPT

    return NATIVE_PROMPT


def clean(reply: str) -> str:
    """The reply as Freefall remembers it in the conversation."""
    try:
        from ..providers.openai_compatible import clean_reply

        return clean_reply(reply).rstrip("\n")
    except Exception:  # pragma: no cover
        return reply.split("<|im_")[0].strip()


# ------------------------------------------------------------------ images
@dataclass
class Images:
    """Where record image paths point. With `out_dir`, every picture is
    copied there (long edge scaled to `edge`, JPEG quality 75, as sent at
    inference) and paths are written relative to `relative_to`."""

    out_dir: Path | None = None
    relative_to: Path | None = None
    edge: int = IMAGE_EDGE
    _done: dict[str, str] = field(default_factory=dict)

    def __call__(self, path: str) -> str:
        if path in self._done:
            return self._done[path]
        src = Path(path)
        if self.out_dir is None:
            out = str(src.resolve())
        else:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            dst = self.out_dir / (hashlib.sha1(str(src.resolve()).encode()).hexdigest()[:16] + ".jpg")
            try:
                from PIL import Image

                with Image.open(src) as im:
                    scale = min(1.0, self.edge / max(im.size))
                    if scale < 1.0:
                        im = im.convert("RGB").resize((max(2, round(im.width * scale)), max(2, round(im.height * scale))), Image.BILINEAR)
                        im.save(dst, "JPEG", quality=75)
                    else:
                        shutil.copyfile(src, dst)
            except Exception:
                shutil.copyfile(src, dst)
            out = str(dst.resolve().relative_to(self.relative_to.resolve())) if self.relative_to else str(dst.resolve())
        self._done[path] = out
        return out


def _user(step: Step, images: Images) -> tuple[dict, list[str]]:
    paths = [images(p) for p in step.image_paths]
    # Text first, pictures after: the order Freefall sends when nothing was read ahead.
    parts: list[dict] = [{"type": "text", "text": step.context_text}]
    parts += [{"type": "image", "image": p} for p in paths]
    return {"role": "user", "content": parts}, paths


def _segments(steps: list[Step], history: int) -> list[list[Step]]:
    history = max(1, history)
    return [steps[i:i + history] for i in range(0, len(steps), history)]


def _meta(task: Task, steps: list[Step]) -> dict:
    return {"task": task.text, "session": task.session, "status": task.status, "verified": task.verified,
            "turns": [s.turn for s in steps], "outcomes": [s.outcome for s in steps],
            "system_prompt_id": steps[0].system_prompt_id if steps else "native"}


# ------------------------------------------------------------------ native
def native_records(tasks: list[Task], *, history: int = DEFAULT_HISTORY, images: Images | None = None,
                   system_prompt: str | None = None, mask_failed: bool = True) -> Iterator[dict]:
    images = images or Images()
    system = system_prompt if system_prompt is not None else native_system_prompt()
    for task in tasks:
        for n, seg in enumerate(_segments(task.steps, history)):
            msgs: list[dict] = [{"role": "system", "content": system}]
            all_paths: list[str] = []
            for s in seg:
                user, paths = _user(s, images)
                all_paths += paths
                reply: dict[str, Any] = {"role": "assistant", "content": clean(s.reply_text)}
                if mask_failed:
                    reply["loss"] = s.outcome not in BAD  # kept as context, not learned from
                msgs += [user, reply]
            yield {"id": f"{task.id}:{n}", "messages": msgs, "images": all_paths, "meta": _meta(task, seg)}


def dpo_records(tasks: list[Task], *, history: int = DEFAULT_HISTORY, images: Images | None = None,
                system_prompt: str | None = None) -> Iterator[dict]:
    images = images or Images()
    system = system_prompt if system_prompt is not None else native_system_prompt()
    for task in tasks:
        for seg in _segments(task.steps, history):
            for i in range(len(seg) - 1):
                bad, good = seg[i], seg[i + 1]
                if bad.outcome not in BAD or good.outcome != "ok" or not good.actions:
                    continue
                if not any(a.mutating or a.verb == "done" for a in good.actions):
                    continue
                prompt: list[dict] = [{"role": "system", "content": system}]
                paths: list[str] = []
                for s in seg[:i]:
                    u, p = _user(s, images)
                    paths += p
                    prompt += [u, {"role": "assistant", "content": clean(s.reply_text)}]
                u, p = _user(bad, images)
                paths += p
                prompt.append(u)
                yield {"id": f"{task.id}:t{bad.turn}", "prompt": prompt, "images": paths,
                       "chosen": [{"role": "assistant", "content": clean(good.reply_text)}],
                       "rejected": [{"role": "assistant", "content": clean(bad.reply_text)}],
                       "meta": {**_meta(task, [bad, good]),
                                "why": [f"{a.line} -> {a.outcome}: {a.reason}" for a in bad.actions if a.outcome in BAD]}}


# ------------------------------------------------------------- primitives
def _clamp(v: int) -> int:
    return max(0, min(GRID, int(v)))


def _center(a: Action) -> tuple[int, int] | None:
    box = a.args.get("box")
    if box:
        x, y, w, h = box
        return _clamp(x + w / 2), _clamp(y + h / 2)
    return None


def primitives(a: Action) -> list[dict] | None:
    """One action as generic GUI primitives on the 0-1000 grid; [] when it
    does nothing on screen (think, note, expect, ...), None when it cannot be
    expressed without Freefall's own executor (open "App", press "Name"
    without the element's box, ...)."""
    v, g = a.verb, a.args
    pt = (_clamp(a.coords[0][0]), _clamp(a.coords[0][1])) if a.coords else _center(a)
    if v == "click":
        if pt is None:
            return None
        if g.get("count", 1) == 2:
            return [{"op": "double", "x": pt[0], "y": pt[1]}]
        return [{"op": "click", "x": pt[0], "y": pt[1], "button": g.get("button", "left"), "count": g.get("count", 1)}]
    if v == "double":
        return None if pt is None else [{"op": "double", "x": pt[0], "y": pt[1]}]
    if v == "move":
        return None if pt is None else [{"op": "move", "x": pt[0], "y": pt[1]}]
    if v == "drag":
        (x1, y1), (x2, y2) = a.coords
        return [{"op": "drag", "x1": _clamp(x1), "y1": _clamp(y1), "x2": _clamp(x2), "y2": _clamp(y2)}]
    if v == "press":
        if g.get("keys"):
            return [{"op": "key", "keys": g["keys"]}]
        return None if pt is None else [{"op": "click", "x": pt[0], "y": pt[1], "button": "left", "count": 1}]
    if v == "focus":
        return None if pt is None else [{"op": "click", "x": pt[0], "y": pt[1], "button": "left", "count": 1}]
    if v == "type":
        if "target" in g:
            if pt is None:
                return None
            # A one-line field's old text is replaced: click, select all, type.
            return [{"op": "click", "x": pt[0], "y": pt[1], "button": "left", "count": 1},
                    {"op": "key", "keys": ["cmd", "a"]}, {"op": "type", "text": g["text"]}]
        return [{"op": "type", "text": g["text"]}]
    if v == "scroll":
        if g.get("direction") == "to" or "target" in g and pt is None:
            return None
        if "dy" in g:
            dx, dy = g["dx"], g["dy"]
            way = ("down" if dy > 0 else "up") if abs(dy) >= abs(dx) else ("right" if dx > 0 else "left")
            return [{"op": "scroll", "x": pt[0], "y": pt[1], "direction": way, "amount": max(abs(dx), abs(dy))}]
        x, y = pt or (500, 500)
        return [{"op": "scroll", "x": x, "y": y, "direction": g["direction"], "amount": g.get("amount") or 5}]
    if v == "wait":
        return [{"op": "wait", "ms": g["ms"]}]
    if v == "done":
        return [{"op": "done", "text": g.get("text", "")}]
    if v == "say":
        return [{"op": "answer", "text": g.get("text", "")}]
    if a.mutating:
        return None  # open, close, place, select, set, hold, release
    return []


def thought(step: Step) -> str:
    return " ".join(a.args.get("text", "") for a in step.actions if a.verb == "think").strip()


def step_primitives(step: Step) -> list[dict] | None:
    out: list[dict] = []
    for a in step.actions:
        if a.outcome in ("rejected", "denied"):
            continue  # never ran: not part of what was done
        p = primitives(a)
        if p is None:
            return None
        out += p
    return out or None


def _per_step(tasks: list[Task], render: Callable[[Task, int, Step, list[dict], list[str], Images], dict | None],
              images: Images | None, skipped: list[str], mask_failed: bool = True) -> Iterator[dict]:
    images = images or Images()
    for task in tasks:
        history: list[str] = []
        for i, s in enumerate(task.steps):
            prims = step_primitives(s)
            if prims is None or not s.image_paths or mask_failed and s.outcome in BAD:
                skipped.append(f"{task.id}:t{s.turn}")
                # Not a record, but it happened: later records see it as written.
                history.append("; ".join(a.line for a in s.actions if a.verb != "think" and a.outcome not in ("rejected", "denied")))
                continue
            rec = render(task, i, s, prims, history, images)
            summary = rec.pop("_summary", "") if rec else ""
            if rec is None:
                skipped.append(f"{task.id}:t{s.turn}")
            history.append(summary)
            if rec is not None:
                yield rec


# ------------------------------------------------------------------ qwen-tool
QWEN_TOOL = {
    "type": "function",
    "function": {
        "name": "computer_use",
        "description": ("Use a mouse and keyboard to interact with a macOS computer, and take screenshots. "
                        "Coordinates are on a 0-1000 grid over the screenshot: [0, 0] is top-left, [1000, 1000] bottom-right."),
        "parameters": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["key", "type", "mouse_move", "left_click", "left_click_drag", "right_click",
                                                      "middle_click", "double_click", "triple_click", "scroll", "hscroll", "wait",
                                                      "terminate", "answer"]},
                "keys": {"type": "array", "description": "Keys pressed together, e.g. [\"cmd\", \"n\"]."},
                "text": {"type": "string"},
                "coordinate": {"type": "array", "description": "[x, y] on the 0-1000 grid."},
                "pixels": {"type": "number", "description": "Scroll amount: positive up (or right), negative down (or left)."},
                "time": {"type": "number", "description": "Seconds to wait."},
                "status": {"type": "string", "enum": ["success", "failure"]},
            },
        },
    },
}
QWEN_SYSTEM = ("You are a helpful assistant.\n\n# Tools\n\nYou may call one or more functions to assist with the user query.\n\n"
               "You are provided with function signatures within <tools></tools> XML tags:\n<tools>\n"
               + json.dumps(QWEN_TOOL, ensure_ascii=False)
               + "\n</tools>\n\nFor each function call, return a json object with function name and arguments within "
                 "<tool_call></tool_call> XML tags:\n<tool_call>\n{\"name\": <function-name>, \"arguments\": <args-json-object>}\n</tool_call>")


def _qwen_calls(p: dict) -> list[dict]:
    op = p["op"]
    if op == "click":
        name = {"right": "right_click", "middle": "middle_click"}.get(p["button"], "triple_click" if p["count"] == 3 else "left_click")
        return [{"action": name, "coordinate": [p["x"], p["y"]]}]
    if op == "double":
        return [{"action": "double_click", "coordinate": [p["x"], p["y"]]}]
    if op == "move":
        return [{"action": "mouse_move", "coordinate": [p["x"], p["y"]]}]
    if op == "drag":
        return [{"action": "mouse_move", "coordinate": [p["x1"], p["y1"]]}, {"action": "left_click_drag", "coordinate": [p["x2"], p["y2"]]}]
    if op == "key":
        return [{"action": "key", "keys": p["keys"]}]
    if op == "type":
        return [{"action": "type", "text": p["text"]}]
    if op == "scroll":
        sign = 1 if p["direction"] in ("up", "right") else -1
        return [{"action": "hscroll" if p["direction"] in ("left", "right") else "scroll", "coordinate": [p["x"], p["y"]], "pixels": sign * p["amount"]}]
    if op == "wait":
        return [{"action": "wait", "time": round(p["ms"] / 1000, 2)}]
    if op == "answer":
        return [{"action": "answer", "text": p["text"]}]
    if op == "done":
        return ([{"action": "answer", "text": p["text"]}] if p["text"] else []) + [{"action": "terminate", "status": "success"}]
    return []


def qwen_tool_records(tasks: list[Task], *, images: Images | None = None, skipped: list[str] | None = None,
                      mask_failed: bool = True) -> Iterator[dict]:
    def render(task: Task, i: int, s: Step, prims: list[dict], history: list[str], images: Images) -> dict:
        calls = [c for p in prims for c in _qwen_calls(p)]
        body = "\n".join("<tool_call>\n" + json.dumps({"name": "computer_use", "arguments": c}, ensure_ascii=False) + "\n</tool_call>" for c in calls)
        th = thought(s)
        paths = [images(p) for p in s.image_paths]
        prev = "\n".join(f"Step {n + 1}: {h}" for n, h in enumerate(history) if h)
        text = f"The user query: {task.text}" + (f"\nTask progress (previous actions):\n{prev}" if prev else "")
        return {"id": f"{task.id}:t{s.turn}", "images": paths,
                "messages": [{"role": "system", "content": QWEN_SYSTEM},
                             {"role": "user", "content": [{"type": "text", "text": text}] + [{"type": "image", "image": p} for p in paths]},
                             {"role": "assistant", "content": (th + "\n" if th else "") + body}],
                "meta": _meta(task, [s]), "_summary": "; ".join(json.dumps(c, ensure_ascii=False) for c in calls)}
    yield from _per_step(tasks, render, images, skipped if skipped is not None else [], mask_failed)


# ------------------------------------------------------------------ ui-tars
UITARS_PROMPT = """You are a GUI agent. You are given a task and your action history, with screenshots. You need to perform the next action to complete the task.

## Output Format
```
Thought: ...
Action: ...
```

## Action Space
click(start_box='(x,y)')
left_double(start_box='(x,y)')
right_single(start_box='(x,y)')
drag(start_box='(x1,y1)', end_box='(x2,y2)')
hotkey(key='cmd n')
type(content='xxx') # Use escape characters \\', \\" and \\n in content.
scroll(start_box='(x,y)', direction='down or up or right or left')
wait() # Sleep for 5s and take a screenshot to check for any changes.
finished(content='xxx') # Use escape characters \\', \\" and \\n in content.

## Note
- Coordinates are on a 0-1000 grid over the screenshot.
- Write a small plan and finally summarize your next action (with its target element) in one sentence in `Thought` part.

## User Instruction
"""


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"').replace("\n", "\\n")


def _uitars_action(p: dict) -> str | None:
    op = p["op"]
    if op == "click":
        if p["button"] == "right":
            return f"right_single(start_box='({p['x']},{p['y']})')"
        return f"left_double(start_box='({p['x']},{p['y']})')" if p["count"] == 2 else f"click(start_box='({p['x']},{p['y']})')"
    if op == "double":
        return f"left_double(start_box='({p['x']},{p['y']})')"
    if op == "drag":
        return f"drag(start_box='({p['x1']},{p['y1']})', end_box='({p['x2']},{p['y2']})')"
    if op == "key":
        return f"hotkey(key='{' '.join(p['keys'])}')"
    if op == "type":
        return f"type(content='{_esc(p['text'])}')"
    if op == "scroll":
        return f"scroll(start_box='({p['x']},{p['y']})', direction='{p['direction']}')"
    if op == "wait":
        return "wait()"
    if op == "done":
        return f"finished(content='{_esc(p['text'])}')"
    return None  # move, answer: not in the UI-TARS desktop action space


def uitars_records(tasks: list[Task], *, images: Images | None = None, skipped: list[str] | None = None,
                   screenshots: int = 5, mask_failed: bool = True) -> Iterator[dict]:
    """One record per turn: the instruction, the last `screenshots - 1`
    turns as picture + response, then this turn's picture and response."""
    done_steps: dict[str, list[tuple[list[str], str]]] = {}

    def render(task: Task, i: int, s: Step, prims: list[dict], history: list[str], images: Images) -> dict:
        actions = [x for x in (_uitars_action(p) for p in prims) if x]
        if not actions:
            return None  # type: ignore[return-value]
        response = f"Thought: {thought(s)}\nAction: " + "\n\n".join(actions)
        paths = [images(p) for p in s.image_paths][-1:]
        past = done_steps.setdefault(task.id, [])
        msgs: list[dict] = [{"role": "user", "content": UITARS_PROMPT + task.text}]
        all_paths: list[str] = []
        for pp, resp in past[-(screenshots - 1):] if screenshots > 1 else []:
            msgs += [{"role": "user", "content": [{"type": "image", "image": x} for x in pp]}, {"role": "assistant", "content": resp}]
            all_paths += pp
        msgs += [{"role": "user", "content": [{"type": "image", "image": x} for x in paths]}, {"role": "assistant", "content": response}]
        all_paths += paths
        past.append((paths, response))
        return {"id": f"{task.id}:t{s.turn}", "messages": msgs, "images": all_paths, "meta": _meta(task, [s]), "_summary": response}
    yield from _per_step(tasks, render, images, skipped if skipped is not None else [], mask_failed)


# ------------------------------------------------------------------ opencua
_PYKEYS = {"cmd": "command", "command": "command", "opt": "option", "alt": "option", "option": "option", "return": "enter",
           "escape": "esc", "esc": "esc", "delete": "backspace", "forwarddelete": "delete", "ctrl": "ctrl", "control": "ctrl",
           "shift": "shift", "space": "space", "tab": "tab", "up": "up", "down": "down", "left": "left", "right": "right"}


def _pyautogui(p: dict) -> str | None:
    op = p["op"]
    if op == "click":
        extra = (", button='right'" if p["button"] == "right" else ", button='middle'" if p["button"] == "middle" else "") + (f", clicks={p['count']}" if p["count"] > 1 else "")
        return f"pyautogui.click(x={p['x']}, y={p['y']}{extra})"
    if op == "double":
        return f"pyautogui.doubleClick(x={p['x']}, y={p['y']})"
    if op == "move":
        return f"pyautogui.moveTo(x={p['x']}, y={p['y']})"
    if op == "drag":
        return f"pyautogui.moveTo(x={p['x1']}, y={p['y1']})\npyautogui.dragTo(x={p['x2']}, y={p['y2']}, duration=0.5)"
    if op == "key":
        keys = [_PYKEYS.get(k, k) for k in p["keys"]]
        return f"pyautogui.press({keys[0]!r})" if len(keys) == 1 else "pyautogui.hotkey(" + ", ".join(repr(k) for k in keys) + ")"
    if op == "type":
        return f"pyautogui.write(message={p['text']!r})"
    if op == "scroll":
        n = p["amount"] if p["direction"] in ("up", "right") else -p["amount"]
        fn = "hscroll" if p["direction"] in ("left", "right") else "scroll"
        return f"pyautogui.moveTo(x={p['x']}, y={p['y']})\npyautogui.{fn}({n})"
    if op == "wait":
        return f"computer.wait(seconds={round(p['ms'] / 1000, 2)})"
    if op == "done":
        return f"computer.terminate(status='success', answer={p['text']!r})"
    if op == "answer":
        return None
    return None


def _describe(a: Action) -> str:
    g = a.args
    target = f' "{g["target"]}"' if g.get("target") else ""
    if a.verb in ("click", "double", "move") and a.coords:
        what = {"click": "Click", "double": "Double-click", "move": "Move the pointer"}[a.verb]
        return f"{what} at ({a.coords[0][0]}, {a.coords[0][1]})."
    if a.verb == "press":
        return f"Press {'+'.join(g['keys'])}." if g.get("keys") else f"Click{target}."
    if a.verb == "type":
        return f'Type "{g.get("text", "")}"' + (f" into{target}." if target else ".")
    if a.verb == "drag":
        return f"Drag from ({a.coords[0][0]}, {a.coords[0][1]}) to ({a.coords[1][0]}, {a.coords[1][1]})."
    if a.verb == "scroll":
        return f"Scroll {g.get('direction') or 'the view'}{target}."
    if a.verb == "wait":
        return f"Wait {g['ms']} ms."
    if a.verb == "done":
        return f"Finish: {g.get('text', '')}"
    if a.verb == "focus":
        return f"Click{target}."
    return a.line


def _observation(context: str) -> str:
    lines = context.splitlines()
    front = next((i for i, x in enumerate(lines) if x.startswith("Front window:")), None)
    if front is None:
        return ""
    return "\n".join(lines[front:front + 13]).strip()


OPENCUA_SYSTEM = ("You are a GUI agent on macOS. You are given a task and a screenshot of the screen. "
                  "Coordinates are on a 0-1000 grid over the screenshot. Output your next action in the requested format, "
                  "with pyautogui code.")


def opencua_records(tasks: list[Task], *, images: Images | None = None, skipped: list[str] | None = None,
                    level: str = "L2", mask_failed: bool = True) -> Iterator[dict]:
    def render(task: Task, i: int, s: Step, prims: list[dict], history: list[str], images: Images) -> dict:
        code = "\n".join(c for c in (_pyautogui(p) for p in prims) if c)
        if not code:
            return None  # type: ignore[return-value]
        acting = [a for a in s.actions if a.outcome not in ("rejected", "denied") and (primitives(a) or [])]
        action = " ".join(_describe(a) for a in acting)
        th, obs = thought(s), _observation(s.context_text)
        l1 = f"## Action:\n{action}\n\n## Code:\n```python\n{code}\n```"
        l2 = f"## Thought:\n{th}\n\n" + l1
        l3 = f"## Observation:\n{obs}\n\n" + l2
        paths = [images(p) for p in s.image_paths]
        prev = "\n".join(f"Step {n + 1}: {h}" for n, h in enumerate(history) if h)
        user_text = f"# Task Instruction:\n{task.text}\n\n" + (f"# Previous Actions:\n{prev}\n\n" if prev else "") + f"Please generate the next move ({level})."
        target = {"L1": l1, "L2": l2, "L3": l3}[level]
        return {"id": f"{task.id}:t{s.turn}", "image": paths[-1] if paths else None, "images": paths,
                "instruction": task.text, "history": [h for h in history if h], "observation": obs, "thought": th,
                "action": action, "code": code, "L1": l1, "L2": l2, "L3": l3,
                "messages": [{"role": "system", "content": OPENCUA_SYSTEM},
                             {"role": "user", "content": [{"type": "image", "image": p} for p in paths] + [{"type": "text", "text": user_text}]},
                             {"role": "assistant", "content": target}],
                "meta": _meta(task, [s]), "_summary": action}
    yield from _per_step(tasks, render, images, skipped if skipped is not None else [], mask_failed)


FORMATS = ("native", "dpo", "qwen-tool", "uitars", "opencua")


def records(fmt: str, tasks: list[Task], *, images: Images | None = None, history: int = DEFAULT_HISTORY,
            skipped: list[str] | None = None, mask_failed: bool = True, level: str = "L2") -> Iterator[dict]:
    if fmt == "native":
        return native_records(tasks, history=history, images=images, mask_failed=mask_failed)
    if fmt == "dpo":
        return dpo_records(tasks, history=history, images=images)
    if fmt == "qwen-tool":
        return qwen_tool_records(tasks, images=images, skipped=skipped, mask_failed=mask_failed)
    if fmt == "uitars":
        return uitars_records(tasks, images=images, skipped=skipped, mask_failed=mask_failed)
    if fmt == "opencua":
        return opencua_records(tasks, images=images, skipped=skipped, level=level, mask_failed=mask_failed)
    raise ValueError(f"unknown format {fmt!r}; use one of {', '.join(FORMATS)}")
