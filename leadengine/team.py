"""Who gets the lead, and what a different plan would have done.

assign() picks one rep and says why each of the others was passed over. The account owner comes first,
then the same company, then the senior rep for a hot lead, then the territory. Someone away or full is
skipped, someone who starts before the lead is due beats someone who doesn't, and between equals the one
with the fewest leads for their share goes first.

simulate() replays past arrivals through that same assign(): each rep works one lead at a time, hot
first, only on shift. Changing hours, capacity or a holiday therefore shows its effect on response times
before anyone publishes it. Times are whole minutes since 1970, UTC. The page runs a port of this file
(web/rules.js); a test compares the two."""
from __future__ import annotations

import copy
import functools
import heapq
import json
import random
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .qualify import territory
from .sequences import HOLIDAYS, TZ

ROOT = Path(__file__).resolve().parent.parent
DAY = 1440
# The response clock runs 08:00 to 18:00 where the lead is, like speed.py; past arrivals only know their territory.
CLOCK = {"EMEA": "Europe/Berlin", "NA": "America/New_York", "APAC": "Australia/Sydney"}
ZONES = {}


def base_plan(icp: dict, path: Path = ROOT / "team.json") -> dict:
    extra = json.loads(path.read_text(encoding="utf-8"))
    reps = {}
    for k, v in icp["routing"]["reps"].items():
        reps[k] = {"name": v["name"], "territory": v["territory"], "capacity": v["capacity"], "senior": bool(v.get("senior")), **copy.deepcopy(extra["reps"][k])}
    return {"reps": reps, "rules": dict(extra["rules"]), "fallback": icp["routing"]["unassigned_territory_owner"]}


def check_plan(plan: dict, old: dict) -> None:
    """ValueError with the field that is wrong. People can't be added or removed here, only their hours and shares."""
    if not isinstance(plan, dict) or set(plan) != {"reps", "rules", "fallback"} or not isinstance(plan["reps"], dict) or set(plan["reps"]) != set(old["reps"]):
        raise ValueError("a plan lists the same reps as before, plus rules and fallback")
    if not isinstance(plan["fallback"], str) or plan["fallback"] not in plan["reps"] or not isinstance(plan["rules"], dict) or set(plan["rules"]) != set(old["rules"]) \
            or not all(isinstance(v, bool) for v in plan["rules"].values()):
        raise ValueError("unknown rule or fallback rep")
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)  # noqa: E731
    for k, r in plan["reps"].items():
        was = old["reps"][k]
        if not isinstance(r, dict) or set(r) != set(was) or r["name"] != was["name"]:
            raise ValueError(f"{k}: unexpected fields")
        if r["territory"] not in ("EMEA", "NA", "APAC", "ALL") or not isinstance(r["senior"], bool):
            raise ValueError(f"{k}: unknown territory")
        try:
            ZoneInfo(r["tz"])
        except Exception:
            raise ValueError(f"{k}: unknown time zone")
        h = r["hours"]
        if not (isinstance(h, list) and len(h) == 2 and all(num(x) and 0 <= x <= 24 and x * 4 == int(x * 4) for x in h) and h[0] < h[1]):
            raise ValueError(f"{k}: hours must be a start before an end, in quarter hours")
        if not isinstance(r["days"], list) or not all(isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6 for d in r["days"]) or len(set(r["days"])) != len(r["days"]):
            raise ValueError(f"{k}: days are 0 (Monday) to 6")
        if not isinstance(r["capacity"], int) or isinstance(r["capacity"], bool) or not 0 <= r["capacity"] <= 50:
            raise ValueError(f"{k}: capacity is 0 to 50 open leads")
        if not num(r["share"]) or not 0.25 <= r["share"] <= 4:
            raise ValueError(f"{k}: share is 0.25 to 4")
        if not isinstance(r["away"], list) or len(r["away"]) > 40:
            raise ValueError(f"{k}: too many absences")
        for a in r["away"]:
            try:
                ok = isinstance(a, list) and len(a) == 2 and date.fromisoformat(a[0]) <= date.fromisoformat(a[1])
            except (TypeError, ValueError):
                ok = False
            if not ok:
                raise ValueError(f"{k}: an absence is a first and a last day")


# ---------- calendar ----------
def minute(dt: datetime) -> int:
    return int(dt.replace(tzinfo=timezone.utc).timestamp() // 60) if dt.tzinfo is None else int(dt.timestamp() // 60)


def local_day(rep: dict, t: int) -> date:
    return datetime.fromtimestamp(t * 60, _zone(rep["tz"])).date()


def _zone(tz):
    if tz not in ZONES:
        ZONES[tz] = ZoneInfo(tz)
    return ZONES[tz]


def away(rep: dict, day: date) -> bool:
    iso = day.isoformat()
    return any(a <= iso <= b for a, b in rep["away"])


def back_on(rep: dict, day: date) -> date:
    while away(rep, day):
        day += timedelta(days=1)
    return day


@functools.lru_cache(maxsize=20000)
def _span(tz, start, end, day):
    at = lambda h: minute(datetime(day.year, day.month, day.day, tzinfo=_zone(tz)).replace(hour=int(h) % 24, minute=int(h * 60) % 60)  # noqa: E731
                          + timedelta(days=int(h) // 24))
    return at(start), at(end)


def shift(rep: dict, day: date):
    """(start, end) of the rep's shift on their local day, in UTC minutes, or None."""
    if day.weekday() not in rep["days"] or day.isoformat() in HOLIDAYS or away(rep, day):
        return None
    return _span(rep["tz"], rep["hours"][0], rep["hours"][1], day)


def next_on(rep: dict, t: int):
    """The first minute from t on at which the rep is working; None if that is more than 60 days away."""
    day = local_day(rep, t)
    for _ in range(60):
        s = shift(rep, day)
        if s and t < s[1]:
            return max(t, s[0])
        day += timedelta(days=1)
    return None


def desk(tz: str) -> dict:
    """The hours in which a response target counts, in the shape of a rep's shift."""
    return {"tz": tz, "days": [0, 1, 2, 3, 4], "hours": [8, 18], "away": []}


def due(t: int, minutes: int, tz: str) -> int:
    d, left = desk(tz), minutes
    day = local_day(d, t)
    while True:
        s = shift(d, day)
        if s and t < s[1]:
            t = max(t, s[0])
            if left <= s[1] - t:
                return t + left
            left -= s[1] - t
        day += timedelta(days=1)


def desk_minutes(a: int, b: int, tz: str) -> int:
    d, n = desk(tz), 0
    day, last = local_day(d, a), local_day(d, b)
    while day <= last:
        s = shift(d, day)
        if s:
            n += max(0, min(b, s[1]) - max(a, s[0]))
        day += timedelta(days=1)
    return n


# ---------- one lead ----------
def assign(lead: dict, plan: dict, load: dict, given: dict, t: int) -> dict:
    """lead: terr, hot, due, account (rep or None), company (rep who has the company already, or None), not_rep (rep to pass over)."""
    reps, look = plan["reps"], {}
    for k, r in reps.items():
        day = local_day(r, t)
        on = next_on(r, t)
        free = load.get(k, 0) < r["capacity"]
        state = "passed over" if k == lead.get("not_rep") else f"away until {back_on(r, day).isoformat()}" if away(r, day) \
            else f"full: {load.get(k, 0)} of {r['capacity']} open" if not free else "starts after this lead is due" if on is None or on > lead["due"] else "free"
        look[k] = {"rep": k, "ok": state in ("free", "starts after this lead is due"), "late": state != "free", "on": on, "why": state,
                   "sort": (0 if state == "free" else 1, 0 if state == "free" else (on or 10 ** 9), given.get(k, 0) / r["share"], load.get(k, 0), k)}

    def pick(rep, why):
        out = [{"rep": k, "ok": k == rep, "why": why if k == rep else v["why"] if v["why"] != "free" or reps[k]["territory"] in (lead["terr"], "ALL")
                else f"covers {reps[k]['territory']}"} for k, v in look.items()]
        return {"owner": rep, "reason": why, "considered": out}

    own = lead.get("account")
    if own in look and own != lead.get("not_rep"):
        if not look[own]["why"].startswith("away"):
            return pick(own, "existing account: goes to the account owner")
    same = lead.get("company")
    if same in look and look[same]["ok"]:
        return pick(same, "same company as an earlier lead: same owner")
    if lead["hot"] and plan["rules"]["hot_to_senior"]:
        for k, r in reps.items():
            if r["senior"] and look[k]["ok"] and not look[k]["late"]:
                return pick(k, "hot lead: senior rep")
    local = sorted((v for k, v in look.items() if reps[k]["territory"] == lead["terr"]), key=lambda v: v["sort"])
    able = [v for v in local if v["ok"]]
    cover = f", {reps[own]['name']} is away" if own in look and look[own]["why"].startswith("away") else ""
    if able and (not able[0]["late"] or not plan["rules"]["help_across"]):
        return pick(able[0]["rep"], f"{lead['terr']} territory, " + ("next in turn" if not able[0]["late"] else "first to start") + cover)
    if plan["rules"]["help_across"]:
        rest = sorted((v for v in look.values() if v["ok"] and not v["late"]), key=lambda v: v["sort"])
        if rest:
            return pick(rest[0]["rep"], f"nobody in {lead['terr'] or 'this territory'} is free before it is due" + cover)
        if able:
            return pick(able[0]["rep"], f"{lead['terr']} territory, first to start" + cover)
    if not local:
        f = plan["fallback"]
        if look[f]["ok"]:
            return pick(f, f"no rep covers {lead['terr'] or 'this country'}: fallback owner" + cover)
        return pick(None, f"no rep covers {lead['terr'] or 'this country'} and the fallback owner is full: waiting in the queue")
    return pick(None, f"every {lead['terr']} rep is at capacity: waiting in the queue" if any(v["why"].startswith("full") for v in local)
                else f"nobody in {lead['terr']} can take it: waiting in the queue")


class TeamRouter:
    """The pipeline's router (qualify.Router) with the team plan behind it."""

    def __init__(self, plan, icp, t, targets, load=None, given=None, companies=None):
        self.plan, self.icp, self.t, self.targets = plan, icp, t, targets
        self.load = {k: (load or {}).get(k, 0) for k in plan["reps"]}
        self.given, self.accounts = dict(given or {}), dict(companies or {})

    def route(self, lead, result, account_owner, domain=""):
        if not result["qualified"] and not account_owner:
            return {"owner": None, "owner_name": "", "reason": "not qualified: nurture list, no owner"}
        if account_owner and account_owner not in self.plan["reps"]:
            return {"owner": account_owner, "owner_name": account_owner, "reason": "existing account owner"}
        out = assign({"terr": territory(lead["country"], self.icp), "hot": result["hot"], "due": due(self.t, self.targets[0 if result["hot"] else 1], TZ.get(lead["country"], "UTC")),
                      "account": account_owner, "company": self.accounts.get(domain) if domain else None}, self.plan, self.load, self.given, self.t)
        rep = out["owner"]
        if rep:
            self.load[rep] += 1
            self.given[rep] = self.given.get(rep, 0) + 1
            if domain:
                self.accounts.setdefault(domain, rep)
        return {"owner": rep, "owner_name": self.plan["reps"][rep]["name"] if rep else "", "reason": out["reason"], "considered": out["considered"]}


# ---------- the next hours ----------
def lane(rep: dict, items: list, t: int, work: int) -> list:
    """One rep's waiting items in the order the desk shows them, back to back while on shift: [[item, start, done], ...].
    start and done are None when the rep is not back within 60 days."""
    out = []
    for i in sorted(items, key=lambda i: (i["due"], i["id"])):
        on = None if t is None else next_on(rep, t)
        t = None if on is None else on + work
        out.append([i, on, t])
    return out


def in_time(rows: list) -> int:
    return sum(1 for i, _, done in rows if done is not None and done <= i["due"])


def rescue(items: list, plan: dict, load: dict, t: int, work: int, top: int = 8) -> dict:
    """Which waiting items will miss their target, and the fewest moves to another rep that change it.

    items: id, owner, due (minute), terr, lead (counts as an open lead), fixed (stays with its owner). Each step takes the one move
    that gets the most items answered in time overall, so a move that only shifts the delay to someone else is never offered."""
    reps, load, moves = plan["reps"], dict(load), []
    mine = {k: [i for i in items if i["owner"] == k] for k in reps}
    lanes = {k: lane(reps[k], mine[k], t, work) for k in reps}
    before = {i["id"]: done for rows in lanes.values() for i, _, done in rows}
    now = sum(in_time(rows) for rows in lanes.values())
    open_to = [k for k in reps if not away(reps[k], local_day(reps[k], t))]
    while len(moves) < top:
        best, ends = None, {i["id"]: done for rows in lanes.values() for i, _, done in rows}
        for a in reps:
            for i in mine[a]:
                if i["fixed"] or i["due"] <= t or any(m["id"] == i["id"] for m in moves):
                    continue
                left = in_time(lane(reps[a], [x for x in mine[a] if x is not i], t, work)) - in_time(lanes[a])
                for b in open_to:
                    if b == a or load.get(b, 0) >= reps[b]["capacity"] or not (plan["rules"]["help_across"] or reps[b]["territory"] in (i["terr"], "ALL")):
                        continue
                    rows = lane(reps[b], mine[b] + [i], t, work)
                    gain = left + in_time(rows) - in_time(lanes[b])
                    done = next(d for x, _, d in rows if x is i)
                    if gain > 0 and done is not None:
                        key = (-gain, int(ends[i["id"]] is not None and ends[i["id"]] <= i["due"]), done, i["id"], b)   # a late one before one that makes room
                        if best is None or key < best[0]:
                            best = (key, i, a, b)
        if best is None:
            break
        _, i, a, b = best
        mine[a], mine[b] = [x for x in mine[a] if x is not i], mine[b] + [i]
        if i["lead"]:
            load[a], load[b] = load.get(a, 0) - 1, load.get(b, 0) + 1
        lanes[a], lanes[b] = lane(reps[a], mine[a], t, work), lane(reps[b], mine[b], t, work)
        moves.append({"id": i["id"], "from": a, "to": b})
    after = {i["id"]: done for rows in lanes.values() for i, _, done in rows}
    for m in moves:
        m.update(before=before[m["id"]], after=after[m["id"]])
    return {"total": len(before), "now": now, "after": sum(in_time(rows) for rows in lanes.values()), "moves": moves}


# ---------- a month again ----------
def simulate(plan: dict, arrivals: list, targets=(15, 240)) -> dict:
    """arrivals: [minute, territory, hot, minutes of work, account owner or None], in order."""
    reps = plan["reps"]
    queue, busy, given = {k: [] for k in reps}, {k: False for k in reps}, {k: 0 for k in reps}
    load, waiting, done, events, n = {k: 0 for k in reps}, [], [], [], 0
    end = arrivals[-1][0] + 30 * DAY if arrivals else 0

    def push(t, kind, what):
        nonlocal n
        n += 1
        heapq.heappush(events, (t, n, kind, what))

    def place(i, t):
        at, terr, hot, work, account = arrivals[i]
        d = due(at, targets[0 if hot else 1], CLOCK.get(terr, "UTC"))
        rep = assign({"terr": terr, "hot": hot, "due": max(d, t), "account": account}, plan, load, given, t)["owner"]
        if rep is None:
            return False
        load[rep] += 1
        given[rep] += 1
        queue[rep].append((0 if hot else 1, d, i))
        wake(rep, t)
        return True

    def wake(rep, t):
        if busy[rep] or not queue[rep]:
            return
        on = next_on(reps[rep], t)
        if on is not None:
            busy[rep] = True
            push(on, "start", rep)

    for i, a in enumerate(arrivals):
        push(a[0], "lead", i)
    while events:
        t, _, kind, what = heapq.heappop(events)
        if t > end:
            break
        if kind == "lead":
            if not place(what, t):
                waiting.append(what)
        elif kind == "start":                       # on shift now: the most urgent of what has arrived by now
            queue[what].sort()
            item = queue[what].pop(0)
            push(t + arrivals[item[2]][3], "done", (what, item[2]))
        else:
            rep, i = what
            busy[rep] = False
            load[rep] -= 1
            done.append((i, rep, desk_minutes(arrivals[i][0], t, CLOCK.get(arrivals[i][1], "UTC"))))
            waiting[:] = [w for w in waiting if not place(w, t)]
            wake(rep, t)
    hot = sorted(m for i, _, m in done if arrivals[i][2])
    rest = sorted(m for i, _, m in done if not arrivals[i][2])
    inside = sum(1 for i, _, m in done if m <= targets[0 if arrivals[i][2] else 1])
    q = lambda xs, p: xs[min(len(xs) - 1, int(len(xs) * p))] if xs else None  # noqa: E731
    return {"leads": len(arrivals), "answered": len(done), "inside": inside, "hot_inside": sum(1 for m in hot if m <= targets[0]), "hot": len(hot),
            "hot_median": q(hot, 0.5), "hot_p90": q(hot, 0.9), "rest_median": q(rest, 0.5), "rest_p90": q(rest, 0.9),
            "by_rep": {k: {"leads": given[k], "inside": sum(1 for i, r, m in done if r == k and m <= targets[0 if arrivals[i][2] else 1])} for k in reps}}


@functools.lru_cache(maxsize=2)
def past_arrivals(seed: int = 11) -> list:
    """Four weeks of synthetic arrivals, 19 October to 13 November 2026. Europe writes in its working day, America
    in its own, and a few forms come in at night."""
    rnd = random.Random(seed)
    out, start = [], minute(datetime(2026, 10, 19))
    for d in range(26):
        weekend = (d % 7) >= 5
        for terr, per_day, lo, hi in (("EMEA", 8, 7, 17), ("NA", 7, 13, 23), ("APAC", 0.5, 0, 8)):
            n = int(per_day * (0.2 if weekend else 1) * (0.7 + 0.6 * rnd.random()) + rnd.random())
            for _ in range(n):
                h = lo + (hi - lo) * (rnd.random() + rnd.random()) / 2 if rnd.random() < 0.88 else 24 * rnd.random()
                account = None
                if rnd.random() < 0.12:
                    account = {"EMEA": ["amira", "luka"], "NA": ["jordan", "priya"], "APAC": ["mateo"]}[terr][int(rnd.random() * (1 if terr == "APAC" else 2))]
                out.append([start + d * DAY + int(h * 60), terr, rnd.random() < 0.38, 3 + int(rnd.random() * 19), account])
    return sorted(out, key=lambda a: a[:2] + [a[3]])


def options(plan: dict, arrivals: list, targets=(15, 240), top: int = 4) -> list:
    """Single changes worth making: every rule flipped, every shift moved by up to two hours, two more open leads per rep,
    each replayed on the same month and ranked by leads answered in time. Only real gains are returned."""
    base = simulate(plan, arrivals, targets)
    tries = [{"kind": "rule", "rule": k, "to": not v} for k, v in sorted(plan["rules"].items())]
    for k in sorted(plan["reps"]):
        a, b = plan["reps"][k]["hours"]
        tries += [{"kind": "hours", "rep": k, "to": [a + d, b + d]} for d in (-2, -1, 1, 2) if a + d >= 0 and b + d <= 24]
        tries.append({"kind": "capacity", "rep": k, "to": plan["reps"][k]["capacity"] + 2})
    out = []
    for c in tries:
        r = simulate(change(plan, c), arrivals, targets)
        gain = r["inside"] - base["inside"]
        if gain >= 3:
            out.append({**c, "inside": r["inside"], "gain": gain, "hot_inside": r["hot_inside"]})
    out.sort(key=lambda o: -o["gain"])
    seen, best = set(), []
    for o in out:                                  # the best shift per rep, not four versions of the same idea
        key = (o["kind"], o.get("rep") or o.get("rule"))
        if key not in seen:
            seen.add(key)
            best.append(o)
    return best[:top]


def change(plan: dict, c: dict) -> dict:
    new = copy.deepcopy(plan)
    if c["kind"] == "rule":
        new["rules"][c["rule"]] = c["to"]
    else:
        new["reps"][c["rep"]][c["kind"]] = c["to"]
    return new
