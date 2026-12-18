"""Python checkers referenced from task files as {"type": "python", "func": "evals.custom_checks:<name>"}.

Each takes the checker Ctx plus the task's "args" and returns (ok, detail). Read-only.
"""
from __future__ import annotations

import re
import struct

from .checkers import Ctx, _files, read_text

SEP = ",\u202f\u00a0"  # comma, narrow no-break space, no-break space (not a plain space)
NUM_RE = re.compile(r"-?\d{1,3}(?:[" + SEP + r"]\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?")


def numbers_in(text: str) -> list[float]:
    out = []
    for m in NUM_RE.findall(text or ""):
        try:
            out.append(float(re.sub("[" + SEP + "]", "", m)))
        except ValueError:
            pass
    return out


def _has(nums: list[float], want: float, tol: float) -> bool:
    return any(abs(n - want) <= tol for n in nums)


def answer_number(ctx: Ctx, value: float, tol: float = 1e-6) -> tuple[bool, str]:
    """The final answer contains this number (thousands separators allowed)."""
    nums = numbers_in(ctx.answer)
    return _has(nums, value, tol), f"want {value} (±{tol}) in answer numbers {nums[:10]}"


def answer_numbers(ctx: Ctx, values: list[float], tol: float = 1e-6) -> tuple[bool, str]:
    nums = numbers_in(ctx.answer)
    missing = [v for v in values if not _has(nums, v, tol)]
    return not missing, f"missing {missing} in answer numbers {nums[:10]}" if missing else f"all of {values} found"


def file_number(ctx: Ctx, path: str, value: float, tol: float = 1e-6) -> tuple[bool, str]:
    text = read_text(path)
    if text is None:
        return False, f"{path}: missing"
    nums = numbers_in(text)
    return _has(nums, value, tol), f"{path}: want {value} in {nums[:10]}"


def png_size(ctx: Ctx, path: str, width: int, height: int) -> tuple[bool, str]:
    """A PNG's pixel size, read from its IHDR chunk."""
    for p in _files(path):
        try:
            with open(p, "rb") as f:
                head = f.read(24)
        except FileNotFoundError:
            continue
        if head[:8] != b"\x89PNG\r\n\x1a\n":
            return False, f"{p}: not a PNG"
        w, h = struct.unpack(">II", head[16:24])
        return (w, h) == (width, height), f"{p}: {w}x{h} (want {width}x{height})"
    return False, f"{path}: missing"


def lines_sorted(ctx: Ctx, path: str, lines: list[str]) -> tuple[bool, str]:
    """File holds exactly these lines, sorted A to Z (case-insensitive)."""
    text = read_text(path)
    if text is None:
        return False, f"{path}: missing"
    got = [ln.strip() for ln in text.splitlines() if ln.strip()]
    want = sorted((ln.strip() for ln in lines), key=str.lower)
    return got == want, f"{path}: {got} (want {want})"


def last_line(ctx: Ctx, path: str, text: str, keep: list[str] | None = None) -> tuple[bool, str]:
    """Last non-empty line equals text, and the earlier lines `keep` are still there in order."""
    body = read_text(path)
    if body is None:
        return False, f"{path}: missing"
    got = [ln.strip() for ln in body.splitlines() if ln.strip()]
    ok = bool(got) and got[-1].lower() == text.lower()
    if keep:
        ok = ok and got[:-1] == [k.strip() for k in keep]
    return ok, f"{path}: lines {got[-6:]}"
