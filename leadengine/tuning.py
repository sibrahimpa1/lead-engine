"""ICP tuning: are the scoring weights right? Decided by code from last quarter's outcomes.

For each scoring factor (industry, company size, seniority, intent) the share of leads that booked a
meeting is compared with the points the ICP gives. A change is proposed only when the value has
enough leads, its meeting rate differs from the rest of that factor by a clear margin (a two-proportion
z-test), and the points it deserves on the factor's own scale differ from today's by a real amount.
Every proposal carries its evidence. Nothing changes until RevOps approves it; a what-if shows first
what the new weights would do to the leads in the queue today.

The history is synthetic and seeded: 900 leads from April to September, with outcomes drawn from a
hidden "true" weighting that differs from icp.json in three planted places, so the evals can measure,
over many seeded histories, how often the planted ones are found and how often something else is
proposed.
"""
from __future__ import annotations

import copy
import math
import random

SIZES = [(1, 19, "1-19"), (20, 49, "20-49"), (50, 199, "50-199"), (200, 999, "200-999"), (1000, 4999, "1000-4999"), (5000, 1000000, "5000+")]
SENIORITY = ["chief", "vp", "head", "director", "manager"]
INTENT = ["demo", "pricing", "webinar", "blog"]
FACTORS = {"industry": "Industry", "size": "Company size", "seniority": "Seniority", "intent": "Intent"}
MIN_N, MIN_Z, MIN_SHIFT = 30, 3.0, 4

# What actually drives meetings in the synthetic history. Differences from icp.json are planted:
# healthcare books far more than its 6 points; 1000-4999 employees books like
# the best band; webinar sign-ups book about as rarely as blog readers.
TRUE = {
    "industry": {"saas": 20, "fintech": 20, "logistics": 18, "manufacturing": 10, "insurance": 8, "healthcare": 19, "retail": 4, "media": 0, "agency": 2},
    "size": {"1-19": 0, "20-49": 6, "50-199": 14, "200-999": 20, "1000-4999": 21, "5000+": 5},
    "seniority": {"chief": 20, "vp": 18, "head": 16, "director": 14, "manager": 8},
    "intent": {"demo": 14, "pricing": 10, "webinar": 0, "blog": 0},
}


def history(seed: int = 4, n: int = 900) -> list:
    rnd = random.Random(seed)
    inds = list(TRUE["industry"])
    out = []
    for i in range(n):
        lead = {"id": f"H-{i + 1:04d}", "industry": rnd.choice(inds), "size": rnd.choice(SIZES)[2],
                "seniority": rnd.choice(SENIORITY), "intent": rnd.choices(INTENT, [3, 3, 3, 2])[0]}
        pts = sum(TRUE[f][lead[f]] for f in FACTORS)
        p = 1 / (1 + math.exp(-(pts - 50) / 7))
        lead["meeting"] = rnd.random() < p
        out.append(lead)
    return out


def current_points(icp: dict) -> dict:
    return {"industry": dict(icp["industries"]),
            "size": {label: next(p for a, b, p in icp["employees"] if a == lo) for lo, hi, label in SIZES},
            "seniority": {k: next(p for pat, p in icp["seniority"] if k in pat.split("|")) for k in SENIORITY},
            "intent": {k: icp["intent"].get(k, 0) for k in INTENT}}


def _z(m1, n1, m2, n2):
    if not n1 or not n2:
        return 0.0
    p = (m1 + m2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2)) or 1e-9
    return (m1 / n1 - m2 / n2) / se


def analyse(hist: list, icp: dict) -> dict:
    cur = current_points(icp)
    overall = sum(h["meeting"] for h in hist) / len(hist)
    factors, proposals = [], []
    for f, label in FACTORS.items():
        rows = []
        for v, pts in cur[f].items():
            grp = [h for h in hist if h[f] == v]
            rest = [h for h in hist if h[f] != v]
            m, mr = sum(h["meeting"] for h in grp), sum(h["meeting"] for h in rest)
            rows.append({"value": v, "points": pts, "n": len(grp), "meetings": m,
                         "rate": round(m / len(grp), 3) if grp else None, "z": round(_z(m, len(grp), mr, len(rest)), 2)})
        ok = [r for r in rows if r["n"] >= MIN_N]
        lo_r, hi_r = min(r["rate"] for r in ok), max(r["rate"] for r in ok)
        lo_p, hi_p = min(r["points"] for r in rows), max(r["points"] for r in rows)
        for r in rows:
            r["deserves"] = None
            if r["n"] < MIN_N or hi_r == lo_r:
                r["why"] = f"only {r['n']} leads: not judged" if r["n"] < MIN_N else "no spread"
                continue
            # the factor's own scale: its worst rate earns its lowest points, its best rate its highest
            r["deserves"] = round(lo_p + (hi_p - lo_p) * (r["rate"] - lo_r) / (hi_r - lo_r))
            shift = r["deserves"] - r["points"]
            if abs(shift) >= max(MIN_SHIFT, round(0.25 * (hi_p - lo_p))) and abs(r["z"]) >= MIN_Z:
                r["why"] = f"{round(r['rate'] * 100)}% booked a meeting against {round(overall * 100)}% overall"
                proposals.append({"id": f"{f}:{r['value']}", "factor": f, "factor_label": label, "value": r["value"],
                                  "from": r["points"], "to": r["deserves"], "n": r["n"], "rate": r["rate"], "z": r["z"],
                                  "why": r["why"]})
            else:
                r["why"] = "in line with its points" if abs(shift) < MIN_SHIFT else f"difference not clear enough (z {r['z']})"
        factors.append({"factor": f, "label": label, "rows": rows})
    return {"overall": round(overall, 3), "leads": len(hist), "period": "2026-04-01 to 2026-09-30", "factors": factors,
            "proposals": sorted(proposals, key=lambda p: -abs(p["to"] - p["from"])),
            "rules": {"min_leads": MIN_N, "min_z": MIN_Z, "min_shift": MIN_SHIFT}}


def apply(icp: dict, proposals: list) -> dict:
    new = copy.deepcopy(icp)
    for p in proposals:
        f, v, to = p["factor"], p["value"], p["to"]
        if f == "industry":
            new["industries"][v] = to
        elif f == "size":
            lo = next(a for a, b, label in SIZES if label == v)
            new["employees"] = [[a, b, to if a == lo else pts] for a, b, pts in new["employees"]]
        elif f == "seniority":
            new["seniority"] = [[pat, to if v in pat.split("|") else pts] for pat, pts in new["seniority"]]
        elif f == "intent":
            new["intent"][v] = to
    return new


def what_if(leads: list, icp_new: dict, score_fn) -> list:
    """Rescore stored leads with the proposed weights; return only the leads whose tier changes."""
    out = []
    for r in leads:
        if not r.get("lead") or r["score"].get("disqualified"):
            continue
        s = score_fn(r["lead"], r.get("enrichment") or {}, icp_new, r.get("existing_contact"))
        before, after = r["score"], s
        tier = lambda x: "hot" if x["hot"] else "qualified" if x["qualified"] else "nurture"  # noqa: E731
        if tier(before) != tier(after) or abs(before["score"] - after["score"]) >= 8:
            out.append({"id": r["id"], "name": f"{r['lead']['first_name']} {r['lead']['last_name']}", "company": r["lead"]["company"],
                        "from": before["score"], "to": after["score"], "tier_from": tier(before), "tier_to": tier(after),
                        "owner": (r.get("route") or {}).get("owner"),
                        "effect": ("now hot: goes to the senior rep and the 15-minute target" if tier(after) == "hot" and tier(before) != "hot"
                                   else "no longer hot: normal response target" if tier(before) == "hot" and tier(after) != "hot"
                                   else "drops to nurture: sequence would not be drafted" if tier(after) == "nurture" and tier(before) != "nurture"
                                   else "now qualified: gets an owner and a draft" if tier(before) == "nurture" and tier(after) != "nurture"
                                   else "score moves, tier stays")})
    return sorted(out, key=lambda x: -abs(x["to"] - x["from"]))
