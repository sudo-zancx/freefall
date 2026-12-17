"""Score `freefall-client hear` output against what was said.

    python benchmarks/hearing/score.py AUDIO_DIR RESULT_DIR [--show]

RESULT_DIR/<variant>.txt is the output of `freefall-client hear AUDIO_DIR/<variant>.wav`.
For every request: the `said` pieces that came for it, joined (the text
Freefall acts on), its word error rate, how many pieces it came in, and the
seconds from the end of its speech to the last piece.
"""
import json, re, sys
from pathlib import Path

ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
ORD = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth", "twelve": "twelfth"}


# Spellings that are the same words (as Whisper's English normaliser has them).
SAME = {"text edit": "textedit", "minimise": "minimize", "usbc": "usb c", "workout": "work out", "okay": "ok"}


def words(n):
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + ("" if n % 10 == 0 else " " + ONES[n % 10])
    if n < 1000:
        return ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " and " + words(n % 100))
    if n < 1000000:
        return words(n // 1000) + " thousand" + ("" if n % 1000 == 0 else (" and " if n % 1000 < 100 else " ") + words(n % 1000))
    return " ".join(ONES[int(d)] for d in str(n))


def number(m):
    s = m.group(0).replace(",", "")
    n = int(s)
    if len(s) == 4 and 2010 <= n <= 2099 or 1100 <= n <= 1999 and len(s) == 4:
        return words(n // 100) + " " + words(n % 100)
    if len(s) > 1 and s.startswith("0"):
        return " ".join(ONES[int(d)] for d in s)
    return words(n)


def ordinal(m):
    w = words(int(m.group(1))).split()
    last = w[-1]
    w[-1] = ORD.get(last, last[:-1] + "ieth" if last.endswith("y") else last + "th")
    return " ".join(w)


def norm(text):
    t = text.lower().replace("’", "'")
    t = t.replace("×", " times ").replace("+", " plus ").replace("=", " equals ")
    t = re.sub(r"£\s*([\d,]+)", r"\1 pounds", t)
    t = re.sub(r"(\d+)%", r"\1 percent", t)
    t = re.sub(r"(\d+):00", r"\1", t)
    t = re.sub(r"\b(\d+)\s*([ap])\.?m\.?\b", r"\1 \2m", t)
    t = re.sub(r"\b(\d+)(st|nd|rd|th)\b", ordinal, t)
    t = re.sub(r"\d[\d,]*", number, t)
    t = re.sub(r"(?<=[a-z])\.(?=[a-z])", " dot ", t)
    t = re.sub(r"[-/]", " ", t)
    t = re.sub(r"[^a-z0-9' ]", " ", t).replace("'", "")
    t = " " + " ".join(t.split()) + " "
    for a, b in SAME.items():
        t = t.replace(f" {a} ", f" {b} ")
    return t.split()


def distance(a, b):
    d = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, d[0] = d[0], i
        for j, y in enumerate(b, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (x != y))
    return d[len(b)]


def score(meta, lines):
    reqs = meta["requests"]
    got = [[] for _ in reqs]
    first = [None] * len(reqs)
    for line in lines:
        m = re.match(r"([\d.]+) (said|hearing) (\[.*\])$", line.strip())
        if not m:
            continue
        t, kind, text = float(m.group(1)), m.group(2), json.loads(m.group(3))[0]
        i = max((k for k, r in enumerate(reqs) if r["start"] + 0.3 < t), default=None)
        if i is None:
            continue
        if kind == "said":
            got[i].append((t, text.split("\x1f")[0]))
        elif text and first[i] is None:
            first[i] = t
    rows = []
    for r, pieces, f in zip(reqs, got, first):
        hyp = " ".join(p for _, p in pieces)
        ref = norm(r["text"])
        rows.append({
            "ref": r["text"], "hyp": hyp, "errors": distance(ref, norm(hyp)), "words": len(ref),
            "pieces": len(pieces), "pauses": r["pauses"],
            "latency": pieces[-1][0] - r["end"] if pieces else None,
            "first": f - r["start"] if f is not None else None,
        })
    return rows


def median(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else float("nan")


def summary(rows):
    lat = [r["latency"] for r in rows if r["latency"] is not None]
    first = [r["first"] for r in rows if r["first"] is not None]
    return {
        "requests": len(rows),
        "wer": sum(r["errors"] for r in rows) / sum(r["words"] for r in rows),
        "exact": sum(r["errors"] == 0 for r in rows) / len(rows),
        "split": sum(r["pieces"] > 1 for r in rows) / len(rows),
        "split_no_pause": sum(r["pieces"] > 1 for r in rows if not r["pauses"]) / max(1, sum(not r["pauses"] for r in rows)),
        "missing": sum(r["pieces"] == 0 for r in rows),
        "latency_median": median(lat), "latency_p90": sorted(lat)[int(len(lat) * 0.9)] if lat else float("nan"),
        "first_words_median": median(first),
    }


def main(audio, results, show=False):
    total = []
    print(f"{'variant':16} {'WER':>6} {'exact':>6} {'split':>6} {'split*':>6} {'miss':>4} {'lat50':>6} {'lat90':>6} {'first':>6}")
    for res in sorted(Path(results).glob("*.txt")):
        meta = json.loads((Path(audio) / f"{res.stem}.json").read_text())
        rows = score(meta, res.read_text().splitlines())
        total += rows
        s = summary(rows)
        print(f"{res.stem:16} {s['wer']:6.1%} {s['exact']:6.0%} {s['split']:6.0%} {s['split_no_pause']:6.0%} {s['missing']:4} {s['latency_median']:6.2f} {s['latency_p90']:6.2f} {s['first_words_median']:6.2f}")
        if show:
            for r in rows:
                if r["errors"] or r["pieces"] != 1:
                    print(f"    [{r['errors']}/{r['words']} x{r['pieces']}] {r['ref']!r}\n{'':20}-> {r['hyp']!r}")
    s = summary(total)
    print(f"{'ALL':16} {s['wer']:6.1%} {s['exact']:6.0%} {s['split']:6.0%} {s['split_no_pause']:6.0%} {s['missing']:4} {s['latency_median']:6.2f} {s['latency_p90']:6.2f} {s['first_words_median']:6.2f}   ({s['requests']} requests)")


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    main(a[0], a[1], "--show" in sys.argv)
