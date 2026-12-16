"""Terminal windows Freefall opened itself, and whether the one in front is one of them.

The user's own terminal windows may be logged in to a server or have work in them, so
nothing is ever typed there. A window counts as Freefall's by its window number, taken
when it opened: a title can say anything. A window of its own stops counting while a
program in it is connected to another machine or asks for a password.
"""
from __future__ import annotations

import os
import re
import subprocess
import time

APP = "com.apple.Terminal"
NEW = re.compile(r"\s*new\s+terminal(\s+window)?\s*", re.I)
# Programs that take what is typed somewhere else, or wait for a password.
AWAY = re.compile(r"^-?(ssh|slogin|mosh|mosh-client|telnet|sftp|ftp|rlogin|sudo|su|doas|passwd|screen|tmux|docker|podman|kubectl)\b", re.I)

# The last line asks for something only the user may type.
ASKS = re.compile(r"\b(password|passphrase|passcode|token|api key|secret)\b[^\n]{0,80}:\s*$", re.I)


def terminal_pid() -> int | None:
    import AppKit

    apps = AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(APP)
    return int(apps[0].processIdentifier()) if apps else None


def windows(pid: int | None, hidden: bool = False) -> list[int]:
    """The numbers of the app's windows on screen, front first; with those on other desktops or in the Dock if `hidden`."""
    if not pid:
        return []
    import Quartz

    shown = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll if hidden else Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID) or []
    return [int(w["kCGWindowNumber"]) for w in shown if w.get("kCGWindowOwnerPID") == pid and w.get("kCGWindowLayer") == 0]


def ttys(pid: int | None) -> dict[str, list[str]]:
    """What runs on each tty that belongs to the Terminal app: {tty: [program, ...]}."""
    if not pid:
        return {}
    table = {}
    for line in subprocess.run(["/bin/ps", "-Axo", "pid=,ppid=,tty=,comm="], capture_output=True, text=True, timeout=3).stdout.splitlines():
        p, up, tty, comm = line.split(None, 3)
        table[int(p)] = (int(up), tty, os.path.basename(comm.strip()))
    out: dict[str, list[str]] = {}
    for p, (up, tty, comm) in table.items():
        at, steps = p, 0
        while at in table and at != pid and steps < 50:
            at, steps = table[at][0], steps + 1
        if at == pid and tty != "??":
            out.setdefault(tty, []).append(comm)
    return out


class OwnShells:
    def __init__(self):
        self._mine: dict[int, str] = {}  # window number: its tty
        self.front = 0  # the number of the own window `refuses` found in front

    def open_new(self) -> str | None:
        """A fresh window in the home folder. None on success, else what went wrong."""
        pid = terminal_pid()
        had, ran = set(windows(pid, hidden=True)), set(ttys(pid))  # opening one can bring the others into view
        done = subprocess.run(["/usr/bin/open", "-a", "Terminal", os.path.expanduser("~")], capture_output=True, text=True, timeout=10)
        if done.returncode != 0:
            return done.stderr.strip()[:120] or "Terminal did not open"
        end = time.monotonic() + 8
        while time.monotonic() < end:
            time.sleep(0.1)
            pid = terminal_pid()
            new, began = [w for w in windows(pid) if w not in had], [t for t in ttys(pid) if t not in ran]
            if len(new) == 1 and len(began) == 1:
                self._mine[new[0]] = began[0]
                return None
        return "Terminal opened, but which window is the new one is not certain, so nothing may be typed there: try once more"

    def refuses(self) -> str:
        """Why nothing may be typed in the terminal in front; "" when it is Freefall's own."""
        from ..capture.focus import active_pid

        if not self._mine:
            return "this terminal window is the user's: it may be logged in to a server. open \"new terminal\" gives you a window of your own"
        pid = terminal_pid()
        if pid is None or active_pid() != pid:
            return "the terminal window you opened is not in front"
        front = windows(pid)
        if not front or front[0] not in self._mine:
            return "the terminal window in front is the user's, not the one you opened"
        runs = ttys(pid).get(self._mine[front[0]])
        if not runs:
            return "nothing runs in that terminal window any more"
        if away := next((r for r in runs if AWAY.match(r)), None):
            return f"{away} runs in that window: it is connected elsewhere or asks for a password, which is the user's"
        self.front = front[0]
        if ASKS.search(self._read(pid).rstrip()):
            return "the terminal asks for a password or a key, which is the user's to type"
        return ""

    def _read(self, pid: int) -> str:
        """The text of the terminal in front. Only asked for once that window is known to be Freefall's."""
        import ApplicationServices as AS

        from .ax import _attr

        app = AS.AXUIElementCreateApplication(pid)
        AS.AXUIElementSetMessagingTimeout(app, 0.3)
        e = _attr(AS, app, "AXFocusedUIElement")
        return str(_attr(AS, e, "AXValue") or "") if e is not None and _attr(AS, e, "AXRole") == "AXTextArea" else ""

    def output(self, most: int = 4000) -> str:
        """The end of what the own window in front shows; "" when another is in front."""
        try:
            if not self._mine or self.refuses():
                return ""
            whole = self._read(terminal_pid()).rstrip()
        except Exception:
            return ""
        return whole if len(whole) <= most else "(earlier lines left out)\n" + whole[-most:].split("\n", 1)[-1]
