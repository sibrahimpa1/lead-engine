"""The service around the lead engine: batches, sequences, mailbox events and CRM reconciliation as
background jobs, with roles and a hash-chained audit log.

A batch is keyed by the file's hash, so a CSV uploaded twice runs once; the CRM write inside it is
an upsert by email, so a retry after a HubSpot rate limit changes nothing that was already written.
Every send has an outbox key (email + step), so a retried send never mails twice. Reply, meeting,
unsubscribe and bounce events arrive on a signed webhook and stop the sequence at once. A job that
keeps failing lands in the error queue, where RevOps retries or drops it.
"""
from __future__ import annotations

import base64
import calendar
import csv
import hashlib
import io
import json
import logging
import random
import time
from datetime import date, datetime

from . import normalize as N
from . import reconcile as RC
from . import sequences as Q
from . import speed as SP
from . import tuning as T
from .crm import FakeCRM
from .dedupe import load_rows
from .drafts import check as check_draft
from .pipeline import ROOT, run
from .platform.access import ApiKeys, RateLimit, WebhookLog, event_id, sign, verify
from .platform.adapters import Mock
from .platform.audit import Audit
from .platform.auth import Forbidden, Roles
from .platform.jobs import Jobs, Permanent
from .platform.store import Conflict, Store
from .qualify import Router, load_icp, score

log = logging.getLogger("leads")

PERMISSIONS = {
    "batch.run": ["RevOps admin", "Service"],
    "sequence.approve": ["SDR", "Sales manager"],
    "sequence.approve_any": ["Sales manager"],
    "sequence.stop": ["SDR", "Sales manager", "RevOps admin"],
    "crm.fix": ["RevOps admin"],
    "errors.manage": ["RevOps admin"],
    "settings.edit": ["RevOps admin"],
    "lead.intake": ["Service", "RevOps admin"],
    "sequence.edit": ["SDR", "Sales manager"],
    "lead.reassign": ["Sales manager"],
    "icp.tune": ["RevOps admin"],
    "keys.manage": ["RevOps admin"],
    "webhooks.manage": ["RevOps admin"],
    "export": ["Sales manager", "RevOps admin"],
    "read": ["SDR", "Sales manager", "RevOps admin", "Viewer"],
}
USERS = {"amira": {"name": "Amira Hadzic", "role": "SDR"}, "jordan": {"name": "Jordan Tate", "role": "SDR"},
         "luka": {"name": "Luka Petrov", "role": "SDR"}, "priya": {"name": "Priya Shah", "role": "SDR"},
         "mateo": {"name": "Mateo Ruiz", "role": "SDR"}, "nora": {"name": "Nora Lindqvist", "role": "Sales manager"},
         "raf": {"name": "Rafael Costa", "role": "RevOps admin"}, "ivy": {"name": "Ivy Chen", "role": "Viewer"},
         "forms": {"name": "Web forms (service account)", "role": "Service"}}
DEFAULT_SETTINGS = {"daily_cap": Q.DAILY_CAP, "send_time": "09:30 local", "step_days": "0, 3, 7", "max_attempts": 4,
                    "webhook_secret": "demo-secret-not-a-real-key", "stop_events": "replied, meeting_booked, unsubscribed, bounced",
                    "sla_hot_minutes": 15, "sla_minutes": 240, "webhook_tolerance_seconds": 300, "rate_per_minute": 120,
                    "alert_channel": "#sales-leads"}
LIMITS = {"daily_cap": (1, 200), "max_attempts": (1, 8), "sla_hot_minutes": (5, 240), "sla_minutes": (15, 2400),
          "webhook_tolerance_seconds": (30, 3600), "rate_per_minute": (10, 10000)}
EVENTS = ("lead.created", "lead.hot", "sequence.stopped", "sla.breached", "icp.changed")
OPEN_STATES = ("pending_approval", "needs_edit")
ENV = {"hubspot": ["HUBSPOT_TOKEN"], "gmail": ["GMAIL_CLIENT_ID", "GMAIL_REFRESH_TOKEN"], "claude": ["ANTHROPIC_API_KEY"],
       "calendar": ["CALENDLY_WEBHOOK_SECRET"], "enrichment": ["CLEARBIT_KEY or APOLLO_KEY"], "slack": ["SLACK_BOT_TOKEN"],
       "webhooks": ["(per subscription)"]}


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


class Outbound(Mock):
    """Outgoing webhooks to the team's own URLs. Mock: records each delivery; a URL can be told to fail."""

    def __init__(self, name):
        super().__init__(name)
        self.failing = {}

    def call(self, op, **kw):
        url = kw.get("url", "")
        if self.failing.get(url):
            self.failing[url] -= 1
            super().call(op, **kw)
            raise ConnectionError(f"{url} answered 503")
        return super().call(op, **kw)


class Idem(Mock):
    def __init__(self, name, prefix):
        super().__init__(name)
        self.prefix, self.refs = prefix, {}

    def call(self, op, **kw):
        super().call(op, **kw)
        k = kw["key"]
        self.refs.setdefault(k, f"{self.prefix}-{100 + len(self.refs) + 1}")
        return {"ref": self.refs[k]}


class Service:
    def __init__(self, store=None, crm=None, bounce=()):
        self.s = store or Store()
        self.audit = Audit(self.s)
        self.jobs = Jobs(self.s, self.audit, base_delay=60)
        self.roles = Roles(USERS, PERMISSIONS)
        self.icp = load_icp()
        self.crm = crm or FakeCRM(seed=ROOT / "data" / "crm_seed.json")
        self.adapters = {"hubspot": Mock("HubSpot CRM"), "gmail": Outbox("Gmail (rep mailboxes)", bounce),
                         "claude": Mock("Claude (recorded drafts)"), "calendar": Mock("Calendly webhooks"), "enrichment": Mock("Firmographics (file)"),
                         "slack": Idem("Slack", "MSG"), "webhooks": Outbound("Outgoing webhooks")}
        self.keys = ApiKeys(self.s, self.roles)
        self.hooks = WebhookLog(self.s)
        self.limits = RateLimit(self.s.clock, per_minute=120)
        self.allow_user_header = True
        self.history = T.history()
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) is None:
                self.s.set_setting(k, v)
        if self.s.setting("icp") is not None:
            self.icp = self.s.setting("icp")
        self.limits.per_minute = int(self.s.setting("rate_per_minute"))

        @self.jobs.handler("batch.run")
        def batch(p, job):
            return self._batch(p)

        @self.jobs.handler("sequence.send")
        def send(p, job):
            return self._send(p["seq"], p["n"])

        @self.jobs.handler("reconcile.run")
        def recon(p, job):
            return self._reconcile()

        @self.jobs.handler("lead.intake")
        def intake(p, job):
            return self._intake(p)

        @self.jobs.handler("sla.check")
        def sla(p, job):
            return self.check_sla()

        @self.jobs.handler("leads.rescore")
        def rescore(p, job):
            return self._rescore()

        @self.jobs.handler("slack.alert")
        def slack(p, job):
            return {"ts": self.adapters["slack"].call("chat.postMessage", key=p["key"], channel=p["channel"], text=p["text"])["ref"]}

        @self.jobs.handler("webhook.deliver")
        def deliver(p, job):
            sub = self.s.x("SELECT * FROM subscriptions WHERE id=?", (p["sub"],)).fetchone()
            if sub is None or sub["disabled_at"]:
                raise Permanent("subscription removed")
            body = json.dumps({"id": p["id"], "event": p["event"], "data": p["data"]}, sort_keys=True).encode()
            ts = str(int(self.s.clock()))
            return self.adapters["webhooks"].call("post", url=sub["url"], body=body.decode(), headers={
                "X-Relay-Event": p["event"], "X-Relay-Timestamp": ts, "X-Relay-Signature": sign(sub["secret"], ts, body)})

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
            self._store_lead(r, p["batch"], self._now_iso())
        planned = 0
        for seq in Q.plan(res["results"], date.fromisoformat(p["start"]), int(self.s.setting("daily_cap"))):
            if not self.s.get("sequences", seq["lead"]):
                self.s.put("sequences", seq["lead"], seq, status="awaiting approval")
                planned += 1
        self.s.put("batches", p["batch"], {"id": p["batch"], "source": p["source"], "summary": res["summary"], "sequences": planned}, status="done")
        return {"crm": res["summary"]["crm"], "sequences": planned}

    # ---------- single leads (web forms, chat) ----------
    def _now_iso(self):
        return time.strftime("%Y-%m-%dT%H:%M", time.gmtime(self.s.clock()))

    def _store_lead(self, r, batch, received_at):
        tgt = SP.target(r["score"], int(self.s.setting("sla_hot_minutes")), int(self.s.setting("sla_minutes")))
        due = SP.due(datetime.strptime(received_at, "%Y-%m-%dT%H:%M"), tgt).strftime("%Y-%m-%dT%H:%M") if tgt and r["route"]["owner"] and r["status"] in OPEN_STATES else None
        rec = {"batch": batch, "received_at": received_at, "sla": {"minutes": tgt, "due": due} if due else None,
               **{k: r.get(k) for k in ("id", "lead", "score", "route", "crm", "status", "draft", "draft_problems", "enrichment",
                                        "existing_contact", "merged", "merge_reasons")}}
        self.s.put("leads", r["id"], rec, status=r["status"])
        return rec

    def _open_load(self):
        load = {}
        for row in self.s.list("leads", limit=100000):
            if row["_status"] in OPEN_STATES and not row.get("responded_at") and row["route"].get("owner"):
                load[row["route"]["owner"]] = load.get(row["route"]["owner"], 0) + 1
        return load

    def intake(self, who, form, submission_id):
        """One web-form or chat lead. The submission id makes a form retry a no-op."""
        self.roles.require(who, "lead.intake")
        missing = [k for k in ("email", "first_name") if not (form.get(k) or "").strip()]
        if missing:
            raise ValueError(f"missing {', '.join(missing)}")
        job = self.jobs.enqueue("lead.intake", {"form": form, "submission": submission_id, "by": who}, key=f"form:{submission_id}",
                                max_attempts=int(self.s.setting("max_attempts")))
        return {"submission": submission_id, **job}

    def _intake(self, p):
        form, now = p["form"], self._now_iso()
        email = N.email(form["email"])
        for row in self.s.list("leads", limit=100000):
            if row.get("lead") and row["lead"]["email"] == email:
                rec = {k: v for k, v in row.items() if not k.startswith("_")}
                rec["merged"] = (rec.get("merged") or [rec["id"]]) + [p["submission"]]
                rec["merge_reasons"] = (rec.get("merge_reasons") or []) + [f"{p['submission']} merged into {rec['id']}: same email after normalisation ({form['email'].strip()!r})"]
                rec["lead"]["sources"] = sorted(set(rec["lead"]["sources"]) | {form.get("source", "webform")})
                if form.get("message"):
                    rec["lead"]["message"] = " / ".join(dict.fromkeys([m for m in (rec["lead"]["message"], form["message"]) if m]))
                self.s.put("leads", rec["id"], rec, status=row["_status"])
                self.audit.record("forms", "lead.merged", f"lead:{rec['id']}", {"submission": p["submission"]}, role="Service")
                return {"merged_into": rec["id"]}
        n = sum(self.s.counts("leads").values())
        lid = f"W-{201 + n - self._batch_leads()}"
        row = {"id": lid, "created_at": now + ":00Z", "source": form.get("source", "webform"), **{k: form.get(k, "") for k in
               ("first_name", "last_name", "email", "company", "title", "country", "phone", "page", "message")}}
        router = Router(self.icp)
        router.load.update({k: v for k, v in self._open_load().items() if k in router.load})
        res = run([row], self.crm, icp=self.icp, router=router)
        r = res["results"][0]
        rec = self._store_lead(r, "forms", now)
        if r["draft"] and r["status"] in OPEN_STATES:   # a blocked draft still gets a sequence, to be edited
            taken = Q.booked(self.s.list("sequences", limit=100000))
            for seq in Q.plan([dict(r, status="pending_approval")], date.fromisoformat(now[:10]), int(self.s.setting("daily_cap")), taken):
                self.s.put("sequences", seq["lead"], seq, status="awaiting approval")
        self.audit.record("forms", "lead.received", f"lead:{lid}", {"submission": p["submission"], "score": r["score"]["score"],
                          "owner": r["route"]["owner"], "status": r["status"]}, role="Service")
        brief = {"id": lid, "email": email, "company": row["company"], "score": r["score"]["score"], "owner": r["route"]["owner"],
                 "status": r["status"], "due": (rec["sla"] or {}).get("due")}
        self.emit("lead.created", brief, key=lid)
        if r["score"]["hot"] and r["route"]["owner"]:
            self.emit("lead.hot", brief, key=lid)
            self.jobs.enqueue("slack.alert", {"key": f"hot:{lid}", "channel": self.s.setting("alert_channel"),
                                              "text": f"Hot lead {lid}: {row['first_name']} {row['last_name']} at {row['company']} (score {r['score']['score']}) "
                                                      f"for {r['route']['owner_name']}, answer by {(rec['sla'] or {}).get('due', '')[11:]} UTC"},
                              key=f"slack:hot:{lid}")
        return {"lead": lid, "status": r["status"], "score": r["score"]["score"], "owner": r["route"]["owner"]}

    def _batch_leads(self):
        return sum(1 for r in self.s.list("leads", limit=100000) if not r["id"].startswith("W-"))

    def leads(self, who, status=None, owner=None, hot=None, q=None, limit=50, offset=0):
        self.roles.require(who, "read")
        qq = (q or "").lower().split()

        def keep(r):
            if not r.get("lead"):
                return False
            if owner and (r["route"] or {}).get("owner") != owner:
                return False
            if hot is not None and bool(r["score"].get("hot")) != hot:
                return False
            text = " ".join([r["id"], r["lead"]["first_name"], r["lead"]["last_name"], r["lead"]["company"], r["lead"]["email"],
                             r["lead"]["title"], r["lead"]["message"]]).lower()
            return all(w in text for w in qq)
        pg = self.s.page("leads", status=status, where=keep, limit=min(int(limit), 200), offset=int(offset))
        pg["items"] = [{"id": r["id"], "name": f"{r['lead']['first_name']} {r['lead']['last_name']}", "company": r["lead"]["company"],
                        "email": r["lead"]["email"], "score": r["score"]["score"], "hot": r["score"]["hot"], "status": r["_status"],
                        "owner": (r["route"] or {}).get("owner"), "received_at": r.get("received_at"), "sla": r.get("sla"),
                        "responded_at": r.get("responded_at"), "version": r["_version"]} for r in pg["items"]]
        return pg

    def lead(self, who, lid):
        self.roles.require(who, "read")
        r = self.s.get("leads", lid)
        if r is None:
            raise KeyError(lid)
        return {k: v for k, v in r.items() if k != "_version"} | {"version": r["_version"]}

    # ---------- speed to lead ----------
    def check_sla(self):
        now = datetime.strptime(self._now_iso(), "%Y-%m-%dT%H:%M")
        load, reps = self._open_load(), self.icp["routing"]["reps"]
        out = []
        for row in self.s.list("leads", limit=100000):
            sla = row.get("sla")
            if not sla or row.get("responded_at") or row.get("escalated") or row["_status"] not in OPEN_STATES:
                continue
            if now <= datetime.strptime(sla["due"], "%Y-%m-%dT%H:%M"):
                continue
            rec = {k: v for k, v in row.items() if not k.startswith("_")}
            late = SP.business_minutes(datetime.strptime(sla["due"], "%Y-%m-%dT%H:%M"), now)
            sug = SP.suggest(rec["lead"], rec["route"]["owner"], reps, self.icp["routing"], load)
            rec["escalated"] = {"at": self._now_iso(), "late_minutes": late, "suggest": sug}
            self.s.put("leads", rec["id"], rec, status=row["_status"])
            name = f"{rec['lead']['first_name']} {rec['lead']['last_name']}"
            self.audit.record("system", "sla.breached", f"lead:{rec['id']}", {"owner": rec["route"]["owner"], "late_minutes": late,
                              "suggest": (sug or {}).get("rep")}, role="system")
            self.jobs.enqueue("slack.alert", {"key": f"sla:{rec['id']}", "channel": self.s.setting("alert_channel"),
                                              "text": f"{name} ({rec['lead']['company']}, score {rec['score']['score']}) has waited {late} min past the "
                                                      f"{sla['minutes']}-minute target with {rec['route']['owner_name'].rstrip('.')}."
                                                      + (f" {sug['name']} has room: reassign?" if sug else "")}, key=f"slack:sla:{rec['id']}")
            self.emit("sla.breached", {"lead": rec["id"], "owner": rec["route"]["owner"], "late_minutes": late,
                                       "suggest": (sug or {}).get("rep")}, key=rec["id"])
            out.append(rec["id"])
        return {"escalated": out}

    def reassign(self, who, lid, rep, expect_version=None):
        role = self._role(who)
        if not self.roles.can(who, "lead.reassign"):
            self._deny(who, "lead.reassign", f"lead:{lid}", f"{role} cannot reassign leads")
        reps = self.icp["routing"]["reps"]
        if rep not in reps:
            raise ValueError(f"unknown rep {rep}")
        row = self.s.get("leads", lid)
        if row is None:
            raise KeyError(lid)
        rec = {k: v for k, v in row.items() if not k.startswith("_")}
        old = rec["route"]["owner"]
        if old == rep:
            raise ValueError("already theirs")
        old_name = rec["route"]["owner_name"]
        rec["route"] = {"owner": rep, "owner_name": reps[rep]["name"], "reason": f"reassigned by {self.roles.user(who)['name']} from {old_name}"}
        self.s.put("leads", lid, rec, status=row["_status"], expect_version=expect_version)
        seq_row = self.s.get("sequences", lid)
        if seq_row:
            seq = {k: v for k, v in seq_row.items() if not k.startswith("_")}
            seq["owner"] = rep
            for st in seq["steps"]:
                st["body"] = st["body"].replace(old_name, reps[rep]["name"])
                st["problems"] = check_draft(st, rec["lead"])
            self.s.put("sequences", lid, seq, status=seq_row["_status"])
        self.adapters["hubspot"].call("contacts.update", email=rec["lead"]["email"], owner=rep)
        self.audit.record(who, "lead.reassigned", f"lead:{lid}", {"from": old, "to": rep}, role=role)
        return rec

    def speed(self):
        rows = [r for r in self.s.list("leads", limit=100000) if r.get("sla") or r.get("responded_at")]
        done = [r for r in rows if r.get("response_minutes") is not None]

        def med(xs):
            xs = sorted(xs)
            return xs[len(xs) // 2] if xs else None
        by_rep = {}
        for r in done:
            by_rep.setdefault(r["route"]["owner"], []).append(r["response_minutes"])
        return {"responded": len(done), "median_hot": med([r["response_minutes"] for r in done if r["score"]["hot"]]),
                "median_other": med([r["response_minutes"] for r in done if not r["score"]["hot"]]),
                "within_target": sum(1 for r in done if r["response_minutes"] <= r["sla"]["minutes"]),
                "breached": sum(1 for r in rows if r.get("escalated")),
                "by_rep": {k: {"median": med(v), "count": len(v)} for k, v in sorted(by_rep.items())}}

    # ---------- ICP tuning ----------
    def icp_analysis(self):
        a = T.analyse(self.history, self.icp)
        a["version"] = int(self.s.setting("icp_version") or 1)
        return a

    def icp_what_if(self, who, ids):
        self.roles.require(who, "read")
        props = [p for p in self.icp_analysis()["proposals"] if p["id"] in ids]
        new = T.apply(self.icp, props)
        leads = [r for r in self.s.list("leads", limit=100000) if r["_status"] in OPEN_STATES + ("nurture",)]
        return {"proposals": props, "changes": T.what_if(leads, new, score)}

    def apply_icp(self, who, ids, expect_version):
        role = self._role(who)
        if not self.roles.can(who, "icp.tune"):
            self._deny(who, "icp.tune", "icp", f"{role} cannot change the ICP")
        version = int(self.s.setting("icp_version") or 1)
        if expect_version != version:
            raise Conflict(f"the ICP is at version {version}; you reviewed version {expect_version}")
        props = [p for p in self.icp_analysis()["proposals"] if p["id"] in ids]
        if not props:
            raise ValueError("choose at least one proposed change")
        self.icp = T.apply(self.icp, props)
        self.s.set_setting("icp", self.icp)
        self.s.set_setting("icp_version", version + 1)
        changes = [{"id": p["id"], "from": p["from"], "to": p["to"]} for p in props]
        self.audit.record(who, "icp.changed", f"icp:v{version + 1}", {"changes": changes}, role=role)
        self.emit("icp.changed", {"version": version + 1, "changes": changes}, key=f"v{version + 1}")
        self.jobs.enqueue("leads.rescore", {"version": version + 1}, key=f"rescore:v{version + 1}")
        return {"version": version + 1, "changes": changes}

    def _rescore(self):
        changed = 0
        for row in self.s.list("leads", limit=100000):
            if row["_status"] not in OPEN_STATES or not row.get("lead"):
                continue
            rec = {k: v for k, v in row.items() if not k.startswith("_")}
            s2 = score(rec["lead"], rec.get("enrichment") or {}, self.icp, rec.get("existing_contact"))
            if s2["score"] != rec["score"]["score"]:
                rec["score_before"] = rec["score"]["score"]  # the response target set on arrival stays
                rec["score"] = s2
                self.s.put("leads", rec["id"], rec, status=row["_status"])
                changed += 1
        return {"rescored": changed}

    # ---------- outgoing webhooks, keys, exports ----------
    def subscribe(self, who, url, events):
        self.roles.require(who, "webhooks.manage")
        if not url.startswith("https://"):
            raise ValueError("webhook URLs must use https")
        bad = [e for e in events if e not in EVENTS]
        if bad or not events:
            raise ValueError(f"unknown events {bad}; choose from {list(EVENTS)}")
        secret = "whsec_" + self.keys.token(18)
        cur = self.s.x("INSERT INTO subscriptions (url, events, secret, created_by, created_at) VALUES (?,?,?,?,?)",
                       (url, json.dumps(sorted(events)), secret, who, self.s.clock()))
        self.audit.record(who, "webhook.subscribed", f"subscription:{cur.lastrowid}", {"url": url, "events": sorted(events)}, role=self._role(who))
        return {"id": cur.lastrowid, "url": url, "events": sorted(events), "secret": secret}

    def unsubscribe(self, who, sub_id):
        self.roles.require(who, "webhooks.manage")
        if self.s.x("UPDATE subscriptions SET disabled_at=? WHERE id=? AND disabled_at IS NULL", (self.s.clock(), sub_id)).rowcount != 1:
            raise KeyError(sub_id)
        self.audit.record(who, "webhook.unsubscribed", f"subscription:{sub_id}", {}, role=self._role(who))

    def subscriptions(self):
        return [dict(r, events=json.loads(r["events"]), secret=r["secret"][:9] + "…") for r in self.s.x("SELECT * FROM subscriptions ORDER BY id")]

    def emit(self, event, data, key):
        for sub in self.s.x("SELECT id, events FROM subscriptions WHERE disabled_at IS NULL").fetchall():
            if event in json.loads(sub["events"]):
                eid = f"{event}:{key}"
                self.jobs.enqueue("webhook.deliver", {"sub": sub["id"], "event": event, "id": eid, "data": data},
                                  key=f"wh:{sub['id']}:{eid}", max_attempts=5)

    def create_key(self, who, user, label):
        self.roles.require(who, "keys.manage")
        k = self.keys.create(user, label, who)
        self.audit.record(who, "key.created", f"key:{k['id']}", {"user": user, "label": label}, role=self._role(who))
        return k

    def revoke_key(self, who, key_id):
        self.roles.require(who, "keys.manage")
        if not self.keys.revoke(key_id):
            raise KeyError(key_id)
        self.audit.record(who, "key.revoked", f"key:{key_id}", {}, role=self._role(who))

    def export_csv(self, who, what):
        role = self._role(who)
        if not self.roles.can(who, "export"):
            self._deny(who, "export", f"export:{what}", f"{role} cannot export")
        if what == "leads":
            rows = [{"id": r["id"], "email": r["lead"]["email"], "name": f"{r['lead']['first_name']} {r['lead']['last_name']}",
                     "company": r["lead"]["company"], "score": r["score"]["score"], "status": r["_status"], "owner": (r["route"] or {}).get("owner") or "",
                     "received_at": r.get("received_at") or "", "responded_at": r.get("responded_at") or "",
                     "response_minutes": r.get("response_minutes", ""), "reasons": "; ".join(f"{p['label']} {p['points']:+d}" for p in r["score"]["parts"])}
                    for r in self.s.list("leads", limit=100000) if r.get("lead")]
        elif what == "sequences":
            rows = [{"lead": r["lead"], "email": r["email"], "owner": r["owner"], "state": r["state"],
                     "steps_sent": sum(st["state"] == "sent" for st in r["steps"]), "approved_by": r.get("approved_by") or ""}
                    for r in self.s.list("sequences", limit=100000)]
        elif what == "audit":
            rows = [{k: e[k] for k in ("seq", "actor", "role", "action", "target")} for e in self.audit.entries(limit=100000)]
        else:
            raise KeyError(what)
        self.audit.record(who, "export", f"export:{what}", {"rows": len(rows)}, role=role)
        buf = io.StringIO()
        if rows:
            w = csv.DictWriter(buf, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        return buf.getvalue()

    def schedule(self):
        """The worker's tick: the speed-to-lead check every five minutes (idempotent per slot)."""
        now = self.s.clock()
        self.jobs.enqueue("sla.check", {}, key=time.strftime("sla:%Y-%m-%dT%H:", time.gmtime(now)) + f"{int(now // 60 % 60) // 5 * 5:02d}")

    # ---------- sequences ----------
    def edit_step(self, who, seq_id, n, subject, body, expect_version=None):
        """Fix a draft step by hand; the same checks run again before it can be approved."""
        role = self._role(who)
        if not self.roles.can(who, "sequence.edit"):
            self._deny(who, "sequence.edit", f"seq:{seq_id}", f"{role} cannot edit sequences")
        row = self.s.get("sequences", seq_id)
        if row is None:
            raise KeyError(seq_id)
        seq = {k: v for k, v in row.items() if not k.startswith("_")}
        if seq["owner"] != who and not self.roles.can(who, "sequence.approve_any"):
            self._deny(who, "sequence.edit", f"seq:{seq_id}", f"owned by {seq['owner']}; only the owner or a sales manager edits")
        if seq["state"] != "awaiting approval":
            raise ValueError(f"sequence is {seq['state']}: approved text can't change")
        if not 1 <= int(n) <= len(seq["steps"]):
            raise KeyError(n)
        lead = self.s.get("leads", seq_id)
        st = seq["steps"][int(n) - 1]
        st.update({"subject": subject, "body": body})
        st["problems"] = check_draft(st, lead["lead"])
        version = self.s.put("sequences", seq_id, seq, status=row["_status"], expect_version=expect_version)
        if int(n) == 1:
            rec = {k: v for k, v in lead.items() if not k.startswith("_")}
            rec["draft"], rec["draft_problems"] = {"subject": subject, "body": body}, st["problems"]
            status = "needs_edit" if st["problems"] else "pending_approval"
            rec["status"] = status
            self.s.put("leads", seq_id, rec, status=status)
        self.audit.record(who, "sequence.edited", f"seq:{seq_id}", {"step": int(n), "problems": st["problems"]}, role=role)
        return dict(seq, version=version)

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
        lead = self.s.get("leads", seq_id)
        if lead and not lead.get("responded_at"):
            rec = {k: v for k, v in lead.items() if not k.startswith("_")}
            rec["responded_at"] = self._now_iso()
            rec["response_minutes"] = SP.business_minutes(datetime.strptime(rec["received_at"], "%Y-%m-%dT%H:%M"),
                                                          datetime.strptime(rec["responded_at"], "%Y-%m-%dT%H:%M")) if rec.get("received_at") else None
            self.s.put("leads", seq_id, rec, status="approved")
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
    def webhook(self, body: bytes, signature: str, timestamp=None):
        why = verify(self.s.setting("webhook_secret"), timestamp, body, signature, self.s.clock(), int(self.s.setting("webhook_tolerance_seconds")))
        if why:
            self.hooks.log("mailbox", None, "rejected", why)
            self.audit.record("webhook", "webhook.rejected", "events", {"why": why}, role="Service")
            raise PermissionError(why)
        ev = json.loads(body)
        if not self.hooks.once("mailbox", event_id("mailbox", ev, body)):
            return {"stopped": None, "duplicate": True}
        at = time.strftime("%Y-%m-%d %H:%M", time.gmtime(self.s.clock()))
        for row in self.s.list("sequences"):
            if row["email"] == ev["email"] and row["_status"] in ("active", "awaiting approval"):
                seq = Q.stop(self._seq(row["lead"]), ev["type"], at)
                for st in seq["steps"]:
                    if st["state"] == "queued":
                        st["state"] = "cancelled"
                self.s.put("sequences", row["lead"], seq, status="stopped")
                self.audit.record("webhook", "sequence.stopped", f"seq:{row['lead']}", {"event": ev["type"], "lead": ev["email"]}, role="Service")
                self.emit("sequence.stopped", {"lead": row["lead"], "event": ev["type"], "email": ev["email"]}, key=row["lead"])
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
        if key in LIMITS:
            lo, hi = LIMITS[key]
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise ValueError(f"{key} must be a whole number")
            if not lo <= value <= hi:
                raise ValueError(f"{key} must be between {lo} and {hi}")
        old = self.s.setting(key)
        self.s.set_setting(key, value)
        self.audit.record(who, "settings.changed", key, {"old": "(hidden)" if "secret" in key else old, "new": "(hidden)" if "secret" in key else value}, role=role)

    def integrations(self):
        return [dict(a.status(), key=k, needs=ENV[k]) for k, a in self.adapters.items()]

    def snapshot(self):
        clean = lambda r: {k: v for k, v in r.items() if k != "_version"}  # noqa: E731
        settings = {k: ("(set)" if "secret" in k else self.s.setting(k)) for k in DEFAULT_SETTINGS}
        settings["icp_version"] = int(self.s.setting("icp_version") or 1)
        return {"sequences": [clean(r) for r in self.s.list("sequences")], "issues": [clean(r) for r in self.s.list("issues")],
                "batches": [clean(r) for r in self.s.list("batches")], "jobs": self.jobs.list(limit=300), "job_counts": self.jobs.counts(),
                "audit": self.audit.entries(limit=300), "audit_ok": self.audit.verify(), "integrations": self.integrations(),
                "roles": self.roles.matrix(), "users": self.roles.users, "settings": settings,
                "leads": [clean(r) for r in self.s.list("leads", limit=100000)], "speed": self.speed(), "icp_analysis": self.icp_analysis(),
                "icp": self.icp, "keys": self.keys.list(), "subscriptions": self.subscriptions(), "webhook_events": self.hooks.recent(100),
                "alerts": [dict(c) for c in self.adapters["slack"].calls], "deliveries": [dict(c) for c in self.adapters["webhooks"].calls],
                "limits": {k: list(v) for k, v in LIMITS.items()}, "event_types": list(EVENTS), "schema_version": self.s.schema_version(),
                "desk_view": getattr(self, "desk_view", None)}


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
    for k in sorted(seqs, key=lambda k: -seqs[k]["score"]):   # the reps work the queue hottest first
        if k == leave:
            continue
        owner = seqs[k]["owner"]
        svc.approve(owner if owner in ("amira", "jordan", "mateo") else "nora", k)
        tick(80)
        svc.schedule()
        svc.jobs.run_due()
    clock[0] = 1794816000.0 + 3600  # 09:00 UTC
    svc.adapters["gmail"].fail_next(2, ConnectionError("Gmail 429: user-rate limit exceeded"))
    for _ in range(14):
        svc.dispatch()
        svc.schedule()
        svc.jobs.run_due()
        tick(1800)
    def event(ev):
        body = json.dumps(ev).encode()
        ts = int(clock[0])
        return body, sign(svc.s.setting("webhook_secret"), ts, body), ts
    replied = event({"id": "evt_8812", "type": "replied", "email": "ella.moreno@pebbleworks.example"})
    svc.webhook(*replied)
    svc.webhook(*replied)                                     # Gmail's push retried: handled once
    try:
        forged = json.dumps({"type": "unsubscribed", "email": "oliver.grant@glasswing.example"}).encode()
        svc.webhook(forged, "0" * 64, int(clock[0]))
    except PermissionError as e:
        log.info("webhook rejected", extra={"ctx": {"why": str(e)}})
    stale = event({"id": "evt_8790", "type": "unsubscribed", "email": "oliver.grant@glasswing.example"})
    tick(900)
    try:
        svc.webhook(*stale)                                   # captured and replayed 15 minutes later
    except PermissionError as e:
        log.info("webhook rejected", extra={"ctx": {"why": str(e)}})
    svc.webhook(*event({"id": "evt_8815", "type": "meeting_booked", "email": "tom@tallyfold.example"}))

    tick(3 * 86400 - 14 * 1800 - 900)  # Thursday 09:00 UTC: follow-ups are due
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
    friday(svc, clock, tick)
    return svc


WEB_LEADS = [  # Friday 20 November: web forms and chat, as they arrive (UTC)
    ("09:04", "sub_51a", {"first_name": "Hana", "last_name": "Novak", "email": "hana.novak@quillpay.example", "company": "Quillpay",
                          "title": "VP Revenue Operations", "country": "CZ", "page": "demo", "message": "We need routing for 3 regions before January.", "source": "webform"}),
    ("09:20", "sub_51b", {"first_name": "Theo", "last_name": "Carter", "email": "theo.carter@stoneline.example", "company": "Stoneline Health",
                          "title": "Chief Operating Officer", "country": "US", "page": "pricing", "message": "Comparing three vendors.", "source": "webform"}),
    ("09:20", "sub_51b", {"first_name": "Theo", "last_name": "Carter", "email": "theo.carter@stoneline.example", "company": "Stoneline Health",
                          "title": "Chief Operating Officer", "country": "US", "page": "pricing", "message": "Comparing three vendors.", "source": "webform"}),
    ("10:02", "sub_51c", {"first_name": "Elif", "last_name": "Yilmaz", "email": "elif@harbourlane.example", "company": "Harbourlane",
                          "title": "Head of Sales Operations", "country": "NL", "page": "pricing", "message": "Pricing for 40 seats?", "source": "chat"}),
    ("10:40", "sub_51d", {"first_name": "Owen", "last_name": "Pratt", "email": "owen.pratt@birchmetrics.example", "company": "Birchmetrics",
                          "title": "Director of Growth", "country": "GB", "page": "webinar", "message": "", "source": "webinar"}),
    ("11:05", "sub_51e", {"first_name": "Hana", "last_name": "Novak", "email": "Hana.Novak+chat@quillpay.example", "company": "Quillpay",
                          "title": "VP RevOps", "country": "CZ", "page": "demo", "message": "Can we start with EMEA only?", "source": "chat"}),
    ("11:15", "sub_51f", {"first_name": "Ruth", "last_name": "Adeyemi", "email": "ruth.adeyemi@calderbank.example", "company": "Calderbank",
                          "title": "VP Sales", "country": "US", "page": "demo", "message": "Book a demo for our SDR team.", "source": "webform"}),
]


def friday(svc, clock, tick):
    """Friday 20 November: leads one at a time from the website and chat, a response clock on each, an SDR who
    fixes a blocked draft, a hot lead that waits too long and is reassigned by the manager, and RevOps
    tuning the ICP from last quarter's outcomes."""
    rnd = random.Random(7)  # the recorded demo is rebuilt in CI and must come out the same
    svc.keys.token = lambda n: base64.urlsafe_b64encode(bytes(rnd.randrange(256) for _ in range(n))).rstrip(b"=").decode()
    form_key = svc.create_key("raf", "forms", "Website forms and chat widget")
    old = svc.create_key("raf", "ivy", "BI dashboard (replaced)")
    svc.revoke_key("raf", old["id"])
    svc.subscribe("raf", "https://hooks.northwind-sales.example/relay", list(EVENTS))
    svc.adapters["webhooks"].failing["https://hooks.northwind-sales.example/relay"] = 1
    clock[0] = 1795161600.0 + 3600  # 2026-11-20 09:00 UTC
    start = clock[0]
    t = lambda hm: start + (int(hm[:2]) - 9) * 3600 + int(hm[3:]) * 60  # noqa: E731
    plan = sorted([(t(hm), "form", (sub, form)) for hm, sub, form in WEB_LEADS], key=lambda x: x[0])
    acted = set()

    def step(now):
        """What the reps do, minute by minute (decided by the demo script, checked by the service)."""
        for row in svc.s.list("leads", limit=1000):
            lid = row["id"]
            if not lid.startswith("W-") or lid in acted:
                continue
            mins = (now - calendar.timegm(time.strptime(row["received_at"], "%Y-%m-%dT%H:%M"))) / 60
            owner = (row["route"] or {}).get("owner")
            seq = svc.s.get("sequences", lid)
            if not seq or not owner:
                continue
            name = row["lead"]["first_name"]
            if name == "Hana" and mins >= 6:
                svc.approve(owner, lid)
                acted.add(lid)
            elif name == "Elif" and mins >= 22:
                st = seq["steps"][0]
                body = st["body"].replace("40 seats", "your team").replace("save 30%", "save time")
                svc.edit_step(owner, lid, 1, st["subject"], body, expect_version=seq["_version"])
                svc.approve(owner, lid)
                acted.add(lid)
            elif name == "Owen" and mins >= 95:
                svc.approve(owner, lid)
                acted.add(lid)
            elif name == "Ruth" and row.get("escalated") and mins >= 28:
                sug = row["escalated"]["suggest"]
                svc.reassign("nora", lid, sug["rep"], expect_version=row["_version"])
                svc.approve(sug["rep"] if sug["rep"] in ("amira", "jordan", "mateo") else "nora", lid)
                acted.add(lid)

    i = 0
    while clock[0] < start + 3.5 * 3600:
        while i < len(plan) and plan[i][0] <= clock[0]:
            sub, form = plan[i][2]
            svc.intake("forms", form, sub)
            i += 1
        svc.schedule()
        svc.jobs.run_due()
        step(clock[0])
        if abs(clock[0] - (start + 2 * 3600 + 40 * 60)) < 1:  # 11:40: what the desk looks like
            svc.desk_view = {"at": svc._now_iso(), "leads": [r["id"] for r in svc.s.list("leads", limit=1000)
                                                              if r["_status"] in OPEN_STATES or r["id"].startswith("W-")]}
        tick(60)
    svc.jobs.run_due()
    # 12:30: RevOps reviews last quarter's outcomes and applies two of the three proposals
    a = svc.icp_analysis()
    pick = [p["id"] for p in a["proposals"] if p["factor"] in ("industry", "intent")]
    svc.icp_what_if("raf", pick)
    try:
        svc.apply_icp("amira", pick, a["version"])
    except Forbidden as e:
        log.info("icp change refused", extra={"ctx": {"who": "amira", "why": str(e)}})
    svc.apply_icp("raf", pick, a["version"])
    tick(120)
    svc.jobs.run_due()
    tick(600)
    svc.jobs.run_due()
    return form_key
