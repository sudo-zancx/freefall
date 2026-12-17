<p align="center"><img src="assets/local/hero.svg" alt="Freefall local: talk to your Mac, it does the work. A spoken request, and Freefall finding and fixing a bug in its own terminal window." width="100%"></p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-ff6a35" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/macOS-Apple%20silicon-161442?logo=apple" alt="macOS on Apple silicon">
  <img src="https://img.shields.io/badge/model-yours-161442" alt="Runs on your own model">
  <a href="#help-build-it"><img src="https://img.shields.io/badge/help-wanted-ff6a35" alt="Help wanted"></a>
</p>

**Say what you want done. Freefall looks at your screen, works out the steps, does them with its own pointer, and checks the result.** The model runs on your own hardware: built and tested with Qwen 35B on a PC next to the Mac.

This is a fork of [walidboulanouar/freefall](https://github.com/walidboulanouar/freefall), the open-source voice and screen agent that works with any model. The fork goes deep on one question: how good can it get on a model you run yourself?

> Early and moving fast. It controls a real Mac and it does get things wrong, so watch it work. Esc twice stops the job.

## What it does

- **Talks like a person, works like an agent.** It tells an order from chat, and while it takes your words as chat it runs no steps. It misjudges that now and then; see the table.
- **Takes on whole jobs.** It plans, notices when a step did not work, steps back when it is stuck, and looks up what may be out of date.
- **Uses the Mac natively.** It presses controls by name, reads what has no name with Apple Vision, and has a pointer of its own. A click on something unnamed borrows yours for an instant.
- **Has its own terminal.** It opens a window of its own and never types in yours. Every command is checked against what you asked before it runs.
- **Stays home.** Speech is recognised on the Mac. Pictures of your screen and the text of what you say go only to your model server. Web searches go to Google, place lookups to Apple, and pages it opens load as usual.

<p align="center"><img src="assets/local/mind.svg" alt="How it thinks: hear, look, think, act, check. When it is stuck it steps back, rethinks and starts afresh." width="100%"></p>

## How well does it work?

<p align="center"><img src="assets/local/timed.svg" alt="Measured times: find and fix a bug 34 seconds, compare three iPads 29 seconds, plan a weekend 27 seconds, free disk space 10 seconds, set the volume 4 seconds" width="100%"></p>

| Test | Result |
|---|---|
| Invented orders it acted on | 54 of 57 |
| Invented chat it wrongly acted on | 1 and 2 of 103, in two runs |
| Wrong "I'm done" claims it caught itself | 8 of 11 |
| Terminal commands judged correctly | 38 of 38, in two runs |

The times are one run each on one setup. The tests are our own small sets, and the wording of the rules was tuned while using them. **Not good yet:** chess puzzles, finding a song in Music quickly, and everything nobody has tried. There is no side-by-side with OpenAI Skydive yet; [building that benchmark](#help-build-it) is the most useful thing you could do. More numbers and limits: [VIDEO_INPUT.md](VIDEO_INPUT.md).

## Try it

You need an Apple silicon Mac, Python 3.11 or later, the Command Line Tools, and an OpenAI-compatible server with a model that reads pictures and `video_url` clips. Only Basalt has been tested; its prefix cache matters a lot for speed. You need macOS 14 and Swift 6. Calls by voice use Apple's on-device speech recognition: macOS 26, with the speech model for your language installed. Typing works without it.

```bash
git clone --branch feat/video-session-local https://github.com/GITHUB_USER/freefall
cd freefall
make app
```

```toml
# ~/.config/freefall/config.toml
provider = "openai-compatible:YOUR-MODEL"
screen_input = "video"
video_edge = 768
reasoning_effort = "none"

[base_urls]
openai-compatible = "http://127.0.0.1:8000/v1"   # your server
```

```bash
.venv/bin/freefall doctor              # which permissions are missing (it does not test your server)
.venv/bin/freefall companion --yes-live
```

The terminal app you start it from needs Screen Recording, Accessibility and Input Monitoring in Privacy & Security, and a restart after that. Calls also need the microphone.

For much better recognition on calls, fetch NVIDIA's Parakeet speech model once on each Mac (about 470 MB from Hugging Face, into `~/Library/Application Support/FluidAudio/Models/parakeet-tdt-0.6b-v3`):

```bash
app/build/freefall-client voice-model
```

Apple's recogniser still shows the words as you speak; when you pause, Parakeet hears the whole sentence again on the Neural Engine (about 0.1 s) and that is what Freefall acts on. Without the model, calls use Apple's words as before. On the hearing benchmark (`benchmarks/hearing/run.sh`) it cut the word error rate from 7.7% to 2.7% (29% to 7% with a humming fan).

Control-Shift-Space opens the panel; the microphone button starts a call. A server on another machine should be reached over `https://` or an SSH tunnel, because your screen travels to it; plain `http://` to another machine is refused unless you allow it yourself. The rest is in [VIDEO_INPUT.md](VIDEO_INPUT.md).

## What it will not do

It is built not to spend money, type passwords, use `sudo`, open SSH sessions or answer macOS permission prompts, and to send, delete or install only when your own words ask for exactly that. Some of this is fixed rules and some is the model's judgment, and either can miss. The companion does not stop to ask each time, so try it on things you can undo.

## Help build it

The goal is frontier-level computer use on a model you own. These would move it most:

| | What | Good for |
|---|---|---|
| **Benchmark** | 50 everyday Mac jobs with a checkable end state, scored on success, time and wrong actions | anyone with a Mac |
| **Speed** | Measure capture to first action, then cut it | inference and systems people |
| **Voice** | Interruptions, shorter pauses, natural turn-taking | audio people |
| **Hands** | Apps with no accessibility names: canvases, games, Electron | macOS developers |
| **Training** | A small open set of recorded jobs to fine-tune on, made for the purpose, never from private use | ML people |

Read [CONTRIBUTING.md](CONTRIBUTING.md), open an issue with what you want to try, and send small pull requests. One rule above all: **no scripts for single apps or tasks.** A fix has to make it better everywhere.

## Credits

Freefall is made by [Walid Boulanouar](https://github.com/walidboulanouar) and its contributors; fixes that help everyone go back there. MIT licensed, like the original. The graphics are drawn by [`assets/local/draw.py`](assets/local/draw.py).
