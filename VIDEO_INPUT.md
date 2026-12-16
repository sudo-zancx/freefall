# Freefall on your own model

`freefall companion` runs Freefall on a local OpenAI-compatible server that reads pictures. The model
sees the front window as a picture on every turn, hears you through speech recognition on the Mac,
and acts with its own pointer. Pictures and words go only to that server; the speech itself stays on the
Mac. The words of a place lookup go to Apple's geocoder, the service Maps uses, and web searches to Google.

```toml
# ~/.config/freefall/config.toml  (top level, above any [table])
provider = "openai-compatible:YOUR-MODEL"
screen_input = "video"    # one running conversation with pictures in it; "image" is the default elsewhere
video_edge = 768          # long edge of a picture in pixels
reasoning_effort = "none" # sent to the server as it is when set
```

```bash
freefall companion --yes-live
```

Control-Shift-Space opens the panel. The microphone button starts a call. Esc twice stops everything.

## One mind

The same model, in the same conversation, talks, thinks and works. After each pause a quick question decides only
what the moment calls for (`brain/talk.py`, `companion.py`):

- **wait**: the sentence broke off, or it was said to somebody else. Nothing happens.
- **talk** or **look**: they want an answer. It may use everything it knows and sees, but no step can run on the Mac.
- **do**: they asked for something. It works, once they have stopped speaking.

The mind may disagree: it wants to act in a conversation, or only answers an order. Then it is asked once to read
the words again, and that decides. On 167 invented moments, run twice, 54 of 57 orders were acted on and 1 and 2 of the 103
others would have started something; 7 could be read either way and are not counted. Terminal commands: 38 of 38 judged as intended, twice. A sentence with a pause in it is read as one sentence. The question takes about 0.6 s.

"Stop" works at once and needs no model. While you speak, whatever is being read ahead is dropped, so your words
do not queue behind a long page.

## Thinking

- Every working reply opens with a thought: what is in front of it, what its last steps really did, what follows.
- **Stepping back.** After two turns without progress, or ten in a row, it reasons about the job apart from the
  conversation it is caught in (4 to 10 s), then starts that conversation afresh with the conclusion.
- **Out of date.** Before it writes facts from memory it is asked whether the world may have moved on. Then it looks
  them up first.
- **Second look.** A claim to be done is checked against the window with fresh eyes. On 28 invented endings this
  caught 8 of 11 wrong ones and held up none of the 17 right ones.
- **Memory.** It knows which documents it wrote in this call and what is in them.

## How a turn works

1. **See.** A stream delivers the front window as it changes. Every turn that has something new to see
   carries a picture. With it go the names of the controls and the texts, after the first time only what
   changed: in the same window the list costs far more to read than the picture.
2. **Act.** The model writes one command per line and each runs as it is finished. Controls are pressed by
   name (`press "Play" of "Yesterday"`). A name that is in no list is read from the picture on this Mac (Apple's
   Vision) and clicked there. Only then does it aim by position, and it is told what it hit.
3. **Read before writing.** A reply that looks something up is cut where it starts to note or write up the
   result: it has not been read yet.
4. **Check.** `done` in the same reply as an action is held until the result has been seen.

While Freefall acts and waits, the screen is streamed: each change goes to the server at once and is read into
its cache, so the next turn adds only words. Measured with made-up frames: first word after 0.17 s, against
0.76 s with a picture still to read and 1.3 s with a 4-frame clip. Six everyday jobs, two runs each, took 58
and 64 s with it and 68 and 87 s without. This is not a continuous feed: the stream pauses while the model
writes a reply, frames are stills except where something keeps moving, and a picture takes about 0.75 s to read.

`done` waits until the last action is 1.2 s old; if the window changed meanwhile, the model looks again.

Between turns the screen is read ahead into the server's cache, so a spoken request sends little more
than its own words.

## Long jobs

- The model keeps a `plan`, ticks off its steps and `note`s facts. All of that is in every turn, or comes
  back when the conversation starts over.
- Nothing is said aloud about a window that was only just opened, and no click is aimed at one.
- A sum of money it wrote that was on no page it read is sent back to be looked up.
- `done` is held while steps of the plan are open, and once more to look the whole job over.
- Going in circles starts the conversation over with plan, notes, steps and what did not work. After two
  fresh starts it gets one turn to answer with what it has, then stops and says so.
- There is no limit on turns or time.

## Safety

A short question to the same model decides about steps whose words could matter (`safety/guard.py`).
Some things are refused whatever it answers: spending money, typing passwords, typing in a terminal window it did not open itself,
answering "are you human" checks, writing over a file or saving a new one that was not asked for.
Closing something that was never saved stops at macOS's question: whether to throw it away is yours to say.
A click by position is judged by the control that is really there. Keys that force apps to quit, lock the screen or
log out are refused unless you ask for that. Input stops while macOS asks for a permission or a password.

What is said, read and done in the companion is not kept. With `--log` it goes to the terminal and to `runs/`.

## Measured, 16 December 2026

Qwen 4 35B on Basalt over a LAN (RTX 5070, part of the model in system memory). One run each, so these
are examples and not reliability figures. Results were read back from the app or the document.

| Job | Time |
|---|---|
| Three current iPads compared with price, screen and weight, with a pick | 29 s |
| A weekend trip: hotel, two sights with opening times, lunch | 27 s |
| Two Rome hotels, weather, opening times, and a dinner place added halfway | 57 s |
| A failing test in a practice folder: cause found, fixed, shown passing, in its own terminal window | 34 s |
| Free disk space, read in the terminal | 10 s |
| Set the Mac's volume | 4 s |
| Skip a song, pause, say what is playing | 2 to 4 s |
| A sum, the newest download, two windows side by side | 3 to 4 s |
| Three buildings looked up on Wikipedia, comparison written in TextEdit | 43 s |
| Headphones under £300 from two review sites, recommendation written | 55 s |
| A day in York: weather, cafe, museum, dinner, written up as a plan | 38 s |
| Last three Formula 1 champions with age and wins, fan guide written | 49 s |
| Three laptops from two shops, comparison and a pick | 91 s |

A picture of 768 px adds about 0.25 s to a turn, one of 1280 px about 0.4 to 1.4 s.

## Known limits

- Music it had to search for took 17 to 80 s through the search field of Music. It can now open the search directly
  (`open "music: calm piano"`); that has not been timed in a whole job yet. From a playlist on screen it takes 4 to 9 s.
- Chess puzzles: it moves the pieces but rarely finds the winning move.
- It can still misjudge: odd times in a plan, the price of a similar model, the wrong site named as the
  source. Check what matters.
- Two controls of one name outside any list can cost it an extra turn or two.
- Games that need fast, exact play are weak.
- Voice was tested with one synthetic voice, clean and with noise, not with many people or rooms.
- Tested with one server and one model, on macOS only.

## Tests

`pytest` covers all of this without a model. In `tests/test_chatgpt_provider.py`, 16 tests fail on a Mac
whose Codex CLI cannot turn off `shell_tool`; they fail the same way without this work.
