"""What a reply asks for, decided by rules that point at the words they used.

The quoted email under a reply and the signature are cut off first, so a "reply STOP to unsubscribe" in
our own quoted footer is never read as a request. Then each kind has its phrases:

    opt_out       stop writing to me            the address is suppressed for good
    away          out of office until a date    the next email moves behind that date
    later         not now, ask again in March   the lead comes back to the desk on that day
    wrong_person  talk to someone else          the sequence stops, the named person is offered as a lead
    declined      no                            the sequence stops
    answer        a question or a yes           a person answers, against the clock

An opt-out always wins. Two other kinds in one reply, a date that can't be read, or no known phrase
gives sure=False: the sequence waits and a person decides. Any reply stops the automatic emails until
it is settled, so a mistake here costs time, never an unwanted email."""
from __future__ import annotations

import re
from datetime import date, timedelta

from .sequences import business_days

KINDS = ("opt_out", "away", "later", "wrong_person", "declined", "answer")

QUOTE = re.compile(r"^(?:>.*|On .{5,120} wrote:|Am .{5,120} schrieb.*:|-{2,} ?Original Message ?-{2,}.*|From: .*|Von: .*|_{8,})$", re.M | re.I)
SIGNATURE = re.compile(r"^(?:-- ?|Sent from my .*|Von meinem .* gesendet)$", re.M)

NOT = r"(?:not|n't|no)\s+(?:\w+\s+){0,2}"
RULES = {
    "opt_out": [r"unsubscribe", r"remove (?:me|us|this address|my (?:name|address|email))", r"take (?:me|us|this address|my (?:name|address|email)) off", r"stop (?:emailing|contacting|writing|sending|messaging)",
                r"(?:do not|don't|dont|never) (?:email|contact|write|mail|message)(?: to)? (?:me|us)", r"no (?:more|further) (?:e-?mails|messages)", r"^stop[.!]?$",
                r"abmelden", r"keine (?:weiteren )?(?:e-?)?mails", r"delete (?:all )?my (?:data|details|address)", r"opt(?:ing)? (?:me )?out", r"(?:don't|do not) want (?:to (?:receive|get|hear)|(?:any )?(?:more )?(?:e-?mails|messages))"],
    "away": [r"out of (?:the )?office", r"(?:am|i'm|im) (?:currently )?(?:away|on (?:annual |parental |sick )?leave|on (?:vacation|holiday)|travell?ing)", r"abwesend",
             r"limited access to (?:my )?e-?mail", r"automatic reply", r"on (?:annual|parental|maternity|paternity) leave", r"nicht im b(?:ü|ue)ro", r"back in (?:the )?office"],
    "later": [r"not (?:a good|the right) time", r"not (?:right )?now", r"(?:too|bit) (?:early|busy)", r"(?:circle|check|come|get|reach|write) (?:back|out|in)?\s?(?:again |to (?:me|us) )?(?:in|after|next|around) ",
              r"(?:next|in the new) (?:quarter|year)", r"budget (?:is )?(?:frozen|freeze|opens|reopens|resets)", r"revisit", r"after (?:the holidays|our|we)", r"try (?:me|us) again"],
    "wrong_person": [r"(?:not|n't) the right (?:person|contact)", r"wrong person", r"(?:no longer|not) (?:with|at|work(?:ing)? (?:for|at)) ", r"(?:has|have|i've) left (?:the )?(?:company|us)?", r"owns this",
                     r"(?:speak|talk|reach out|write|get in touch)\s?(?:to|with)? (?:my colleague|our)", r"(?:handled|looked after|run|owned) by", r"(?:please )?contact my colleague",
                     r"(?:in charge|responsible) (?:of|for) (?:this|that) (?:is|now)"],
    "declined": [r"not interested", r"no,? thank(?:s| you)", r"no interest", r"(?:went|going|gone) with (?:another|a different|someone)", r"not (?:a fit|for us|looking)",
                 r"we(?:'ll| will)? pass", r"opted for", r"already (?:have|use|chose|picked) (?:a|an|another)", r"kein interesse"],
    "answer": [r"\?", r"(?:call|ring|phone) me", r"(?:sounds|looks) (?:good|great|interesting)", r"(?:happy|keen|glad|love) to (?:talk|chat|see|meet|learn)", r"(?:let's|lets|can we|could we) (?:talk|meet|do|set)",
               r"(?:monday|tuesday|wednesday|thursday|friday)[^.\n]{0,30}(?:works|suits|is (?:good|fine))", r"(?:works|suits) (?:for )?(?:me|us)", r"(?:send|share) (?:me|us|over|the|your)", r"book(?:ed)? (?:a|the) (?:call|demo|meeting|slot)",
               r"(?:^|[.\n] ?)yes\b", r"interested(?! in (?:your )?thesis)"],
}
COMPILED = {k: [re.compile(p, re.I | re.M) for p in ps] for k, ps in RULES.items()}
KEEP = re.compile(r"(?:don't|do not|not|never|no need to)\s+(?:\w+\s+)?$", re.I)   # "please don't remove me"

MONTHS = {m: i + 1 for i, ms in enumerate(("january jan januar", "february feb februar", "march mar märz maerz", "april apr", "may mai", "june jun juni",
                                           "july jul juli", "august aug", "september sep sept", "october oct oktober okt", "november nov",
                                           "december dec dezember dez")) for m in ms.split()}
DAYS = {d: i for i, d in enumerate(("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"))}
WORDS = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "six": 6, "couple": 2}
_M = "|".join(sorted(MONTHS, key=len, reverse=True))
UNTIL = re.compile(r"\b(?:until|till|through|thru|bis)\b[^.\n]{0,24}$", re.I)   # the last day away, not the first day back
DATES = [
    ("iso", re.compile(r"\b(?P<y>20\d\d)-(?P<m>\d\d)-(?P<d>\d\d)\b", re.I)),
    ("dm", re.compile(r"\b(?P<d>\d{1,2})(?:st|nd|rd|th|\.)?(?: of)? (?P<mon>" + _M + r")\b\.?(?:,? (?P<y>20\d\d))?", re.I)),
    ("md", re.compile(r"\b(?P<mon>" + _M + r")\.? (?P<d>\d{1,2})(?:st|nd|rd|th)?\b(?:,? (?P<y>20\d\d))?", re.I)),
    ("num", re.compile(r"\b(?P<a>\d{1,2})[./](?P<b>\d{1,2})[./]?(?:(?P<y>20\d\d))?(?!\d)", re.I)),
    ("in", re.compile(r"\bin (?:about |around )?(?P<n>\d{1,2}|a|one|two|three|four|six|(?:a )?couple(?: of)?) (?P<unit>day|week|month)s?", re.I)),
    ("month", re.compile(r"\b(?:in|after|from|early|mid|late|until|around)[- ]{1,2}(?:the end of )?(?P<mon>" + _M + r")\b(?:,? (?P<y>20\d\d))?", re.I)),
    ("quarter", re.compile(r"\b(?:next quarter|q(?P<q>[1-4])(?:,? (?P<y>20\d\d))?)\b", re.I)),
    ("year", re.compile(r"\b(?:next year|(?:in )?the new year|after the holidays)\b", re.I)),
    ("nextweek", re.compile(r"\bnext (?P<unit>week|month)\b", re.I)),
    ("weekday", re.compile(r"\b(?P<wd>" + "|".join(DAYS) + r")\b", re.I)),
]
PERSON = re.compile(r"(?:contact|colleague|to|with|by|now|is|write|reach|email|please)[, ]+(?P<name>[A-ZÀ-Ý][\w'-]+(?: (?:de |van |von )?[A-ZÀ-Ý][\w'-]+)?)")
ADDRESS = re.compile(r"[\w.+-]{1,64}@[\w-]+(?:\.[\w-]+)+")


def strip(text: str) -> str:
    """The person's own words: without the quoted email and the signature."""
    text = (text or "").replace("\r\n", "\n")[:20000]
    for rx in (QUOTE, SIGNATURE):
        m = rx.search(text)
        if m and text[:m.start()].strip():
            text = text[:m.start()]
        elif m and rx is QUOTE:   # answered below the quote
            text = "\n".join(line for line in text.split("\n") if not rx.match(line))
    return text.strip()


def _safe(y, m, d):
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _future(today, m, d, y=None):
    if y:
        return _safe(int(y), m, d)
    day = _safe(today.year, m, d)
    return day if day and day >= today else _safe(today.year + 1, m, d)


def find_date(text: str, today: date):
    """The first working day after the named absence or wait, with the words it came from; None when there is no clear one."""
    for kind, rx in DATES:
        m = rx.search(text)
        if not m:
            continue
        g = m.groupdict()
        if kind == "iso":
            day = _safe(int(g["y"]), int(g["m"]), int(g["d"]))
        elif kind in ("dm", "md"):
            day = _future(today, MONTHS[g["mon"].lower()], int(g["d"]), g["y"])
        elif kind == "num":
            a, b = int(g["a"]), int(g["b"])
            if a <= 12 and b <= 12 and a != b and "." not in m.group(0):
                return None                      # 03/04 is March or April: a person reads it
            day = _future(today, b, a, g["y"]) if b <= 12 else _future(today, a, b, g["y"])
        elif kind == "in":
            w = g["n"].lower().split()
            n = int(w[0]) if w[0].isdigit() else WORDS.get(w[-1] if w[-1] in WORDS else ("couple" if "couple" in w else w[0]), 1)
            day = today + timedelta(days=n * {"day": 1, "week": 7, "month": 30}[g["unit"].lower()])
        elif kind == "month":
            day = _future(today.replace(day=1), MONTHS[g["mon"].lower()], 1, g["y"])
        elif kind == "quarter":
            q = int(g["q"]) if g["q"] else (today.month - 1) // 3 + 2
            y = int(g["y"]) if g.get("y") else today.year + (0 if g["q"] and (q - 1) * 3 + 1 > today.month else 0)
            if q > 4:
                q, y = 1, y + 1
            day = date(y, (q - 1) * 3 + 1, 1)
            if day <= today:
                day = date(y + 1, (q - 1) * 3 + 1, 1)
        elif kind == "year":
            day = date(today.year + 1, 1, 4)
        elif kind == "nextweek":
            day = today + timedelta(days=7 - today.weekday()) if g["unit"].lower() == "week" else (today.replace(day=1) + timedelta(days=32)).replace(day=1)
        else:
            day = today + timedelta(days=(DAYS[g["wd"].lower()] - today.weekday()) % 7 or 7)
        if day is None or day > today + timedelta(days=400) or day < today:
            return None
        if kind != "month" and UNTIL.search(text[:m.start()]):
            day += timedelta(days=1)
        return business_days(day, 0), m.span()
    return None


def classify(raw: str, today: date) -> dict:
    text = strip(raw)
    hits = {}
    for kind, rules in COMPILED.items():
        for rx in rules:
            m = rx.search(text)
            if m and not (kind == "opt_out" and KEEP.search(text[:m.start()])):
                hits.setdefault(kind, []).append(m.span())
    if "declined" in hits:                       # "not interested" also contains "interested"
        hits["answer"] = [s for s in hits.get("answer", []) if not any(a <= s[0] < b for a, b in hits["declined"])]
    if "later" in hits or "away" in hits or "wrong_person" in hits:   # polite questions around it change nothing
        hits["answer"] = [s for s in hits.get("answer", []) if text[s[0]:s[1]].strip(" .\n").lower() not in ("?", "yes")]
        if "answer" in hits and re.search(r"(?:next|in|after) ", text, re.I) and "later" in hits:
            hits["answer"] = []
    hits = {k: v for k, v in hits.items() if v}
    out = {"text": text, "kind": "answer", "sure": False, "evidence": [], "until": None, "referral": None}
    if "opt_out" in hits:
        kind, sure = "opt_out", True
    elif "away" in hits and "wrong_person" not in hits:
        kind, sure = "away", True
    elif len(hits) == 1:
        kind, sure = next(iter(hits)), True
    elif "wrong_person" in hits and set(hits) <= {"wrong_person", "away", "answer"}:
        kind, sure = "wrong_person", True
    elif "declined" in hits and "later" in hits:  # "not interested right now, try us in March"
        kind, sure = "later", True
    elif hits:
        kind, sure = next(k for k in KINDS if k in hits), False
    else:
        return out
    out.update(kind=kind, sure=sure, evidence=sorted(hits[kind]))
    if kind in ("away", "later"):
        found = find_date(text, today)
        if found:
            out["until"] = found[0].isoformat()
            out["evidence"].append(found[1])
        else:
            out["sure"] = False                   # they said when, or not at all, and it can't be read
    if kind == "wrong_person":
        a = ADDRESS.search(text)
        p = next((m for m in PERSON.finditer(text) if not re.search(r"(?:longer|not) (?:with|at)$", text[:m.start("name")].rstrip(), re.I)), None)
        mail = a.group(0).rstrip(".").lower() if a else ""
        local = [w for w in re.split(r"[._-]", mail.split("@")[0]) if w.isalpha()]
        name = p.group("name") if p else " ".join(w.capitalize() for w in local) if len(local) == 2 else ""
        out["referral"] = {"email": mail, "name": name} if mail or name else None
        out["evidence"] += [m.span() for m in (a,) if m]
    out["evidence"] = _join(out["evidence"])
    return out


def _join(spans):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out
