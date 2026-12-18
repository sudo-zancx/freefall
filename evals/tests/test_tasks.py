import copy
from collections import Counter

import pytest

from evals import tasks as T

GOOD = {
    "id": "demo-task", "category": "calculator", "difficulty": "easy", "prompt": "Open Calculator.",
    "checker": {"type": "app_running", "app": "Calculator"}, "safe": True,
    "setup": ["{helper} quit Calculator", "mkdir -p {dir}/x", "rm -rf {dir}/old"],
    "teardown": ["{helper} app-restore TextEdit"], "timeout_s": 60,
}


def test_suite_loads_and_is_sized():
    tasks = T.load_tasks()
    assert 30 <= len(tasks) <= 40
    cats = Counter(t.category for t in tasks)
    assert set(cats) == set(T.CATEGORIES)
    assert all(n >= 3 for n in cats.values())
    assert {t.difficulty for t in tasks} == set(T.DIFFICULTIES)
    assert len({t.id for t in tasks}) == len(tasks)
    assert all(t.safe for t in tasks)


def test_rendering_uses_task_dir():
    t = next(t for t in T.load_tasks() if t.id == "text-append-line")
    assert "{dir}" not in t.rendered_prompt()
    assert f"{T.EVAL_ROOT}/text-append-line/todo.txt" in t.rendered_prompt()
    assert t.rendered_checker()["args"]["path"] == f"{T.EVAL_ROOT}/text-append-line/todo.txt"
    assert "-m evals.helpers" in t.render("{helper} lines {dir}/a")


def test_filters():
    only = T.load_tasks(only=["calc-chain", "launch-textedit"])
    assert [t.id for t in only] == ["calc-chain", "launch-textedit"]
    assert all(t.category == "finder" for t in T.load_tasks(categories=["finder"]))
    with pytest.raises(T.TaskError):
        T.load_tasks(only=["no-such-task"])
    with pytest.raises(T.TaskError):
        T.load_tasks(categories=["games"])


def test_good_task_validates():
    assert T.validate(GOOD) == []
    t = T.from_dict(GOOD)
    assert t.timeout_s == 60.0 and t.max_turns is None


@pytest.mark.parametrize("change,needle", [
    ({"safe": False}, "safe: true"),
    ({"category": "games"}, "category"),
    ({"difficulty": "extreme"}, "difficulty"),
    ({"id": "Bad Id"}, "id must"),
    ({"timeout_s": 1}, "timeout_s"),
    ({"surprise": 1}, "unknown key"),
    ({"prompt": "Send an email to Sam"}, "prompt mentions"),
    ({"prompt": "Buy the cheapest lamp"}, "prompt mentions"),
    ({"prompt": "Open my Downloads folder"}, "prompt mentions"),
    ({"prompt": "Delete the file"}, "prompt mentions"),
    ({"setup": ["rm -rf ~/Documents/x"]}, "home folder"),
    ({"setup": ["rm -rf /var/tmp/x"]}, "rm outside"),
    ({"setup": ["sudo true"]}, "sudo"),
    ({"setup": ["defaults write -g AppleInterfaceStyle Dark"]}, "read-only"),
    ({"setup": ["pkill -x Calculator"]}, "killing processes"),
    ({"setup": ["killall Finder"]}, "killing processes"),
    ({"setup": ["{helper} quit Safari"]}, "quit only"),
    ({"setup": ["{helper} quit TextEdit"]}, "quit only"),
    ({"setup": ["osa" "script -e 'beep'"]}, "scripting other apps"),
    ({"checker": {"type": "shell", "cmd": "echo tell " "application x"}}, "scripting other apps"),
    ({"setup": ["curl https://example.com -o {dir}/a"]}, "network"),
    ({"checker": {"type": "magic"}}, "unknown checker"),
    ({"checker": {"type": "file_regex", "path": "/etc/hosts", "pattern": "x"}}, "must start with"),
    ({"checker": {"type": "answer_regex", "pattern": "("}}, "bad regex"),
    ({"checker": {"type": "python", "func": "os:system"}}, "evals package"),
    ({"checker": {"type": "all_of", "checks": []}}, "non-empty"),
    ({"checker": {"type": "any_of", "checks": [{"type": "shell", "cmd": "sudo ls"}]}}, "sudo"),
])
def test_validation_rejects(change, needle):
    bad = copy.deepcopy(GOOD)
    bad.update(change)
    problems = T.validate(bad)
    assert any(needle in p for p in problems), problems
    with pytest.raises(T.TaskError):
        T.from_dict(bad)


def test_missing_fields():
    assert any("missing" in p for p in T.validate({"id": "x"}))


def test_loader_reports_bad_files(tmp_path):
    (tmp_path / "a.json").write_text("{not json")
    with pytest.raises(T.TaskError, match="invalid JSON"):
        T.load_tasks(tmp_path)
    (tmp_path / "a.json").unlink()
    import json
    (tmp_path / "wrong-name.json").write_text(json.dumps(GOOD))
    with pytest.raises(T.TaskError, match="file name"):
        T.load_tasks(tmp_path)


def test_in_eval_root():
    assert T.in_eval_root(f"{T.EVAL_ROOT}/a/b.txt")
    assert not T.in_eval_root("/etc/hosts")
    assert not T.in_eval_root(f"{T.EVAL_ROOT}/../etc")
    assert not T.in_eval_root(T.EVAL_ROOT + "-evil/x")


def test_suite_hash_changes_with_tasks():
    tasks = T.load_tasks()
    h = T.suite_hash(tasks)
    assert h == T.suite_hash(list(reversed(tasks)))
    tasks[0].prompt += " now"
    assert T.suite_hash(tasks) != h
