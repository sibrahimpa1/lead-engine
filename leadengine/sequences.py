"""Follow-up sequences after the first email: drafted for approval, scheduled by code, stopped by events.

A rep approves the whole sequence, not one email at a time: the approved first touch, a follow-up
on business day 3 and a short last note on business day 7. Each step is checked with the same rules
as the first draft. Sends go out at 09:30 in the lead's own timezone on business days, never more
than a rep's daily cap (the overflow moves to the next business day), and every send has an outbox
key, so a retry never sends twice. A reply, a booked meeting, an unsubscribe or a bounce cancels
every step still waiting.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .drafts import check

# One zone per country, the one with most business there; daylight saving comes with it.
TZ = {"DE": "Europe/Berlin", "NL": "Europe/Amsterdam", "SE": "Europe/Stockholm", "FR": "Europe/Paris", "ES": "Europe/Madrid",
      "IT": "Europe/Rome", "CZ": "Europe/Prague", "GB": "Europe/London", "IE": "Europe/Dublin", "US": "America/New_York",
      "CA": "America/Toronto", "AU": "Australia/Sydney"}
STEP_DAYS = [0, 3, 7]
DAILY_CAP = 3          # per rep per day in the demo; 30 to 50 is usual for a warmed mailbox
STOP = {"replied": "replied", "meeting_booked": "booked a meeting", "unsubscribed": "unsubscribed", "bounced": "bounced"}
HOLIDAYS = {f"{y}-{d}" for y in range(2026, 2041) for d in ("01-01", "12-24", "12-25", "12-26", "12-31")}


def business_days(start: date, n: int) -> date:
    d = start
    while d.weekday() >= 5 or d.isoformat() in HOLIDAYS:
        d += timedelta(days=1)
    added = 0
    while added < n:
        d += timedelta(days=1)
        if d.weekday() < 5 and d.isoformat() not in HOLIDAYS:
            added += 1
    return d


def zone(country: str) -> ZoneInfo:
    return ZoneInfo(TZ.get(country, "UTC"))


def at_local(day: date, country: str, hour: int = 9, minute: int = 30) -> dict:
    """send_at in UTC and the same moment as the lead sees it."""
    local = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone(country))
    off = local.utcoffset().total_seconds() / 3600
    return {"send_at": local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
            "local": f"{day.isoformat()} {hour:02d}:{minute:02d} UTC{off:+g}"}


def follow_ups(lead: dict, first: dict, rep_name: str) -> list:
    """The two follow-ups, written from the lead record only, so code can check every fact."""
    name, company = lead["first_name"] or "there", lead["company"] or "your team"
    return [
        first,
        {"subject": f"Re: {first['subject']}",
         "body": f"Hi {name},\n\nFollowing up on my note about {company}. If it helps, I can share how similar teams set this up "
                 f"before we talk, so the call is short and specific.\n\nWould next week suit you?\n\nBest,\n{rep_name}"},
        {"subject": f"Re: {first['subject']}",
         "body": f"Hi {name},\n\nI'll leave it here so I don't crowd your inbox. If {company} picks this up later, reply to this email "
                 f"and it comes straight to me.\n\nBest,\n{rep_name}"},
    ]


def plan(results: list, start: date, cap: int = DAILY_CAP, booked: dict | None = None) -> list:
    """Every approved-ready lead gets a sequence; code assigns each step a send time.
    `booked` counts sends already planned per (owner, day), so single leads respect the cap too."""
    per_day: dict = dict(booked or {})
    seqs = []
    for r in sorted(results, key=lambda r: -r["score"]["score"]):
        if r["status"] != "pending_approval" or not r["draft"]:
            continue
        lead, owner = r["lead"], r["route"]["owner"]
        steps = follow_ups(lead, r["draft"], r["route"]["owner_name"])
        out = []
        for i, (draft, days) in enumerate(zip(steps, STEP_DAYS)):
            day = business_days(start, days)
            while per_day.get((owner, day), 0) >= cap:
                day = business_days(day, 1)
            per_day[(owner, day)] = per_day.get((owner, day), 0) + 1
            out.append({"n": i + 1, "subject": draft["subject"], "body": draft["body"], "problems": check(draft, lead),
                        **at_local(day, lead["country"]),
                        "state": "scheduled", "key": f"{lead['email']}:step{i + 1}"})
        seqs.append({"lead": r["id"], "email": lead["email"], "name": f"{lead['first_name']} {lead['last_name']}", "company": lead["company"],
                     "owner": owner, "score": r["score"]["score"], "state": "awaiting approval", "steps": out})
    return seqs


def reschedule(seq: dict, first: date, country: str, cap: int, booked_days: dict) -> dict:
    """Move the waiting emails so the next one leaves on `first` or later; the business days between them stay."""
    waiting = [s for s in seq["steps"] if s["state"] == "scheduled"]
    per_day = dict(booked_days)
    for s in waiting:
        day = business_days(first, STEP_DAYS[s["n"] - 1] - STEP_DAYS[waiting[0]["n"] - 1])
        while per_day.get((seq["owner"], day), 0) >= cap:
            day = business_days(day, 1)
        per_day[(seq["owner"], day)] = per_day.get((seq["owner"], day), 0) + 1
        s.update(at_local(day, country))
        s.pop("held", None)
    return seq


def keep_gaps(seq: dict, country: str) -> None:
    """After one email was held, push the later ones back so none overtakes it or follows too soon."""
    prev = None
    for s in seq["steps"]:
        if s["state"] not in ("scheduled", "sent", "queued"):
            continue
        day = date.fromisoformat(s["local"][:10])
        if prev and s["state"] == "scheduled":
            least = business_days(prev[1], STEP_DAYS[s["n"] - 1] - STEP_DAYS[prev[0] - 1])
            if day < least:
                s.update(at_local(least, country))
                day = least
        prev = (s["n"], day)


def booked(seqs: list) -> dict:
    out: dict = {}
    for q in seqs:
        for st in q["steps"]:
            if st["state"] in ("scheduled", "queued", "sent"):
                k = (q["owner"], date.fromisoformat(st["local"][:10]))
                out[k] = out.get(k, 0) + 1
    return out


def stop(seq: dict, event: str, at: str) -> dict:
    """An event from the mailbox or the calendar cancels every step still waiting."""
    if event not in STOP:
        raise ValueError(event)
    for s in seq["steps"]:
        if s["state"] in ("scheduled", "queued"):
            s["state"] = "cancelled"
    seq["state"] = f"stopped: {STOP[event]}"
    seq["stopped_at"] = at
    return seq
