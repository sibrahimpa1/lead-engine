"""Two-way sync with the CRM, field by field.

For every contact the last agreed values are kept (the base). Comparing both sides with the base tells who
changed what: a change on one side flows to the other; a change on both sides is a conflict for a person,
unless the field has a fixed winner (the score is ours, the lifecycle stage is HubSpot's). An empty value
never overwrites a filled one. Every applied change is logged with its old values and can be undone, as long
as nobody has changed the field since."""
from __future__ import annotations

import time

from . import normalize as N
from .platform.store import Conflict, atomic, bare

FIELDS = {"jobtitle": "Job title", "company": "Company", "phone": "Phone", "country": "Country", "owner": "Owner",
          "lifecycle": "Lifecycle stage", "lead_score": "Score"}
IN_LEAD = {"jobtitle": "title", "company": "company", "phone": "phone", "country": "country"}
POLICIES = ("ask", "relay", "hubspot")
DEFAULT_POLICY = {"jobtitle": "ask", "company": "ask", "phone": "ask", "country": "ask", "owner": "ask", "lifecycle": "hubspot", "lead_score": "relay"}


def merge(base: str, ours: str, theirs: str, policy: str = "ask") -> str:
    """'same', 'pull' (HubSpot's value comes in), 'push' (ours goes out) or 'conflict'."""
    base, ours, theirs = (str(v or "") for v in (base, ours, theirs))
    if ours == theirs:
        return "same"
    if not ours or not theirs:
        return "pull" if theirs else "push"
    if policy != "ask":
        return "push" if policy == "relay" else "pull"
    if ours == base:
        return "pull"
    if theirs == base:
        return "push"
    return "conflict"


class SyncMixin:
    def policy(self):
        return {**DEFAULT_POLICY, **(self.s.setting("sync_policy") or {})}

    def _ours(self, rec, base):
        out = {f: str(rec["lead"].get(k) or "") for f, k in IN_LEAD.items()}
        out.update(owner=(rec.get("route") or {}).get("owner") or "", lifecycle=rec.get("lifecycle") or base.get("lifecycle", ""),
                   lead_score=str(rec["score"]["score"]))
        return out

    def _theirs(self, contact):
        return {f: N.country(str(contact.get(f) or "")) if f == "country" else str(contact.get(f) or "") for f in FIELDS}

    def _agree(self, email):
        """Right after we wrote a contact: what HubSpot holds now is what both sides know."""
        c = self.crm.contacts.get(email)
        if c:
            self.s.put("sync_base", email, self._theirs(c))

    def run_sync(self, who):
        self.roles.require(who, "crm.fix")
        n = int(self.s.setting("sync_runs") or 0) + 1
        self.s.set_setting("sync_runs", n)
        return self.jobs.enqueue("crm.sync", {}, key=f"sync:{n}")

    @atomic
    def _sync(self):
        policy, moved, open_now = self.policy(), 0, set()
        for row in self.s.list("leads"):
            if not row.get("lead"):
                continue
            email = row["lead"]["email"]
            contact, base = self.crm.contacts.get(email), self.s.get("sync_base", email)
            if contact is None or base is None:
                continue
            ours, theirs = self._ours(row, base), self._theirs(contact)
            for f in FIELDS:
                what = merge(base.get(f, ""), ours[f], theirs[f], policy[f])
                if what == "pull" and f == "owner" and theirs[f] not in self.team["reps"]:
                    what = "conflict"                      # HubSpot names someone who can't work the lead
                if what == "conflict":
                    open_now.add(self._conflict(row, f, base.get(f, ""), ours[f], theirs[f], contact))
                elif what != "same":
                    self._apply(row["id"], f, theirs[f] if what == "pull" else ours[f], "system", what)
                    moved += 1
                elif base.get(f, "") != ours[f]:           # both sides made the same change
                    self._set_base(email, f, ours[f])
        for c in self.s.list("conflicts", status="open"):  # settled by hand on one side since the last run
            if c["id"] not in open_now:
                self.s.put("conflicts", c["id"], bare(c), status="gone")
        self.s.set_setting("synced_at", self._now_iso())
        return {"changes": moved, "conflicts": len(open_now)}

    def _conflict(self, row, f, base, ours, theirs, contact):
        cid = f"{row['id']}:{f}"
        rec = {"id": cid, "lead": row["id"], "name": f"{row['lead']['first_name']} {row['lead']['last_name']}", "company": row["lead"]["company"],
               "field": f, "base": base, "relay": ours, "hubspot": theirs, "hubspot_by": contact.get("changed_by", ""), "found_at": self._now_iso()}
        old = self.s.get("conflicts", cid)
        if old is None or old["_status"] != "open" or any(old[k] != rec[k] for k in ("base", "relay", "hubspot")):
            self.s.put("conflicts", cid, rec, status="open")
        return cid

    def _set_base(self, email, f, value):
        self.s.put("sync_base", email, {**bare(self.s.get("sync_base", email) or {}), f: value})

    def _apply(self, lid, f, value, who, how, log=True):
        """Write one agreed value to both sides and to the base, with what follows from it."""
        row = self.s.get("leads", lid)
        rec, email = bare(row), row["lead"]["email"]
        contact = self.crm.contacts.get(email)
        base = self.s.get("sync_base", email) or {}
        was = {"relay": self._ours(rec, base)[f], "hubspot": self._theirs(contact)[f], "base": base.get(f, "")}
        if was["hubspot"] != value:
            self.crm.contacts[email] = {**contact, f: value, "changed_by": "Relay"}
            self.jobs.enqueue("crm.push", {"email": email, "field": f, "value": value}, max_attempts=int(self.s.setting("max_attempts")))
        if was["relay"] != value:
            if f in IN_LEAD:
                rec["lead"][IN_LEAD[f]] = value
                self.s.put("leads", lid, rec, status=row["_status"])
            elif f == "owner" and value:
                self._move(lid, value, "owner changed in HubSpot" if how == "pull" else "owner agreed in the CRM sync")
            elif f == "lifecycle":
                rec["lifecycle"] = value
                self.s.put("leads", lid, rec, status=row["_status"])
                if value == "customer":
                    self._stop_all(email, "now a customer", who)
        self._set_base(email, f, value)
        if log:
            n = int(self.s.setting("sync_seq") or 0) + 1
            self.s.set_setting("sync_seq", n)
            self.s.put("sync_log", f"S-{n:04d}", {"id": f"S-{n:04d}", "at": self._now_iso(), "by": who, "how": how, "lead": lid,
                                                  "name": f"{rec['lead']['first_name']} {rec['lead']['last_name']}", "field": f, "value": value, "was": was}, status="done")
        return was

    @atomic
    def resolve(self, who, ids, take, value=None):
        """Settle conflicts: take 'relay', 'hubspot' or a typed 'value'. Several at once is one decision, all or none."""
        role = self._role(who)
        if not self.roles.can(who, "crm.resolve"):
            self._deny(who, "crm.resolve", "conflicts", f"{role} cannot settle CRM conflicts")
        if take not in ("relay", "hubspot", "value") or not isinstance(ids, list) or not 1 <= len(ids) <= 500 or not all(isinstance(i, str) for i in ids):
            raise ValueError("take relay, hubspot or value, for 1 to 500 conflicts")
        if take == "value" and (not isinstance(value, str) or not value.strip() or len(value) > 120):
            raise ValueError("a value of up to 120 characters is needed")
        done = []
        for cid in ids:
            c = self.s.get("conflicts", cid)
            if c is None:
                raise KeyError(cid)
            if c["_status"] != "open":
                raise Conflict(f"{c['name']}, {FIELDS[c['field']].lower()}: already settled")
            v = value.strip() if take == "value" else c[take]
            if c["field"] == "owner" and v not in self.team["reps"]:
                raise ValueError(f"{v} is not on the team")
            if c["field"] == "country":
                v = N.country(v)
                if len(v) != 2 or not v.isalpha():
                    raise ValueError(f"{v} is not a country we know: use its two-letter code")
            now = self._theirs(self.crm.contacts[self.s.get("leads", c["lead"])["lead"]["email"]])[c["field"]]
            if now != c["hubspot"]:
                raise Conflict(f"{c['name']}, {FIELDS[c['field']].lower()}: HubSpot changed again, sync first")
            self._apply(c["lead"], c["field"], v, who, "settled")
            self.s.put("conflicts", cid, {**bare(c), "settled_by": who, "value": v}, status="settled")
            done.append(cid)
        self.audit.record(who, "crm.settled", "conflicts", {"take": take, "ids": done}, role=role)
        return {"settled": done, "log": [r["id"] for r in self.s.list("sync_log")][-len(done):]}

    @atomic
    def undo_sync(self, who, log_id):
        """Put both sides back as they were before one applied change."""
        role = self._role(who)
        if not self.roles.can(who, "crm.resolve"):
            self._deny(who, "crm.resolve", f"sync:{log_id}", f"{role} cannot undo CRM changes")
        e = self.s.get("sync_log", log_id)
        if e is None:
            raise KeyError(log_id)
        if e["_status"] != "done":
            raise ValueError("already undone")
        row = self.s.get("leads", e["lead"])
        email, f = row["lead"]["email"], e["field"]
        contact, base = self.crm.contacts[email], self.s.get("sync_base", email)
        if self._ours(row, base)[f] != e["value"] or self._theirs(contact)[f] != e["value"]:
            raise Conflict("the field changed again since; undo would overwrite that")
        self._apply(e["lead"], f, e["was"]["relay"], who, "undo", log=False)
        if e["was"]["hubspot"] != e["was"]["relay"]:
            self.crm.contacts[email] = {**self.crm.contacts[email], f: e["was"]["hubspot"]}
            self.jobs.enqueue("crm.push", {"email": email, "field": f, "value": e["was"]["hubspot"]})
        self._set_base(email, f, e["was"]["base"])
        self.s.put("sync_log", log_id, {**bare(e), "undone_by": who}, status="undone")
        cid = f"{e['lead']}:{f}"
        c = self.s.get("conflicts", cid)
        if c and c["_status"] == "settled":
            self.s.put("conflicts", cid, bare(c), status="open")
        self.audit.record(who, "crm.undone", f"sync:{log_id}", {"field": f, "lead": e["lead"]}, role=role)
        return {"id": log_id}

    @atomic
    def set_policy(self, who, field, policy):
        role = self._role(who)
        if not self.roles.can(who, "crm.fix"):
            self._deny(who, "crm.policy", field, f"{role} cannot change who wins")
        if field not in FIELDS or policy not in POLICIES:
            raise ValueError(f"policy is one of {', '.join(POLICIES)}")
        self.s.set_setting("sync_policy", {**self.policy(), field: policy})
        self.audit.record(who, "crm.policy", field, {"to": policy}, role=role)
        return self.policy()

    def stamp(self):
        return time.strftime("%Y-%m-%d %H:%M", time.gmtime(self.s.clock()))
