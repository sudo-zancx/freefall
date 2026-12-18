"""The simulated desktop: windows of fake apps, their controls, focus and input.

Geometry is in screen points of a 1512x982 MacBook-like display, drawn at one
pixel per point. Each app lays out its controls from its own state, so what is
drawn, what the accessibility table lists and what a click hits always agree.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from freefall.elements import ElementTable

SCREEN_W, SCREEN_H = 1512, 982
MENU_H = 24
TITLE_H = 28  # a window's title bar; controls are laid out below it


@lru_cache(maxsize=32)
def font(size: int, bold: bool = False):
    for path in ("/System/Library/Fonts/HelveticaNeue.ttc", "/System/Library/Fonts/Helvetica.ttc",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(path, size, index=1 if bold and path.endswith(".ttc") else 0)
        except Exception:
            continue
    return ImageFont.load_default(size=size)


@dataclass
class W:
    """One control or text of a window, in window coordinates (points)."""

    key: str
    role: str  # AXButton, AXTextField, AXSearchField, AXStaticText, AXCheckBox, AXPopUpButton, AXRow, AXMenuItem
    rect: tuple[float, float, float, float]
    title: str = ""
    value: str | None = None
    placeholder: str = ""
    label: str = ""  # drawn text when it differs from the accessible name (calculator "×" is "Multiply")
    enabled: bool = True
    off: str = ""  # "above" / "below": scrolled out of its list's view
    style: dict = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.title or self.placeholder


class App:
    """Base for a simulated app: one window, text fields kept in `values`."""

    name = "App"
    rect = (100, 100, 600, 400)  # window rect in screen points
    pid = 0

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.focus: str | None = None
        self.sel_all = False
        self.popup: str | None = None  # key of the open pop-up button
        self.popup_hi = 0
        self.log: list[str] = []

    # what subclasses provide
    def title(self) -> str:
        return self.name

    def widgets(self) -> list[W]:
        return []

    def press(self, key: str, desk: "Desktop") -> None:  # a button, a row, a menu item
        pass

    def char(self, ch: str, desk: "Desktop") -> bool:  # typing with no field focused
        return False

    def key(self, key: str, mods: set[str], desk: "Desktop") -> bool:  # a key with no field focused
        return False

    def changed(self, key: str, desk: "Desktop") -> None:  # a field's text changed
        pass

    def submit(self, key: str, desk: "Desktop") -> None:  # return in a field
        pass

    def options(self, key: str) -> list[str]:  # a pop-up button's choices
        return []

    def choose(self, key: str, option: str, desk: "Desktop") -> None:
        self.values[key] = option

    def scroll(self, rows: int, x: float, y: float) -> bool:
        return False

    def menus(self) -> dict[str, str]:  # "Edit > Select All" -> action name
        return {}

    def state(self) -> dict:
        return {"values": dict(self.values), "focus": self.focus}

    # helpers
    def field_widgets(self) -> list[W]:
        return [w for w in self.widgets() if w.role in ("AXTextField", "AXSearchField") and w.enabled and not w.off]

    def widget(self, key: str) -> W | None:
        return next((w for w in self.widgets() if w.key == key), None)


class Desktop:
    """All the apps, their window order, the clipboard and the pointer."""

    def __init__(self, apps: list[App], front: str | None = None) -> None:
        self.apps = {a.name: a for a in apps}
        for i, a in enumerate(apps):
            a.pid = 7001 + i
        self.order = [a.name for a in apps]  # front first
        self.hidden: set[str] = set()
        if front:
            self.activate(front)
        self.clipboard = ""
        self.pointer = (SCREEN_W / 2, SCREEN_H / 2)
        self.version = 0
        self.events: list[str] = []  # what happened, in words, for logs and tests

    # ------------------------------------------------------------ windows
    def changed(self, what: str) -> None:
        self.version += 1
        self.events.append(what)

    def front(self) -> App | None:
        return next((self.apps[n] for n in self.order if n not in self.hidden), None)

    def activate(self, name: str) -> None:
        self.hidden.discard(name)
        self.order.remove(name)
        self.order.insert(0, name)

    def find_app(self, name: str) -> App | None:
        want = name.strip().lower().removesuffix(".app").strip()
        if not want:
            return None
        for a in self.apps.values():
            n = a.name.lower()
            if want == n or want in n or n in want or want == a.title().lower():
                return a
        for a in self.apps.values():  # a window by (part of) its title
            if want in a.title().lower():
                return a
        return None

    def open(self, name: str) -> str | None:
        app = self.find_app(name)
        if app is None:
            return f"Unable to find application named '{name}'"
        if self.front() is not app:
            self.activate(app.name)
            self.changed(f"open {app.name}")
        return None

    def close(self, name: str) -> str | None:
        app = self.find_app(name)
        if app is None or app.name in self.hidden:
            return f"no open window called {name}"
        self.hidden.add(app.name)
        app.popup = None
        self.changed(f"close {app.name}")
        return None

    def window_at(self, x: float, y: float) -> App | None:
        for n in self.order:
            if n in self.hidden:
                continue
            a = self.apps[n]
            wx, wy, ww, wh = a.rect
            if wx <= x < wx + ww and wy <= y < wy + wh:
                return a
        return None

    # ------------------------------------------------------------ controls
    def menu_items(self, app: App) -> list[W]:
        """The open pop-up menu of `app`, as menu items under its button."""
        if not app.popup:
            return []
        btn = app.widget(app.popup)
        if btn is None:
            return []
        x, y, w, h = btn.rect
        out = []
        for i, opt in enumerate(app.options(app.popup)):
            out.append(W(f"{app.popup}:opt:{opt}", "AXMenuItem", (x, y + h + 2 + 24 * i, max(w, 160), 24), title=opt,
                         style={"hi": i == app.popup_hi, "checked": app.values.get(app.popup) == opt}))
        return out

    def controls(self, app: App) -> list[W]:
        return self.menu_items(app) + app.widgets()

    def find(self, app: App, key: str) -> W | None:
        return next((w for w in self.controls(app) if w.key == key), None)

    def hit(self, app: App, x: float, y: float) -> W | None:
        """The control of `app` at screen point (x, y)."""
        lx, ly = x - app.rect[0], y - app.rect[1] - TITLE_H
        for w in self.controls(app):
            if w.off or w.role == "AXStaticText" and not w.style.get("hit"):
                continue
            rx, ry, rw, rh = w.rect
            if rx <= lx < rx + rw and ry <= ly < ry + rh:
                return w
        return None

    def focused(self) -> tuple[App, W] | None:
        app = self.front()
        if app is None or app.focus is None:
            return None
        w = app.widget(app.focus)
        return (app, w) if w is not None and w.enabled else None

    def set_focus(self, app: App, key: str | None, select_all: bool = False) -> None:
        if app.focus != key or app.sel_all != select_all:
            app.focus, app.sel_all = key, select_all
            self.changed(f"focus {app.name}.{key}")

    def act(self, app: App, w: W, how: str = "press") -> str | None:
        """Press (or focus) control `w` of `app`. None on success, else why not."""
        if not w.enabled:
            return f'"{w.name}" is disabled'
        if w.role == "AXMenuItem":
            key = w.key.split(":opt:")[0]
            app.popup = None
            app.choose(key, w.title, self)
            self.changed(f"choose {app.name}.{key}={w.title}")
            return None
        if app.popup and how == "press":
            app.popup = None  # a press elsewhere closes an open menu
            self.changed(f"menu closed {app.name}")
        if w.role in ("AXTextField", "AXSearchField"):
            self.set_focus(app, w.key)
            return None
        if how == "focus":
            return None
        if w.role == "AXCheckBox":
            app.values[w.key] = "" if app.values.get(w.key) else "1"
            self.changed(f"toggle {app.name}.{w.key}={bool(app.values[w.key])}")
            return None
        if w.role == "AXPopUpButton":
            app.popup = w.key
            opts = app.options(w.key)
            app.popup_hi = opts.index(app.values[w.key]) if app.values.get(w.key) in opts else 0
            self.changed(f"menu open {app.name}.{w.key}")
            return None
        app.press(w.key, self)
        self.changed(f"press {app.name}.{w.key}")
        return None

    def set_field(self, app: App, key: str, text: str) -> None:
        """`type in "Field" "text"`: the one-line field's old text is replaced."""
        self.set_focus(app, key)
        app.values[key] = text
        app.sel_all = False
        app.changed(key, self)
        self.changed(f"set {app.name}.{key}={text!r}")

    # ------------------------------------------------------------ input
    def click(self, x: float, y: float, count: int = 1, button: str = "left") -> None:
        self.pointer = (x, y)
        app = self.window_at(x, y)
        if app is None:
            self.changed(f"click desktop {x:.0f},{y:.0f}")
            return
        if self.front() is not app:
            self.activate(app.name)
            self.changed(f"activate {app.name}")
        if button != "left":
            return
        w = self.hit(app, x, y)
        if w is None:
            if app.popup:
                app.popup = None
                self.changed(f"menu closed {app.name}")
            return
        if count >= 2 and w.role in ("AXTextField", "AXSearchField"):
            self.set_focus(app, w.key, select_all=True)  # a double click selects the word: here, all of it
            return
        if count >= 2 and w.role in ("AXButton", "AXCheckBox"):
            return  # the first click of the pair did it
        if count >= 2 and w.role == "AXRow":
            return
        self.act(app, w)

    def type_text(self, text: str) -> None:
        app = self.front()
        if app is None:
            return
        f = self.focused()
        if app.popup:  # type-select in an open menu
            opts = app.options(app.popup)
            hit = next((i for i, o in enumerate(opts) if o.lower().startswith(text.lower())), None)
            if hit is not None:
                app.popup_hi = hit
                self.changed(f"menu highlight {opts[hit]}")
            return
        if f is None:
            for ch in text:
                if app.char(ch, self):
                    self.changed(f"char {app.name} {ch!r}")
                else:
                    self.events.append(f"typed nowhere {ch!r}")
            return
        a, w = f
        old = a.values.get(w.key, "")
        new = text.replace("\n", "")
        a.values[w.key] = new if a.sel_all else old + new
        a.sel_all = False
        a.changed(w.key, self)
        self.changed(f"type {a.name}.{w.key}={a.values[w.key]!r}")
        if "\n" in text:
            a.submit(w.key, self)
            self.changed(f"submit {a.name}.{w.key}")

    def key(self, key: str, mods: set[str]) -> None:
        app = self.front()
        if app is None:
            return
        mods = {m.removeprefix("right") if m.startswith("right") else m for m in mods}
        if mods == {"cmd"} and key in ("w", "q"):
            self.close(app.name)
            return
        if mods == {"cmd"} and key == "tab":
            shown = [n for n in self.order if n not in self.hidden]
            if len(shown) > 1:
                self.activate(shown[1])
                self.changed(f"activate {shown[1]}")
            return
        if app.popup:
            opts = app.options(app.popup)
            if key == "escape":
                app.popup = None
            elif key in ("down", "up") and opts:
                app.popup_hi = (app.popup_hi + (1 if key == "down" else -1)) % len(opts)
            elif key in ("return", "space") and opts:
                k, app.popup = app.popup, None
                app.choose(k, opts[app.popup_hi], self)
            else:
                return
            self.changed(f"menu key {key}")
            return
        f = self.focused()
        if f is not None:
            a, w = f
            val = a.values.get(w.key, "")
            if mods == {"cmd"} and key == "a":
                a.sel_all = True
            elif mods == {"cmd"} and key == "c":
                self.clipboard = val if a.sel_all else self.clipboard
                return
            elif mods == {"cmd"} and key == "x":
                if a.sel_all:
                    self.clipboard, a.values[w.key], a.sel_all = val, "", False
                    a.changed(w.key, self)
            elif mods == {"cmd"} and key == "v":
                a.values[w.key] = self.clipboard if a.sel_all else val + self.clipboard
                a.sel_all = False
                a.changed(w.key, self)
            elif not mods and key in ("delete", "forwarddelete"):
                a.values[w.key] = "" if a.sel_all else val[:-1]
                a.sel_all = False
                a.changed(w.key, self)
            elif not mods and key == "tab" or mods == {"shift"} and key == "tab":
                fields = a.field_widgets()
                keys = [x.key for x in fields]
                i = keys.index(w.key) if w.key in keys else -1
                nxt = keys[(i + (-1 if "shift" in mods else 1)) % len(keys)]
                a.focus, a.sel_all = nxt, True  # tabbing into a field selects its text
            elif not mods and key == "return":
                a.submit(w.key, self)
            elif not mods and key == "escape":
                if w.role == "AXSearchField":
                    a.values[w.key] = ""
                    a.changed(w.key, self)
            elif key in ("left", "right", "home", "end", "up", "down"):
                a.sel_all = False
            else:
                if a.key(key, mods, self):
                    self.changed(f"key {a.name} {key}")
                return
            self.changed(f"key {a.name}.{w.key} {'+'.join(sorted(mods) + [key])}")
            return
        if not mods and key == "tab":
            fields = app.field_widgets()
            if fields:
                app.focus, app.sel_all = fields[0].key, True
                self.changed(f"tab {app.name}")
            return
        if app.key(key, mods, self):
            self.changed(f"key {app.name} {'+'.join(sorted(mods) + [key])}")

    def scroll(self, x: float, y: float, rows: int) -> bool:
        """Scroll the list under (x, y) by `rows` (positive: further down)."""
        app = self.window_at(x, y) or self.front()
        if app is None:
            return False
        lx, ly = x - app.rect[0], y - app.rect[1] - TITLE_H
        if app.scroll(rows, lx, ly):
            self.changed(f"scroll {app.name} {rows}")
            return True
        return False

    def menu(self, path: str) -> str | None:
        app = self.front()
        if app is None:
            return "no app in front"
        norm = " > ".join(p.strip().lower() for p in path.split(">"))
        generic = {"edit > select all": ("cmd", "a"), "edit > copy": ("cmd", "c"), "edit > paste": ("cmd", "v"), "edit > cut": ("cmd", "x"),
                   "window > close": ("cmd", "w"), f"{app.name.lower()} > quit {app.name.lower()}": ("cmd", "q")}
        if norm in generic:
            m, k = generic[norm]
            self.key(k, {m})
            return None
        for p, action in app.menus().items():
            if p.lower() == norm:
                app.press(action, self)
                self.changed(f"menu {app.name} {p}")
                return None
        return f'no menu command "{path}" in {app.name}'

    # ------------------------------------------------------------ what is seen
    def render(self) -> Image.Image:
        img = Image.new("RGB", (SCREEN_W, SCREEN_H), (196, 201, 208))
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, SCREEN_W, MENU_H), fill=(236, 236, 238))
        front = self.front()
        if front is not None:
            d.text((36, 5), front.name, fill=(0, 0, 0), font=font(13, True))
            x = 36 + d.textlength(front.name, font=font(13, True)) + 20
            for m in ("File", "Edit", "View", "Window", "Help"):
                d.text((x, 5), m, fill=(0, 0, 0), font=font(13))
                x += d.textlength(m, font=font(13)) + 18
        d.text((SCREEN_W - 120, 5), "Thu 9:41", fill=(0, 0, 0), font=font(13))
        for name in reversed(self.order):
            if name not in self.hidden:
                self._draw_window(d, self.apps[name], active=self.apps[name] is front)
        return img

    def _draw_window(self, d: ImageDraw.ImageDraw, app: App, active: bool) -> None:
        x, y, w, h = app.rect
        d.rounded_rectangle((x + 2, y + 4, x + w + 2, y + h + 6), 10, fill=(170, 174, 180))  # shadow
        d.rounded_rectangle((x, y, x + w, y + h), 10, fill=(246, 246, 246), outline=(160, 160, 160))
        d.rectangle((x + 1, y + TITLE_H - 1, x + w - 1, y + TITLE_H), fill=(220, 220, 220))
        for i, c in enumerate(((255, 95, 87), (254, 188, 46), (40, 200, 64)) if active else ((205, 205, 205),) * 3):
            d.ellipse((x + 12 + 20 * i, y + 8, x + 24 + 20 * i, y + 20), fill=c)
        title = app.title()
        tw = d.textlength(title, font=font(13, True))
        d.text((x + (w - tw) / 2, y + 6), title, fill=(40, 40, 40) if active else (150, 150, 150), font=font(13, True))
        ox, oy = x, y + TITLE_H
        for wd in app.widgets():
            if not wd.off:
                self._draw(d, app, wd, ox, oy)
        for wd in self.menu_items(app):
            self._draw(d, app, wd, ox, oy)

    def _draw(self, d: ImageDraw.ImageDraw, app: App, w: W, ox: float, oy: float) -> None:
        x, y, ww, hh = w.rect
        box = (ox + x, oy + y, ox + x + ww, oy + y + hh)
        st = w.style
        size = st.get("size", 13)
        f = font(size, st.get("bold", False))
        text = w.label or w.title
        if w.role == "AXStaticText":
            val = w.value or ""
            if st.get("bg"):
                d.rectangle(box, fill=st["bg"])
            color = st.get("color", (30, 30, 30))
            if st.get("align") == "right":
                tw = d.textlength(val, font=f)
                d.text((box[2] - tw - 8, box[1] + (hh - size) / 2 - 2), val, fill=color, font=f)
            else:
                d.text((box[0], box[1] + (hh - size) / 2 - 2), val, fill=color, font=f)
        elif w.role == "AXButton":
            fill = st.get("fill", (252, 252, 252))
            d.rounded_rectangle(box, st.get("radius", 6), fill=fill if w.enabled else (235, 235, 235), outline=(190, 190, 190))
            tw = d.textlength(text, font=f)
            d.text((box[0] + (ww - tw) / 2, box[1] + (hh - size) / 2 - 2), text, fill=st.get("color", (20, 20, 20)) if w.enabled else (160, 160, 160), font=f)
        elif w.role in ("AXTextField", "AXSearchField"):
            focused = app.focus == w.key
            d.rounded_rectangle(box, 5, fill=(255, 255, 255), outline=(10, 132, 255) if focused else (185, 185, 185), width=2 if focused else 1)
            val = app.values.get(w.key, "")
            if val:
                if focused and app.sel_all:
                    tw = d.textlength(val, font=f)
                    d.rectangle((box[0] + 6, box[1] + 4, box[0] + 8 + tw, box[3] - 4), fill=(179, 215, 255))
                d.text((box[0] + 7, box[1] + (hh - size) / 2 - 2), val, fill=(20, 20, 20), font=f)
            elif w.placeholder:
                d.text((box[0] + 7, box[1] + (hh - size) / 2 - 2), w.placeholder, fill=(160, 160, 160), font=f)
            if focused and not app.sel_all:
                cx = box[0] + 8 + d.textlength(val, font=f)
                d.line((cx, box[1] + 5, cx, box[3] - 5), fill=(20, 20, 20), width=1)
        elif w.role == "AXCheckBox":
            on = bool(app.values.get(w.key))
            cb = (box[0], box[1] + (hh - 16) / 2, box[0] + 16, box[1] + (hh + 16) / 2)
            d.rounded_rectangle(cb, 4, fill=(10, 132, 255) if on else (255, 255, 255), outline=(150, 150, 150))
            if on:
                d.line((cb[0] + 3, cb[1] + 8, cb[0] + 7, cb[1] + 12, cb[0] + 13, cb[1] + 4), fill=(255, 255, 255), width=2)
            d.text((box[0] + 24, box[1] + (hh - size) / 2 - 2), text, fill=(20, 20, 20), font=f)
        elif w.role == "AXPopUpButton":
            d.rounded_rectangle(box, 6, fill=(255, 255, 255), outline=(185, 185, 185))
            d.text((box[0] + 8, box[1] + (hh - size) / 2 - 2), w.value or "", fill=(20, 20, 20), font=f)
            cx, cy = box[2] - 14, box[1] + hh / 2
            d.polygon([(cx - 4, cy - 2), (cx + 4, cy - 2), (cx, cy + 3)], fill=(80, 80, 80))
        elif w.role == "AXRow":
            sel = st.get("selected")
            d.rectangle(box, fill=(10, 100, 220) if sel else (255, 255, 255) if st.get("even") else (244, 245, 247))
            d.text((box[0] + 10, box[1] + (hh - size) / 2 - 2), w.label or w.title, fill=(255, 255, 255) if sel else (20, 20, 20), font=f)
            if st.get("detail"):
                dw = d.textlength(st["detail"], font=font(12))
                d.text((box[2] - dw - 10, box[1] + (hh - 12) / 2 - 2), st["detail"], fill=(230, 230, 255) if sel else (120, 120, 120), font=font(12))
        elif w.role == "AXMenuItem":
            fill = (10, 100, 220) if st.get("hi") else (250, 250, 250)
            d.rectangle(box, fill=fill, outline=(200, 200, 200))
            mark = "• " if st.get("checked") else "   "
            d.text((box[0] + 8, box[1] + 4), mark + w.title, fill=(255, 255, 255) if st.get("hi") else (20, 20, 20), font=font(13))

    def view_of(self, app: App | None) -> tuple[float, float, float, float]:
        """What a frame shows: the front window (as freefall's video_focus=window sends)."""
        return app.rect if app is not None else (0, 0, SCREEN_W, SCREEN_H)

    def table(self, seq: int, width: int, height: int, view: tuple[float, float, float, float]) -> ElementTable | None:
        """The front window's accessibility table, in the pixels of a `width`x`height` frame of `view`."""
        app = self.front()
        if app is None:
            return None
        vx, vy, vw, vh = view
        kx, ky = width / vw, height / vh

        def px(w: W) -> tuple[int, int, int, int]:
            gx, gy = app.rect[0] + w.rect[0], app.rect[1] + TITLE_H + w.rect[1]
            return round((gx - vx) * kx), round((gy - vy) * ky), max(1, round(w.rect[2] * kx)), max(1, round(w.rect[3] * ky))

        controls, texts = [], []
        for w in self.controls(app):
            x, y, ww, hh = px(w)
            if not w.off and not (0 <= x + ww // 2 < width and 0 <= y + hh // 2 < height):
                continue
            el: dict = {"role": w.role, "x": x, "y": y, "w": ww, "h": hh, "sid": (app.name, w.key)}
            if w.off:
                el.update(x=0, y=0, w=1, h=1, off=w.off, at=(x, y, ww, hh))
            if w.role == "AXStaticText":
                if w.value:
                    el["value"] = w.value
                    texts.append(el)
                continue
            if w.title:
                el["title"] = w.title
            if w.placeholder:
                el["placeholder"] = w.placeholder
            if w.role in ("AXTextField", "AXSearchField"):
                v = app.values.get(w.key, "")
                if v:
                    el["value"] = v
            elif w.role == "AXCheckBox":
                el["value"] = "1" if app.values.get(w.key) else "0"
            elif w.role == "AXPopUpButton":
                el["value"] = w.value or ""
            elif w.role == "AXRow":
                el["in_table"] = True
            if not w.enabled:
                el["enabled"] = False
            controls.append(el)
        out = {i: el for i, el in enumerate(controls + texts, 1)}
        t = ElementTable(f"sim-{seq}", seq, width, height, out)
        t.late = True
        t.title = app.title()
        f = self.focused()
        if f is not None:
            t.keyboard = (f[1].name[:60], f[0].values.get(f[1].key, "")[:80])
        rows = sum(1 for w in app.widgets() if w.role == "AXRow")
        if rows > 12:
            t.lists = [(getattr(app, "list_name", "list"), rows)]
        return t

    def windows(self) -> list[dict]:
        """Open windows front to back, as capture.desk reads them."""
        return [{"pid": self.apps[n].pid, "app": n, "title": self.apps[n].title(), "rect": tuple(self.apps[n].rect)}
                for n in self.order if n not in self.hidden]

    def state(self) -> dict:
        return {"front": self.front().name if self.front() else None, "hidden": sorted(self.hidden),
                "clipboard": self.clipboard, "apps": {n: a.state() for n, a in self.apps.items()}}


def plain(text: str) -> str:
    """Lower case, no spaces or thousands separators: for comparing what a field holds."""
    return re.sub(r"[\s,]", "", text.casefold())
