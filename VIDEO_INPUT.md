# Video input for local models (experimental)

`screen_input = "video"` sends the screen to a local OpenAI-compatible server as short video
clips in one running conversation, instead of one screenshot in a fresh prompt per turn.
Screenshot mode (`screen_input = "image"`) is the default and is unchanged.

```toml
# ~/.config/freefall/config.toml  (top level, above any [table])
provider = "openai-compatible:qwen4-hq"
screen_input = "video"
video_edge = 640          # long edge of the clip; fewer pixels, fewer tokens, faster turns
reasoning_effort = "none" # sent to the server as-is when set
```

## How it works

1. **Capture.** With video input the command line captures from a ScreenCaptureKit stream
   (`--capture-backend sck-stream`, chosen automatically): the system pushes frames as the screen
   changes, up to 10 a second, and nothing is captured per call. The older backend takes one
   screenshot per call (`SCScreenshotManager`) and is still the default for screenshot mode.
2. **Sampling.** Each planner turn takes what was on screen at four evenly spaced times over the
   last two seconds (`capture/clip.py: sample_window`). A screen that did not change gives the same
   picture at several times, as in any recording.
3. **Clip.** Those frames are wrapped as Motion JPEG in an AVI container. Nothing is re-encoded and
   no encoder or new dependency is needed.
4. **Session.** The provider appends each clip to one conversation and never rewrites an earlier
   turn, so a server with a prefix cache reads only the new clip. Text goes before the clip and
   nothing after it, which saves the server one read pass.
5. **Coordinates.** The clip is smaller than the captured frame, so the model answers on the
   0-1000 grid and the brain converts to pixels.

## Watching while acting (read-ahead)

While Freefall acts and waits, a background observer (`brain/loop.py: _observe_loop`) sends each
screen change to the server as a clip and asks for one token. The reply is thrown away; what stays
is the server's cache. The next planner turn opens with those same clips, so it only adds text.
Up to three clips are read ahead per turn; a screen that has not changed is not re-read. A failed
read costs nothing: the turn reads the clip itself.

## What "video" means here, precisely

- The source is a screen stream and the model reads each clip through its video path, with real
  timing between frames.
- It is **not** a continuous feed and the model does not watch while it writes. One request runs at
  a time. Each clip is four frames at 2 frames a second; a change is read after the screen has been
  still for 0.2 s, or once a second while it keeps changing.
- Read-ahead moves the cost; it does not remove it. Reading a clip still takes the server about
  1.05 s. The planner turn is fast only when that read finished while Freefall was busy anyway
  (running the last action, waiting for the app). From a screen change to the first click is still
  about 1.5 s on this server.
- The first turn of a task has nothing read ahead.
- The macOS app already captures with a ScreenCaptureKit stream and sends changed frames to the
  brain; video input then builds clips from those frames with their real times. The app's stream
  is change-gated at 4 frames a second, so a clip there is only as dense as the frames it sent.

## Measured

Server: Basalt 0.7.3, Qwen4-35B-A3B (NVFP4), one RTX 5070 with part of the model in system RAM,
over a LAN. Freefall's own planner prompt, provider and command parser; synthetic 1280x720 screens;
six turns a run; time from the planner's request to the first parsed `click`.

| Mode | Median time to first click | Worst click error |
|---|---|---|
| Screenshot, 1280 px | 2.42 s | 4 px |
| Video, 640 px, text after clip | 1.39 s | 27 px |
| Video, 640 px, text before clip | 1.15 s | 16 px |
| Video, 640 px, clip read ahead (the read itself took 1.05 s, before the request) | 0.46 s | 16 px |

Earlier clips were fully served from the server's cache on every turn (4,250 of 4,400 prompt
tokens by turn six with read-ahead). The model sometimes answers `inspect` (zoom) before clicking
at 640 px.

## Verified and not verified

Verified:
- Offline tests for the clip container, sampling, session, read-ahead and the planner loop in dry
  run against a mock server: `tests/test_video_session.py` (18 tests).
- The stream backend on a real display: 50 frames pushed in 5 s with no capture calls.
- One real-screen dry run through the command line (stream capture, video session, Basalt): the
  task finished in a single turn, so the multi-turn cache and read-ahead were exercised only on
  synthetic screens.

Not verified:
- Click accuracy on real controls. A first attempt against FixtureApp on the real screen gave no
  usable result: the window was not in front, and a rerun was stopped part-way. No real-target
  number exists yet. The synthetic figures above are plain drawn buttons and say little about
  small or crowded real targets.
- Read-ahead on a real screen, and how often it overlaps real waiting time.
- The macOS app with video input (only the command line was run).
- Live mode (`--live`): nothing has been injected with video input; dry runs only.
- Any server other than Basalt. `fps` and `max_frames` on the `video_url` part are Basalt's
  fields; another server may ignore or reject them.
- On the real dry run the model pressed the shortcut for Desktop where the task asked for Downloads.
- Windows and Linux capture (the stream backend is macOS only; other systems keep `mss`).

## Test suite

`pytest`: 563 passed, 13 skipped, 16 failed. The same 16 fail on the commit this branch starts from
(98e1c32) on the same Mac, with or without a user config. All are in
`tests/test_chatgpt_provider.py` (the Codex CLI provider); the first is
`test_login_status_runs_only_the_cli`, where the sign-in status comes back `unknown` and the test
expects `chatgpt`. Their cause was not tracked down.
