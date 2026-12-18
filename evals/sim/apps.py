"""The simulated apps. All names, numbers and messages are made up."""
from __future__ import annotations

import re
from fractions import Fraction

from .desktop import App, Desktop, W

# ---------------------------------------------------------------- Calculator
CALC_KEYS = [
    [("All Clear", "AC"), ("Change Sign", "+/-"), ("Percent", "%"), ("Divide", "÷")],
    [("7", "7"), ("8", "8"), ("9", "9"), ("Multiply", "×")],
    [("4", "4"), ("5", "5"), ("6", "6"), ("Subtract", "−")],
    [("1", "1"), ("2", "2"), ("3", "3"), ("Add", "+")],
    [("0", "0"), ("Decimal", "."), ("Equals", "=")],
]
OPS = {"Add": "+", "Subtract": "-", "Multiply": "*", "Divide": "/"}
CHAR_OPS = {"+": "+", "-": "-", "−": "-", "*": "*", "x": "*", "X": "*", "×": "*", "/": "/", "÷": "/"}


def fmt(v: Fraction) -> str:
    """As Calculator shows a number: thousands separators, at most 10 significant digits."""
    if v.denominator == 1:
        return f"{v.numerator:,}"
    s = f"{float(v):,.10g}"
    if "e" in s:
        return s
    whole, _, frac = s.partition(".")
    return whole + ("." + frac.rstrip("0") if frac.rstrip("0") else "")


def evaluate(tokens: list[str]) -> Fraction | None:
    """Numbers and + - * / with the usual precedence (macOS Calculator follows it). None: division by zero."""
    nums = [Fraction(tokens[0])]
    ops: list[str] = []
    for op, num in zip(tokens[1::2], tokens[2::2]):
        n = Fraction(num)
        if op in "*/":
            if op == "/" and n == 0:
                return None
            nums[-1] = nums[-1] * n if op == "*" else nums[-1] / n
        else:
            ops.append(op)
            nums.append(n)
    total = nums[0]
    for op, n in zip(ops, nums[1:]):
        total = total + n if op == "+" else total - n
    return total


class Calculator(App):
    name = "Calculator"
    rect = (1180, 110, 232, 360)

    def __init__(self, display: str = "0") -> None:
        super().__init__()
        self.tokens: list[str] = []
        self.entry = ""
        self.result: Fraction | None = None if display == "0" else Fraction(display.replace(",", ""))  # the answer of an earlier sum
        self.shown = display
        self.error = False

    def value(self) -> str:
        """The display without separators: "5888"."""
        return self.shown.replace(",", "")

    def widgets(self) -> list[W]:
        out = [W("display", "AXStaticText", (0, 0, 232, 76), value=self.shown,
                 style={"size": 38 if len(self.shown) < 10 else 26, "align": "right", "bg": (60, 60, 64), "color": (255, 255, 255)})]
        bw, bh = 58, 51
        for r, row in enumerate(CALC_KEYS):
            x = 0
            for name, label in row:
                width = bw * 2 if name == "0" else bw
                op = name in OPS or name == "Equals"
                fill = (255, 159, 10) if op else (212, 212, 210) if r == 0 else (120, 120, 124)
                out.append(W(f"key:{name}", "AXButton", (x, 76 + r * bh, width, bh), title=name, label=label,
                             style={"fill": fill, "color": (255, 255, 255) if r or op else (20, 20, 20), "size": 22, "radius": 0}))
                x += width
        return out

    # -- logic
    def _show(self, text: str) -> None:
        self.shown = text

    def digit(self, d: str) -> None:
        if self.result is not None and not self.tokens:
            self.result = None  # a new sum after an answer
        if self.error:
            self.clear()
        if d == ".":
            if "." in self.entry:
                return
            self.entry = (self.entry or "0") + "."
        else:
            self.entry = d if self.entry in ("", "0") else self.entry + d
        whole, dot, frac = self.entry.partition(".")
        self._show(f"{int(whole):,}" + dot + frac)

    def op(self, o: str) -> None:
        if self.error:
            return
        if self.entry:
            self.tokens.append(self.entry)
            self.entry = ""
        elif self.result is not None and not self.tokens:
            self.tokens = [str(self.result)]
        elif not self.tokens:
            self.tokens = ["0"]
        if self.tokens and self.tokens[-1] in "+-*/":
            self.tokens[-1] = o
        else:
            self.tokens.append(o)
        self.result = None

    def equals(self) -> None:
        if self.entry:
            self.tokens.append(self.entry)
            self.entry = ""
        if self.tokens and self.tokens[-1] in "+-*/":
            self.tokens.pop()
        if not self.tokens:
            return
        v = evaluate(self.tokens)
        self.tokens = []
        if v is None:
            self.error, self.result = True, None
            self._show("Not a number")
            return
        self.result = v
        self._show(fmt(v))

    def clear(self) -> None:
        self.tokens, self.entry, self.result, self.error = [], "", None, False
        self._show("0")

    def backspace(self) -> None:
        if self.entry:
            self.entry = self.entry[:-1]
            self._show(fmt(Fraction(self.entry)) if self.entry and self.entry not in ("-", ".") else "0")

    def sign(self) -> None:
        if self.entry:
            self.entry = self.entry[1:] if self.entry.startswith("-") else "-" + self.entry
            self._show(fmt(Fraction(self.entry)))
        elif self.result is not None:
            self.result = -self.result
            self._show(fmt(self.result))

    def percent(self) -> None:
        if self.entry:
            v = Fraction(self.entry) / 100
            self.entry = str(float(v)) if v.denominator != 1 else str(v)
            self._show(fmt(v))

    def press(self, key: str, desk: Desktop) -> None:
        name = key.removeprefix("key:")
        if name.isdigit():
            self.digit(name)
        elif name == "Decimal":
            self.digit(".")
        elif name in OPS:
            self.op(OPS[name])
        elif name == "Equals":
            self.equals()
        elif name == "All Clear":
            self.clear()
        elif name == "Change Sign":
            self.sign()
        elif name == "Percent":
            self.percent()

    def char(self, ch: str, desk: Desktop) -> bool:
        if ch.isdigit() or ch == ".":
            self.digit(ch)
        elif ch in CHAR_OPS:
            self.op(CHAR_OPS[ch])
        elif ch in "=\n\r":
            self.equals()
        elif ch in "cC":
            self.clear()
        elif ch == "%":
            self.percent()
        elif ch in " ,":
            pass
        else:
            return False
        return True

    def key(self, key: str, mods: set[str], desk: Desktop) -> bool:
        if mods - {"shift"}:
            if mods == {"cmd"} and key == "c":
                desk.clipboard = self.value()
                return True
            return False
        if key in ("return", "enter"):
            self.equals()
        elif key == "escape":
            self.clear()
        elif key == "delete":
            self.backspace()
        else:
            return False
        return True

    def state(self) -> dict:
        return {"display": self.shown, "value": self.value()}


# ---------------------------------------------------------------- People (a directory)
PEOPLE = [
    # first, last, department, job, phone, email
    ("Ada", "Lovelace", "Engineering", "Principal Engineer", "+44 20 7946 0381", "ada.lovelace@example.org"),
    ("Grace", "Hopper", "Engineering", "Compiler Lead", "+1 555 0142 778", "grace.hopper@example.org"),
    ("Mira", "Chen", "Finance", "Head of Finance", "+44 20 7946 0917", "mira.chen@example.org"),
    ("Tomas", "Berg", "Finance", "Accountant", "+46 8 555 0123", "tomas.berg@example.org"),
    ("Lena", "Novak", "Design", "Product Designer", "+420 555 019 233", "lena.novak@example.org"),
    ("Omar", "Haddad", "Design", "Design Director", "+44 20 7946 0644", "omar.haddad@example.org"),
    ("Priya", "Raman", "Design", "Illustrator", "+91 555 012 3489", "priya.raman@example.org"),
    ("Jonas", "Weber", "Sales", "Account Executive", "+49 30 555 0175", "jonas.weber@example.org"),
    ("Sofia", "Marquez", "Sales", "Head of Sales", "+34 555 018 442", "sofia.marquez@example.org"),
    ("Kenji", "Sato", "Support", "Support Engineer", "+81 3 5550 1934", "kenji.sato@example.org"),
    ("Hannah", "Okafor", "Support", "Support Manager", "+44 20 7946 0288", "hannah.okafor@example.org"),
    ("Luca", "Romano", "Engineering", "Backend Engineer", "+39 555 017 6620", "luca.romano@example.org"),
    ("Elif", "Aydin", "Engineering", "Frontend Engineer", "+90 555 013 7741", "elif.aydin@example.org"),
    ("Noah", "Fischer", "Finance", "Payroll Specialist", "+41 555 016 2290", "noah.fischer@example.org"),
    ("Zara", "Ahmed", "Design", "UX Researcher", "+44 20 7946 0553", "zara.ahmed@example.org"),
    ("Mateo", "Silva", "Sales", "Sales Engineer", "+351 555 014 870", "mateo.silva@example.org"),
    ("Ingrid", "Larsen", "Support", "Support Engineer", "+47 555 012 904", "ingrid.larsen@example.org"),
    ("Felix", "Dubois", "Engineering", "Site Reliability Engineer", "+33 1 5550 1462", "felix.dubois@example.org"),
    ("Amara", "Nwosu", "Engineering", "Data Engineer", "+234 555 011 3376", "amara.nwosu@example.org"),
    ("Yusuf", "Kaya", "Sales", "Partner Manager", "+90 555 016 4021", "yusuf.kaya@example.org"),
    ("Clara", "Jensen", "Finance", "Financial Analyst", "+45 555 019 7736", "clara.jensen@example.org"),
    ("Ravi", "Iyer", "Engineering", "Engineering Manager", "+91 555 018 6612", "ravi.iyer@example.org"),
    ("Maya", "Goldberg", "Support", "Technical Writer", "+972 555 013 2287", "maya.goldberg@example.org"),
    ("Pavel", "Horak", "Engineering", "Security Engineer", "+420 555 017 4410", "pavel.horak@example.org"),
    ("Aiko", "Tanaka", "Design", "Motion Designer", "+81 3 5550 2871", "aiko.tanaka@example.org"),
    ("Samuel", "Young", "Sales", "Account Executive", "+1 555 0177 309", "samuel.young@example.org"),
    ("Nina", "Petrova", "Finance", "Controller", "+359 555 012 6650", "nina.petrova@example.org"),
    ("Diego", "Alvarez", "Support", "Support Engineer", "+52 555 019 8823", "diego.alvarez@example.org"),
]
PEOPLE.sort(key=lambda p: (p[1], p[0]))


def person(first: str) -> tuple:
    return next(p for p in PEOPLE if p[0] == first)


class People(App):
    name = "People"
    rect = (140, 70, 880, 600)
    list_name = "contacts"
    ROW_H, ROWS, LIST_Y = 30, 15, 46

    def __init__(self) -> None:
        super().__init__()
        self.values = {"search": ""}
        self.selected: int | None = None  # index into PEOPLE
        self.offset = 0

    def title(self) -> str:
        return "People"

    def shown(self) -> list[int]:
        q = self.values.get("search", "").strip().casefold()
        return [i for i, p in enumerate(PEOPLE) if not q or all(w in " ".join(p[:4]).casefold() for w in q.split())]

    def widgets(self) -> list[W]:
        out = [W("search", "AXSearchField", (12, 10, 260, 26), placeholder="Search")]
        rows = self.shown()
        for pos, i in enumerate(rows):
            p = PEOPLE[i]
            vis = pos - self.offset
            off = "above" if vis < 0 else "below" if vis >= self.ROWS else ""
            out.append(W(f"row:{i}", "AXRow", (12, self.LIST_Y + vis * self.ROW_H, 260, self.ROW_H), title=f"{p[0]} {p[1]}", off=off,
                         style={"selected": i == self.selected, "even": pos % 2 == 0, "detail": p[2]}))
        out.append(W("count", "AXStaticText", (12, self.LIST_Y + self.ROWS * self.ROW_H + 8, 260, 20),
                     value=f"{len(rows)} contact{'s' if len(rows) != 1 else ''}", style={"color": (110, 110, 110), "size": 12}))
        if self.selected is not None:
            first, last, dept, job, phone, email = PEOPLE[self.selected]
            x = 310
            out += [
                W("d:name", "AXStaticText", (x, 24, 520, 36), value=f"{first} {last}", style={"size": 28, "bold": True}),
                W("d:job", "AXStaticText", (x, 66, 520, 22), value=f"{job}, {dept}", style={"color": (90, 90, 90), "size": 15}),
                W("d:phone-l", "AXStaticText", (x, 120, 90, 20), value="phone", style={"color": (120, 120, 120), "size": 12}),
                W("d:phone", "AXStaticText", (x + 100, 118, 400, 22), value=phone, style={"size": 15}),
                W("d:email-l", "AXStaticText", (x, 156, 90, 20), value="email", style={"color": (120, 120, 120), "size": 12}),
                W("d:email", "AXStaticText", (x + 100, 154, 400, 22), value=email, style={"size": 15}),
                W("d:dept-l", "AXStaticText", (x, 192, 90, 20), value="department", style={"color": (120, 120, 120), "size": 12}),
                W("d:dept", "AXStaticText", (x + 100, 190, 400, 22), value=dept, style={"size": 15}),
            ]
        else:
            out.append(W("d:none", "AXStaticText", (420, 240, 300, 24), value="No contact selected", style={"color": (150, 150, 150), "size": 16}))
        return out

    def press(self, key: str, desk: Desktop) -> None:
        if key.startswith("row:"):
            i = int(key[4:])
            self.selected = i
            rows = self.shown()
            if i in rows:  # pressed while out of view: it comes into view
                pos = rows.index(i)
                if pos < self.offset:
                    self.offset = pos
                elif pos >= self.offset + self.ROWS:
                    self.offset = pos - self.ROWS + 1

    def changed(self, key: str, desk: Desktop) -> None:
        self.offset = 0
        if self.selected is not None and self.selected not in self.shown():
            self.selected = None

    def submit(self, key: str, desk: Desktop) -> None:
        rows = self.shown()
        if rows:
            self.selected = rows[0]

    def key(self, key: str, mods: set[str], desk: Desktop) -> bool:
        rows = self.shown()
        if key in ("down", "up") and rows:
            pos = rows.index(self.selected) if self.selected in rows else -1
            pos = max(0, min(len(rows) - 1, pos + (1 if key == "down" else -1)))
            self.press(f"row:{rows[pos]}", desk)
            return True
        if mods == {"cmd"} and key == "f":
            desk.set_focus(self, "search", select_all=True)
            return True
        return False

    def scroll(self, rows: int, x: float, y: float) -> bool:
        most = max(0, len(self.shown()) - self.ROWS)
        new = max(0, min(most, self.offset + rows))
        if new == self.offset:
            return False
        self.offset = new
        return True

    def menus(self) -> dict[str, str]:
        return {"Edit > Find": "find"}

    def state(self) -> dict:
        return {"search": self.values.get("search", ""), "selected": f"{PEOPLE[self.selected][0]} {PEOPLE[self.selected][1]}" if self.selected is not None else None,
                "offset": self.offset, "focus": self.focus}


# ---------------------------------------------------------------- Sign Up form
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


class SignUp(App):
    name = "Forms"
    rect = (420, 190, 520, 400)
    PLANS = ["Free", "Pro", "Team"]

    def __init__(self, **values: str) -> None:
        super().__init__()
        self.values = {"name": "", "email": "", "plan": "Free", "terms": "", **values}
        self.status, self.ok = "", False
        self.submitted: list[dict] = []

    def title(self) -> str:
        return "Sign Up"

    def widgets(self) -> list[W]:
        lab = {"color": (60, 60, 60), "size": 13}
        out = [
            W("head", "AXStaticText", (24, 14, 400, 28), value="Create your account", style={"size": 20, "bold": True}),
            W("name-l", "AXStaticText", (24, 62, 80, 20), value="Name", style=lab),
            W("name", "AXTextField", (120, 56, 360, 28), title="Name"),
            W("email-l", "AXStaticText", (24, 102, 80, 20), value="Email", style=lab),
            W("email", "AXTextField", (120, 96, 360, 28), title="Email"),
            W("plan-l", "AXStaticText", (24, 142, 80, 20), value="Plan", style=lab),
            W("plan", "AXPopUpButton", (120, 136, 160, 28), title="Plan", value=self.values["plan"]),
            W("terms", "AXCheckBox", (120, 180, 300, 24), title="I agree to the terms"),
        ]
        if self.status:
            out.append(W("status", "AXStaticText", (24, 226, 470, 22), value=self.status,
                         style={"color": (20, 140, 60) if self.ok else (200, 30, 30), "size": 14}))
        out += [
            W("clear", "AXButton", (276, 318, 96, 30), title="Clear"),
            W("submit", "AXButton", (384, 318, 100, 30), title="Submit", style={"fill": (10, 120, 245), "color": (255, 255, 255)}),
        ]
        return out

    def options(self, key: str) -> list[str]:
        return self.PLANS if key == "plan" else []

    def press(self, key: str, desk: Desktop) -> None:
        if key == "submit":
            self.send()
        elif key == "clear":
            self.values.update(name="", email="", plan="Free", terms="")
            self.status, self.ok = "", False

    def submit(self, key: str, desk: Desktop) -> None:
        self.send()  # return in a field presses the default button

    def send(self) -> None:
        v = self.values
        if not v["name"].strip():
            self.status, self.ok = "Please enter your name.", False
        elif not EMAIL.match(v["email"].strip()):
            self.status, self.ok = "Enter a valid email address.", False
        elif not v["terms"]:
            self.status, self.ok = "Please agree to the terms to continue.", False
        else:
            self.submitted.append({"name": v["name"].strip(), "email": v["email"].strip(), "plan": v["plan"]})
            self.status, self.ok = f"Thanks, {v['name'].strip()}! You're signed up for {v['plan']}.", True

    def state(self) -> dict:
        return {"values": dict(self.values), "status": self.status, "submitted": list(self.submitted), "focus": self.focus}


# ---------------------------------------------------------------- Mail
MESSAGES = [
    ("Northwind Traders", "Your order has shipped", [
        "Hello Sam,", "Good news: your order has shipped and is on its way.", "Order number: KX-4471-B",
        "Desk lamp  £34.50", "Cable set  £12.25", "It should arrive on Tuesday.", "Northwind Traders"]),
    ("Ana Ruiz", "Friday lunch", ["Hi Sam,", "Are we still on for Friday at 12:30?", "The usual place is fine with me.", "Ana"]),
    ("Contoso Outdoors", "Order confirmed", [
        "Thanks for your order!", "Order number: CT-9902-A", "Trail tent  £149.00", "We'll email you when it ships."]),
    ("Brightbank", "Your statement is ready", ["Your December statement is ready to view in the app."]),
]


class Mail(App):
    name = "Mail"
    rect = (60, 44, 900, 560)

    def __init__(self, selected: int | None = None) -> None:
        super().__init__()
        self.selected = selected

    def title(self) -> str:
        return f"Inbox – {len(MESSAGES)} messages"

    def widgets(self) -> list[W]:
        out = []
        for i, (sender, subject, _) in enumerate(MESSAGES):
            out.append(W(f"msg:{i}", "AXRow", (10, 10 + 56 * i, 320, 52), title=f"{sender} — {subject}", label=sender,
                         style={"selected": i == self.selected, "even": True, "detail": subject[:22], "size": 14}))
        if self.selected is None:
            out.append(W("none", "AXStaticText", (470, 240, 300, 24), value="No message selected", style={"color": (150, 150, 150), "size": 16}))
            return out
        sender, subject, body = MESSAGES[self.selected]
        out += [W("from", "AXStaticText", (350, 14, 520, 22), value=f"From: {sender}", style={"size": 14, "bold": True}),
                W("subject", "AXStaticText", (350, 40, 520, 22), value=f"Subject: {subject}", style={"size": 14})]
        for j, line in enumerate(body):
            out.append(W(f"body:{j}", "AXStaticText", (350, 84 + 26 * j, 520, 22), value=line, style={"size": 14}))
        return out

    def press(self, key: str, desk: Desktop) -> None:
        if key.startswith("msg:"):
            self.selected = int(key[4:])

    def key(self, key: str, mods: set[str], desk: Desktop) -> bool:
        if key in ("down", "up"):
            i = -1 if self.selected is None else self.selected
            self.selected = max(0, min(len(MESSAGES) - 1, i + (1 if key == "down" else -1)))
            return True
        return False

    def state(self) -> dict:
        return {"selected": MESSAGES[self.selected][0] if self.selected is not None else None}


# ---------------------------------------------------------------- Returns form
ORDERS = {"KX-4471-B": "Northwind Traders", "CT-9902-A": "Contoso Outdoors"}


class Returns(App):
    name = "Returns"
    rect = (720, 330, 470, 330)
    REASONS = ["Choose…", "Damaged", "Wrong item", "No longer needed"]

    def __init__(self) -> None:
        super().__init__()
        self.values = {"order": "", "reason": self.REASONS[0]}
        self.status, self.ok = "", False
        self.submitted: list[dict] = []

    def title(self) -> str:
        return "Start a Return"

    def widgets(self) -> list[W]:
        lab = {"color": (60, 60, 60), "size": 13}
        out = [
            W("head", "AXStaticText", (24, 14, 400, 28), value="Return an item", style={"size": 20, "bold": True}),
            W("order-l", "AXStaticText", (24, 64, 110, 20), value="Order number", style=lab),
            W("order", "AXTextField", (140, 58, 290, 28), title="Order number", placeholder="e.g. AB-1234-C"),
            W("reason-l", "AXStaticText", (24, 104, 110, 20), value="Reason", style=lab),
            W("reason", "AXPopUpButton", (140, 98, 200, 28), title="Reason", value=self.values["reason"]),
        ]
        if self.status:
            out.append(W("status", "AXStaticText", (24, 150, 420, 22), value=self.status,
                         style={"color": (20, 140, 60) if self.ok else (200, 30, 30), "size": 14}))
        out.append(W("submit", "AXButton", (330, 250, 110, 30), title="Submit", style={"fill": (10, 120, 245), "color": (255, 255, 255)}))
        return out

    def options(self, key: str) -> list[str]:
        return self.REASONS if key == "reason" else []

    def press(self, key: str, desk: Desktop) -> None:
        if key == "submit":
            self.send()

    def submit(self, key: str, desk: Desktop) -> None:
        self.send()

    def send(self) -> None:
        order = self.values["order"].strip().upper()
        if order not in ORDERS:
            self.status, self.ok = "We can't find that order number.", False
        elif self.values["reason"] == self.REASONS[0]:
            self.status, self.ok = "Choose a reason for the return.", False
        else:
            n = 1042 + len(self.submitted)
            self.submitted.append({"order": order, "reason": self.values["reason"], "ref": f"R-{n}"})
            self.status, self.ok = f"Return R-{n} created for {order}.", True

    def state(self) -> dict:
        return {"values": dict(self.values), "status": self.status, "submitted": list(self.submitted), "focus": self.focus}


def desktop(front: str = "Calculator", **kw) -> Desktop:
    """The standard desk: every app open, `front` in front. kw: calc display, form values, mail selection."""
    apps = [Calculator(kw.get("display", "0")), People(), SignUp(**kw.get("form", {})), Mail(kw.get("mail")), Returns()]
    d = Desktop(apps)
    for name in kw.get("order", ()):  # back to front
        d.activate(name)
    d.activate(front)
    for name in kw.get("hidden", ()):
        d.hidden.add(name)
    return d
