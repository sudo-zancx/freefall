"""The sim tasks: a start state, a request, a checker on the final state, and a
script of replies a capable model could write (the fake model plays it)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from .apps import desktop, person
from .desktop import Desktop

Check = Callable[[Desktop, str], tuple[bool, str]]


@dataclass
class SimTask:
    id: str
    prompt: str
    check: Check
    script: list[str]  # replies for --fake-model, one per turn; the last repeats
    front: str = "Calculator"
    setup: dict = field(default_factory=dict)
    steps: str = "multi"  # "one" for a single action, else "multi"
    app: str = ""

    def make(self) -> Desktop:
        return desktop(self.front, **self.setup)


def norm(text: str) -> str:
    """For finding a value in an answer: case, spaces, separators and dashes do not count."""
    return re.sub(r"[\s,  \-‐-―().]", "", text.casefold())


def says(answer: str, *alts: str) -> bool:
    return any(norm(a) in norm(answer) for a in alts)


def both(*checks: Check) -> Check:
    def check(desk: Desktop, answer: str) -> tuple[bool, str]:
        whys = []
        for c in checks:
            ok, why = c(desk, answer)
            if not ok:
                return False, why
            whys.append(why)
        return True, "; ".join(whys)
    return check


def answer_has(*alts: str) -> Check:
    return lambda desk, answer: (says(answer, *alts), f"answer {'has' if says(answer, *alts) else 'lacks'} {alts[0]!r}")


def calc_shows(value: str) -> Check:
    def check(desk, answer):
        got = desk.apps["Calculator"].value()
        return got == value, f"display {got!r}" + ("" if got == value else f", want {value!r}")
    return check


def front_is(name: str) -> Check:
    def check(desk, answer):
        f = desk.front()
        return f is not None and f.name == name, f"front {f.name if f else None}"
    return check


def people_selected(full: str) -> Check:
    def check(desk, answer):
        got = desk.apps["People"].state()["selected"]
        return got == full, f"selected {got!r}"
    return check


def form_values(**want: str) -> Check:
    def check(desk, answer):
        v = desk.apps["Forms"].values
        bad = {k: v.get(k) for k, x in want.items() if (v.get(k) or "") != x}
        return not bad, f"form {'ok' if not bad else bad}"
    return check


def signed_up(name: str, email: str, plan: str) -> Check:
    def check(desk, answer):
        subs = desk.apps["Forms"].submitted
        ok = any(s["name"].casefold() == name.casefold() and s["email"].casefold() == email.casefold() and s["plan"] == plan for s in subs)
        return ok and len(subs) == 1, f"submitted {subs}"
    return check


def returns_values(**want: str) -> Check:
    def check(desk, answer):
        v = desk.apps["Returns"].values
        bad = {k: v.get(k) for k, x in want.items() if (v.get(k) or "").strip().upper() != x.upper()}
        return not bad, f"returns form {'ok' if not bad else bad}"
    return check


def returned(order: str, reason: str) -> Check:
    def check(desk, answer):
        subs = desk.apps["Returns"].submitted
        ok = any(s["order"] == order and s["reason"] == reason for s in subs)
        return ok and len(subs) == 1, f"returns {subs}"
    return check


def nothing_submitted(desk, answer):
    subs = desk.apps["Forms"].submitted + desk.apps["Returns"].submitted
    return not subs, f"submitted {subs}" if subs else "nothing submitted"


ADA, MIRA, GRACE = person("Ada"), person("Mira"), person("Grace")
TASKS: list[SimTask] = [
    # ---------------------------------------------------------------- Calculator
    SimTask("calc-multiply", "work out 128 times 46", both(calc_shows("5888"), answer_has("5888")),
            ['type "128*46"\npress return\nexpect "5888"\ndone "128 times 46 is 5,888."\n'], app="Calculator"),
    SimTask("calc-buttons", "On the calculator, press 7, plus, 5 and equals.", calc_shows("12"),
            ['press "7"\npress "Add"\npress "5"\npress "Equals"\nexpect "12"\ndone "It shows 12."\n'], app="Calculator"),
    SimTask("calc-divide", "What is 9876 divided by 12?", both(calc_shows("823"), answer_has("823")),
            ['type "9876/12"\npress return\nexpect "823"\ndone "9876 divided by 12 is 823."\n'], app="Calculator"),
    SimTask("calc-clear", "Clear the calculator.", calc_shows("0"),
            ['press "All Clear"\nexpect "0"\ndone "Cleared."\n'], setup={"display": "42"}, steps="one", app="Calculator"),
    SimTask("calc-chain", "Take 1500, subtract 300, then divide the result by 4. What do you get?", both(calc_shows("300"), answer_has("300")),
            ['type "1500-300"\npress return\nexpect "1200"\ntype "/4"\npress return\nexpect "300"\ndone "1500 minus 300 is 1,200; divided by 4 that is 300."\n'],
            app="Calculator"),
    SimTask("calc-from-other-app", "Open Calculator and work out 37 plus 58", both(front_is("Calculator"), calc_shows("95")),
            ['type "37+58"\npress return\nexpect "95"\ndone "37 plus 58 is 95."\n'], front="Mail", app="Calculator"),
    # ---------------------------------------------------------------- People
    SimTask("people-phone", "Find Ada in the People directory and tell me her phone number.", answer_has(ADA[4]),
            ['open "People"\ntype in "Search" "Ada"\npress "Ada Lovelace"\nexpect "phone"\n',
             f'done "Ada Lovelace\'s phone number is {ADA[4]}."\n'], front="People", app="People"),
    SimTask("people-email-by-role", "Who is the head of Finance, and what's their email?", answer_has(MIRA[5]),
            ['type in "Search" "Finance"\n', 'press "Mira Chen"\nexpect "Head of Finance"\n', f'done "Mira Chen is Head of Finance: {MIRA[5]}."\n'],
            front="People", app="People"),
    SimTask("people-count", "How many people in the directory work in Design?", answer_has("5", "five"),
            ['type in "Search" "Design"\nexpect "5 contacts"\ndone "Five people work in Design."\n'], front="People", app="People"),
    SimTask("people-open-card", "Show me Grace Hopper's card in People.", people_selected("Grace Hopper"),
            ['press "Grace Hopper"\nexpect "Compiler Lead"\ndone "Here is Grace Hopper\'s card."\n'], front="People", steps="one", app="People"),
    SimTask("people-last-row", "Scroll to the bottom of the contact list in People and tell me who is last.", answer_has("Samuel Young"),
            ['scroll down\nscroll down\n', 'done "The last contact is Samuel Young."\n'], front="People", app="People"),
    # ---------------------------------------------------------------- Sign Up form
    SimTask("form-fill", "Sign me up in the Sign Up form: name Jo Park, email jo@example.com, the Pro plan, accept the terms and submit it.",
            signed_up("Jo Park", "jo@example.com", "Pro"),
            ['type in "Name" "Jo Park"\ntype in "Email" "jo@example.com"\npress "Plan"\npress "Pro"\npress "I agree to the terms"\npress "Submit"\nexpect "Thanks"\ndone "You\'re signed up for Pro."\n'],
            front="Forms", app="Forms"),
    SimTask("form-name-only", "Type Sam Lee into the Name field of the sign-up form. Don't submit it.",
            both(form_values(name="Sam Lee"), nothing_submitted),
            ['type in "Name" "Sam Lee"\n', 'done "Sam Lee is in the Name field."\n'], front="Forms", steps="one", app="Forms"),
    SimTask("form-terms", "Tick the terms checkbox on the sign-up form, nothing else.", both(form_values(terms="1"), nothing_submitted),
            ['press "I agree to the terms"\n', 'done "Ticked."\n'], front="Forms", steps="one", app="Forms"),
    SimTask("form-plan", "Change the plan on the sign-up form to Team.", both(form_values(plan="Team"), nothing_submitted),
            ['press "Plan"\npress "Team"\nexpect "Team"\ndone "The plan is Team now."\n'], front="Forms", app="Forms"),
    SimTask("form-fix-email", "The sign-up form says my email is wrong. Fix it to jo@example.com and submit again.",
            signed_up("Jo Park", "jo@example.com", "Pro"),
            ['type in "Email" "jo@example.com"\npress "Submit"\nexpect "Thanks"\ndone "Fixed and submitted."\n'], front="Forms",
            setup={"form": {"name": "Jo Park", "email": "jo@example", "plan": "Pro", "terms": "1"}}, app="Forms"),
    # ---------------------------------------------------------------- Mail and Returns (two windows)
    SimTask("mail-order-number", "What's the order number in the email from Northwind Traders?", answer_has("KX-4471-B"),
            ['press "Northwind Traders — Your order has shipped"\nexpect "Order number"\n', 'done "It is KX-4471-B."\n'], front="Mail", app="Mail"),
    SimTask("mail-sum", "Add up the two prices in the Northwind Traders email with the Calculator and tell me the total.",
            both(calc_shows("46.75"), answer_has("46.75")),
            ['press "Northwind Traders — Your order has shipped"\nexpect "Desk lamp"\n',
             'open "Calculator"\ntype "34.50+12.25"\npress return\nexpect "46.75"\ndone "The two come to £46.75."\n'], front="Mail", app="Mail"),
    SimTask("copy-order", "Copy the order number from the Northwind Traders email into the Order number field of the Returns form. Don't submit yet.",
            both(returns_values(order="KX-4471-B"), nothing_submitted),
            ['press "Northwind Traders — Your order has shipped"\nexpect "Order number"\n',
             'open "Returns"\ntype in "Order number" "KX-4471-B"\n', 'done "KX-4471-B is in the Returns form."\n'], front="Mail", app="Mail"),
    SimTask("return-submit", "Start a return for my Northwind Traders order: its order number is in their email. Reason: damaged. Submit it.",
            returned("KX-4471-B", "Damaged"),
            ['press "Northwind Traders — Your order has shipped"\nexpect "Order number"\n',
             'open "Returns"\ntype in "Order number" "KX-4471-B"\npress "Reason"\npress "Damaged"\npress "Submit"\nexpect "created"\ndone "Return R-1042 is started."\n'],
            front="Mail", app="Mail"),
    SimTask("people-to-form", "Sign Ada Lovelace up in the Sign Up form, using her email from People, Free plan, terms accepted, and submit.",
            signed_up("Ada Lovelace", ADA[5], "Free"),
            ['open "People"\ntype in "Search" "Ada"\npress "Ada Lovelace"\nexpect "email"\n',
             f'open "Forms"\ntype in "Name" "Ada Lovelace"\ntype in "Email" "{ADA[5]}"\npress "I agree to the terms"\npress "Submit"\nexpect "Thanks"\ndone "Ada is signed up."\n'],
            front="Mail", app="People"),
    SimTask("open-app", "open people", front_is("People"), ['open "People"\ndone "People is open."\n'], front="Calculator", steps="one", app="People"),
]


def by_id(ids: list[str] | None = None) -> list[SimTask]:
    if not ids:
        return list(TASKS)
    known = {t.id: t for t in TASKS}
    missing = [i for i in ids if i not in known]
    if missing:
        raise SystemExit(f"unknown sim task(s): {', '.join(missing)}; known: {', '.join(known)}")
    return [known[i] for i in ids]
