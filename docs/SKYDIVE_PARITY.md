# Freefall → Skydive parity blueprint

Research date: 2026-12-18. Sources are listed at the end. "Verified" means a primary or credible source says it; everything else is our design choice.

## What Skydive is (verified)

- A mode of the ChatGPT Mac app (macOS 26+), launched 2026-12-14. It works on the user's real desktop, not a VM. It needs Screen Recording, Accessibility and Microphone permission.
- The model is GPT-6.1 Terra (October 2026) in a special streaming serving path. The public API Terra takes text and images only. Skydive streams live desktop video and raw microphone audio tokens into one model, reportedly over WebRTC.
- Terra is not the most accurate computer-use model (OSWorld 2.1: 74.2% at max effort; others score 78–84%). It wins on speed and cost. Skydive is about as accurate as the old loop, but takes about 2 min per task against 11 min.
- One model watches, listens, thinks and acts at the same time, with no screenshot-then-wait loop. It starts acting before the user finishes speaking, and knows when it is being addressed without push-to-talk.
- Actions come in ordered batches (API `computer_call.actions[]`): click, double_click, drag, move, scroll, keypress, type, wait. The model is done when it sends no more actions.
- Control:
  - Moving the mouse or typing pauses it.
  - Esc twice within 1 s stops it.
  - Sending and deleting pause a few seconds with Dismiss and Approve.
  - Safety is a two-tier monitor that can block an action: fast probes on every token, escalating to a reasoning model.
- UI:
  - A small top-centre panel that can be dragged to either top corner.
  - Its own cursor, described as a "blue orb".
  - Drawings and notes on screen, each with an X to dismiss it.
  - Two modes: Act and Guide.
  - Pace setting: Deliberate, Balanced or Fast.
  - Ctrl+Space opens it; Cmd+D switches between typing and speaking.
- Reviewers found:
  - Mistakes happen faster, not less often.
  - It struggles with moving targets.
  - Chatting with it mid-task makes it slow and confused.
  - App and page load times are often the bottleneck.

## What the literature says moves the needle (verified)

- Planning dominates: 75–94% of agent time goes to model calls; screenshots 1–4%; executing actions 1–2%.
- Several actions per observation roughly halve the number of steps.
- Too many images dilute attention. Turning old screens into text notes beats re-sending them.
- Speculation pays only where it is cheap to undo. A strong-model check before irreversible steps costs little speed.
- Starting work on partial speech is fast but error-prone, and correcting mid-task is still unsolved. Keep early starts to reversible steps.

## Where Freefall stands

| Skydive | Freefall now | Gap / plan |
|---|---|---|
| One model, video and audio in | Text plus picture per turn. Speech goes through Apple partials plus Parakeet. | No local audio-token model. Keep the ASR path; train the LoRA on ASR-noisy text. |
| Acts while you speak | Early start on partial speech; only `open` and thinking run until the sentence ends | Done. Tune what may run early. |
| Batched actions, run as they stream | Yes: each line runs as soon as it arrives; up to 40 steps per reply | Done |
| Fast reaction | Model turn ~0.2 s text-only, 0.9 s with one 768 px picture, 1.5–1.7 s with a 4-frame clip | One still by default; first turn without a picture when the controls list is rich (done); engine read-ahead under test |
| Typed and spoken in one panel | Hotkey panel and voice call | Typed requests now skip the order check (done) |
| Top-centre panel, orb cursor, Act/Guide, pace, Approve/Dismiss | Top-centre pill, pointer, guide mode, pace verb, Allow/Cancel | Panel redesign in progress |
| Mouse moves → pause; Esc×2 → stop | Input monitor and Esc×2 | Verify live |
| Risky steps pause for review | Model-judged SafetyGuard plus confirm | Keep |
| Measured on OSWorld | None | evals/ suite in progress |
| Trained for speed per step | The user trains LoRAs | Training-data exporter in progress (src/freefall/trainlog) |

## Work in flight

1. Core speed (lead): typed skip, screen pre-opened, parallel warm-up, picture-free first turn. Done in 56d0e3e. Next: the done-verification waits, and one still per turn.
2. Panel UI (agent): Skydive-like panel, orb, Act/Guide and pace controls, Approve/Dismiss.
3. Evaluation suite (agent): `evals/`, about 35 self-checking safe tasks, speed and success per model build.
4. Training data (agent): `python -m freefall.trainlog export` to native, Qwen tool-call, UI-TARS and OpenCUA formats.
5. Engine experiments (agent): image prefix caching, picture size against accuracy, concurrency on the lane.

## Sources

openai.com/index/meet-skydive · help.openai.com/en/articles/20001745 · openai.com/index/introducing-gpt-6-1-terra · deploymentsafety.openai.com/gpt-6-1-terra (§10) · developers.openai.com/api/docs/guides/tools-computer-use · macstories.net/stories/openais-skydive-redefines-computer-use-again · venturebeat.com (Skydive launch) · engadget.com (Skydive) · theaibridges.substack.com/p/chatgpt-skydive-tested-on-mac · mindstudio.ai/blog/skydive-hands-on-first-impressions · arxiv 2506.16042 (OSWorld-Human) · arxiv 2510.04371 (Speculative Actions) · arxiv 2612.00870 (HybridSpec-CUA) · arxiv 2606.29472 (AOI) · platform.claude.com computer-use docs · github.com/xlang-ai/OpenCUA · huggingface.co/ByteDance-Seed/UI-TARS-1.5-7B
