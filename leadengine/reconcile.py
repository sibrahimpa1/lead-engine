"""Reconciliation: what the CRM says against what the engine knows.

CRMs drift: contacts are created by hand, reps leave, scores go stale, the same person ends up
twice. This report compares the CRM's contacts and companies with the engine's last run and lists
each difference with the fix. Only safe fixes are offered as one click (filling an empty owner,
refreshing a stale score); merges and ownership changes go to the sales manager, because the engine
never overwrites an owner.
"""
from __future__ import annotations

from . import normalize as N


def _person(c: dict) -> str:
    return N.person(c.get("firstname", ""), c.get("lastname", "")) + "|" + (c.get("company_domain") or N.domain(c["email"]))


def run(crm_contacts: list, crm_companies: list, results: list, reps: dict) -> list:
    issues = []
    by_email = {r["lead"]["email"]: r for r in results}
    company_owner = {c["domain"]: c.get("owner") for c in crm_companies}
    seen: dict = {}
    for c in crm_contacts:
        key = _person(c)
        if key in seen and seen[key]["email"] != c["email"]:
            issues.append({"kind": "duplicate", "severity": "high", "target": c["email"], "other": seen[key]["email"],
                           "detail": f"{c.get('firstname')} {c.get('lastname')} exists twice: {seen[key]['email']} and {c['email']}",
                           "fix": "merge the two contacts in HubSpot (keeps the older record and its owner)", "safe": False})
        seen.setdefault(key, c)
        owner = c.get("owner") or ""
        if owner and owner not in reps:
            issues.append({"kind": "owner_left", "severity": "high", "target": c["email"],
                           "detail": f"owned by {owner}, who is no longer a rep", "fix": "reassign to the account owner or the territory's rep", "safe": False})
        engine = by_email.get(c["email"])
        by_design = engine is not None and not engine["route"].get("owner")   # nurture and queue have no owner on purpose
        if not owner and c.get("lifecycle") != "subscriber" and not by_design:
            dom = c.get("company_domain") or N.domain(c["email"])
            suggest = company_owner.get(dom) or (by_email.get(c["email"], {}).get("route") or {}).get("owner")
            issues.append({"kind": "no_owner", "severity": "medium", "target": c["email"], "detail": "no owner, so nobody follows up",
                           "fix": f"set owner to {suggest}" if suggest else "route it through the engine", "safe": bool(suggest), "value": suggest})
        dom = c.get("company_domain") or N.domain(c["email"])
        if owner and company_owner.get(dom) and company_owner[dom] != owner and owner in reps:
            issues.append({"kind": "account_conflict", "severity": "medium", "target": c["email"],
                           "detail": f"contact owned by {owner}, its company by {company_owner[dom]}", "fix": "agree one owner per account", "safe": False})
        r = by_email.get(c["email"])
        if r and c.get("lead_score") and str(r["score"]["score"]) != str(c["lead_score"]):
            issues.append({"kind": "stale_score", "severity": "low", "target": c["email"],
                           "detail": f"CRM score {c['lead_score']}, engine score {r['score']['score']}", "fix": f"update lead_score to {r['score']['score']}",
                           "safe": True, "value": str(r["score"]["score"])})
        if c.get("lifecycle") == "customer" and r and r["status"] == "pending_approval":
            issues.append({"kind": "customer_in_sequence", "severity": "high", "target": c["email"],
                           "detail": "a customer is about to get a new-business sequence", "fix": "drop the sequence and tell the account owner", "safe": False})
    crm_emails = {c["email"] for c in crm_contacts}
    for r in results:
        if r["crm"] is None and not r["score"]["disqualified"] and r["lead"]["email"] not in crm_emails:
            issues.append({"kind": "missing_in_crm", "severity": "medium", "target": r["lead"]["email"], "detail": "qualified in the engine but not in the CRM",
                           "fix": "upsert it", "safe": True})
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(issues, key=lambda i: (order[i["severity"]], i["kind"], i["target"]))
