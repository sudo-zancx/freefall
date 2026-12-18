"""Setup/teardown helpers for task files: `{helper} <command> ...` in a task's setup or teardown.

  png PATH W H [R G B]        write a solid-colour PNG (no Pillow needed)
  lines PATH LINE...          write a text file, one argument per line
  sized PATH BYTES            write a file of exactly BYTES bytes
  quit APP                    ask a data-free app (Calculator, System Settings) to quit
  app-snapshot APP            remember whether APP runs and the titles of its windows
  app-restore APP             quit APP if the task started it, else close only the windows the task opened
  safari-snapshot             app-snapshot for Safari
  safari-open URL             snapshot Safari, then `open -a Safari URL`
  safari-restore [REGEX]      close new Safari windows showing an eval site; quit Safari if the task started it
  finder-snapshot             app-snapshot for Finder
  finder-close-ours DIR       close new Finder windows titled like a folder inside DIR

No app is scripted. Apps are quit with NSRunningApplication.terminate (never
forced), and windows are closed by pressing their own close button through the
Accessibility API. A window that does not close (for example one asking to save)
is left open, and a "LEFT_OPEN: ..." line is printed. The runner stores those lines in
the result row. Files are written only inside /tmp/ffeval.
"""
from __future__ import annotations

import json
import os
import re
import struct
import subprocess
import sys
import time
import zlib

from . import macos
from . import tasks as _tasks
from .tasks import QUITTABLE_APPS, in_eval_root

EVAL_SITES = r"example\.com|iana\.org|wikipedia\.org|^about:blank$"


def _state_dir() -> str:
    return os.path.join(_tasks.EVAL_ROOT, ".state")


def _guard(path: str) -> str:
    if not in_eval_root(path):
        raise SystemExit(f"refusing to write outside {_tasks.EVAL_ROOT}: {path}")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    return path


def png_bytes(w: int, h: int, rgb: tuple[int, int, int] = (40, 120, 220)) -> bytes:
    row = b"\x00" + bytes(rgb) * w
    raw = row * h

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def _state_path(name: str) -> str:
    os.makedirs(_state_dir(), exist_ok=True)
    return os.path.join(_state_dir(), name.replace(" ", "_") + ".json")


def _save(name: str, data: dict) -> None:
    with open(_state_path(name), "w") as f:
        json.dump(data, f)


def _load(name: str) -> dict | None:
    try:
        with open(_state_path(name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def left_open(app: str, what: str) -> None:
    print(f"LEFT_OPEN: {app}: {what}")


def quit_app(app: str, restoring: bool = False) -> None:
    """Quit an app. From a task's shell only data-free apps; a restore may quit the app the task started."""
    if not restoring and app not in QUITTABLE_APPS:
        raise SystemExit(f"refusing to quit {app}: only {sorted(QUITTABLE_APPS)}")
    if macos.running(app) and not macos.quit_app(app):
        left_open(app, "did not quit (it may be asking to save)")


def app_snapshot(app: str) -> None:
    _save(app, {"running": macos.running(app), "titles": macos.window_titles(app)})


def close_new_windows(app: str, keep_titles: list[str], also=lambda win: True) -> None:
    """Close the app's windows whose title was not there at snapshot time (and `also(win)` holds)."""
    targets = [w for w in macos.windows(app) if macos.window_title(w) not in keep_titles and also(w)]
    for w in targets:
        macos.close_window(w)
    if targets:
        time.sleep(0.5)
    for w in macos.windows(app):
        t = macos.window_title(w)
        if t not in keep_titles and also(w):
            left_open(app, f"window {t!r} did not close")


def app_restore(app: str, also=lambda win: True) -> None:
    state = _load(app)
    if state is None:
        left_open(app, "no snapshot; nothing closed")
        return
    if not macos.running(app):
        return
    if not state.get("running"):
        if app == "Finder":
            close_new_windows(app, [], also)
            return
        quit_app(app, restoring=True)
        return
    close_new_windows(app, state.get("titles", []), also)


def safari_open(url: str) -> None:
    app_snapshot("Safari")
    p = subprocess.run(["open", "-a", "Safari", url], capture_output=True, text=True, timeout=20)
    if p.returncode != 0:
        raise SystemExit(f"safari-open failed: {p.stderr.strip()}")


def safari_restore(pattern: str = EVAL_SITES) -> None:
    rx = re.compile(pattern, re.I)
    app_restore("Safari", also=lambda w: any(rx.search(u) for u in macos.window_urls(w)))


def finder_close_ours(folder: str) -> None:
    if not in_eval_root(folder):
        raise SystemExit(f"finder-close-ours: {folder} is outside {_tasks.EVAL_ROOT}")
    names = {os.path.basename(folder.rstrip("/"))}
    for _root, dirs, _files in os.walk(folder):
        names.update(dirs)
    app_restore("Finder", also=lambda w: macos.window_title(w) in names)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(__doc__)
        return 2
    cmd, args = argv[0], argv[1:]
    if cmd == "png":
        path, w, h = args[0], int(args[1]), int(args[2])
        rgb = tuple(int(a) for a in args[3:6]) if len(args) >= 6 else (40, 120, 220)
        with open(_guard(path), "wb") as f:
            f.write(png_bytes(w, h, rgb))  # type: ignore[arg-type]
    elif cmd == "lines":
        with open(_guard(args[0]), "w") as f:
            f.write("".join(a + "\n" for a in args[1:]))
    elif cmd == "sized":
        with open(_guard(args[0]), "wb") as f:
            f.write(b"x" * int(args[1]))
    elif cmd == "quit":
        quit_app(" ".join(args))
    elif cmd == "app-snapshot":
        app_snapshot(" ".join(args))
    elif cmd == "app-restore":
        app_restore(" ".join(args))
    elif cmd == "safari-snapshot":
        app_snapshot("Safari")
    elif cmd == "safari-open":
        safari_open(args[0])
    elif cmd == "safari-restore":
        safari_restore(*args[:1])
    elif cmd == "finder-snapshot":
        app_snapshot("Finder")
    elif cmd == "finder-close-ours":
        finder_close_ours(args[0])
    else:
        print(f"unknown helper command: {cmd}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
