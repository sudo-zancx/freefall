"""Draws the pictures of the README: python assets/local/draw.py. Plain SVG; every number is from VIDEO_INPUT.md."""
from html import escape
from pathlib import Path

HERE = Path(__file__).parent
SANS = "-apple-system,BlinkMacSystemFont,'SF Pro Display',Inter,'Segoe UI',Helvetica,Arial,sans-serif"
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"
DEFS = """<defs>
<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#050816"/><stop offset=".45" stop-color="#161442"/><stop offset=".75" stop-color="#4a2350"/><stop offset="1" stop-color="#c24e33"/></linearGradient>
<linearGradient id="drop" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#ff9a6a"/><stop offset=".55" stop-color="#ff6a35"/><stop offset="1" stop-color="#e8532b"/></linearGradient>
<radialGradient id="glow"><stop offset="0" stop-color="#ff6a35" stop-opacity=".5"/><stop offset="1" stop-color="#ff6a35" stop-opacity="0"/></radialGradient>
</defs>"""
DROP = '<path d="M6 4 L44 15 C55 18 62 28 62 38 C62 52 51 62 38 62 C27 62 18 55 15 45 Z" fill="url(#drop)"/><ellipse cx="33" cy="27" rx="9" ry="5.5" transform="rotate(-40 33 27)" fill="#fff" fill-opacity=".35"/>'


def text(x, y, s, size, fill="#f7f8fc", weight=400, family=SANS, more=""):
    return f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" font-weight="{weight}" fill="{fill}" {more}>{escape(s)}</text>'


def stars(w, h, n=60):
    out, v = [], 7
    for _ in range(n):
        v = (v * 48271) % 2147483647
        x, v = v % w, (v * 48271) % 2147483647
        y, r = v % h, 0.6 + (v % 7) / 8
        out.append(f'<circle cx="{x}" cy="{y}" r="{r:.1f}" fill="#fff" fill-opacity=".{3 + v % 5}"/>')
    return "".join(out)


def page(w, h, body, label, css=""):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="{escape(label, quote=True)}">'
            f"<style>@media (prefers-reduced-motion:no-preference){{{css}}}</style>{DEFS}{body}</svg>\n")


# What he did in one real run on a practice folder, start to end 34 s.
RUN = [("think", "The test failed. I need to see the code."), ("type", "cat shop.py"), ("out", "    return sum(xs) - 1"),
       ("think", "total([2, 3]) gives 4, not 5. The - 1 is the bug."), ("type", "sed -i '' 's/ - 1//' shop.py"),
       ("type", "python3 -c 'import test_shop; ...'"), ("done", "The test passes now. I removed the - 1.")]
LOOK = {"think": ("#b9b4e6", "●"), "type": ("#ffffff", "$"), "out": ("#8d90a6", " "), "done": ("#7ee2a8", "✓")}


def window(x, y):
    out = [f'<g transform="translate({x} {y})"><rect width="700" height="436" rx="18" fill="#14151c" stroke="#ffffff" stroke-opacity=".13"/>',
           '<circle cx="28" cy="28" r="7" fill="#ff5f57"/><circle cx="52" cy="28" r="7" fill="#febc2e"/><circle cx="76" cy="28" r="7" fill="#28c840"/>',
           text(350, 34, "a terminal window of its own", 16, "#8d90a6", more='text-anchor="middle"'), '<path d="M0 56H700" stroke="#fff" stroke-opacity=".09"/>']
    for i, (kind, words) in enumerate(RUN):
        colour, sign = LOOK[kind]
        yy = 102 + i * 49
        out.append(f'<g class="l l{i}">' + text(30, yy, sign, 18, "#ff7a45" if kind == "type" else colour, 600, MONO)
                   + text(58, yy, words, 19, colour, 600 if kind == "done" else 400, SANS if kind in ("think", "done") else MONO, 'xml:space="preserve"') + "</g>")
    return "".join(out) + "</g>"


def hero(w=1600, h=720, still=False):
    css = "".join(f".l{i}{{animation:a{i} 14s infinite both}}@keyframes a{i}{{0%,{2 + i * 8}%{{opacity:0}}{4 + i * 8}%,94%{{opacity:1}}98%,100%{{opacity:0}}}}" for i in range(len(RUN)))
    css += ".d{animation:f 5s ease-in-out infinite}@keyframes f{50%{transform:translateY(-14px)}}"
    css += "".join(f".b{i}{{transform-box:fill-box;transform-origin:center;animation:v 1.1s {i * .13:.2f}s ease-in-out infinite}}" for i in range(7)) + "@keyframes v{50%{transform:scaleY(.35)}}"
    bars = "".join(f'<rect class="b{i}" x="{i * 9}" y="{-k / 2}" width="4.5" height="{k}" rx="2.2" fill="#ff7a45"/>' for i, k in enumerate((10, 20, 30, 18, 28, 16, 8)))
    body = (f'<rect width="{w}" height="{h}" rx="{0 if still else 28}" fill="url(#sky)"/>' + stars(w, h // 2)
            + f'<g transform="translate(90 70) scale(.62)">{DROP}</g>' + text(142, 101, "Freefall", 31, weight=700) + text(268, 101, "local", 31, "#ff9a6a", 500)
            + text(86, 300, "Talk to your Mac.", 78, weight=750, more='letter-spacing="-2.6"') + text(86, 388, "It does the work.", 78, weight=750, more='letter-spacing="-2.6"')
            + text(90, 456, "A voice and screen agent on your own model.", 27, "#cfd0e2") + text(90, 494, "It looks, thinks, acts and checks its work.", 27, "#cfd0e2")
            + f'<g transform="translate(90 560)"><rect width="528" height="60" rx="30" fill="#14151c" fill-opacity=".82" stroke="#ff7a45" stroke-opacity=".55"/><g transform="translate(26 30)">{bars}</g>'
            + text(104, 38, "Find out why this test fails, and fix it.", 22) + "</g>" + window(812, 142)
            + f'<circle cx="1478" cy="562" r="120" fill="url(#glow)"/><g transform="translate(1440 520)"><g class="d"><g transform="scale(1.35)" stroke="#fff" stroke-width="3">{DROP}</g></g></g>')
    return page(w, h, body, "Freefall local: talk to your Mac, it does the work. A spoken request, and Freefall finding and fixing a bug in its own terminal window.", "" if still else css)


def mind(w=1600, h=560):
    steps = [("Hear", "An order, or just talk?", "Talk never moves", "anything on the Mac."), ("Look", "The front window as", "a picture, with its", "controls by name."),
             ("Think", "What did my last step", "really do? What", "follows from it?"), ("Act", "One line at a time,", "each run as soon as", "it is written."),
             ("Check", "Fresh eyes on every", "claim to be done,", "before you hear it.")]
    css = "".join(f".s{i}{{animation:p 7.5s {i * 1.5}s infinite}}" for i in range(5)) + "@keyframes p{0%,18%{stroke-opacity:1}26%,100%{stroke-opacity:.16}}.k{animation:g 1.2s linear infinite}@keyframes g{to{stroke-dashoffset:-20}}"
    out = [f'<rect width="{w}" height="{h}" rx="28" fill="#0d0e18"/>', text(80, 106, "One mind does all of it", 46, weight=750, more='letter-spacing="-1.4"'),
           text(80, 150, "The same model, in the same conversation, talks, thinks and works.", 24, "#a9abc0")]
    for i, (name, *lines) in enumerate(steps):
        x = 80 + i * 292
        out.append(f'<rect class="s{i}" x="{x}" y="204" width="260" height="196" rx="20" fill="#171926" stroke="#ff7a45" stroke-width="2.5" stroke-opacity=".16"/>'
                   + text(x + 26, 256, name, 30, "#ff9a6a", 700) + "".join(text(x + 26, 298 + k * 31, t, 21, "#dfe0ee") for k, t in enumerate(lines)))
        if i < 4:
            out.append(f'<path class="k" d="M{x + 262} 302h28" stroke="#ff7a45" stroke-width="3" stroke-dasharray="5 5"/>')
    out.append('<path class="k" d="M1378 402v46a22 22 0 0 1-22 22H232a22 22 0 0 1-22-22v-44" fill="none" stroke="#ff7a45" stroke-width="3" stroke-dasharray="5 5"/>'
               '<rect x="520" y="446" width="560" height="48" rx="24" fill="#0d0e18"/>' + text(800, 477, "Stuck? It steps back, rethinks, and starts afresh.", 22, "#dfe0ee", 600, more='text-anchor="middle"'))
    return page(w, h, "".join(out), "How it thinks: hear, look, think, act, check. When it is stuck it steps back, rethinks and starts afresh.", css)


def timed(w=1600, h=600):
    jobs = [("Find a bug, fix it, show the test pass", 34), ("Compare three current iPads, with a pick", 29), ("Plan a weekend in Bath and write it up", 27),
            ("Free disk space, read in the terminal", 10), ("Set the Mac's volume", 4)]
    css = "".join(f".t{i}{{transform-origin:690px 0;animation:w 1.1s {i * .12:.2f}s cubic-bezier(.2,.8,.2,1) both}}" for i in range(5)) + "@keyframes w{from{transform:scaleX(0)}}"
    out = [f'<rect width="{w}" height="{h}" rx="28" fill="#0d0e18"/>', text(80, 106, "Real jobs, real seconds", 46, weight=750, more='letter-spacing="-1.4"'),
           text(80, 150, "One run each on a Mac, with Qwen 35B on a PC in the same room.", 24, "#a9abc0")]
    for i, (name, s) in enumerate(jobs):
        y = 206 + i * 70
        out.append(text(80, y + 31, name, 26, "#dfe0ee") + f'<rect class="t{i}" x="690" y="{y}" width="{s * 20}" height="44" rx="10" fill="url(#drop)"/>' + text(690 + s * 20 + 18, y + 32, f"{s} s", 28, weight=700))
    return page(w, h, "".join(out), "Measured times: " + "; ".join(f"{n}, {s} seconds" for n, s in jobs), css)


if __name__ == "__main__":
    (HERE / "hero.svg").write_text(hero(), encoding="utf-8")
    (HERE / "mind.svg").write_text(mind(), encoding="utf-8")
    (HERE / "timed.svg").write_text(timed(), encoding="utf-8")
