# Training data from Freefall runs

`freefall.trainlog` turns the JSONL telemetry Freefall writes with `--runs-dir`
into training sets for the local model (Qwen 4 35B-A3B with a LoRA) and for
other open computer-use models.

```sh
# what is there
python -m freefall.trainlog stats --runs runs/
python -m freefall.trainlog stats --runs runs/ --filtered --json   # what export would keep

# the main set: Freefall's own conversation, verified tasks only, scrubbed
python -m freefall.trainlog export --format native --runs runs/ --out data/sft.jsonl \
    --dedupe --images-dir data/images

# preference pairs: a failed turn (rejected) and the turn that fixed it (chosen)
python -m freefall.trainlog export --format dpo --runs runs/ --out data/dpo.jsonl --images-dir data/images

# other model families
python -m freefall.trainlog export --format qwen-tool --runs runs/ --out data/qwen_tool.jsonl
python -m freefall.trainlog export --format uitars    --runs runs/ --out data/uitars.jsonl
python -m freefall.trainlog export --format opencua   --runs runs/ --out data/opencua.jsonl --level L2

# check the reader on a log
python -m freefall.trainlog steps --runs runs/20261201-100000-abc123.jsonl --keep-failures
```

`runs/` holds what you typed and saw. Exports are scrubbed by default, but
read a sample before you share a set with anyone.

## What is read

One session log can hold several tasks. A task runs from `task_start` (or its
first `turn`) to `run_done`; each planner turn is one step:

| step field | from |
|---|---|
| `task` | the `task` event if logged, else the first turn's context (`The user says: "..."` / `Task: ...`) |
| `turn`, `context_text`, `frame_seq`, `frame_t`, `request_t` | `turn` |
| `image_paths` | `turn.images`, else `<log stem>/frames/<frame_seq>.jpg` |
| `reply_text`, `ttft_ms`, input/output/cached tokens | `turn_done` |
| `actions` | the reply parsed line by line: verb, args, coordinates on the 0-1000 grid |
| action `outcome` | `ok`, `failed` (`timing.extra.error`, an `expect` never seen, a refused `done`), `rejected` (`rejected` event), `denied` (safety gate), `not_run` (cut, after `done`) |
| `expect` | `expect` events (text, seen, ms) |
| `verified_done` | the step wrote `done` and `run_done.status == "done"` (verified by step_done) |
| wall times | `turn` / `turn_done` session clock, frame and request times |

A torn last line (Freefall killed mid-write) ends the log; other bad lines are skipped.

## Filters

| option | effect |
|---|---|
| (default) | only tasks whose `run_done.status` is `done` (verified); turns with no reply dropped; text scrubbed |
| `--keep-failures` | keep tasks that ended any other way (`unverified`, `asked`, `max_turns`, `error`, ...) |
| `--drop-rejected` | drop turns with a rejected or denied command |
| `--dedupe` | drop a turn whose state (context minus the clock line, plus screenshot bytes) was already seen |
| `--no-redact` | keep text as logged |
| `--no-mask` | train on failed turns too (by default native marks them `"loss": false`, other formats leave them out) |

Scrubbing uses `freefall.redact` (API keys, bearer tokens, JWTs) plus email
addresses (`[email]`), runs of 9+ digits (`[number]`), `password: ...`
pairs, long letter-and-digit tokens, and whatever is typed into a field whose
name says password, passcode, PIN, token or key.

## Formats

All coordinates are on Freefall's **0-1000 grid** over the screenshot as the
model saw it: x then y, `0 0` top-left, `1000 1000` bottom-right, integers.
Never pixels.

### native (the main one)

Exactly what Freefall sends a local model: `NATIVE_PROMPT` as system, then per
turn a user message (the context text first, then the picture) and the reply
as the assistant message, as Freefall remembers it (`clean_reply`). One record
per task, split every `--history` turns (16, where Freefall starts its own
conversation over).

```json
{"id": "20261201-100000-aaaaaa#0:0",
 "messages": [
  {"role": "system", "content": "You are Freefall. You live on this Mac beside the user: ..."},
  {"role": "user", "content": [
    {"type": "text", "text": "The user says: \"Write hello in a new note\"\nNow: ...\nFront window: Finder, titled \"Desktop\"\n(no controls listed: work from the picture)"},
    {"type": "image", "image": "images/3f2a9c1e0b7d4a55.jpg"}]},
  {"role": "assistant", "content": "open \"Notes\"\nthink \"Notes opens; a new note comes next.\"\nexpect \"Notes\"\npress \"File > New Note\"", "loss": true},
  {"role": "user", "content": [{"type": "text", "text": "Task: Write hello in a new note\nSteps ran: all ok\nFront window: Notes, titled \"New Note\"\ntextarea \"Body\""},
                               {"type": "image", "image": "images/9b0c7e21d4f8a611.jpg"}]},
  {"role": "assistant", "content": "type \"hello\"\nclick 512 300\ndone \"Wrote hello in a new note.\"", "loss": true}],
 "images": ["images/3f2a9c1e0b7d4a55.jpg", "images/9b0c7e21d4f8a611.jpg"],
 "meta": {"task": "Write hello in a new note", "status": "done", "verified": true, "turns": [1, 2], "outcomes": ["ok", "ok"]}}
```

`loss: false` marks an assistant turn whose step failed: it stays in the
conversation as context (the next turn's feedback refers to it) but should not
be learned from. ms-swift reads a per-message `loss` key; for trainers that do
not, drop those records' turns or use `--drop-rejected`. For LLaMA-Factory's
sharegpt layout, replace each image part with an `<image>` token in the text
and keep the top-level `images` list (same order).

### dpo

Native-shaped pairs for DPO/ORPO (TRL's conversational layout): the prompt is
the conversation up to and including a turn whose step failed, `rejected` is
what the model wrote there, `chosen` is the next turn's reply that went right.

```json
{"id": "20261202-090000-bbbbbb#0:t1",
 "prompt": [{"role": "system", "content": "You are Freefall. ..."},
            {"role": "user", "content": [{"type": "text", "text": "Task: Log in to the demo site\nFront window: Safari, titled \"Login\"\n..."},
                                         {"type": "image", "image": "images/1c....jpg"}]}],
 "chosen":   [{"role": "assistant", "content": "press \"Sign In\"\nexpect \"Welcome\""}],
 "rejected": [{"role": "assistant", "content": "think \"Fill the form, then sign in.\"\n...\nclick 400 600"}],
 "meta": {"why": ["click 400 600 -> failed: no window there"]}}
```

The chosen reply was written after the model saw the failure, so these pairs
teach "do what worked" more than a clean counterfactual. Keep the set small and
use it after SFT.

### qwen-tool

Qwen-VL `computer_use` function calls (Qwen-Agent's `<tools>` system prompt),
one record per turn, earlier turns as a text history.

```json
{"messages": [
  {"role": "system", "content": "You are a helpful assistant.\n\n# Tools ... computer_use ... 0-1000 grid ..."},
  {"role": "user", "content": [{"type": "text", "text": "The user query: Log in to the demo site\nTask progress (previous actions):\nStep 1: type in \"Email\" ...; click 400 600"},
                               {"type": "image", "image": "images/4d....jpg"}]},
  {"role": "assistant", "content": "<tool_call>\n{\"name\": \"computer_use\", \"arguments\": {\"action\": \"left_click\", \"coordinate\": [500, 600]}}\n</tool_call>"}]}
```

### uitars

UI-TARS `Thought:` / `Action:` with `click(start_box='(x,y)')`, `left_double`,
`right_single`, `drag`, `hotkey(key='cmd n')`, `type(content='...')`,
`scroll(start_box=..., direction=...)`, `wait()`, `finished(content='...')`.
The last four turns come along as picture + response history. Several
actions of one Freefall turn are written one after another, separated by a
blank line.

```
Thought: Fill the form, then sign in.
Action: click(start_box='(500,420)')

hotkey(key='cmd a')

type(content='[email]')
```

### opencua

OpenCUA levels: `L1` action, `L2` thought + action, `L3` observation (the
front window and the first controls of the context) + thought + action, each
with pyautogui code (grid coordinates). `--level` picks the one used as the
assistant message; all three are in the record.

~~~
## Thought:
Fill the form, then sign in.

## Action:
Type "[email]" into "Email". Click at (400, 600).

## Code:
```python
pyautogui.click(x=500, y=420)
pyautogui.hotkey('command', 'a')
pyautogui.write(message='[email]')
pyautogui.click(x=400, y=600)
```
~~~

### What the three foreign formats cannot hold

They have no `open "App"`, `close`, `place`, `select`, `set`, `scroll to "text"`
or named element presses. A turn with such a line is left out of those formats
(counted in `turns_skipped`). `press "Name"`, `type in "Field" ...` and
`focus "Field"` become a click at the element's centre once the log records
the element's box (hook 4 below); until then they are skipped too. `think`
becomes the thought; `note`, `plan`, `expect`, `inspect`, `find` and drawings
are dropped.

## Recipe for the Qwen 4 35B-A3B LoRA

1. **Train on `native`.** It is the exact input and output the model meets at
   inference: same system prompt, same context text, same command language,
   same conversation shape. The foreign formats are for training or comparing
   other model families, not for this LoRA.
2. **Data:** verified tasks only (the default), `--dedupe`, scrubbed. Failed
   turns inside a successful task stay as context with `loss: false`: the model
   learns to recover after a failure without learning the mistake.
3. **Mix** (starting point, by assistant turns):
   - ~80% native SFT from verified runs;
   - ~10-15% native turns that came right after a failure (they are already in
     the set; upsample them ×2 if recovery is weak);
   - ~5-10% short native turns where the reply is only `done "..."` (talk,
     answers) so the model keeps answering without acting when it should.

   Then a short DPO pass on `dpo` (beta ~0.1, lr ~5e-7 to 1e-6, one epoch).
4. **Coordinates:** 0-1000 grid, integers, x then y, over the picture as sent
   (the front window or the display). Freefall converts to pixels itself. Do
   not mix in pixel-space data (Qwen 2.5-VL style) or the model will mix the two.
5. **Images:** JPEG, long edge **768 px** (`Config.video_edge`), aspect kept,
   both sides even, quality 75: what `capture/clip.py` sends. `--images-dir`
   writes them so. Keep the text part before the picture, as Freefall does.
6. **System prompt:** export with the `NATIVE_PROMPT` the model will run with.
   When it changes, export again; old runs then train the new prompt with old
   replies, so check `meta.system_prompt_id`.
7. **Context length:** 16 turns per record (`--history 16`) matches Freefall
   starting the conversation over; long CLI tasks run with 40.
8. **LoRA starting point:** rank 16-32, alpha = 2×rank, lr 1e-4, 2-3 epochs,
   on the attention and shared projections; leave the MoE router frozen. Hold
   out whole sessions (not turns) for evaluation.

Freefall's warm-up exchange (the made-up "otters" conversation the provider
puts before a task in video mode) is not in the records: it never happened.

## Hooks the telemetry still needs

The exporter works on today's logs, but these fields make the data complete.
They belong in `brain/loop.py` (and `telemetry.py`), outside this module:

1. **Screenshots** (needed for any image training): in `Brain._turn`, after
   `images = ...`, write the JPEG bytes the provider sends (scaled to
   `video_edge`, quality 75) to `<runs_dir>/<session_id>/frames/<frame.seq>.jpg`
   (attached crops as `<seq>-x<i>.jpg`, owner-only like the log) and add
   `images=[relative paths]` and `look=look` to the `turn` event.
2. **Task text:** `self._log("task", text=task)` at the start of `Brain._run`
   (today it is read back from the first context).
3. **Prompt id:** add `prompt_id` (`"native"` or the `system_prompt(...)`
   variant) and a short hash of the prompt to the `turn` event.
4. **Element boxes:** in `Brain._dispatch`, for `el_press` / `el_type` /
   `el_focus` (and named clicks), `timing.extra["box"] = [x, y, w, h]` of
   `cmd.args["element"]` on the 0-1000 grid of the turn's frame.
5. **`run_done.verified_p`:** the step_done probability, to filter by confidence.
6. **Video turns:** a `clip=true` flag on `turn` when a video clip was sent
   instead of a still, and the number of clips read ahead.
