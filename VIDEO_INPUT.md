# Freefall on your own model

`freefall companion` runs Freefall on a local OpenAI-compatible server that reads pictures. The model
sees the front window as a picture on every turn, hears you through speech recognition on the Mac,
and acts with its own pointer. Pictures, words and speech stay between your Mac and that server. Only the
name of a town in a place search goes to Apple's geocoder, the service Maps uses.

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

## How a turn works

1. **See.** A stream delivers the front window as it changes. Every turn that has something new to see
   carries a picture. With it go the names of the controls and the texts, after the first time only what
   changed: in the same window the list costs far more to read than the picture.
2. **Act.** The model writes one command per line and each runs as it is finished. Controls are pressed by
   name (`press "Play" of "Yesterday"`), and by position where only the picture shows them.
3. **Read before writing.** A reply that looks something up is cut where it starts to note or write up the
   result: it has not been read yet.
4. **Check.** `done` in the same reply as an action is held until the result has been seen.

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
Some things are refused whatever it answers: spending money, typing passwords, typing in a terminal,
answering "are you human" checks, writing over a file or saving a new one that was not asked for.
Input stops while macOS asks for a permission or a password.

The terminal log and the files in `runs/` hold what was on screen. Do not let it read secrets.

## Measured, 16 December 2026

Qwen 4 35B on Basalt over a LAN (RTX 5070, part of the model in system memory). One run each, so these
are examples and not reliability figures. Results were read back from the app or the document.

| Job | Time |
|---|---|
| Skip a song, pause, say what is playing | 2 to 4 s |
| A sum, the newest download, two windows side by side | 3 to 4 s |
| Three buildings looked up on Wikipedia, comparison written in TextEdit | 43 s |
| Headphones under £300 from two review sites, recommendation written | 55 s |
| A day in York: weather, cafe, museum, dinner, written up as a plan | 38 s |
| Last three Formula 1 champions with age and wins, fan guide written | 49 s |
| Three laptops from two shops, comparison and a pick | 91 s |

A picture of 768 px adds about 0.25 s to a turn, one of 1280 px about 0.4 to 1.4 s.

## Known limits

- It can still misjudge: odd times in a plan, the price of a similar model, the wrong site named as the
  source. Check what matters.
- Two controls of one name outside any list can cost it an extra turn or two.
- Games that need fast, exact play are weak.
- Voice was tested with one synthetic voice, clean and with noise, not with many people or rooms.
- Tested with one server and one model, on macOS only.

## Tests

`pytest` covers all of this without a model. In `tests/test_chatgpt_provider.py`, 16 tests fail on a Mac
whose Codex CLI cannot turn off `shell_tool`; they fail the same way without this work.
