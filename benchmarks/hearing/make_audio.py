"""Spoken requests for measuring Freefall's hearing, made with `say` (no microphone).

    python benchmarks/hearing/make_audio.py OUT_DIR

Writes one call per voice to OUT_DIR/<variant>.wav (16 kHz mono): a second of
room, then every request in requests.txt with 4 s of room after each, and
OUT_DIR/<variant>.json with each request's text and where its speech starts
and ends. Variants differ in voice, speed, loudness and background noise.
Standard library only.
"""
import array, json, math, random, subprocess, sys, tempfile, wave
from pathlib import Path

RATE = 16000
GAP = 4.0
PAUSES = [0.6, 0.9, 0.5, 1.0, 0.75]  # mid-request pauses, in turn
# name: (voice, words per minute, speech gain in dB, noise kind, signal-to-noise dB)
VARIANTS = {
    "samantha": ("Samantha", 185, 0, None, None),
    "daniel-fast": ("Daniel", 230, 0, None, None),
    "karen-pink12": ("Karen", 180, 0, "pink", 12),
    "moira-quiet": ("Moira", 190, -24, "pink", 22),
    "eddy-hum8": ("Eddy (English (UK))", 175, -6, "hum", 8),
    "rishi-babble10": ("Rishi", 170, 0, "babble", 10),
}


def requests():
    here = Path(__file__).with_name("requests.txt")
    return [l.strip() for l in here.read_text().splitlines() if l.strip() and not l.startswith("#")]


def speak(voice, wpm, text):
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "s.wav"
        subprocess.run(["say", "-v", voice, "-r", str(wpm), "--file-format=WAVE", f"--data-format=LEI16@{RATE}", "-o", str(out), text], check=True)
        with wave.open(str(out)) as w:
            a = array.array("h", w.readframes(w.getnframes()))
    x = [s / 32768 for s in a]
    # Trim say's own silence so the timings below are the speech itself.
    loud = [i for i, s in enumerate(x) if abs(s) > 0.01]
    return x[loud[0]:loud[-1] + 1] if loud else x


def rms(x):
    return math.sqrt(sum(s * s for s in x) / max(1, len(x)))


def noise(kind, n, rnd, babble_src):
    if kind == "pink":  # Paul Kellet's filter
        b0 = b1 = b2 = 0.0
        out = []
        for _ in range(n):
            w = rnd.random() * 2 - 1
            b0 = 0.99765 * b0 + w * 0.0990460
            b1 = 0.96300 * b1 + w * 0.2965164
            b2 = 0.57000 * b2 + w * 1.0526913
            out.append(b0 + b1 + b2 + w * 0.1848)
        return out
    if kind == "hum":  # a fan: mains hum, its harmonics and a little hiss
        return [0.6 * math.sin(2 * math.pi * 100 * i / RATE) + 0.3 * math.sin(2 * math.pi * 200 * i / RATE + 1)
                + 0.2 * math.sin(2 * math.pi * 50 * i / RATE) + 0.25 * (rnd.random() * 2 - 1) for i in range(n)]
    if kind == "babble":  # other people talking, a room away: several voices laid over each other
        out = [0.0] * n
        for k, src in enumerate(babble_src):
            off = rnd.randrange(len(src))
            for i in range(n):
                out[i] += src[(i + off) % len(src)]
        # muffle (a wall) with a one-pole low-pass
        y, a = 0.0, 0.15
        for i in range(n):
            y += a * (out[i] - y)
            out[i] = y
        return out
    raise ValueError(kind)


def main(out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    texts = requests()
    babble = None
    for name, (voice, wpm, gain, kind, snr) in VARIANTS.items():
        rnd = random.Random(name)
        signal, items, p = [0.0] * RATE, [], 0
        for text in texts:
            parts = [t.strip() for t in text.split("|")]
            start = len(signal) / RATE
            for j, part in enumerate(parts):
                if j:
                    signal += [0.0] * int(PAUSES[p % len(PAUSES)] * RATE)
                    p += 1
                signal += speak(voice, wpm, part)
            items.append({"text": " ".join(parts), "start": round(start, 3), "end": round(len(signal) / RATE, 3), "pauses": len(parts) - 1})
            signal += [0.0] * int(GAP * RATE)
        g = 10 ** (gain / 20)
        signal = [s * g for s in signal]
        if kind:
            if kind == "babble" and babble is None:
                lines = texts[::3]
                babble = [sum((speak(v, 200, t) for t in lines[i::3]), []) for i, v in enumerate(["Fred", "Kathy", "Ralph"])]
            n = noise(kind, len(signal), rnd, babble)
            speech = rms([s for s in signal if s != 0.0])
            k = speech / (rms(n) * 10 ** (snr / 20))
            signal = [s + k * v for s, v in zip(signal, n)]
        peak = max(abs(s) for s in signal)
        if peak > 0.99:
            signal = [s * 0.99 / peak for s in signal]
        with wave.open(str(out_dir / f"{name}.wav"), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
            w.writeframes(array.array("h", (int(s * 32767) for s in signal)).tobytes())
        (out_dir / f"{name}.json").write_text(json.dumps({"voice": voice, "wpm": wpm, "gain_db": gain, "noise": kind, "snr_db": snr, "requests": items}, indent=1))
        print(name, f"{len(signal) / RATE:.0f}s", flush=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".scratch/hearing")
