"""The service around the lead engine: batches, sequences, mailbox events and CRM reconciliation as
background jobs, with roles and a hash-chained audit log.

A batch is keyed by the file's hash, so a CSV uploaded twice runs once; the CRM write inside it is
an upsert by email, so a retry after a HubSpot rate limit changes nothing that was already written.
Every send has an outbox key (email + step), so a retried send never mails twice. Reply, meeting,
unsubscribe and bounce events arrive on a signed webhook and stop the sequence at once. A job that
keeps failing lands in the error queue, where RevOps retries or drops it.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from datetime import date

from . import reconcile as RC
from . import sequences as Q
from .crm import FakeCRM
from .dedupe import load_rows
from .pipeline import ROOT, run
from .platform.adapters import Mock
from .platform.audit import Audit
from .platform.auth import Forbidden, Roles
from .platform.jobs import Jobs, Permanent
from .platform.store import Store
from .qualify import load_icp

log = logging.getLogger("leads")

PERMISSIONS = {
    "batch.run": ["RevOps admin", "Service"],
    "sequence.approve": ["SDR", "Sales manager"],
    "sequence.approve_any": ["Sales manager"],
    "sequence.stop": ["SDR", "Sales manager", "RevOps admin"],
    "crm.fix": ["RevOps admin"],
    "errors.manage": ["RevOps admin"],
    "settings.edit": ["RevOps admin"],
    "read": ["SDR", "Sales manager", "RevOps admin", "Viewer"],
}
USERS = {"amira": {"name": "Amira Hadzic", "role": "SDR"}, "jordan": {"name": "Jordan Tate", "role": "SDR"},
         "luka": {"name": "Luka Petrov", "role": "SDR"}, "priya": {"name": "Priya Shah", "role": "SDR"},
         "mateo": {"name": "Mateo Ruiz", "role": "SDR"}, "nora": {"name": "Nora Lindqvist", "role": "Sales manager"},
         "raf": {"name": "Rafael Costa", "role": "RevOps admin"}, "ivy": {"name": "Ivy Chen", "role": "Viewer"},
         "forms": {"name": "Web forms (service account)", "role": "Service"}}
DEFAULT_SETTINGS = {"daily_cap": Q.DAILY_CAP, "send_time": "09:30 local", "step_days": "0, 3, 7", "max_attempts": 4,
                    "webhook_secret": "demo-secret-not-a-real-key", "stop_events": "replied, meeting_booked, unsubscribed, bounced"}
ENV = {"hubspot": ["HUBSPOT_TOKEN"], "gmail": ["GMAIL_CLIENT_ID", "GMAIL_REFRESH_TOKEN"], "claude": ["ANTHROPIC_API_KEY"],
       "calendar": ["CALENDLY_WEBHOOK_SECRET"], "enrichment": ["CLEARBIT_KEY or APOLLO_KEY"]}


class Outbox(Mock):
    """Gmail send that, like an outbox table with a unique key, mails once per key; some addresses bounce."""

    def __init__(self, name, bounce=()):
        super().__init__(name)
        self.sent, self.bounce = {}, set(bounce)

    def call(self, op, **kw):
        super().call(op, **kw)
        if kw.get("to") in self.bounce:
            raise Permanent(f"550 5.1.1 {kw['to']}: mailbox unavailable")
        k = kw["key"]
        if k not in self.sent:
            self.sent[k] = f"MSG-{1000 + len(self.sent) + 1}"
        return {"ref": self.sent[k]}


def sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class Service:
    def __init__(self, store=None, crm=None, bounce=()):
        self.s = store or Store()
        self.audit = Audit(self.s)
        self.jobs = Jobs(self.s, self.audit, base_delay=60)
        self.roles = Roles(USERS, PERMISSIONS)
        self.icp = load_icp()
        self.crm = crm or FakeCRM(seed=ROOT / "data" / "crm_seed.json")
        self.adapters = {"hubspot": Mock("HubSpot CRM"), "gmail": Outbox("Gmail (rep mailboxes)", bounce),
                         "claude": Mock("Claude (recorded drafts)"), "calendar": Mock("Calendly webhooks"), "enrichment": Mock("Firmographics (file)")}
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) is None:
                self.s.set_setting(k, v)

        @self.jobs.handler("batch.run")
        def batch(p, job):
            return self._batch(p)

        @self.jobs.handler("sequence.send")
        def send(p, job):
            return self._send(p["seq"], p["n"])

        @self.jobs.handler("reconcile.run")
        def recon(p, job):
            return self._reconcile()

    def _role(self, who):
        return self.roles.user(who)["role"]

    def _deny(self, who, action, target, why):
        self.audit.record(who, "denied", target, {"action": action, "why": why}, role=self._role(who))
        raise Forbidden(why)

    # ---------- batches ----------
    def ingest(self, who, csv_text, source, start):
        self.roles.require(who, "batch.run")
        key = hashlib.sha256(csv_text.encode()).hexdigest()[:12]
        job = self.jobs.enqueue("batch.run", {"batch": key, "source": source, "csv": csv_text, "start": start},
                                key=f"batch:{key}", max_attempts=self.s.setting("max_attempts"))
        self.audit.record(who, "batch.duplicate" if job["duplicate"] else "batch.queued", f"batch:{key}", {"source": source}, role=self._role(who))
        return {"batch": key, **job}

    def _batch(self, p):
        self.adapters["hubspot"].call("contacts.batch_upsert", batch=p["batch"])   # a 429 here retries the whole batch safely
        rows = load_rows(None, text=p["csv"])
        res = run(rows, self.crm, icp=self.icp)
        for r in res["results"]:
            self.s.put("leads", r["id"], {"batch": p["batch"], **{k: r[k] for k in ("id", "lead", "score", "route", "crm", "status", "draft_problems")}},
                       status=r["status"])
        planned = 0
        for seq in Q.plan(res["results"], date.fromisoformat(p["start"]), int(self.s.setting("daily_cap"))):
            if not self.s.get("sequences", seq["lead"]):
                self.s.put("sequences", seq["lead"], seq, status="awaiting approval")
                planned += 1
        self.s.put("batches", p["batch"], {"id": p["batch"], "source": p["source"], "summary": res["summary"], "sequences": planned}, status="done")
        return {"crm": res["summary"]["crm"], "sequences": planned}

    # ---------- sequences ----------
    def _seq(self, seq_id):
        row = self.s.get("sequences", seq_id)
        if row is None:
            raise KeyError(seq_id)
        return {k: v for k, v in row.items() if not k.startswith("_")}

    def approve(self, who, seq_id):
        role = self._role(who)
        if not self.roles.can(who, "sequence.approve"):
            self._deny(who, "sequence.approve", f"seq:{seq_id}", f"{role} cannot approve sequences")
        seq = self._seq(seq_id)
        if seq["owner"] != who and not self.roles.can(who, "sequence.approve_any"):
            self._deny(who, "sequence.approve", f"seq:{seq_id}", f"owned by {seq['owner']}; only the owner or a sales manager approves")
        if seq["state"] != "awaiting approval":
            raise ValueError(f"sequence is {seq['state']}")
        if any(s["problems"] for s in seq["steps"]):
            raise ValueError("a step fails the checks; edit it first")
        seq["state"], seq["approved_by"] = "active", who
        self.s.put("sequences", seq_id, seq, status="active")
        self.audit.record(who, "sequence.approved", f"seq:{seq_id}", {"lead": seq["email"], "steps": len(seq["steps"])}, role=role)
        return seq

    def dispatch(self):
        """Queue every scheduled step whose send time has come. The outbox key makes this safe to run often."""
        now = time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(self.s.clock()))
        queued = 0
        for row in self.s.list("sequences", status="active"):
            seq = self._seq(row["lead"])
            for st in seq["steps"]:
                if st["state"] == "scheduled" and st["send_at"] <= now:
                    st["state"] = "queued"
                    self.jobs.enqueue("sequence.send", {"seq": seq["lead"], "n": st["n"]}, key=f"send:{st['key']}", max_attempts=self.s.setting("max_attempts"))
                    queued += 1
            self.s.put("sequences", seq["lead"], seq, status=row["_status"])
        return queued

    def _send(self, seq_id, n):
        seq = self._seq(seq_id)
        st = seq["steps"][n - 1]
        if seq["state"] != "active" or st["state"] == "cancelled":
            return {"skipped": seq["state"]}
        try:
            r = self.adapters["gmail"].call("messages.send", to=seq["email"], key=st["key"], frm=seq["owner"])
        except Permanent:
            Q.stop(seq, "bounced", time.strftime("%Y-%m-%d %H:%M", time.gmtime(self.s.clock())))
            st["state"] = "failed"
            self.s.put("sequences", seq_id, seq, status="stopped")
            self.audit.record("system", "sequence.stopped", f"seq:{seq_id}", {"event": "bounced", "lead": seq["email"]}, role="system")
            raise
        st["state"], st["message"] = "sent", r["ref"]
        if all(s["state"] in ("sent", "cancelled") for s in seq["steps"]):
            seq["state"] = "completed"
        self.s.put("sequences", seq_id, seq, status="completed" if seq["state"] == "completed" else "active")
        return {"sent": r["ref"], "step": n}

    def stop_sequence(self, who, seq_id, why):
        role = self._role(who)
        if not self.roles.can(who, "sequence.stop"):
            self._deny(who, "sequence.stop", f"seq:{seq_id}", f"{role} cannot stop sequences")
        seq = self._seq(seq_id)
        for st in seq["steps"]:
            if st["state"] in ("scheduled", "queued"):
                st["state"] = "cancelled"
        seq["state"] = f"stopped: {why}"
        self.s.put("sequences", seq_id, seq, status="stopped")
        self.audit.record(who, "sequence.stopped", f"seq:{seq_id}", {"why": why, "lead": seq["email"]}, role=role)
        return seq

    # ---------- mailbox and calendar events ----------
    def webhook(self, body: bytes, signature: str):
        if not hmac.compare_digest(sign(self.s.setting("webhook_secret"), body), signature or ""):
            self.audit.record("webhook", "webhook.rejected", "events", {"why": "bad signature"}, role="Service")
            raise PermissionError("bad signature")
        ev = json.loads(body)
        at = time.strftime("%Y-%m-%d %H:%M", time.gmtime(self.s.clock()))
        for row in self.s.list("sequences"):
            if row["email"] == ev["email"] and row["_status"] in ("active", "awaiting approval"):
                seq = Q.stop(self._seq(row["lead"]), ev["type"], at)
                for st in seq["steps"]:
                    if st["state"] == "queued":
                        st["state"] = "cancelled"
                self.s.put("sequences", row["lead"], seq, status="stopped")
                self.audit.record("webhook", "sequence.stopped", f"seq:{row['lead']}", {"event": ev["type"], "lead": ev["email"]}, role="Service")
                return {"stopped": row["lead"], "event": ev["type"]}
        return {"stopped": None}

    # ---------- reconciliation ----------
    def run_reconcile(self, who, key):
        self.roles.require(who, "crm.fix")
        return self.jobs.enqueue("reconcile.run", {}, key=f"reconcile:{key}")

    def _reconcile(self):
        results = []
        for row in self.s.list("leads", limit=1000):
            r = {k: v for k, v in row.items() if not k.startswith("_")}
            results.append(r)
        issues = RC.run(list(self.crm.contacts.values()), list(self.crm.companies.values()), results, self.icp["routing"]["reps"])
        for i, iss in enumerate(issues):
            iid = f"R-{i + 1:02d}"
            if not self.s.get("issues", iid):
                self.s.put("issues", iid, {"id": iid, **iss}, status="open")
        return {"issues": len(issues)}

    def apply_fix(self, who, iid):
        role = self._role(who)
        if not self.roles.can(who, "crm.fix"):
            self._deny(who, "crm.fix", f"issue:{iid}", f"{role} cannot change CRM records")
        iss = self.s.get("issues", iid)
        if not iss["safe"]:
            raise ValueError("not a one-click fix: it needs a person in HubSpot")
        c = self.crm.contacts.get(iss["target"])
        if iss["kind"] == "no_owner" and not c.get("owner"):
            c["owner"] = iss["value"]
        elif iss["kind"] == "stale_score":
            c["lead_score"] = iss["value"]
        self.adapters["hubspot"].call("contacts.update", email=iss["target"])
        clean = {k: v for k, v in iss.items() if not k.startswith("_")}
        self.s.put("issues", iid, {**clean, "fixed_by": who}, status="fixed")
        self.audit.record(who, "crm.fixed", f"issue:{iid}", {"kind": iss["kind"], "contact": iss["target"], "value": iss.get("value")}, role=role)
        return self.s.get("issues", iid)

    def resolve_issue(self, who, iid, note):
        """A person fixed it outside the engine (a merge in HubSpot, a sequence stopped): close it with a note."""
        role = self._role(who)
        if not self.roles.can(who, "sequence.approve_any") and not self.roles.can(who, "crm.fix"):
            self._deny(who, "issue.resolve", f"issue:{iid}", f"{role} cannot close CRM issues")
        iss = {k: v for k, v in self.s.get("issues", iid).items() if not k.startswith("_")}
        self.s.put("issues", iid, {**iss, "fixed_by": who, "note": note}, status="fixed")
        self.audit.record(who, "issue.resolved", f"issue:{iid}", {"kind": iss["kind"], "note": note}, role=role)

    # ---------- operations ----------
    def error_action(self, who, job_id, what):
        if not self.roles.can(who, "errors.manage"):
            self._deny(who, f"job.{what}", f"job:{job_id}", f"{self._role(who)} cannot manage the error queue")
        getattr(self.jobs, what)(job_id, who)
        return self.jobs.get(job_id)

    def update_setting(self, who, key, value):
        role = self._role(who)
        if not self.roles.can(who, "settings.edit"):
            self._deny(who, "settings.edit", key, f"{role} cannot change settings")
        if key not in DEFAULT_SETTINGS:
            raise KeyError(key)
        old = self.s.setting(key)
        self.s.set_setting(key, value)
        self.audit.record(who, "settings.changed", key, {"old": "(hidden)" if "secret" in key else old, "new": "(hidden)" if "secret" in key else value}, role=role)

    def integrations(self):
        return [dict(a.status(), key=k, needs=ENV[k]) for k, a in self.adapters.items()]

    def snapshot(self):
        clean = lambda r: {k: v for k, v in r.items() if k != "_version"}  # noqa: E731
        settings = {k: ("(set)" if "secret" in k else self.s.setting(k)) for k in DEFAULT_SETTINGS}
        return {"sequences": [clean(r) for r in self.s.list("sequences")], "issues": [clean(r) for r in self.s.list("issues")],
                "batches": [clean(r) for r in self.s.list("batches")], "jobs": self.jobs.list(limit=300), "job_counts": self.jobs.counts(),
                "audit": self.audit.entries(limit=300), "audit_ok": self.audit.verify(), "integrations": self.integrations(),
                "roles": self.roles.matrix(), "users": self.roles.users, "settings": settings}


def _drift(svc):
    """What people changed in HubSpot after the batch: hand-made contacts, a rep who left, a score edit, a deal won."""
    d = json.loads((ROOT / "data" / "crm_drift.json").read_text())
    for c in d["contacts"]:
        svc.crm.contacts.setdefault(c["email"], dict(c))
    for co in d["companies"]:
        svc.crm.companies.setdefault(co["domain"], dict(co))
    for e in d["edits"]:
        svc.crm.contacts[e["email"]].update({k: v for k, v in e.items() if k not in ("email", "by")})


def demo_run(path=":memory:"):
    """One week of the engine: a batch with a HubSpot rate limit that recovers, sequences approved by
    their owners (and refused for others), sends spread over the daily cap, a bounce that stops a
    sequence and parks the send in the error queue, signed reply and meeting events, a forged event
    rejected, the same CSV uploaded twice, and a reconciliation of what people changed in HubSpot."""
    from .platform import logs
    logs.setup()
    clock = [1794816000.0]  # 2026-11-16 08:00 UTC, a Monday
    svc = Service(Store(path, clock=lambda: clock[0]), bounce={"liam@fennick.example"})
    tick = lambda s: clock.__setitem__(0, clock[0] + s)  # noqa: E731
    csv_text = (ROOT / "data" / "leads.csv").read_text(encoding="utf-8")
    svc.adapters["hubspot"].fail_next(1, ConnectionError("HubSpot 429: ten-second rate limit"))
    svc.ingest("raf", csv_text, "trade show list + web forms", "2026-11-16")
    svc.jobs.run_due()
    tick(70)
    svc.jobs.run_due()
    svc.ingest("forms", csv_text, "the same file, uploaded again", "2026-11-16")
    tick(60)
    svc.jobs.run_due()

    seqs = {r["lead"]: r for r in svc.s.list("sequences")}
    for who in ("ivy", "amira"):
        try:
            svc.approve(who, next(k for k, v in seqs.items() if v["owner"] == "mateo"))
        except Forbidden as e:
            log.info("approval refused", extra={"ctx": {"who": who, "why": str(e)}})
    leave = sorted(seqs)[-1]
    for k in sorted(seqs):
        if k == leave:
            continue
        owner = seqs[k]["owner"]
        svc.approve(owner if owner in ("amira", "jordan", "mateo") else "nora", k)
    tick(3600)  # 09:00 UTC
    svc.adapters["gmail"].fail_next(2, ConnectionError("Gmail 429: user-rate limit exceeded"))
    for _ in range(14):
        svc.dispatch()
        svc.jobs.run_due()
        tick(1800)
    body = json.dumps({"type": "replied", "email": "ella.moreno@pebbleworks.example"}).encode()
    svc.webhook(body, sign(svc.s.setting("webhook_secret"), body))
    try:
        forged = json.dumps({"type": "unsubscribed", "email": "oliver.grant@glasswing.example"}).encode()
        svc.webhook(forged, "0" * 64)
    except PermissionError as e:
        log.info("webhook rejected", extra={"ctx": {"why": str(e)}})
    body = json.dumps({"type": "meeting_booked", "email": "tom@tallyfold.example"}).encode()
    svc.webhook(body, sign(svc.s.setting("webhook_secret"), body))

    tick(3 * 86400 - 14 * 1800)  # Thursday 09:00 UTC: follow-ups are due
    for _ in range(30):
        svc.dispatch()
        svc.jobs.run_due()
        tick(1800)

    for j in svc.jobs.list("dead"):
        try:
            svc.error_action("amira", j["id"], "drop")
        except Forbidden as e:
            log.info("drop refused", extra={"ctx": {"who": "amira", "why": str(e)}})
        svc.error_action("raf", j["id"], "drop")

    _drift(svc)
    svc.run_reconcile("raf", "2026-11-19")
    svc.jobs.run_due()
    for row in svc.s.list("issues"):
        if row["safe"] and row["kind"] in ("no_owner", "stale_score"):
            svc.apply_fix("raf", row["id"])
    for row in svc.s.list("issues"):
        if row["kind"] == "customer_in_sequence":
            seq = next(r for r in svc.s.list("sequences") if r["email"] == row["target"])
            if seq["_status"] in ("active", "awaiting approval"):
                svc.stop_sequence("nora", seq["lead"], "now a customer")
            svc.resolve_issue("nora", row["id"], "sequence stopped; account owner told")
    svc.update_setting("raf", "daily_cap", 40)
    return svc
