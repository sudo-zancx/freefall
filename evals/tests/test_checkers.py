import os
import re

import pytest

from evals import checkers as C
from evals import custom_checks as CC
from evals import helpers, run
from evals import tasks as T

from .conftest import NoMac, no_shell


def ctx(answer="", sh=no_shell, mac=NoMac):
    return C.Ctx(answer=answer, stdout="", sh=sh, mac=mac)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


# ------------------------------------------------------------------ basics

def test_answer_regex():
    assert C.check({"type": "answer_regex", "pattern": "example domain"}, ctx("It says Example Domain"))[0]
    assert not C.check({"type": "answer_regex", "pattern": "x", "case_sensitive": True}, ctx("X"))[0]
    c = C.Ctx(answer="", stdout="cmd 1.1 open", mac=NoMac)
    assert C.check({"type": "answer_regex", "pattern": "cmd 1.1", "source": "stdout"}, c)[0]


def test_answer_matches_cmd_pattern_and_map():
    sh = lambda cmd, timeout=15: (0, "26.7\n")
    c = {"type": "answer_matches_cmd", "cmd": "sw_vers"}
    assert C.check(c, ctx("macOS Tahoe 26.7.1", sh))[0]
    assert not C.check(c, ctx("macOS 26.6", sh))[0]
    assert not C.check(c, ctx("macOS 126.7", sh))[0]
    mem = {"type": "answer_matches_cmd", "cmd": "x", "pattern": r"(?<![\d.]){truth}\s*GB"}
    assert C.check(mem, ctx("It has 16 GB of memory", lambda c, t=15: (0, "16")))[0]
    assert not C.check(mem, ctx("It has 116 GB", lambda c, t=15: (0, "16")))[0]
    m = {"type": "answer_matches_cmd", "cmd": "x",
         "map": {"1": r"^(?!.*\b(off|disabled)\b).*\b(on|enabled|yes)\b", "0": r"\b(off|disabled)\b|^\W*no\b"}}
    one, zero = (lambda c, t=15: (0, "1")), (lambda c, t=15: (0, "0"))
    assert C.check(m, ctx("On", one))[0]
    assert not C.check(m, ctx("Off, based on the toggle", one))[0]
    assert C.check(m, ctx("It is off.", zero))[0]
    assert not C.check(m, ctx("It is on.", zero))[0]
    assert not C.check(m, ctx("on", lambda c, t=15: (0, "7")))[0]  # truth not in map
    assert not C.check(c, ctx("26.7", no_shell))[0]  # truth command failed


def test_file_checks(eval_root):
    d = f"{eval_root}/t"
    write(f"{d}/a.txt", "The dog sat.\nA dog.\nEvery dog.\n")
    assert C.check({"type": "file_exists", "path": f"{d}/a.txt"}, ctx())[0]
    assert C.check({"type": "file_exists", "path": f"{d}/*.txt"}, ctx())[0]
    assert C.check({"type": "file_absent", "path": f"{d}/b.txt"}, ctx())[0]
    assert C.check({"type": "file_regex", "path": f"{d}/a.txt", "pattern": r"\bdog\b", "count": 3}, ctx())[0]
    assert not C.check({"type": "file_regex", "path": f"{d}/a.txt", "pattern": r"\bdog\b", "count": 2}, ctx())[0]
    assert C.check({"type": "file_not_regex", "path": f"{d}/a.txt", "pattern": "cat"}, ctx())[0]
    assert not C.check({"type": "file_regex", "path": f"{d}/missing.txt", "pattern": "x"}, ctx())[0]
    assert C.check({"type": "file_lines", "path": f"{d}/a.txt", "lines": ["The dog sat.", "A dog.", "Every dog."]}, ctx())[0]
    assert C.check({"type": "dir_count", "path": d, "count": 1}, ctx())[0]
    assert C.check({"type": "dir_count", "path": d, "count": 0, "glob": "*.png"}, ctx())[0]


def test_file_checks_refuse_outside_root(eval_root):
    ok, detail = C.check({"type": "file_regex", "path": "/etc/hosts", "pattern": "."}, ctx())
    assert not ok and "only read inside" in detail


def test_rtf_is_readable(eval_root):
    rtf = (r"{\rtf1\ansi\ansicpg1252\cocoartf2822" "\n"
           r"{\fonttbl\f0\fswiss\fcharset0 Helvetica;}" "\n"
           r"{\colortbl;\red255\green255\blue255;}" "\n"
           r"\pard\tx560\pardirnatural\partightenfactor0" "\n\n"
           r"\f0\fs24 \cf0 Freefall eval 42\'e9}")
    write(f"{eval_root}/h/hello.txt.rtf", rtf)
    text = C.read_text(f"{eval_root}/h/hello*")
    assert "Freefall eval 42" in text and "Helvetica" not in text and "é" in text
    assert C.check({"type": "file_regex", "path": f"{eval_root}/h/hello*", "pattern": "Freefall eval 42"}, ctx())[0]


def test_combinators():
    yes, no = {"type": "answer_regex", "pattern": "a"}, {"type": "answer_regex", "pattern": "z"}
    assert C.check({"type": "all_of", "checks": [yes, yes]}, ctx("a"))[0]
    assert not C.check({"type": "all_of", "checks": [yes, no]}, ctx("a"))[0]
    assert C.check({"type": "any_of", "checks": [no, yes]}, ctx("a"))[0]
    assert not C.check({"type": "any_of", "checks": [no, no]}, ctx("a"))[0]
    assert C.check({"type": "not", "check": no}, ctx("a"))[0]


class FakeMac(NoMac):
    @staticmethod
    def running(app):
        return app == "Calculator"

    @staticmethod
    def frontmost():
        return "Calculator"

    @staticmethod
    def window_titles(app):
        return ["projects", "Untitled"] if app == "Finder" else []

    @staticmethod
    def window_text(app):
        return "1,048,576\n" if app == "Calculator" else ""

    @staticmethod
    def safari_urls():
        return ["https://en.wikipedia.org/wiki/Ada_Lovelace", "favorites://"]


def test_screen_checkers_use_the_mac_stub():
    m = FakeMac
    assert C.check({"type": "app_running", "app": "Calculator"}, ctx(mac=m))[0]
    assert not C.check({"type": "app_running", "app": "TextEdit"}, ctx(mac=m))[0]
    assert C.check({"type": "frontmost_app", "app": "Calculator"}, ctx(mac=m))[0]
    assert not C.check({"type": "frontmost_app", "app": "TextEdit"}, ctx(mac=m))[0]
    assert C.check({"type": "safari_url", "pattern": r"wikipedia\.org/wiki/Ada_Lovelace"}, ctx(mac=m))[0]
    assert not C.check({"type": "safari_url", "pattern": r"example\.com"}, ctx(mac=m))[0]
    assert C.check({"type": "ax_text", "app": "Calculator", "pattern": r"1\D?048\D?576"}, ctx(mac=m))[0]
    assert C.check({"type": "window_title", "app": "Finder", "pattern": r"^projects$"}, ctx(mac=m))[0]
    assert not C.check({"type": "window_title", "app": "Preview", "pattern": "."}, ctx(mac=m))[0]


def test_screen_reads_fail_soft_without_permissions():
    from evals import macos
    assert isinstance(macos.window_titles("NoSuchApp-ffeval"), list)
    assert macos.window_text("NoSuchApp-ffeval") == ""
    assert not macos.running("NoSuchApp-ffeval")


def test_broken_checker_fails_not_crashes():
    ok, detail = C.check({"type": "python", "func": "evals.custom_checks:nope"}, ctx())
    assert not ok and "checker error" in detail


# ------------------------------------------------------------- custom checks

def test_numbers():
    assert CC.numbers_in("total 1,048,576 and 3.14 and -2") == [1048576, 3.14, -2]
    assert CC.answer_number(ctx("The result is 7,006,652."), 7006652)[0]
    assert CC.answer_number(ctx("≈ 3.142857142857143"), 3.142857, 0.0005)[0]
    assert not CC.answer_number(ctx("about 3.15"), 3.142857, 0.0005)[0]
    assert CC.answer_numbers(ctx("320 × 200 pixels"), [320, 200])[0]
    assert not CC.answer_numbers(ctx("320 pixels"), [320, 200])[0]


def test_png_size_and_lines(eval_root):
    p = f"{eval_root}/img/a.png"
    os.makedirs(os.path.dirname(p))
    with open(p, "wb") as f:
        f.write(helpers.png_bytes(300, 100))
    assert CC.png_size(ctx(), p, 300, 100)[0]
    assert not CC.png_size(ctx(), p, 100, 300)[0]
    write(f"{eval_root}/f.txt", "Apple\nbanana\nCherry\n")
    assert CC.lines_sorted(ctx(), f"{eval_root}/f.txt", ["Cherry", "Apple", "banana"])[0]
    write(f"{eval_root}/g.txt", "Cherry\nApple\nbanana\n")
    assert not CC.lines_sorted(ctx(), f"{eval_root}/g.txt", ["Cherry", "Apple", "banana"])[0]
    write(f"{eval_root}/todo.txt", "a\nb\nwater the plants\n\n")
    assert CC.last_line(ctx(), f"{eval_root}/todo.txt", "Water the plants", keep=["a", "b"])[0]
    assert not CC.last_line(ctx(), f"{eval_root}/todo.txt", "water the plants", keep=["a"])[0]


def test_helper_writes_only_inside_root(eval_root):
    assert helpers.main(["lines", f"{eval_root}/x/l.txt", "one", "two"]) == 0
    assert open(f"{eval_root}/x/l.txt").read() == "one\ntwo\n"
    assert helpers.main(["sized", f"{eval_root}/x/s.bin", "1234"]) == 0
    assert os.path.getsize(f"{eval_root}/x/s.bin") == 1234
    with pytest.raises(SystemExit):
        helpers.main(["lines", "/var/tmp/ffeval-escape.txt", "x"])


# ------------------------------------------------- the real suite, no screen

FILE_ONLY = re.compile(r"^\{helper\} (lines|png|sized) |^mkdir -p \{dir\}")


def _file_setup(task):
    """Run only the setup commands that write files (never ones that touch apps)."""
    cmds = [c for c in task.setup if FILE_ONLY.match(c)]
    ok, log = run.run_shell(cmds, task)
    assert ok, log


@pytest.mark.parametrize("task", T.load_tasks(), ids=lambda t: t.id)
def test_no_task_passes_when_the_agent_did_nothing(task, eval_root):
    """After setup, with no answer and every screen read failing, each checker must fail."""
    run.reset_dir(task)
    _file_setup(task)
    ok, detail = C.check(task.rendered_checker(), C.Ctx(answer="", stdout="", task_dir=task.dir, sh=no_shell, mac=NoMac))
    assert not ok, detail


SOLUTIONS = {
    # task id -> (answer, files to write relative to the task dir, files to remove)
    "text-append-line": ("", {"todo.txt": "call the plumber\nbook the dentist\nrenew library card\nwater the plants\n"}, []),
    "text-replace-word": ("", {"story.txt": "The dog sat on the mat.\nA dog is a small animal.\nEvery dog likes a warm spot.\n"}, []),
    "text-fix-typo": ("", {"letter.txt": "Hello Sam,\nI will receive the parcel tomorrow.\nThanks,\nAlex\n"}, []),
    "text-read-code": ("The code is KESTREL-7731.", {}, []),
    "finder-rename": ("", {"files/final.txt": "quarterly plan\n"}, ["files/draft.txt"]),
    "finder-count": ("There are 7 files.", {}, []),
    "finder-largest": ("beta.bin is the largest file.", {}, []),
    "multi-calc-textedit": ("", {"result.txt": "Result:\n1,591\n"}, []),
    "multi-textedit-calc": ("The total is $249.74", {}, []),
    "multi-finder-textedit": ("", {"project/readme.txt": "Status: final\nOwner: Robin\n"}, []),
    "ms-sort-lines": ("", {"fruit.txt": "Apple\nBanana\nCherry\nMango\nPear\n"}, []),
    "ms-calc-two-results": ("", {"sale.txt": "126\n714\n"}, []),
    "calc-power": ("2^20 = 1,048,576", {}, []),
    "calc-divide": ("22 ÷ 7 ≈ 3.1429", {}, []),
}


@pytest.mark.parametrize("tid", sorted(SOLUTIONS))
def test_solved_tasks_pass(tid, eval_root):
    (task,) = T.load_tasks(only=[tid])
    run.reset_dir(task)
    _file_setup(task)
    answer, files, remove = SOLUTIONS[tid]
    for rel, text in files.items():
        write(f"{task.dir}/{rel}", text)
    for rel in remove:
        os.remove(f"{task.dir}/{rel}")
    ok, detail = C.check(task.rendered_checker(), C.Ctx(answer=answer, task_dir=task.dir, sh=no_shell, mac=NoMac))
    assert ok, detail


def test_preview_rotate_solution(eval_root):
    (task,) = T.load_tasks(only=["ms-preview-rotate"])
    run.reset_dir(task)
    _file_setup(task)
    with open(f"{task.dir}/wide.png", "wb") as f:
        f.write(helpers.png_bytes(100, 300))
    assert C.check(task.rendered_checker(), ctx())[0]
