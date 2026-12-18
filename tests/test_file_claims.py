"""Claims to be done with files are held against what the app's accessibility says, and the
steps that lead there work: a document opens by its path, a text's end is in sight, the keys
after opening another app are not judged as going to the terminal, and the own terminal exists
in a CLI run (all offline: windows are made-up tables, files live in a temporary folder)."""
import asyncio
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest
from test_video_session import brain_on, live, video_provider  # noqa: F401

import freefall.brain.loop as loop
from freefall.act import executor as ex
from freefall.commands import parse_line
from freefall.elements import ElementTable
from freefall.safety.guard import SafetyGuard


def window(elements, title="", document="", edited=None):
    t = ElementTable("t", 1, 1280, 720, {i: el for i, el in enumerate(elements, 1)})
    t.title, t.document, t.edited = title, document, edited
    return t


TEXT = {"role": "AXTextArea", "title": "First Text View", "value": "call the plumber\nbook the dentist\nrenew library card\nwater the plants"}


def rows(*names):
    return [{"role": "AXRow", "title": n, "x": 10, "y": 30 * i, "w": 300, "h": 28} for i, n in enumerate(names)]


# --- what the model reads of a long text ---------------------------------------------------

def test_a_text_area_shows_its_end_where_lines_get_added():
    line = next(x for x in window([{**TEXT, "x": 0, "y": 0, "w": 900, "h": 600}]).named_lines() if x.startswith("textarea"))
    assert line.endswith('water the plants"'), line  # cut at 60 it read "...\nWater t", and the model typed the rest again


def test_a_long_value_says_that_it_goes_on():
    line = next(x for x in window([{"role": "AXTextField", "title": "Note", "value": "x" * 80, "x": 0, "y": 0, "w": 90, "h": 20}]).named_lines() if "Note" in x)
    assert "(goes on)" in line


def test_the_front_window_line_says_which_file_and_whether_it_is_saved():
    assert loop.document_words(window([], document="/private/tmp/a/todo.txt", edited=True)) == " (the file /private/tmp/a/todo.txt, with changes not saved yet)"
    assert loop.document_words(window([], document="/private/tmp/a/todo.txt", edited=False)).endswith("all saved)")
    assert loop.document_words(window([], document="/tmp/folder/")) == ""


# --- the claim against the window ----------------------------------------------------------

SAVE_TASK = "Open /tmp/x/todo.txt in TextEdit, add a new last line that says: water the plants. Then save the file."


def test_a_save_claim_with_the_document_still_edited_is_held():
    w = window([TEXT], "todo.txt", "/private/tmp/x/todo.txt", edited=True)
    assert "not saved" in loop.claim_problem("todo.txt now ends with water the plants.", SAVE_TASK, w, "TextEdit")
    w.edited = False  # /tmp and /private/tmp are one folder
    assert loop.claim_problem("todo.txt now ends with water the plants.", SAVE_TASK, w, "TextEdit") == ""


def test_a_claim_about_one_file_while_another_is_in_front_is_held():
    task = "Use Calculator to find 15% of 840. Open /tmp/x/sale.txt in TextEdit, write both numbers on separate lines, and save the file."
    other = window([TEXT], "notes.svg", "/Users/me/notes.svg", edited=False)
    assert "notes.svg" in loop.claim_problem("126 and 714 are written to sale.txt and saved.", task, other, "TextEdit")
    rtf = window([TEXT], "hello.txt.rtf", "/tmp/x/hello.txt.rtf", edited=False)  # saved, but as rich text under another name
    assert "hello.txt.rtf" in loop.claim_problem("hello.txt is saved.", "Save it in /tmp/x with the name hello.txt.", rtf, "TextEdit")
    elsewhere = window([TEXT], "sale.txt", "/tmp/y/sale.txt", edited=False)
    assert "/tmp/y" in loop.claim_problem("Both numbers are saved in sale.txt.", task, elsewhere, "TextEdit")
    untitled = window([TEXT], "Untitled 3", "", edited=True)
    assert loop.claim_problem("Both numbers are saved in sale.txt.", task, untitled, "TextEdit")


def test_a_claim_that_says_what_failed_is_not_held():
    w = window([TEXT], "todo.txt", "/tmp/x/todo.txt", edited=True)
    assert loop.claim_problem("I could not save todo.txt: the disk is full.", SAVE_TASK, w, "TextEdit") == ""


RENAME = "In Finder, rename the file draft.txt in /tmp/x/files to final.txt."


def test_a_rename_is_believed_only_from_a_folder_that_lists_the_new_name():
    info = window([{"role": "AXTextField", "title": "Name", "value": "final.txt"}, {"role": "AXStaticText", "value": "final.txt"}], "final.txt Info")
    assert "lists no files" in loop.claim_problem("Renamed draft.txt to final.txt.", RENAME, info, "Finder")
    assert loop.claim_problem("Renamed draft.txt to final.txt.", RENAME, window(rows("final.txt", "notes.txt"), "files"), "Finder") == ""
    assert "still lists" in loop.claim_problem("Renamed draft.txt to final.txt.", RENAME, window(rows("draft.txt", "final.txt"), "files"), "Finder")
    assert "does not list" in loop.claim_problem("Renamed draft.txt to final.txt.", RENAME, window(rows("draft.txt"), "files"), "Finder")


def test_files_still_listed_where_they_were_were_not_moved():
    task = "In Finder, inside /tmp/x/mixed, create folders text and images, then move the .txt files into text and the .png files into images."
    claim = "moved all .txt files into text and all .png files into images"
    assert "a.txt" in loop.claim_problem(claim, task, window(rows("a.txt", "c.png", "images", "text"), "mixed"), "Finder")
    assert loop.claim_problem(claim, task, window(rows("images", "text"), "mixed"), "Finder") == ""
    move = "In Finder, move photo.png from /tmp/x/shots into the archive folder that is inside the same folder."
    assert "photo.png" in loop.claim_problem("photo.png is now in the archive folder.", move, window(rows("archive", "photo.png"), "shots"), "Finder")
    assert loop.claim_problem("photo.png is now in the archive folder.", move, window(rows("photo.png"), "archive"), "Finder") == ""


# --- in the loop ---------------------------------------------------------------------------

class Doc:
    """The front window as accessibility reads it, with its file and whether it is saved."""

    def __init__(self, table):
        self.table = table

    async def wait_for(self, seq, width, height, timeout=0.3):
        return self.table


def editor(live, replies, table):
    _, state = live
    state["replies"] = replies
    brain, backend, show = brain_on(video_provider(), text_turns=True, done_needs_look=True, early_done_threshold=None, verify_done=False,
                                    app_response_timeout_s=0.05, max_turns=8)
    brain.cfg.dry_run = False
    brain.elements = Doc(table)
    return brain


def test_a_done_the_window_contradicts_is_held_however_often_it_is_written(live):
    w = window([TEXT], "todo.txt", "/tmp/x/todo.txt", edited=True)
    brain = editor(live, ['done "todo.txt is saved."\n'] * 6, w)
    result = asyncio.run(brain.run(SAVE_TASK))
    # Held each time, past the two holds after which the same answer used to stand; then it ends saying so.
    assert result.turns == loop.CLAIM_HOLDS + 1, result
    assert result.summary.startswith("todo.txt is saved. (Not confirmed:") and "not saved" in result.summary
    assert result.status == "unverified", result  # not shown as finished: the app says otherwise


def test_a_done_the_window_bears_out_stands(live):
    w = window([TEXT], "todo.txt", "/tmp/x/todo.txt", edited=False)
    brain = editor(live, ['done "todo.txt is saved."\n'], w)
    result = asyncio.run(brain.run(SAVE_TASK))
    assert result.turns == 1 and result.summary == "todo.txt is saved."


def test_an_expect_for_what_showed_before_the_steps_proves_nothing(live):
    class Finder:
        async def wait_for(self, seq, width, height, timeout=0.3):
            return window([{"role": "AXStaticText", "value": "photo.png"}], "shots")

    brain = editor(live, ['press cmd+v\nexpect "photo.png"\ndone "it is in archive"\n', 'done "it is in archive"\n'], None)
    brain.elements = Finder()
    asyncio.run(brain.run("move photo.png into archive"))
    assert 'saw "photo.png" (it was there before these steps too)' in brain.confirmed
    assert 'saw "photo.png"' not in brain.confirmed


# --- the steps that lead there -------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "darwin", reason="open is the Mac's")
def test_open_shows_a_document_by_its_path_but_runs_nothing(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: ran.append(argv) or SimpleNamespace(returncode=0, stderr=""))
    story = tmp_path / "story.txt"
    story.write_text("the cat sat")
    assert ex.open_locally(str(story)) is None and ran[-1] == ["/usr/bin/open", str(story)]
    script = tmp_path / "go.command"
    script.write_text("echo hi")
    assert "could run" in ex.open_locally(str(script))
    sneaky = tmp_path / "notes.txt"
    sneaky.write_text("echo hi")
    os.chmod(sneaky, 0o755)
    assert "could run" in ex.open_locally(str(sneaky))
    assert "no such file or folder" in ex.open_locally(str(tmp_path / "gone.txt"))
    assert len(ran) == 1


def test_keys_after_opening_another_app_are_not_terminal_keys():
    guard = SafetyGuard(lambda *a: None)
    typed = parse_line('type "Freefall eval 42"')
    guard.window, guard.opened = "Terminal, me -- zsh", "TextEdit"
    assert not guard.in_shell(typed)
    guard.window, guard.opened = "TextEdit, Untitled", "new terminal"
    assert guard.in_shell(typed)
    guard.window, guard.opened = "Terminal, me -- zsh", ""
    assert guard.in_shell(typed)
    guard.window = "Terminal, x, then TextEdit"  # a title a program in the terminal set
    assert guard.in_shell(typed)


@pytest.mark.skipif(sys.platform != "darwin", reason="terminal windows of its own are the Mac's")
def test_a_cli_run_has_terminal_windows_of_its_own():
    from freefall.cli import live_guard

    executor = SimpleNamespace(shells=None)
    guard = live_guard(SimpleNamespace(ask=None), executor, lambda m: None, "make a folder")
    assert guard.shells is not None and executor.shells is guard.shells  # else open "new terminal" fails and the user's terminal is all there is


def test_a_replace_that_left_the_old_word_is_not_done():
    from types import SimpleNamespace as N

    from freefall.brain.loop import claim_problem

    text = "The cat sat on the mat. Another cat came by, and the cat left. " * 2
    table = N(title="story.txt", document="/tmp/x/story.txt", edited=False,
              elements={1: {"role": "AXTextArea", "value": text}})
    why = claim_problem("every cat is now dog and the file is saved", "Open /tmp/x/story.txt in TextEdit, replace every cat with dog, and save it.", table, "TextEdit")
    assert "still has" in why and '"cat"' in why
    done = N(title="story.txt", document="/tmp/x/story.txt", edited=False,
             elements={1: {"role": "AXTextArea", "value": text.replace("cat", "dog")}})
    assert claim_problem("every cat is now dog and the file is saved", "Open /tmp/x/story.txt in TextEdit, replace every cat with dog, and save it.", done, "TextEdit") == ""


def test_an_answer_that_points_at_the_value_instead_of_giving_it_is_held():
    from freefall.brain.loop import value_missing

    task = "Open System Settings and tell me which macOS version this Mac runs."
    assert "gives none" in value_missing("macOS version shown in About", task)
    assert value_missing("This Mac runs macOS 26.3.", task) == ""
    assert value_missing("12 times 7 is 84.", "open Calculator and work out 12 times 7") == ""
    assert value_missing("Opened Safari.", "open Safari") == ""  # no value asked for
    assert value_missing("There are none.", "how many files are in the folder?") == ""


def test_a_rename_said_as_is_now_is_checked_and_short_documents_count():
    from types import SimpleNamespace as N

    from freefall.brain.loop import claim_problem

    folder = N(title="files", document="/tmp/x/files/", edited=None,
               elements={1: {"role": "AXRow", "title": ""}, 2: {"role": "AXTextField", "value": "draft.txt"}})
    why = claim_problem("draft.txt is now final.txt.", "In Finder, rename the file draft.txt in /tmp/x/files to final.txt.", folder, "Finder")
    assert "final.txt" in why
    short = N(title="story.txt", document="/tmp/x/story.txt", edited=False,
              elements={1: {"role": "AXTextArea", "value": "A cat. The cat. My cat."}, 2: {"role": "AXTextField", "value": "dog"}})
    task = 'Open /tmp/x/story.txt in TextEdit, replace every "cat" with "dog", and save the file.'
    assert "still has" in claim_problem('Replaced every "cat" with "dog" and saved the file.', task, short, "TextEdit")
