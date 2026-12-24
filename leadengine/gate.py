"""The last check before an email leaves, run at send time and not when the sequence was planned.

Between approval and the send, days pass: the person unsubscribes, a colleague answers, the deal closes,
the worker is down overnight. Every rule here is looked up again in the same transaction that claims the
email. A failed rule either stops the sequence (`block`) or moves the email to a later time (`hold`).

The consent rule is a setting, not legal advice: the countries where an imported address needs a recorded
opt-in are chosen by the team."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import normalize as N
from .sequences import HOLIDAYS, at_local, business_days, zone

FMT = "%Y-%m-%dT%H:%MZ"
JUST_WROTE = 60          # minutes in which a first answer may go out at any hour
BASIS = {"webform": "asked us", "chat": "asked us", "webinar": "signed up", "referral": "referred by a colleague"}


def consent(lead: dict, recorded: dict | None) -> str:
    """Why we may write to this person, or an empty string."""
    if recorded:
        return f"{recorded['how']} ({recorded['at'][:10]})"
    return next((BASIS[s] for s in ("webform", "chat", "webinar", "referral") if s in lead["sources"] and s in BASIS), "")


def next_window(now: datetime, country: str) -> str:
    """The next 09:30 on a business day where the lead is."""
    local = now.astimezone(zone(country))
    day = local.date() if (local.hour, local.minute) < (9, 30) else local.date() + timedelta(days=1)
    return at_local(business_days(day, 0), country)["send_at"]


def in_hours(now: datetime, country: str) -> bool:
    local = now.astimezone(zone(country))
    return local.weekday() < 5 and local.date().isoformat() not in HOLIDAYS and 8 <= local.hour < 18


def decide(lead: dict, step: dict, ctx: dict) -> dict:
    """ctx: now (aware datetime), suppressed (record or None), consent (record or None), opt_in (countries), customer (bool),
    colleague (name of someone at the company with an unsettled reply, or ''), company_week (emails to the company in 7 days),
    company_max, sent_today, cap, wrote_minutes_ago, approved (the approved text is still this text)."""
    now, country = ctx["now"], lead["country"]
    tomorrow = next_window(now.astimezone(timezone.utc) + timedelta(hours=14), country)
    basis = consent(lead, ctx["consent"])
    sup = ctx["suppressed"]
    fresh = step["n"] == 1 and ctx.get("wrote_minutes_ago") is not None and ctx["wrote_minutes_ago"] <= JUST_WROTE
    rows = [
        ("suppressed", "block", not sup, f"{sup['value']}: {sup['reason']}" if sup else "Not on the do-not-contact list"),
        ("customer", "block", not ctx["customer"], "Already a customer" if ctx["customer"] else "Not a customer"),
        ("approved", "block", ctx.get("approved", True), "The text is the one that was approved" if ctx.get("approved", True) else "The text changed after approval"),
        ("consent", "block", bool(basis) or country not in ctx["opt_in"],
         f"May be contacted: {basis}" if basis else f"Imported, no opt-in on record ({country})" if country in ctx["opt_in"] else f"Imported; {country} needs no recorded opt-in"),
        ("colleague", "hold", not ctx["colleague"], f"{ctx['colleague']} at the same company replied and is not settled yet" if ctx["colleague"] else "Nobody else there is waiting for us"),
        ("company", "hold", ctx["company_week"] < ctx["company_max"], f"{ctx['company_week']} of {ctx['company_max']} emails to the company in 7 days"),
        ("cap", "hold", ctx["sent_today"] < ctx["cap"], f"{ctx['sent_today']} of {ctx['cap']} emails from this mailbox today"),
        ("hours", "hold", fresh or in_hours(now, country), "They wrote within the hour" if fresh else now.astimezone(zone(country)).strftime("%H:%M where they are")),
    ]
    checks = [{"rule": r, "ok": bool(ok), "why": why, "does": does} for r, does, ok, why in rows]
    bad = [c for c in checks if not c["ok"]]
    block = next((c for c in bad if c["does"] == "block"), None)
    if block:
        return {"verdict": "block", "rule": block["rule"], "why": block["why"], "until": None, "checks": checks}
    if bad:
        until = next_window(now, country) if bad == [c for c in bad if c["rule"] == "hours"] else tomorrow
        return {"verdict": "hold", "rule": bad[0]["rule"], "why": bad[0]["why"], "until": until, "checks": checks}
    return {"verdict": "send", "rule": None, "why": "", "until": None, "checks": checks}


def domain_of(email: str) -> str:
    return "" if N.is_freemail(email) else N.domain(email)
