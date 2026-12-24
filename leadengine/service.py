"""The service around the lead engine: batches, sequences, mailbox events and CRM reconciliation as
background jobs, with roles and a hash-chained audit log.

A batch is keyed by the file's hash, so a CSV uploaded twice runs once; the CRM write inside it is
an upsert by email, so a retry after a HubSpot rate limit changes nothing that was already written.
Every send is claimed in an outbox table (email + step) before it leaves, so a retry never mails twice. Reply, meeting,
unsubscribe and bounce events arrive on a signed webhook and stop the sequence at once. A job that
keeps failing lands in the error queue, where RevOps retries or drops it.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta, timezone

from . import gate as G
from . import normalize as N
from . import reconcile as RC
from . import sequences as Q
from . import speed as SP
from . import tuning as T
from .crm import StoreCRM
from .desk import LIVE, OPEN_STATES, UNDO_SECONDS, DeskMixin, text_hash
from .dedupe import INTENT_RANK, load_rows
from .drafts import BANNED, MAX_WORDS, ReplayDrafter
from .drafts import check as check_draft
from .pipeline import ROOT, run
from .platform.access import ApiKeys, RateLimit, WebhookLog, event_id, sign, verify
from .platform import csvsafe, outbound
from .platform.adapters import Mock
from .platform.audit import Audit
from .platform.auth import Forbidden, Roles
from .platform.jobs import Jobs, Permanent
from .platform.store import Conflict, Store, atomic, bare
from .qualify import load_icp, score
from .sync import FIELDS, SyncMixin
from .teamops import TeamMixin

log = logging.getLogger("leads")

PERMISSIONS = {
    "batch.run": ["RevOps admin", "Service"],
    "sequence.approve": ["SDR", "Sales manager"],
    "sequence.approve_any": ["Sales manager"],
    "sequence.stop": ["SDR", "Sales manager", "RevOps admin"],
    "sequence.stop_any": ["Sales manager", "RevOps admin"],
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
    "reply.handle": ["SDR", "Sales manager"],
    "suppress.add": ["SDR", "Sales manager", "RevOps admin"],
    "suppress.lift": ["Sales manager", "RevOps admin"],
    "team.edit": ["Sales manager"],
    "crm.resolve": ["Sales manager", "RevOps admin"],
    "read": ["SDR", "Sales manager", "RevOps admin", "Viewer"],
}
USERS = {"amira": {"name": "Amira Hadzic", "role": "SDR"}, "jordan": {"name": "Jordan Tate", "role": "SDR"},
         "luka": {"name": "Luka Petrov", "role": "SDR"}, "priya": {"name": "Priya Shah", "role": "SDR"},
         "mateo": {"name": "Mateo Ruiz", "role": "SDR"}, "nora": {"name": "Nora Lindqvist", "role": "Sales manager"},
         "raf": {"name": "Rafael Costa", "role": "RevOps admin"}, "ivy": {"name": "Ivy Chen", "role": "Viewer"},
         "forms": {"name": "Web forms (service account)", "role": "Service"}}
DEFAULT_SETTINGS = {"daily_cap": Q.DAILY_CAP, "max_attempts": 4, "webhook_secret": "demo-secret-not-a-real-key",
                    "sla_hot_minutes": 15, "sla_minutes": 240, "webhook_tolerance_seconds": 300, "rate_per_minute": 120,
                    "sla_reply_minutes": 30, "handling_minutes": 3, "company_week_max": 4, "opt_in_countries": "DE", "alert_channel": "#sales-leads"}
LIMITS = {"sla_reply_minutes": (5, 480), "handling_minutes": (1, 120), "company_week_max": (1, 50), "daily_cap": (1, 200), "max_attempts": (1, 8), "sla_hot_minutes": (5, 240), "sla_minutes": (15, 2400),
          "webhook_tolerance_seconds": (30, 3600), "rate_per_minute": (10, 10000)}
EVENTS = ("lead.created", "lead.hot", "reply.received", "sequence.stopped", "sla.breached", "icp.changed")
FORM = {"email": 254, "first_name": 80, "last_name": 80, "company": 120, "title": 120, "country": 2, "phone": 40, "page": 40,
        "message": 4000, "source": 40}  # longest value accepted per field
EMAIL = re.compile(r"[^@\s<>\"',;:()\\]{1,64}@(?:[a-z0-9-]{1,63}\.)+[a-z]{2,24}", re.I | re.ASCII)
MAX_ROWS = 5000
ENV = {"hubspot": ["HUBSPOT_TOKEN"], "gmail": ["GMAIL_CLIENT_ID", "GMAIL_REFRESH_TOKEN"], "claude": ["ANTHROPIC_API_KEY"],
       "calendar": ["CALENDLY_WEBHOOK_SECRET"], "enrichment": ["CLEARBIT_KEY or APOLLO_KEY"], "slack": ["SLACK_BOT_TOKEN"],
       "webhooks": ["(per subscription)"]}


def clean_form(form):
    """A lead as it may be stored: known fields, text only, bounded, no control characters, a real address."""
    if not isinstance(form, dict):
        raise ValueError("a lead must be a JSON object")
    out = {}
    for k, longest in FORM.items():
        v = form.get(k)
        if v is None:
            v = ""
        if not isinstance(v, str):
            raise ValueError(f"{k} must be text")
        v = "".join(c for c in v if ord(c) >= 32 or (k == "message" and c == "\n")).strip()
        v = N.country(v) if k == "country" else v
        if len(v) > longest:
            raise ValueError(f"{k} is longer than {longest} characters")
        out[k] = v
    missing = [k for k in ("email", "first_name") if not out[k]]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")
    if not EMAIL.fullmatch(out["email"]):
        raise ValueError("email is not a valid address")
    out["source"] = out["source"] or "webform"
    return out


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
        if os.environ.get("PRODUCT_LIVE") == "1":
            self.calls.append({"op": op, "url": url})
            return outbound.post(url, kw["body"], kw["headers"])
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


class Service(DeskMixin, TeamMixin, SyncMixin):
    def __init__(self, store=None, crm=None, bounce=()):
        self.s = store or Store()
        self.audit = Audit(self.s)
        self.jobs = Jobs(self.s, self.audit, base_delay=60)
        self.roles = Roles(USERS, PERMISSIONS)
        self.crm = crm or StoreCRM(self.s, ROOT / "data" / "crm_seed.json")
        self.adapters = {"hubspot": Mock("HubSpot CRM"), "gmail": Outbox("Gmail (rep mailboxes)", bounce),
                         "claude": Mock("Drafts (sample text)"), "calendar": Mock("Calendly webhooks"), "enrichment": Mock("Firmographics (file)"),
                         "slack": Idem("Slack", "MSG"), "webhooks": Outbound("Outgoing webhooks")}
        self.keys = ApiKeys(self.s, self.roles)
        self.hooks = WebhookLog(self.s)
        self.limits = RateLimit(self.s.clock, per_minute=120)
        self.allow_user_header = False
        self.demo = False
        self.history = T.history()
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) is None:
                self.s.set_setting(k, v)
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

        @self.jobs.handler("reply.send")
        def reply(p, job):
            return self._send_answer(p["reply"])

        @self.jobs.handler("crm.sync")
        def sync(p, job):
            out = self._sync()
            return {**out, "issues": self._reconcile()["issues"]}

        @self.jobs.handler("crm.push")
        def push(p, job):
            self.adapters["hubspot"].call("contacts.update", email=p["email"], properties={p["field"]: p["value"]})
            return {"pushed": p["field"]}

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

    @property
    def icp(self):
        """Read from the store every time: the worker must score with the version RevOps just applied in the API."""
        return self.s.setting("icp") or load_icp()

    def _role(self, who):
        return self.roles.user(who)["role"]

    def _deny(self, who, action, target, why):
        self.audit.record(who, "denied", target, {"action": action, "why": why}, role=self._role(who))
        raise Forbidden(why)

    # ---------- batches ----------
    def ingest(self, who, csv_text, source, start):
        self.roles.require(who, "batch.run")
        if not isinstance(csv_text, str) or not csv_text.strip():
            raise ValueError("csv must be the text of a CSV file")
        try:
            date.fromisoformat(start)
        except (TypeError, ValueError):
            raise ValueError("start must be a date like 2026-11-16")
        rows = load_rows(None, text=csv_text)
        if not isinstance(source, str):
            raise ValueError("source must be text")
        if not rows or "email" not in rows[0]:
            raise ValueError("the file needs a header row with an email column")
        if len(rows) > MAX_ROWS:
            raise ValueError(f"{len(rows)} rows; the limit is {MAX_ROWS} per file")
        key = hashlib.sha256(csv_text.encode()).hexdigest()[:12]
        job = self.jobs.enqueue("batch.run", {"batch": key, "source": source, "csv": csv_text, "start": start},
                                key=f"batch:{key}", max_attempts=self.s.setting("max_attempts"))
        self.audit.record(who, "batch.duplicate" if job["duplicate"] else "batch.queued", f"batch:{key}", {"source": source}, role=self._role(who))
        return {"batch": key, **job}

    def _batch(self, p):
        self.adapters["hubspot"].call("contacts.batch_upsert", batch=p["batch"])   # a 429 here retries the whole batch safely
        return self._store_batch(p)

    @atomic
    def _store_batch(self, p):
        rows = []
        for i, raw in enumerate(load_rows(None, text=p["csv"])):
            row = {k: (raw.get(k) or "") for k in ("id", "created_at", *FORM)}
            rows.append({**row, "id": re.sub(r"[^A-Za-z0-9]+", "-", row["id"]).strip("-")[:40] or f"I-{p['batch'][:4]}-{i + 1}", "source": row["source"] or "csv_import"})
        stored = {r["lead"]["email"]: r for r in self.s.list("leads") if r.get("lead")}
        res = run([r for r in rows if EMAIL.fullmatch(r["email"].strip())], self.crm, icp=self.icp, router=self._router())
        res["summary"].update(rows=len(rows), skipped=len(rows) - res["summary"]["rows"])
        fresh, merged = [], 0
        for r in res["results"]:
            old = stored.get(r["lead"]["email"])
            if old:                                        # known from an earlier file or form: one person stays one lead
                self._merge(bare(old), old["_status"], ", ".join(r["merged"]), r["lead"], f"file {p['batch']}")
                self._second_look(old["id"])
                merged += 1
                continue
            r["id"] = self._free_id(r["id"], p["batch"][:4])   # another row or file used this id for someone else
            self._store_lead(r, p["batch"], self._now_iso())
            fresh.append(r)
        planned = self._plan(fresh, date.fromisoformat(p["start"]))
        self.s.put("batches", p["batch"], {"id": p["batch"], "source": p["source"], "summary": res["summary"], "sequences": planned,
                                           "known": merged}, status="done")
        return {"crm": res["summary"]["crm"], "sequences": planned}

    def _plan(self, results, start):
        """Sequences to approve. A blocked draft gets one too: a person edits it, the checks run again."""
        ready = [dict(r, status="pending_approval") for r in results if r["draft"] and r["status"] in OPEN_STATES]
        seqs = Q.plan(ready, start, int(self.s.setting("daily_cap")), Q.booked(self.s.list("sequences")))
        for seq in seqs:
            self.s.put("sequences", seq["lead"], seq, status="awaiting approval")
        return len(seqs)

    def _merge(self, rec, status, ref, lead, how):
        """A known person wrote again: keep one lead, add what is new, never blank out what is there."""
        rec["merged"] = (rec.get("merged") or [rec["id"]]) + [ref]
        rec["merge_reasons"] = (rec.get("merge_reasons") or []) + [f"{ref} merged into {rec['id']}: same email after normalisation ({how})"]
        old = rec["lead"]
        old["sources"] = sorted(set(old["sources"]) | set(lead["sources"]))
        if lead["message"]:
            old["message"] = " / ".join(dict.fromkeys(m for m in (old["message"], lead["message"]) if m))
        for k in ("title", "phone", "country"):
            old[k] = lead[k] or old[k]
        for k in ("last_name", "company"):
            old[k] = old[k] or lead.get(k, "")
        old["page"] = max(old["page"], lead.get("page", ""), key=lambda v: INTENT_RANK.get(v, 0))
        self.s.put("leads", rec["id"], rec, status=status)

    def _free_id(self, want, tag):
        lid, n = want, 1
        while self.s.get("leads", lid):
            lid, n = f"{want}-{tag}" + (f"-{n}" if n > 1 else ""), n + 1
        return lid

    def _second_look(self, lid):
        """Someone we had put aside wrote again. What they say now may make them worth an answer; the clock starts now."""
        row = self.s.get("leads", lid)
        if row["_status"] not in ("nurture", "disqualified"):
            return None
        rec, email = bare(row), row["lead"]["email"]
        rec["score"] = score(rec["lead"], rec.get("enrichment") or {}, self.icp, self.crm.contacts.get(email))
        if not rec["score"]["qualified"]:
            self.s.put("leads", lid, rec, status=row["_status"])
            return None
        rec = self._place(rec, self._now_iso())
        self.audit.record("system", "lead.qualified", f"lead:{lid}", {"score": rec["score"]["score"], "owner": rec["route"]["owner"]}, role="system")
        return rec

    def _place(self, rec, received_at, route=None):
        """An owner, a draft and a sequence for a lead that had none. Without room it waits in the queue."""
        lead = rec["lead"]
        route = route or self._router().route(lead, rec["score"], None, G.domain_of(lead["email"]))
        draft = ReplayDrafter().draft({**lead, "id": rec["id"]}, route) if route["owner"] else None
        problems = check_draft(draft, lead) if draft else []
        rec.update(route=route, draft=draft, draft_problems=problems, status="queued" if not draft else "needs_edit" if problems else "pending_approval")
        out = self._store_lead(rec, rec["batch"], received_at)
        contact = self.crm.contacts.get(lead["email"])
        if route["owner"] and contact and not contact.get("owner"):
            self.crm.contacts[lead["email"]] = {**contact, "owner": route["owner"]}
            self._agree(lead["email"])
        self._plan([rec], self._today())
        return out

    # ---------- single leads (web forms, chat) ----------
    def _now_iso(self):
        return time.strftime("%Y-%m-%dT%H:%M", time.gmtime(self.s.clock()))

    def _store_lead(self, r, batch, received_at):
        tgt = SP.target(r["score"], int(self.s.setting("sla_hot_minutes")), int(self.s.setting("sla_minutes")))
        due = SP.due(datetime.strptime(received_at, "%Y-%m-%dT%H:%M"), tgt, r["lead"]["country"]).strftime("%Y-%m-%dT%H:%M") if tgt and r["route"]["owner"] and r["status"] in OPEN_STATES else None
        rec = {"batch": batch, "received_at": received_at, "sla": {"minutes": tgt, "due": due} if due else None,
               **{k: r.get(k) for k in ("id", "lead", "score", "route", "crm", "status", "draft", "draft_problems", "enrichment",
                                        "existing_contact", "merged", "merge_reasons")},
               **{k: r[k] for k in ("consent", "lifecycle") if r.get(k)}}
        self.s.put("leads", r["id"], rec, status=r["status"])
        if r["crm"]:
            self._agree(r["lead"]["email"])
        return rec

    def _open_load(self):
        load = {}
        for row in self.s.list("leads"):
            if row["_status"] in OPEN_STATES and not row.get("responded_at") and row["route"].get("owner"):
                load[row["route"]["owner"]] = load.get(row["route"]["owner"], 0) + 1
        return load

    def intake(self, who, form, submission_id):
        """One web-form or chat lead. The submission id makes a form retry a no-op."""
        self.roles.require(who, "lead.intake")
        form = clean_form(form)
        if not isinstance(submission_id, str) or not 1 <= len(submission_id) <= 200:
            raise ValueError("the submission id must be 1 to 200 characters")
        job = self.jobs.enqueue("lead.intake", {"form": form, "submission": submission_id, "by": who}, key=f"form:{submission_id}",
                                max_attempts=int(self.s.setting("max_attempts")))
        if job["duplicate"] and self.jobs.get(job["id"])["payload"]["form"] != form:
            raise Conflict(f"submission {submission_id} was already used for a different lead")
        return {"submission": submission_id, **job}

    @atomic
    def _intake(self, p):
        form, now = p["form"], self._now_iso()
        email = N.email(form["email"])
        for row in self.s.list("leads"):
            if row.get("lead") and row["lead"]["email"] == email:
                lead = {**form, "sources": [form["source"]], "phone": N.phone(form["phone"], form["country"])}
                self._merge(bare(row), row["_status"], p["submission"], lead, repr(form["email"]))
                self.audit.record("forms", "lead.merged", f"lead:{row['id']}", {"submission": p["submission"]}, role="Service")
                again = self._second_look(row["id"])
                if again:
                    self._announce(again)
                elif row["_status"] not in OPEN_STATES and (row.get("route") or {}).get("owner") and form["message"]:
                    self._reply(self.s.get("leads", row["id"]), form["message"], f"New {form['source']} message", ask=True)
                return {"merged_into": row["id"]}
        n = sum(self.s.counts("leads").values())
        lid = self._free_id(f"W-{201 + n - self._batch_leads()}", "web")
        row = {"id": lid, "created_at": now + ":00Z", **form}
        res = run([row], self.crm, icp=self.icp, router=self._router())
        r = res["results"][0]
        rec = self._store_lead(r, "forms", now)
        self._plan([r], date.fromisoformat(now[:10]))
        self.audit.record("forms", "lead.received", f"lead:{lid}", {"submission": p["submission"], "score": r["score"]["score"],
                          "owner": r["route"]["owner"], "status": r["status"]}, role="Service")
        self._announce(rec)
        return {"lead": lid, "status": r["status"], "score": r["score"]["score"], "owner": r["route"]["owner"]}

    def _announce(self, r):
        lid, lead, due = r["id"], r["lead"], (r["sla"] or {}).get("due")
        brief = {"id": lid, "email": lead["email"], "company": lead["company"], "score": r["score"]["score"], "owner": r["route"]["owner"], "status": r["status"], "due": due}
        self.emit("lead.created", brief, key=lid)
        if r["score"]["hot"] and r["route"]["owner"]:
            self.emit("lead.hot", brief, key=lid)
            self.jobs.enqueue("slack.alert", {"key": f"hot:{lid}", "channel": self.s.setting("alert_channel"),
                                              "text": f"Hot lead {lid}: {lead['first_name']} {lead['last_name']} at {lead['company']} (score {r['score']['score']}) "
                                                      f"for {r['route']['owner_name']}, answer by {(due or '')[11:]} UTC"},
                              key=f"slack:hot:{lid}")

    def _batch_leads(self):
        return sum(1 for r in self.s.list("leads") if not r["id"].startswith("W-"))

    def leads(self, who, status=None, owner=None, hot=None, q=None, limit=50, offset=0):
        self.roles.require(who, "read")
        limit, offset = max(1, min(int(limit), 200)), max(0, int(offset))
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
        pg = self.s.page("leads", status=status, where=keep, limit=limit, offset=offset)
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
    @atomic
    def check_sla(self):
        now = datetime.strptime(self._now_iso(), "%Y-%m-%dT%H:%M")
        load, given = self._open_load(), self._given()
        out = []
        for row in self.s.list("leads"):
            sla = row.get("sla")
            if not sla or row.get("responded_at") or row.get("escalated") or row["_status"] not in OPEN_STATES:
                continue
            if now <= datetime.strptime(sla["due"], "%Y-%m-%dT%H:%M"):
                continue
            rec = {k: v for k, v in row.items() if not k.startswith("_")}
            late = SP.business_minutes(datetime.strptime(sla["due"], "%Y-%m-%dT%H:%M"), now, rec["lead"]["country"])
            sug = self._someone_else(rec, load, given)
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
        for row in self.s.list("replies", status="open"):
            if row.get("escalated") or not row.get("sla") or now <= datetime.strptime(row["sla"]["due"], "%Y-%m-%dT%H:%M"):
                continue
            country = self.s.get("leads", row["lead"])["lead"]["country"]
            late = SP.business_minutes(datetime.strptime(row["sla"]["due"], "%Y-%m-%dT%H:%M"), now, country)
            self.s.put("replies", row["id"], {**bare(row), "escalated": {"at": self._now_iso(), "late_minutes": late}}, status="open")
            self.audit.record("system", "sla.breached", f"reply:{row['id']}", {"owner": row["owner"], "late_minutes": late}, role="system")
            self.jobs.enqueue("slack.alert", {"key": f"sla:{row['id']}", "channel": self.s.setting("alert_channel"),
                                              "text": f"{row['name']} ({row['company']}) replied and has waited {late} min past the {row['sla']['minutes']}-minute target"},
                              key=f"slack:sla:{row['id']}")
            self.emit("sla.breached", {"lead": row["lead"], "reply": row["id"], "owner": row["owner"], "late_minutes": late}, key=row["id"])
            out.append(row["id"])
        return {"escalated": out}

    @atomic
    def reassign(self, who, lid, rep, expect_version=None):
        role = self._role(who)
        if not self.roles.can(who, "lead.reassign"):
            self._deny(who, "lead.reassign", f"lead:{lid}", f"{role} cannot reassign leads")
        if rep not in self.team["reps"]:
            raise ValueError(f"unknown rep {rep}")
        row = self.s.get("leads", lid)
        if row is None:
            raise KeyError(lid)
        if expect_version is not None and row["_version"] != expect_version:
            raise Conflict(f"lead {lid} changed (version {row['_version']}, you had {expect_version})")
        old = (row.get("route") or {}).get("owner")
        if old == rep:
            raise ValueError("already theirs")
        if row["_status"] == "disqualified":
            raise ValueError("a disqualified lead has no owner")
        rec = self._reassign(who, row, rep, f"reassigned by {self.roles.user(who)['name']}")
        self.audit.record(who, "lead.reassigned", f"lead:{lid}", {"from": old, "to": rep}, role=role)
        return rec

    def _reassign(self, who, row, rep, reason):
        rec = self._move(row["id"], rep, reason)
        email = row["lead"]["email"]
        contact = self.crm.contacts.get(email)
        base = self.s.get("sync_base", email) or {}
        if contact and contact.get("owner") not in (rep, base.get("owner")) and base:
            return rec     # HubSpot's owner was changed meanwhile too: the next sync asks a person instead of overwriting it
        if contact and contact.get("owner") != rep:
            self.crm.contacts[email] = {**contact, "owner": rep, "changed_by": "Relay"}
            self._set_base(email, "owner", rep)
            self.jobs.enqueue("crm.push", {"email": email, "field": "owner", "value": rep})
        return rec

    def _move(self, lid, rep, reason):
        """The lead, its sequence, its open replies and the signature go to another rep."""
        row = self.s.get("leads", lid)
        rec, name = bare(row), self.team["reps"][rep]["name"]
        old_name = (rec.get("route") or {}).get("owner_name")
        rec["route"] = {"owner": rep, "owner_name": name, "reason": reason + (f" from {old_name}" if old_name else ""), "considered": []}
        if row["_status"] == "queued":                   # it waited for an owner: now it gets its draft and its clock too
            return self._place(rec, rec["received_at"], rec["route"])
        self.s.put("leads", lid, rec, status=row["_status"])
        seq_row = self.s.get("sequences", lid)
        if seq_row:
            seq = bare(seq_row)
            seq["owner"] = rep
            self._sign(seq["steps"], old_name, name, rec["lead"])
            self.s.put("sequences", lid, seq, status=seq_row["_status"])
        for r in self.s.list("replies"):
            if r["lead"] == lid:
                new = bare(r)
                if new.get("before"):                    # what a correction would bring back
                    self._sign(new["before"]["steps"], old_name, name, rec["lead"])
                if r["_status"] in ("open", "waiting"):
                    new["owner"] = rep
                if new.get("before") or r["_status"] in ("open", "waiting"):
                    self.s.put("replies", r["id"], new, status=r["_status"])
        return rec

    @staticmethod
    def _sign(steps, old_name, name, lead):
        for st in steps:
            if st["state"] == "sent" or not old_name:
                continue
            kept = "approved_hash" in st and st["approved_hash"] == text_hash(st)
            st["body"] = st["body"].replace(old_name, name)
            st["problems"] = check_draft(st, lead)
            if kept:
                st["approved_hash"] = text_hash(st)      # only the signature changed

    def speed(self):
        rows = [r for r in self.s.list("leads") if r.get("sla") or r.get("responded_at")]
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
        return {"proposals": props, "changes": T.what_if(self.rescorable(), new, score)}

    def rescorable(self):
        return [r for r in self.s.list("leads") if r["_status"] in OPEN_STATES + ("nurture",)]

    @atomic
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
        self.s.set_setting("icp", T.apply(self.icp, props))
        self.s.set_setting("icp_version", version + 1)
        changes = [{"id": p["id"], "from": p["from"], "to": p["to"]} for p in props]
        self.audit.record(who, "icp.changed", f"icp:v{version + 1}", {"changes": changes}, role=role)
        self.emit("icp.changed", {"version": version + 1, "changes": changes}, key=f"v{version + 1}")
        self.jobs.enqueue("leads.rescore", {"version": version + 1}, key=f"rescore:v{version + 1}")
        return {"version": version + 1, "changes": changes}

    @atomic
    def _rescore(self):
        changed = 0
        for row in self.s.list("leads"):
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
    @atomic
    def subscribe(self, who, url, events):
        self.roles.require(who, "webhooks.manage")
        outbound.allowed(url)
        if not isinstance(events, list):
            raise ValueError("events must be a list")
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

    @atomic
    def create_key(self, who, user, label):
        self.roles.require(who, "keys.manage")
        role, target = self._role(who), self.roles.user(user)["role"]
        if any(target in roles and role not in roles for roles in PERMISSIONS.values()):
            self._deny(who, "keys.manage", f"user:{user}", f"a key for {user} could do things {role} can't; {user} has to ask an administrator")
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
                    for r in self.s.list("leads") if r.get("lead")]
        elif what == "sequences":
            rows = [{"lead": r["lead"], "email": r["email"], "owner": r["owner"], "state": r["state"],
                     "steps_sent": sum(st["state"] == "sent" for st in r["steps"]), "approved_by": r.get("approved_by") or ""}
                    for r in self.s.list("sequences")]
        elif what == "audit":
            rows = [{k: e[k] for k in ("seq", "actor", "role", "action", "target")} for e in self.audit.entries(limit=100000)]
        else:
            raise KeyError(what)
        self.audit.record(who, "export", f"export:{what}", {"rows": len(rows)}, role=role)
        return csvsafe.write(rows)

    def schedule(self):
        """The worker's tick: people who asked for later, and the response check every five minutes (idempotent per slot)."""
        now = self.s.clock()
        with self.s.tx():
            self._wake()
            self._place_waiting()
        self.jobs.enqueue("sla.check", {}, key=time.strftime("sla:%Y-%m-%dT%H:", time.gmtime(now)) + f"{int(now // 60 % 60) // 5 * 5:02d}")

    def _place_waiting(self):
        """Leads that arrived when everyone was full get an owner as soon as someone has room."""
        for row in self.s.list("leads", status="queued"):
            rec = bare(row)
            route = self._router().route(rec["lead"], rec["score"], None, G.domain_of(rec["lead"]["email"]))
            if not route["owner"]:
                continue
            self._place(rec, rec["received_at"], route)
            self.audit.record("system", "lead.placed", f"lead:{rec['id']}", {"owner": route["owner"]}, role="system")

    # ---------- sequences ----------
    @atomic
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
        if not isinstance(subject, str) or not isinstance(body, str) or len(subject) > 200 or len(body) > 5000:
            raise ValueError("subject (up to 200 characters) and body (up to 5000) must be text")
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

    @atomic
    def approve(self, who, seq_id, expect_version=None):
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
        lead = self.s.get("leads", seq_id)
        g = self.gate(seq, seq["steps"][0], lead) if lead else None
        if g and g["verdict"] == "block":
            raise ValueError(g["why"])
        if lead:
            self._time_first(seq, lead)
        seq.update(state="active", approved_by=who, approvals=seq.get("approvals", 0) + 1)
        for st in seq["steps"]:
            st["approved_hash"] = text_hash(st)
        self.s.put("sequences", seq_id, seq, status="active", expect_version=expect_version)   # approve what you read, not a newer edit
        if lead and not lead.get("responded_at"):
            rec = bare(lead)
            rec["responded_at"] = self._now_iso()
            rec["response_minutes"] = SP.business_minutes(datetime.strptime(rec["received_at"], "%Y-%m-%dT%H:%M"),
                                                          datetime.strptime(rec["responded_at"], "%Y-%m-%dT%H:%M"), rec["lead"]["country"]) if rec.get("received_at") else None
            self.s.put("leads", seq_id, rec, status="approved")
        self.audit.record(who, "sequence.approved", f"seq:{seq_id}", {"lead": seq["email"], "steps": len(seq["steps"])}, role=role)
        return seq

    def _time_first(self, seq, lead_row):
        """Someone who wrote to us gets the first email now, or when their working day starts; an import keeps its planned slot."""
        first, now, country = seq["steps"][0], self._now(), lead_row["lead"]["country"]
        if lead_row["batch"] != "forms" and first["send_at"] > now.strftime(G.FMT):
            return
        soon = now + timedelta(seconds=UNDO_SECONDS)
        age = (now.replace(tzinfo=None) - datetime.strptime(lead_row["received_at"], "%Y-%m-%dT%H:%M")).total_seconds() / 60
        if G.in_hours(soon, country) or age <= G.JUST_WROTE:
            local = soon.astimezone(Q.zone(country))
        else:
            local = datetime.strptime(G.next_window(now, country), G.FMT).replace(tzinfo=timezone.utc).astimezone(Q.zone(country))
        first.update(Q.at_local(local.date(), country, local.hour, local.minute))
        Q.keep_gaps(seq, country)

    @atomic
    def unapprove(self, who, seq_id):
        """Undo an approval, possible until the first email has left."""
        seq = self._seq(seq_id)
        self._own(who, "sequence.approve", seq["owner"], f"seq:{seq_id}")
        if seq["state"] != "active" or any(st["state"] == "sent" for st in seq["steps"]) \
                or self.s.x("SELECT 1 FROM outbox WHERE key=?", (seq["steps"][0]["key"],)).fetchone():
            raise ValueError("the first email has left already")
        for st in seq["steps"]:
            st["state"] = "scheduled"
            st.pop("approved_hash", None)
        seq.pop("approved_by", None)
        self.s.put("sequences", seq_id, {**seq, "state": "awaiting approval"}, status="awaiting approval")
        lead = self.s.get("leads", seq_id)
        if lead and lead["_status"] == "approved":
            rec = bare(lead)
            rec.update(responded_at=None, response_minutes=None, status="pending_approval")
            self.s.put("leads", seq_id, rec, status="pending_approval")
        self.audit.record(who, "sequence.unapproved", f"seq:{seq_id}", {}, role=self._role(who))

    @atomic
    def dispatch(self):
        """Queue every scheduled step whose send time has come. The outbox key makes this safe to run often."""
        now = time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(self.s.clock()))
        queued = 0
        for row in self.s.list("sequences", status="active"):
            seq = self._seq(row["lead"])
            for st in seq["steps"]:
                if st["state"] == "scheduled" and st["send_at"] <= now:
                    st["state"] = "queued"
                    self.jobs.enqueue("sequence.send", {"seq": seq["lead"], "n": st["n"]}, key=f"send:{st['key']}:{st['send_at']}:{seq.get('approvals', 1)}", max_attempts=self.s.setting("max_attempts"))
                    queued += 1
                    self.s.put("sequences", seq["lead"], seq, status=row["_status"])
        return queued

    def _claim(self, key, sender, to):
        """Write down that this email is leaving, before it does. False when it already left."""
        row = self.s.x("SELECT state FROM outbox WHERE key=?", (key,)).fetchone()
        if row and row["state"] == "sending":
            raise Permanent("a worker stopped while sending this email: look in the sent folder, then retry or drop it")
        if row is None:
            self.s.x("INSERT INTO outbox (key, state, at, sender, domain) VALUES (?,?,?,?,?)", (key, "sending", self.s.clock(), sender, G.domain_of(to)))
        return row is None

    def _mail(self, key, to, sender):
        """The mailbox has no idempotency key, so an email whose outcome is unknown is never sent again by itself."""
        try:
            r = self.adapters["gmail"].call("messages.send", to=to, key=key, frm=sender)
        except TimeoutError:
            raise Permanent("the mailbox did not answer in time: look in the sent folder, then retry or drop it")
        except Exception:  # refused, so not sent: give the claim back
            self.s.x("DELETE FROM outbox WHERE key=? AND state='sending'", (key,))
            raise
        self.s.x("UPDATE outbox SET state='sent', ref=?, at=? WHERE key=?", (r["ref"], self.s.clock(), key))
        return r

    def _deliver(self, key, to, sender):
        with self.s.tx():
            new = self._claim(key, sender, to)
        return self._mail(key, to, sender) if new else {"ref": self.s.x("SELECT ref FROM outbox WHERE key=?", (key,)).fetchone()["ref"]}

    def _send(self, seq_id, n):
        with self.s.tx():   # the gate and the claim see the same moment
            seq = self._seq(seq_id)
            st = seq["steps"][n - 1]
            if seq["state"] != "active" or st["state"] in ("cancelled", "sent"):
                return {"skipped": seq["state"]}
            lead = self.s.get("leads", seq_id)
            if not self.s.x("SELECT 1 FROM outbox WHERE key=?", (st["key"],)).fetchone():
                g = self.gate(seq, st, lead)
                if g["verdict"] != "send":
                    return self._held(seq, st, g, lead["lead"])
            new = self._claim(st["key"], seq["owner"], seq["email"])
        try:
            r = self._mail(st["key"], seq["email"], seq["owner"]) if new else {"ref": self.s.x("SELECT ref FROM outbox WHERE key=?", (st["key"],)).fetchone()["ref"]}
        except Permanent as e:
            if "unavailable" in str(e):
                self._bounced(seq_id, n)
            raise
        with self.s.tx():
            seq = self._seq(seq_id)   # read again: a reply may have stopped it while the email was on its way
            seq["steps"][n - 1].update(state="sent", message=r["ref"])
            seq["steps"][n - 1].pop("held", None)
            if seq["state"] == "active" and all(x["state"] in ("sent", "cancelled") for x in seq["steps"]):
                seq["state"] = "completed"
            self.s.put("sequences", seq_id, seq, status=seq["state"].split(":")[0])
        return {"sent": r["ref"], "step": n}

    @atomic
    def _bounced(self, seq_id, n):
        seq = Q.stop(self._seq(seq_id), "bounced", self.stamp())
        seq["steps"][n - 1]["state"] = "failed"
        self.s.put("sequences", seq_id, seq, status="stopped")
        self._suppress(seq["email"], "the address does not exist", "system", source="bounce")
        self.audit.record("system", "sequence.stopped", f"seq:{seq_id}", {"event": "bounced", "lead": seq["email"]}, role="system")

    @atomic
    def stop_sequence(self, who, seq_id, why):
        role = self._role(who)
        if not self.roles.can(who, "sequence.stop"):
            self._deny(who, "sequence.stop", f"seq:{seq_id}", f"{role} cannot stop sequences")
        seq = self._seq(seq_id)
        row = self.s.get("sequences", seq_id)
        if seq["owner"] != who and not self.roles.can(who, "sequence.stop_any"):
            self._deny(who, "sequence.stop", f"seq:{seq_id}", f"owned by {seq['owner']}; only the owner, a sales manager or RevOps stops it")
        if row["_status"] not in LIVE:
            raise ValueError(f"sequence is {seq['state']}")
        why = str(why)[:200]
        seq = self._halt(row, why)
        self.audit.record(who, "sequence.stopped", f"seq:{seq_id}", {"why": why, "lead": seq["email"]}, role=role)
        self._tell_stopped(seq, why)
        return seq

    # ---------- mailbox and calendar events ----------
    def webhook(self, body: bytes, signature: str, timestamp=None):
        why = verify(self.s.setting("webhook_secret"), timestamp, body, signature, self.s.clock(), int(self.s.setting("webhook_tolerance_seconds")))
        if why:
            self.hooks.log("mailbox", None, "rejected", why)
            self.audit.record("webhook", "webhook.rejected", "events", {"why": why}, role="Service")
            raise PermissionError(why)
        try:
            ev = json.loads(body)
        except ValueError:
            raise ValueError("the event is not JSON")
        if not isinstance(ev, dict) or ev.get("type") not in Q.STOP or not isinstance(ev.get("email"), str) or not N.email(ev["email"]):
            raise ValueError(f"an event needs an email and a type: {', '.join(Q.STOP)}")
        return self._event(ev, body)

    @atomic
    def _event(self, ev, body):
        """Recorded and applied in one transaction, so a crash in between can't lose an unsubscribe."""
        if not self.hooks.once("mailbox", event_id("mailbox", ev, body)):
            return {"stopped": None, "duplicate": True}
        email, stopped = N.email(ev["email"]), []
        lead = next((r for r in self.s.list("leads") if r.get("lead") and r["lead"]["email"] == email), None)
        live = [r["lead"] for r in self.s.list("sequences") if r["email"] == email and r["_status"] in LIVE]
        if ev["type"] == "replied" and isinstance(ev.get("text"), str) and ev["text"].strip() and lead and (lead.get("route") or {}).get("owner"):
            r = self._reply(lead, ev["text"], ev.get("subject", ""))
            self.emit("reply.received", {"lead": lead["id"], "reply": r["id"], "kind": r["kind"] if r["sure"] else "unsure", "email": email}, key=r["id"])
            now = self.s.get("sequences", lead["id"])
            return {"stopped": lead["id"] if now and now["_status"] == "stopped" and live else None, "event": "replied", "reply": r["id"], "kind": r["kind"], "sure": r["sure"]}
        if ev["type"] in ("unsubscribed", "bounced"):   # kept for good: a new import or form must not start again
            self._suppress(email, "unsubscribed" if ev["type"] == "unsubscribed" else "the address does not exist", "webhook", source="event")
            if lead and ev["type"] == "unsubscribed":
                self.jobs.enqueue("crm.push", {"email": email, "field": "hs_email_optout", "value": "true"})
            return {"stopped": live[0], "event": ev["type"]} if live else {"stopped": None}
        for row in self.s.list("sequences"):
            if row["lead"] in live:
                self._halt(row, Q.STOP[ev["type"]])
                self.audit.record("webhook", "sequence.stopped", f"seq:{row['lead']}", {"event": ev["type"], "lead": email}, role="Service")
                self._tell_stopped(row, ev["type"])
                stopped.append(row["lead"])
        return {"stopped": stopped[0], "event": ev["type"]} if stopped else {"stopped": None}

    # ---------- reconciliation ----------
    def run_reconcile(self, who, key):
        self.roles.require(who, "crm.fix")
        return self.jobs.enqueue("reconcile.run", {}, key=f"reconcile:{key}")

    @atomic
    def _reconcile(self):
        live = {r["lead"] for r in self.s.list("sequences") if r["_status"] in LIVE}
        results = [{**bare(row), "status": "pending_approval" if row["id"] in live else row["_status"]} for row in self.s.list("leads")]
        issues = RC.run(list(self.crm.contacts.values()), list(self.crm.companies.values()), results, self.team["reps"])
        found = set()
        for iss in issues:   # the id comes from the problem, so the next run recognises it and a new one is never hidden
            iid = "R-" + hashlib.sha256("|".join((iss["kind"], iss["target"], iss.get("other", ""))).encode()).hexdigest()[:6]
            found.add(iid)
            old = self.s.get("issues", iid)
            if old is None or old["_status"] == "gone" or (old["_status"] == "fixed" and iss["safe"]) or (old["_status"] == "open" and bare(old) != {"id": iid, **iss}):
                self.s.put("issues", iid, {"id": iid, **iss}, status="open")
        for row in self.s.list("issues", status="open"):
            if row["id"] not in found:
                self.s.put("issues", row["id"], bare(row), status="gone")
        return {"issues": len(issues)}

    def _issue(self, iid):
        iss = self.s.get("issues", iid)
        if iss is None:
            raise KeyError(iid)
        if iss["_status"] != "open":
            raise ValueError("already closed")
        return iss

    @atomic
    def apply_fix(self, who, iid):
        role = self._role(who)
        if not self.roles.can(who, "crm.fix"):
            self._deny(who, "crm.fix", f"issue:{iid}", f"{role} cannot change CRM records")
        iss = self._issue(iid)
        if not iss["safe"]:
            raise ValueError("not a one-click fix: it needs a person in HubSpot")
        c = self.crm.contacts.get(iss["target"])
        if c is None:
            raise ValueError("the contact is no longer in the CRM")
        field, value = ("owner" if iss["kind"] == "no_owner" else "lead_score"), iss["value"]
        if iss["kind"] == "no_owner":
            if c.get("owner"):
                raise Conflict(f"{c['owner']} owns this contact now")
            self.crm.contacts[iss["target"]] = {**c, "owner": iss["value"]}
        elif iss["kind"] == "stale_score":
            self.crm.contacts[iss["target"]] = {**c, "lead_score": iss["value"]}
        if self.s.get("sync_base", iss["target"]):
            self._set_base(iss["target"], field, value)
        self.jobs.enqueue("crm.push", {"email": iss["target"], "field": field, "value": value})
        clean = {k: v for k, v in iss.items() if not k.startswith("_")}
        self.s.put("issues", iid, {**clean, "fixed_by": who}, status="fixed")
        self.audit.record(who, "crm.fixed", f"issue:{iid}", {"kind": iss["kind"], "contact": iss["target"], "value": iss.get("value")}, role=role)
        return self.s.get("issues", iid)

    @atomic
    def resolve_issue(self, who, iid, note):
        """A person fixed it outside the engine (a merge in HubSpot, a sequence stopped): close it with a note."""
        role = self._role(who)
        if not self.roles.can(who, "sequence.approve_any") and not self.roles.can(who, "crm.fix"):
            self._deny(who, "issue.resolve", f"issue:{iid}", f"{role} cannot close CRM issues")
        iss = bare(self._issue(iid))
        self.s.put("issues", iid, {**iss, "fixed_by": who, "note": note}, status="fixed")
        self.audit.record(who, "issue.resolved", f"issue:{iid}", {"kind": iss["kind"], "note": note}, role=role)

    # ---------- operations ----------
    @atomic
    def error_action(self, who, job_id, what):
        if not self.roles.can(who, "errors.manage"):
            self._deny(who, f"job.{what}", f"job:{job_id}", f"{self._role(who)} cannot manage the error queue")
        job = self.jobs.get(job_id)
        if job is None or what not in ("retry", "drop"):
            raise KeyError(job_id)
        if what == "retry" and job["kind"] == "sequence.send":   # a person looked and says it was not sent
            st = self._seq(job["payload"]["seq"])["steps"][job["payload"]["n"] - 1]
            self.s.x("DELETE FROM outbox WHERE key=? AND state='sending'", (st["key"],))
        if what == "retry" and job["kind"] == "reply.send":
            self.s.x("DELETE FROM outbox WHERE key LIKE ? AND state='sending'", (f"%:reply:{job['payload']['reply']}",))
        getattr(self.jobs, what)(job_id, who)
        return self.jobs.get(job_id)

    @atomic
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
        elif key == "opt_in_countries":
            if not isinstance(value, str) or not re.fullmatch(r"\s*([A-Za-z]{2}(\s*,\s*[A-Za-z]{2})*)?\s*", value):
                raise ValueError("list two-letter country codes, like DE, AT")
            value = ", ".join(c.strip().upper() for c in value.split(",") if c.strip())
        elif not isinstance(value, str) or not value.strip() or len(value) > 200:
            raise ValueError(f"{key} must be text")
        elif key == "webhook_secret" and len(value) < 16:
            raise ValueError("webhook_secret must be at least 16 characters")
        old = self.s.setting(key)
        self.s.set_setting(key, value)
        if key == "rate_per_minute":
            self.limits.per_minute = value
        self.audit.record(who, "settings.changed", key, {"old": "(hidden)" if "secret" in key else old, "new": "(hidden)" if "secret" in key else value}, role=role)

    def integrations(self):
        return [dict(a.status(), key=k, needs=ENV[k]) for k, a in self.adapters.items()]

    def desk_context(self):
        """What the desk needs next to each open item: the gate's answer for the first email, and meeting times per rep."""
        out = {}
        for r in self.s.list("leads"):
            seq = self.s.get("sequences", r["id"])
            if r["_status"] in OPEN_STATES and seq:
                out[r["id"]] = {"gate": self.gate(seq, seq["steps"][0], r)}
        for r in self.s.list("replies", status="open"):
            country = self.s.get("leads", r["lead"])["lead"]["country"]
            out[r["id"]] = {"slots": {k: self.slots(k, country) for k in self.team["reps"]}}
        return out

    def snapshot(self):
        clean = lambda r: {k: v for k, v in r.items() if k != "_version"} | {"version": r["_version"]}  # noqa: E731
        settings = {k: ("(set)" if "secret" in k else self.s.setting(k)) for k in DEFAULT_SETTINGS}
        settings["icp_version"] = int(self.s.setting("icp_version") or 1)
        return {"sequences": [clean(r) for r in self.s.list("sequences")], "issues": [clean(r) for r in self.s.list("issues")],
                "batches": [clean(r) for r in self.s.list("batches")], "jobs": self.jobs.list(limit=300), "job_counts": self.jobs.counts(),
                "audit": self.audit.entries(limit=300), "audit_ok": self.audit.verify(), "integrations": self.integrations(),
                "roles": self.roles.matrix(), "users": self.roles.users, "settings": settings,
                "leads": [clean(r) for r in self.s.list("leads")], "speed": self.speed(), "icp_analysis": self.icp_analysis(),
                "icp": self.icp, "keys": self.keys.list(), "subscriptions": self.subscriptions(), "webhook_events": self.hooks.recent(100),
                "replies": [clean(r) for r in self.s.list("replies")],
                "suppressions": [clean(r) for r in self.s.list("suppressions")],
                "conflicts": [clean(r) for r in self.s.list("conflicts")], "sync_log": [clean(r) for r in self.s.list("sync_log")],
                "sync": {"policy": self.policy(), "at": self.s.setting("synced_at"), "fields": FIELDS},
                "team": {"plan": self.team, "version": self.team_version(), "versions": [clean(r) for r in self.s.list("team_versions")],
                         "given": self._given(), **dict(zip(("arrivals", "sample"), self.arrivals()))}, "demo": self.demo,
                "rules": {"banned": BANNED, "max_words": MAX_WORDS, "holidays": sorted(Q.HOLIDAYS), "tz": Q.TZ},
                "desk": self.desk_context(),
                "alerts": [dict(c) for c in self.adapters["slack"].calls], "deliveries": [dict(c) for c in self.adapters["webhooks"].calls],
                "limits": {k: list(v) for k, v in LIMITS.items()}, "event_types": list(EVENTS), "schema_version": self.s.schema_version()}


    def state(self, who):
        """What the web page shows, without what this role may not open."""
        snap = self.snapshot()
        for j in snap["jobs"]:
            j["payload"] = {k: v for k, v in j["payload"].items() if k not in ("csv", "form", "url", "body")}
        if not self.roles.can(who, "webhooks.manage"):
            snap.update(keys=[], subscriptions=[], webhook_events=[], deliveries=[])
        snap.update(me=who, now=self._now_iso(), sent=self.s.x("SELECT COUNT(*) FROM outbox WHERE state='sent'").fetchone()[0])
        return snap


def demo_run(path=":memory:"):
    """The sample demo week (demo.py); kept importable from here."""
    from .demo import demo_run as f
    return f(path)
