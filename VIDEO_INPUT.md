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

## Click accuracy on real controls

FixtureApp (this repo's test app, 420x372 pt) in front on a 1920x1080 display, captured by the
stream backend, through the planner prompt, provider and parser. Four targets (Search button,
Search field, Send button, window close button), each asked twice with a fresh session; a hit is a
click inside the control. Samples were kept only while FixtureApp was the front app.

| What the model was sent | Hits |
|---|---|
| Whole screen, screenshot at 1280 px | 2 of 8 |
| Whole screen, video at 640 px | 0 of 8 |
| Whole screen, video at 1280 px | 1 of 8 |
| The app's window only at full size, screenshot | 6 of 8 |
| The app's window only at full size, video (640 px cap, not reached) | 8 of 8 |

On the whole screen a 24 pt button is 16 px high at 1280 px and 8 px at 640 px, and the model often
could not find the window at all (`open "FixtureApp"`, `find`).

**Fix: front-window capture (`video_focus = "window"`, the default with video input).** The capture
loop grabs the display at its own size and sends only the front app's window
(`capture/focus.py`). The frame carries the window's rectangle as its geometry, so clicks map to
the screen unchanged, and the prompt tells the model it sees one window and to use `open "App"` to
switch. Through the real command line in dry run, same four targets twice: **7 of 8** would-be
clicks inside the control (the eighth turn answered with `say` and no click), median 1.4 s to the
first command. `video_focus = "screen"` restores whole-display frames.

Limits: eight samples on one simple app. A window larger than `video_edge` is still scaled down
(a full-screen window at 640 px has the same problem as the whole screen; raise `video_edge` or
use `inspect`). Only windows on the captured display are followed; menus, the Dock and other
windows are not in view.

## Acting through accessibility (command line and companion)

Clicking from pixels is the fallback. With Accessibility granted, each turn reads the front app's
controls (`act/ax_table.py`, about 0.1 s) and the model acts on them by name:

- `press "7"`, `type in "Search" "tea"`, `press "File > New"` (menu bar, no menu opens). Controls are
  pressed through accessibility, so the user's pointer does not move. A control with no such action
  gets a real click, and the pointer is put back.
- Names, not numbers: with ids the model mixed up button "1" and id #18 (21x21 for 12x12).
- A reply may name controls of a window an earlier line opens; each step waits for its control, only
  in the app the reply works in. If a step fails, is refused or cannot be parsed, the rest is skipped.
- `done` counts only after the model has seen the result of its last action.
- When the list says everything (a known window, or one filled by named controls) the turn sends no
  clip: about 0.5 s instead of 1.0 to 1.5 s. Read-ahead is off inside tasks; it caused double reads.
- A task that starts by naming an app or home folder ("Open Calculator and ...") has it opened
  before the first model turn.
- While a macOS permission or password prompt is on screen, no input is sent at all.

`freefall companion` stays ready: Control-Option-Space opens a text field at the top of the screen.
The panel (system material, SF Symbols) shows state, replies, Stop, and asks confirmations; only a
click on Allow is a yes. Freefall has its own pointer. Both are drawn by `freefall-client overlay`.

### Measured live (real input, result read from the app afterwards)

| Task | Runs correct | Median |
|---|---|---|
| Calculator: open, clear, 12 x 12 | 8 of 8 | 2.6 s |
| FixtureApp: type, search, open second result | 6 of 6 | 3.0 s (2.2 to 6.3) |

One run each, after the last fixes: 847-259 then /3 in 3.1 s; Dictionary lookup 4.3 s; System Settings,
Displays 5.0 s; Pictures folder 7.8 s; Downloads folder 20 s (10 s of it a macOS access prompt that
`open ~/Downloads` raised; Finder's Go menu is used now). TextEdit, new document and type: 3.2 s.
Seven button presses take about 0.1 s; nearly all the time is the model reading and writing.

## The macOS app path

Run once with the headless client (`freefall-client connect --capture app --target-app FixtureApp
--mode dry-run`) against a brain with video input: the client's ScreenCaptureKit stream sent the
window, the brain built the clip, and the model answered `click`, `type "tea"`, `click`, `done` in
one turn. Both clicks were inside the right controls by the boxes above. First command after 4.0 s
(first turn of a session, nothing cached). No element table was sent (Accessibility was not
granted to the process that ran it). Freefall.app itself was not run.

## Not verified

- Live, since the last changes: Go-menu folders, merged sidebar rows, a first turn without a clip,
  and `freefall companion` from the shortcut to a finished task. A macOS prompt was on screen. The
  panel's field was opened, filled and submitted through accessibility only.
- Freefall.app does not have the by-name control path for the whole screen (only for a chosen target
  app), nor the no-input-during-prompts rule. Use the companion.
- Web pages, dense interfaces, apps with poor accessibility, long tasks.
- Servers other than Basalt; Windows and Linux.

## Test suite

`pytest`: 584 passed, 13 skipped, 16 failed. The same 16 fail on the commit this branch starts from.
All are in `tests/test_chatgpt_provider.py`: the Codex CLI on this Mac cannot turn off `shell_tool`,
which that provider requires. `app/scripts/test.sh`: 195 Swift tests pass (plain `swift test` runs none
of them with Command Line Tools only).

## Speed work, 15 December 2026

Measured with `freefall companion` on the Mac and Qwen 4 35B on Basalt 0.7.3 over the LAN. Single
runs of each task, from submitted request to finished, with the result read back from the app.

| Request | Time |
|---|---|
| Open the Downloads folder | 0.2 to 0.6 s |
| System Settings, Sound or Displays page | 0.4 to 0.6 s |
| Calculator: one sum | 1.4 to 1.9 s |
| Calculator: 2 to the power of 10 by multiplying | 2.8 s |
| Dictionary: look up a word | 1.8 s |
| Finder: is Safari in Applications | 3.2 s |
| System Settings: which macOS version | 3.4 s |

- Requests that say exactly what to open run without the model (`reflex`), through the same safety gate.
- Every task branches off one exchange the server has already read (`warm`). A shared system prompt alone was
  not reused by the server: 2.2 s to the first token against 0.2 s.
- Short ASCII text is typed one character per event. Calculator kept only the first character of a longer event.
- One reply runs at most 40 steps. Three identical replies in a row, or a step the user did not allow, end the run.
- Beside a macOS permission pop-up (`UserNotificationCenter`), presses by name in another app still run. Mouse and
  key input does not. Beside password and sign-in prompts nothing runs.

Not covered: web pages, long multi-app tasks and repeated runs for reliability figures. There is no shell tool.

## Judgment, web pages and calls, 15 December 2026

- **Web pages** are read whole as one document from the browser's accessibility tree (`act/webpage.py`): text,
  headings and every control with its state (chosen, open, greyed out), on screen or not. 1,013 nodes took 62 ms on a
  large shop page. After the first read only changed lines are sent. Pressing something off screen scrolls it in first.
- **Scrolling** goes to a named thing or moves the pane under the pointer (`scroll to "Chip"`, `scroll down`,
  `scroll right "Accessories"`). Vertical scrolls move the app's own scroll bar, so the user's pointer stays put;
  sideways scrolls inside a page use wheel events and borrow it for a moment.
- **Safety** is a short question to the same local model (`safety/guard.py`), about 0.55 s, only for steps whose words
  could matter. Spending money, typing passwords and running a typed terminal command are always blocked.
- **No limits** on rounds or time in the companion. It ends when done, stopped, or repeating itself.
- **Calls**: the microphone button in the panel (or Start a Call on the menu bar icon's right click) keeps the
  microphone open. Speech is recognised on the Mac (macOS 26, `VoiceCall.swift`); nothing is recorded or sent as audio.
  Words spoken during a task reach the next turn at once. `FREEFALL_CALL_FILE` plays a file instead, for tests.
- **Thinking**: low effort before a long request and after a step that did not work; none otherwise.

## Listening, screens and pace, evening of 15 December 2026

- **Listening** (`VoiceCall.swift`): each thing said gets its own recogniser, from 0.6 s before the first sound to the
  pause after it. Ten synthetic sentences played in a row all came out separately, on clean audio and with added
  low noise at 10 dB and about 3 dB. Words are still misheard, more with noise. The room's level is the quietest
  tenth of the last 5 s. Not measured on a real microphone or with music playing.
- **Screens** (`capture/desk.py`, about 20 ms): the windows that show on each screen, how covered they are, and what
  the user's mouse is over. Sent when a task starts and when the user speaks.
- **Early start**: an app named in a sentence that is still going opens at once. Nothing else runs before the end.
- **Pace**: `pace fast|normal|careful` scales pointer, scroll and drawing times, and decides about thinking first.
- **Closing**: `close "Name"` presses that app's own close buttons. Cmd+W and Cmd+Q are refused if another app has come
  to the front, for terminals, and for a second window when one was asked for. Before this a test run closed windows
  that were not part of the request, a private Safari window among them.
- **Return** waits until a one-line field holds the text just typed. Safari dropped it in new tabs and opened its first
  suggestion.

2048 on play2048.co, one game each. Simulated over 1,000 games, repeating left-up-right-down has a median of 2,346
(90th percentile 3,332) and random keys 1,068, so neither game shows skill.

| Game | Score | Highest tile | Moves | Time, whole task |
|---|---|---|---|---|
| Without pictures | 1,416 | 128 | 143 | 32 s |
| With pictures on request | 3,056 | 256 | 253 | 51 s |

## One live session, and what the harness used to hide, 15 and 16 December 2026

- A call is one `LiveSession` (`session.py`): between requests the screen is read ahead, so a request sends only its words.
- All the text an app offers now reaches the model: headings, rows an app draws itself (a forecast), long names to their end
  (where ratings stand), and what is out of view, marked above, below or to the side.
- New commands: `find`, `select`, `place`. `open` also takes a folder by name.
- Scrolling moves the largest pane that really scrolls, not a side list and not a map (there the wheel zooms).
- After typing in a search field the list is read once it stands still.
- An answer held back once and given again word for word stands. A run that goes in circles gets one turn to answer.
- Numbers in an answer that are neither in the window, its page, the request nor earlier answers are questioned once.
- The guard blocks overwriting a file, or saving an untitled document, unless the user's words ask for it.

Tried and dropped: a second model call that judges each answer. With the screen text it rejected about half of 52 past
answers, most of them right; without it, it missed every wrong answer it was given.

Known limits: Maps searches for a town whose name is also a business name ("hotel in York") can return places elsewhere,
and he may accept them. The server is slower for the first minutes after loading. Voice was tested with one synthetic
voice, clean and with noise about 15 dB below it, not with a person in a room.
