"""Speed to lead, decided in code.

Every qualified lead gets a response target from its tier: hot leads 15 minutes, others 4 hours
(both settings). The clock runs in business hours where the lead is (08:00 to 18:00, Monday to Friday,
no holidays), so a form filled on Saturday night is due on Monday morning, and one from New York is
not late before New York is at work. The response is the owner's approval of the first email. A lead
past its target is escalated once, with a rep who could take it (team.assign)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .sequences import HOLIDAYS, zone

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


def _local(t: datetime, country: str) -> datetime:
    return t.replace(tzinfo=timezone.utc).astimezone(zone(country)).replace(tzinfo=None)


def _utc(t: datetime, country: str) -> datetime:
    return t.replace(tzinfo=zone(country)).astimezone(timezone.utc).replace(tzinfo=None)


def due(received: datetime, minutes: int, country: str = "") -> datetime:
    """`received` and the result are UTC; the clock runs in the country's business hours (UTC when unknown)."""
    t, left = _next_open(_local(received, country)), minutes
    while left > 0:
        end = t.replace(hour=CLOSE, minute=0)
        step = min(left, int((end - t).total_seconds() // 60))
        t += timedelta(minutes=step)
        left -= step
        if left:
            t = _next_open(t)
    return _utc(t, country)


def business_minutes(a: datetime, b: datetime, country: str = "") -> int:
    """Business minutes from a to b (0 if b is earlier)."""
    a, b = _local(a, country), _local(b, country)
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

