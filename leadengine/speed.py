"""Speed to lead, decided in code.

Every qualified lead gets a response target from its tier: hot leads 15 minutes, others 4 hours
(both settings). The clock runs in business hours only (08:00 to 18:00 UTC, Monday to Friday, no
holidays), so a form filled on Saturday night is due on Monday morning, not breached by then. The
response is the owner's approval of the first email. A lead past its target is escalated once, with
a suggested rep: someone in the lead's territory with capacity left, fewest open leads first."""
from __future__ import annotations

from datetime import datetime, timedelta

from .qualify import territory
from .sequences import HOLIDAYS

OPEN, CLOSE = 8, 18


def _open(t: datetime) -> bool:
    return t.weekday() < 5 and t.strftime("%Y-%m-%d") not in HOLIDAYS and OPEN <= t.hour < CLOSE


def _next_open(t: datetime) -> datetime:
    t = t.replace(second=0, microsecond=0)
    while not _open(t):
        if t.weekday() < 5 and t.strftime("%Y-%m-%d") not in HOLIDAYS and t.hour < OPEN:
            t = t.replace(hour=OPEN, minute=0)
        else:
            t = (t + timedelta(days=1)).replace(hour=OPEN, minute=0)
    return t


def due(received: datetime, minutes: int) -> datetime:
    t, left = _next_open(received), minutes
    while left > 0:
        end = t.replace(hour=CLOSE, minute=0)
        step = min(left, int((end - t).total_seconds() // 60))
        t += timedelta(minutes=step)
        left -= step
        if left:
            t = _next_open(t)
    return t


def business_minutes(a: datetime, b: datetime) -> int:
    """Business minutes from a to b (0 if b is earlier)."""
    n, t = 0, _next_open(a)
    while t < b:
        end = min(b, t.replace(hour=CLOSE, minute=0))
        n += max(0, int((end - t).total_seconds() // 60))
        t = _next_open(t.replace(hour=CLOSE, minute=0))
    return n


def target(score: dict, hot_minutes: int, minutes: int):
    if not score.get("qualified"):
        return None
    return hot_minutes if score.get("hot") else minutes


def suggest(lead: dict, owner: str, reps: dict, routing: dict, open_load: dict) -> dict | None:
    terr = territory(lead["country"], {"routing": routing})
    cands = [r for r, v in reps.items() if r != owner and v["territory"] in (terr, "ALL") and open_load.get(r, 0) < v["capacity"]]
    if not cands:
        return None
    best = sorted(cands, key=lambda r: (open_load.get(r, 0), reps[r]["territory"] == "ALL", r))[0]
    return {"rep": best, "name": reps[best]["name"],
            "why": f"{reps[best]['territory'] if reps[best]['territory'] != 'ALL' else 'covers every'} territory, "
                   f"{open_load.get(best, 0)} open of {reps[best]['capacity']}"}
