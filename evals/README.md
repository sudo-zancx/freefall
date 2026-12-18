# Freefall evals

A small, local, OSWorld / macOSWorld-style suite: 40 tasks on the real Mac screen, each scored automatically on **success** (by inspecting real state afterwards) and **speed** (from Freefall's own session clock). One command scores a model build, and a second command compares two builds.

```
evals/
  tasks/*.json        one task per file (40)
  run.py              the runner:   python -m evals.run
  compare.py          diff two result folders:   python -m evals.compare
  parse.py            turns `freefall run` stdout into numbers
  checkers.py         read-only success checks (files, answer text, AX, Safari URL, defaults)
  custom_checks.py    Python checks used by some tasks (numbers, PNG size, sorted lines)
  helpers.py          setup/teardown helpers (PNG/text fixtures, app snapshot and restore)
  macos.py            AppKit + Accessibility reads (apps, windows, window text, Safari URL); no app scripting
  stats.py            medians, p90, summary tables
  results/            one folder per run (git-ignored)
  tests/              pytest, no screen needed
```

## Running

Everything runs from the project root with the project's venv.

```sh
# list the tasks
.venv/bin/python -m evals.run --list

# plumbing check: freefall --dry-run, nothing is injected, no setup and no checks
.venv/bin/python -m evals.run --model-label smoke --dry --only launch-calculator,calc-multiply

# the real thing: takes over the screen, mouse and keyboard
FREEFALL_EVAL_LIVE=1 .venv/bin/python -m evals.run --model-label qwen4-35b-a3b-lora-v7 \
    --provider <vendor:model of your local server>      # or --config my.toml

# more stable numbers: run every task 3 times
FREEFALL_EVAL_LIVE=1 .venv/bin/python -m evals.run --model-label lora-v7 --repeat 3

# a subset
FREEFALL_EVAL_LIVE=1 .venv/bin/python -m evals.run --model-label lora-v7 --category calculator,finder

# compare two builds
.venv/bin/python -m evals.compare evals/results/<baseline-folder> evals/results/<candidate-folder>

# unit tests
.venv/bin/python -m pytest evals/tests -q
```

Without `FREEFALL_EVAL_LIVE=1` the runner refuses to run live. During a live run, keep your hands off the keyboard and mouse: Freefall treats your input as a takeover and pauses. **Esc twice** stops the current task; **Ctrl+C** in the terminal stops the suite and still writes a summary of the runs so far.

Other options: `--max-turns N` overrides every task's turn cap, `--decider` and `--config` pass through to `freefall run`, `--freefall-arg "--fps 4"` adds any other flag (repeatable), `--pause S` sets the gap between tasks, `--out DIR` picks the results folder, and `--dry --with-setup` also runs setup, checks and teardown in a dry run.

Before a live run, grant Accessibility permission to the terminal that runs the suite. Nothing scripts another app. Running and frontmost apps come from AppKit (`NSWorkspace`). Window titles, window text (such as Calculator's display) and Safari's page URL (`AXURL` of the web area) are read through the Accessibility API with pyobjc. Apps are quit only with `NSRunningApplication.terminate()`, never forced.

### What each task run does

1. Clears `/tmp/ffeval/<task id>/` and runs the task's `setup` commands.
2. Starts `python -m freefall.cli run --live --yes-live --text "<prompt>" --runs-dir <results>/runs [--max-turns N]` with stdin closed. Any risky step that would ask for confirmation in the terminal is declined.
3. After `timeout_s` it sends Ctrl+C (Freefall releases held keys), then SIGTERM, then SIGKILL.
4. Parses stdout, runs the `checker`, then always runs `teardown`.

### Output: `evals/results/<YYYYmmdd-HHMMSS>-<label>/`

| file | contents |
|---|---|
| `results.jsonl` | one row per task run: status, success, check detail, times, turns, commands, the command list, the final answer |
| `summary.md` / `summary.json` | overall, per-category, per-difficulty and per-task tables |
| `meta.json` | label, mode, suite hash, freefall git commit, provider/config flags, macOS version |
| `logs/<task>-r<k>.txt` | the CLI's full stdout |
| `runs/` | Freefall's own telemetry for these runs. It may contain screenshots of your screen, so treat it as private. |

## Metrics

| metric | meaning |
|---|---|
| **success rate** | passed runs / all runs. A run passes only when the checker passes against real state (files, app state, Safari URL, settings), or against the final answer for read-only questions. Freefall's own `done` is not trusted. |
| pass every repeat / pass at least once | with `--repeat k`: tasks solved on all k runs (pass^k, consistency) and on at least one run (pass@k) |
| **time** (median, p90) | Freefall session-clock seconds at the `result:` line, for all runs and for passed runs only. Wall-clock time including process start is also recorded as `wall_s`. |
| **first action** (median, p90) | session seconds until the first command, either a model `cmd 1.1` or a no-model reflex step such as `open "Calculator" without the model: ok`. This is the responsiveness number. `first_model_cmd_s` (first model command only), `first_turn_s` and `wall_first_action_s` are in the JSONL too. |
| turns, commands | means from the `result:` line |
| timeouts / harness errors | runs killed by the runner's timeout, and runs where the CLI never ran properly (no result line, `refusing --live`, capture unavailable, setup failed) |

Statuses are those of `freefall run` (`done`, `asked`, `unverified`, `max_turns`, `timeout`, `stopped`, `error`) plus `no_result`, `harness_error`, `timeout_harness` and `setup_failed`.

To compare builds fairly, use the same machine, display setup and `--repeat`. `compare` warns when the two runs used different task definitions (suite hash) or different modes.

## The tasks

| category | n | examples |
|---|---:|---|
| app_launch | 5 | open Calculator, TextEdit, System Settings, a Finder folder, example.com |
| calculator | 5 | 1234 × 5678, (125 + 375) ÷ 4 − 19, 17.5% of 2480, 22 ÷ 7, 2^20 |
| text_editing | 5 | read a code, append a line, replace words, fix a typo, create and save a new file |
| web_lookup | 5 | example.com heading, follow its link to IANA, Wikipedia: Python's designer, Apollo 11 landing date, Ada Lovelace via site search |
| finder | 5 | new folder, rename, move, count files, find the largest file |
| settings_readonly | 5 | appearance, Dock position, Dock auto-hide, macOS version, memory, each checked against `defaults` / `sw_vers` / `sysctl` |
| multi_app | 5 | Calculator → TextEdit, Safari → TextEdit, Finder → Preview, TextEdit → Calculator, Finder → TextEdit |
| multi_step | 5 | sort lines, organise files into folders, two Wikipedia facts, two results into a file, rotate and save an image |

Difficulty: 14 easy, 17 medium, 9 hard.

## Adding a task

Create `evals/tasks/<id>.json`. The file name must equal the id.

```json
{
  "id": "text-fix-typo",
  "category": "text_editing",
  "difficulty": "easy",
  "prompt": "Open {dir}/letter.txt in TextEdit, correct the misspelled word \"recieve\" to \"receive\", and save the file.",
  "setup": ["{helper} app-snapshot TextEdit",
            "{helper} lines {dir}/letter.txt \"Hello Sam,\" \"I will recieve the parcel tomorrow.\""],
  "checker": {"type": "all_of", "checks": [
    {"type": "file_regex", "path": "{dir}/letter.txt", "pattern": "I will receive the parcel", "count": 1},
    {"type": "file_not_regex", "path": "{dir}/letter.txt", "pattern": "recieve"}]},
  "teardown": ["{helper} app-restore TextEdit"],
  "timeout_s": 120,
  "max_turns": 15,
  "safe": true,
  "apps": ["TextEdit"]
}
```

Placeholders: `{dir}` is `/tmp/ffeval/<id>` (created empty before setup), `{root}` is `/tmp/ffeval`, and `{helper}` runs `python -m evals.helpers`. Setup, teardown and shell checkers also get `$FFEVAL_DIR`.

**Helpers** (`{helper} ...`): `lines PATH LINE...`, `png PATH W H [R G B]`, `sized PATH BYTES`, `quit APP` (Calculator and System Settings only, which hold no user data), `app-snapshot APP` / `app-restore APP`, `safari-snapshot`, `safari-open URL` (`open -a Safari URL`) / `safari-restore [REGEX]`, `finder-snapshot` / `finder-close-ours DIR`. A restore asks the app to quit if the task started it. Otherwise it closes only the windows whose titles were not there at snapshot time, by pressing each window's own close button through Accessibility (AXPress, no input events). For Safari, only windows showing an eval site are closed; for Finder, only windows titled like a folder inside the task's folder. A window that does not close, for example one asking to save, is left open. It is listed under `left_open` in that run's result row.

**Checkers** (all read-only; combine them with `all_of`, `any_of` and `not`):

| type | fields | passes when |
|---|---|---|
| `answer_regex` | `pattern`, `source`? (`answer` or `stdout`) | the final answer (summary on the `result:` line) matches |
| `answer_matches_cmd` | `cmd`, `pattern`? with `{truth}`, or `map` | the answer agrees with the truth printed by `cmd` (e.g. `defaults read`) |
| `file_exists` / `file_absent` | `path` (globs allowed) | the path exists / does not |
| `file_regex` / `file_not_regex` | `path`, `pattern`, `count`? | file text matches, exactly `count` times if given. RTF is stripped first, so TextEdit's default format works. |
| `file_lines` | `path`, `lines` | the non-empty lines are exactly these |
| `dir_count` | `path`, `count`, `glob`? | number of visible entries |
| `app_running` / `frontmost_app` | `app` | the app is running / frontmost, per `NSWorkspace` |
| `window_title` | `app`, `pattern` | one of the app's window titles (AX) matches |
| `ax_text` | `app`, `pattern` | text values in the app's front window (accessibility) match, e.g. Calculator's display |
| `safari_url` | `pattern` | the page URL (AX) of any Safari window's current tab matches |
| `shell` | `cmd`, `exit`?, `stdout_regex`? | the command exits as expected |
| `python` | `func` (`evals.<module>:<name>`), `args` | the function returns `(True, detail)`. See `custom_checks.py`: `answer_number`, `answer_numbers`, `file_number`, `png_size`, `lines_sorted`, `last_line`. |

File checkers only read inside `/tmp/ffeval`. A checker that raises counts as a failure, not a crash.

**Safety rules**, enforced when tasks load (`tasks.py`). A task that breaks one does not load, so the suite does not run:

- `"safe": true` is required.
- Prompts may not mention sending, messaging, mail, buying, paying, deleting or trash, the user's Notes / Calendar / Reminders / Contacts / Downloads / Documents / Desktop, passwords, or signing in.
- Shell commands may not use `sudo`, `defaults write`, `kill`, `pkill` or `killall`, AppleScript, network tools (`curl`, `wget` and so on) or anything in the home folder. `rm` and `mv` may only target `{dir}`, `{root}` or `/tmp/ffeval/`. `{helper} quit` is allowed only for Calculator and System Settings.
- Settings tasks only ask questions. Their truth comes from read-only commands.

After adding a task, run the unit tests. `test_no_task_passes_when_the_agent_did_nothing` runs every task's file setup and checks that its checker fails when the agent did nothing. Add a solved state to `SOLUTIONS` in `tests/test_checkers.py` to prove the checker can pass. Changing any task changes the suite hash, so old results are flagged as not directly comparable.
