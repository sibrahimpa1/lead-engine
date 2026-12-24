"""The desk side of the service: replies that move a sequence, the do-not-contact list, consent, and the
send gate's context. The decisions themselves are in replies.py and gate.py; this file applies them."""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone

from . import gate as G
from . import normalize as N
from . import sequences as Q
from . import speed as SP
from . import team as TM
from .drafts import check
from .platform.jobs import Permanent
from .platform.store import Conflict, atomic, bare
from .replies import KINDS, classify

OPEN_STATES = ("pending_approval", "needs_edit")
LIVE = ("active", "awaiting approval", "paused")
UNDO_SECONDS = 60


def text_hash(step):
    return hashlib.sha256(json.dumps([step["subject"], step["body"]]).encode()).hexdigest()[:16]


class DeskMixin:
    def _now(self):
        return datetime.fromtimestamp(self.s.clock(), timezone.utc)

    def _today(self, country=""):
        return self._now().astimezone(Q.zone(country)).date()

    # ---------- do not contact ----------
    def suppressed(self, email):
        for key in (f"email:{email}", f"domain:{N.domain(email)}"):
            r = self.s.get("suppressions", key)
            if r and r["_status"] == "active":
                return bare(r)
        return None

    def _suppress(self, value, reason, by, source=""):
        value = value.strip().lower().lstrip("@")
        if "@" in value:
            value = N.email(value)
            kind = "email"
        else:
            kind = "domain"
            if value in N.FREEMAIL:
                raise ValueError(f"{value} is a public mail provider: add single addresses")
        if not value or "." not in value or any(c.isspace() for c in value) or len(value) > 254:
            raise ValueError("give an email address or a company domain")
        key = f"{kind}:{value}"
        old = self.s.get("suppressions", key)
        if old is None or old["_status"] != "active":
            self.s.put("suppressions", key, {"id": key, "value": value, "reason": str(reason)[:200], "by": by, "source": source, "at": self._now_iso()}, status="active")
        self._stop_all(value, "unsubscribed" if source else "do not contact", by, source)
        return key

    @atomic
    def suppress(self, who, value, reason):
        role = self._role(who)
        if not self.roles.can(who, "suppress.add"):
            self._deny(who, "suppress.add", "suppressions", f"{role} cannot change the do-not-contact list")
        if not isinstance(value, str) or not isinstance(reason, str) or not reason.strip():
            raise ValueError("an address or domain and a reason are needed")
        key = self._suppress(value, reason.strip(), who)
        self.audit.record(who, "suppression.added", key, {"reason": reason[:200]}, role=role)
        return bare(self.s.get("suppressions", key))

    @atomic
    def lift(self, who, key, note):
        role = self._role(who)
        if not self.roles.can(who, "suppress.lift"):
            self._deny(who, "suppress.lift", key, f"{role} cannot take anyone off the do-not-contact list")
        r = self.s.get("suppressions", key)
        if r is None or r["_status"] != "active":
            raise KeyError(key)
        if not isinstance(note, str) or not note.strip():
            raise ValueError("say why: the note stays in the audit log")
        self.s.put("suppressions", key, {**bare(r), "lifted_by": who, "note": note[:200]}, status="lifted")
        self.audit.record(who, "suppression.lifted", key, {"note": note[:200]}, role=role)

    def _stop_all(self, value, why, who, source=""):
        """Stop every live sequence to an address, or to everyone at a domain."""
        n = 0
        for row in self.s.list("sequences"):
            if row["_status"] in LIVE and (row["email"] == value or N.domain(row["email"]) == value):
                self._halt(row, why, source)
                self.audit.record(who, "sequence.stopped", f"seq:{row['lead']}", {"why": why, "lead": row["email"]}, role="system" if who == "system" else None)
                self._tell_stopped(row, why)
                n += 1
        return n

    def _halt(self, row, why, by=""):
        """by: the reply that asked for it, so that only correcting that reply can start the emails again."""
        seq = bare(row)
        for st in seq["steps"]:
            if st["state"] in ("scheduled", "queued"):
                st["state"] = "cancelled"
        seq.update(state=f"stopped: {why}", stopped_at=self.stamp(), by_reply=by)
        self.s.put("sequences", seq["lead"], seq, status="stopped")
        lead = self.s.get("leads", seq["lead"])
        if lead and lead["_status"] in OPEN_STATES:      # its draft can't be approved any more, so it is nobody's work
            self.s.put("leads", seq["lead"], {**bare(lead), "status": "closed"}, status="closed")
        return seq

    def _tell_stopped(self, seq, why):
        """One event per stop: a sequence that was started again can stop a second time."""
        n = self.s.get("sequences", seq["lead"])["_version"]
        self.emit("sequence.stopped", {"lead": seq["lead"], "event": why, "email": seq["email"]}, key=f"{seq['lead']}:{n}")

    # ---------- consent ----------
    @atomic
    def record_consent(self, who, lid, how):
        role = self._role(who)
        row = self.s.get("leads", lid)
        if row is None:
            raise KeyError(lid)
        self._own(who, "sequence.edit", row["route"].get("owner"), f"lead:{lid}")
        if not isinstance(how, str) or not 3 <= len(how.strip()) <= 200:
            raise ValueError("say how they agreed, in up to 200 characters")
        self.s.put("leads", lid, {**bare(row), "consent": {"how": how.strip(), "at": self._now_iso(), "by": who}}, status=row["_status"])
        self.audit.record(who, "consent.recorded", f"lead:{lid}", {"how": how.strip()}, role=role)
        seq = self.s.get("sequences", lid)
        if seq and seq["state"] == "paused: no opt-in on record":
            self._resume(bare(seq))

    def _own(self, who, action, owner, target):
        """The owner of the record, or a sales manager."""
        role = self._role(who)
        if not self.roles.can(who, action):
            self._deny(who, action, target, f"{role} cannot do this")
        if owner != who and not self.roles.can(who, "sequence.approve_any"):
            self._deny(who, action, target, f"owned by {owner}; only the owner or a sales manager can do this")

    def _resume(self, seq, first=None):
        """Active again, with the waiting emails moved so that none is in the past and the gaps between them stay."""
        lead = self.s.get("leads", seq["lead"])["lead"]
        for st in seq["steps"]:
            if st["state"] in ("cancelled", "queued"):
                st["state"] = "scheduled"
        others = Q.booked([r for r in self.s.list("sequences") if r["lead"] != seq["lead"]])
        today = self._today(lead["country"])
        waiting = [st for st in seq["steps"] if st["state"] == "scheduled"]
        now = self._now().strftime(G.FMT)
        if waiting and (first or waiting[0]["send_at"] <= now):
            local = self._now().astimezone(Q.zone(lead["country"]))
            start = first or (today if (local.hour, local.minute) < (9, 30) else today + timedelta(days=1))
            Q.reschedule(seq, start, lead["country"], int(self.s.setting("daily_cap")), others)
        seq["state"] = "active"
        seq.pop("by_reply", None)
        self.s.put("sequences", seq["lead"], seq, status="active")
        return seq

    # ---------- the send gate ----------
    def gate(self, seq, step, lead_row):
        lead, now = lead_row["lead"], self._now()
        dom = G.domain_of(lead["email"])
        week = self.s.clock() - 7 * 86400
        day = self.s.clock() - self.s.clock() % 86400
        contact = self.crm.contacts.get(lead["email"]) or {}
        colleague = next((r["name"] for r in self.s.list("replies", status="open")
                          if dom and r["email"] != lead["email"] and G.domain_of(r["email"]) == dom), "")
        wrote = None
        if lead_row.get("batch") == "forms":
            wrote = (now.replace(tzinfo=None) - datetime.strptime(lead_row["received_at"], "%Y-%m-%dT%H:%M")).total_seconds() / 60
        return G.decide(lead, step, {
            "now": now, "suppressed": self.suppressed(lead["email"]), "consent": lead_row.get("consent"),
            "opt_in": [c.strip().upper() for c in str(self.s.setting("opt_in_countries")).split(",") if c.strip()],
            "customer": "customer" in (contact.get("lifecycle"), lead_row.get("lifecycle")), "colleague": colleague,
            "company_week": self.s.x("SELECT COUNT(*) FROM outbox WHERE state='sent' AND domain=? AND at>?", (dom, week)).fetchone()[0] if dom else 0,
            "company_max": int(self.s.setting("company_week_max")),
            "sent_today": self.s.x("SELECT COUNT(*) FROM outbox WHERE sender=? AND at>=?", (seq["owner"], day)).fetchone()[0],
            "cap": int(self.s.setting("daily_cap")), "wrote_minutes_ago": wrote,
            "approved": "approved_hash" not in step or step["approved_hash"] == text_hash(step)})

    def _held(self, seq, st, g, lead):
        """The gate said no: write down why, and either wait, pause or stop."""
        note = {"rule": g["rule"], "why": g["why"], "at": self._now_iso()}
        if g["verdict"] == "hold":
            local = datetime.strptime(g["until"], G.FMT).replace(tzinfo=timezone.utc).astimezone(Q.zone(lead["country"]))
            st.update(Q.at_local(local.date(), lead["country"]), state="scheduled", held=note)
            Q.keep_gaps(seq, lead["country"])
            self.s.put("sequences", seq["lead"], seq, status="active")
        elif g["rule"] == "consent":
            st.update(state="scheduled", held=note)
            seq["state"] = "paused: no opt-in on record"
            self.s.put("sequences", seq["lead"], seq, status="paused")
        elif g["rule"] == "approved":
            st.update(state="scheduled", held=note)
            seq["state"] = "awaiting approval"
            self.s.put("sequences", seq["lead"], seq, status="awaiting approval")
        else:
            st["held"] = note
            self._halt(seq, "do not contact" if g["rule"] == "suppressed" else "now a customer")
        self.audit.record("system", "send.held" if g["verdict"] == "hold" else "send.blocked", f"seq:{seq['lead']}", {"step": st["n"], **note}, role="system")
        return {g["verdict"]: g["why"], "until": g["until"]}

    # ---------- replies ----------
    def _reply(self, lead_row, text, subject="", ask=False):
        lead = lead_row["lead"]
        seq = self.s.get("sequences", lead_row["id"])
        c = classify(text, self._today(lead["country"]))
        if ask and c["kind"] != "opt_out":   # they came to us through a form: a person answers
            c.update(kind="answer", sure=True, until=None, referral=None)
        rid = f"M-{101 + sum(self.s.counts('replies').values())}"
        r = {"id": rid, "lead": lead_row["id"], "email": lead["email"], "name": f"{lead['first_name']} {lead['last_name']}", "company": lead["company"],
             "owner": (lead_row.get("route") or {}).get("owner"), "subject": str(subject or (f"Re: {seq['steps'][0]['subject']}" if seq else ""))[:200],
             **c, "read_as": {"kind": c["kind"], "sure": c["sure"], "until": c["until"]}, "received_at": self._now_iso(),
             "before": {"state": seq["state"], "status": seq["_status"], "steps": seq["steps"]} if seq else None}
        return self._settle(r, c["kind"] if c["sure"] else None, c["until"], "system")

    def _settle(self, r, kind, until, who):
        """Apply what a reply asks for. kind None: nobody knows yet, so the sequence waits and a person reads it."""
        row = self.s.get("sequences", r["lead"])
        live = row is not None and row["_status"] in LIVE
        lead = self.s.get("leads", r["lead"])["lead"]
        r.update(kind=kind or r["kind"], sure=kind is not None, until=until, sla=None, wake_on=None)
        status = "done"
        if kind is None or kind == "answer":
            status = "open"
            if live and kind:
                self._halt(row, "replied", r["id"])
            elif live:
                self.s.put("sequences", r["lead"], {**bare(row), "state": "paused: a reply needs reading", "by_reply": r["id"]}, status="paused")
            r["effect"] = "Sequence stopped" if kind else "Sequence waits"
        elif kind == "opt_out":
            self._suppress(r["email"], "asked not to be contacted", "system", source=r["id"])
            if self.crm.contacts.get(r["email"]):
                self.jobs.enqueue("crm.push", {"email": r["email"], "field": "hs_email_optout", "value": "true"})
            r["effect"] = "Added to do not contact"
        elif kind == "away":
            until = until or Q.business_days(self._today(lead["country"]), 5).isoformat()
            back = date.fromisoformat(until)
            r.update(until=until, effect="Nothing was scheduled")
            if live and row["_status"] == "paused" and row.get("by_reply") not in (None, "", r["id"]):
                r["effect"] = "Sequence waits"               # another reply is still unread
            elif live and row["_status"] != "awaiting approval":
                seq = self._resume({**bare(row), "note": f"away until {until}"}, first=Q.business_days(back, 1))
                nxt = next((s for s in seq["steps"] if s["state"] == "scheduled"), None)
                r["effect"] = f"Next email moved to {nxt['local'][:10]}" if nxt else "No email was left to send"
        elif kind == "later":
            if live:
                self._halt(row, "asked for later", r["id"])
            r.update(wake_on=until, effect=f"Back on the desk on {until}")
            status = "waiting"
        elif kind == "wrong_person":
            if live:
                self._halt(row, "wrong person", r["id"])
            r["effect"], status = "Sequence stopped", "open" if r.get("referral") else "done"
        elif kind == "declined":
            if live:
                self._halt(row, "declined", r["id"])
            r["effect"] = "Sequence stopped"
        if status == "open":
            minutes = int(self.s.setting("sla_reply_minutes"))
            got = datetime.strptime(r["received_at"], "%Y-%m-%dT%H:%M")
            r["sla"] = {"minutes": minutes, "due": SP.due(got, minutes, lead["country"]).strftime("%Y-%m-%dT%H:%M")}
        r["settled_by"] = who
        self.s.put("replies", r["id"], r, status=status)
        self.audit.record(who, "reply.read", f"reply:{r['id']}", {"kind": kind or "unsure", "until": until, "effect": r["effect"]},
                          role="system" if who == "system" else self._role(who))
        return r

    def _open_reply(self, who, rid, statuses=("open",)):
        row = self.s.get("replies", rid)
        if row is None:
            raise KeyError(rid)
        self._own(who, "reply.handle", row["owner"], f"reply:{rid}")
        if statuses and row["_status"] not in statuses:
            raise ValueError("this reply is already settled")
        return row

    @atomic
    def read_as(self, who, rid, kind, until=None, expect_version=None):
        """A person corrects what a reply means: the earlier effect is taken back, then the right one applied."""
        row = self._open_reply(who, rid, None)
        if expect_version is not None and row["_version"] != expect_version:
            raise Conflict("this reply changed since you opened it")
        if kind not in KINDS:
            raise ValueError(f"kind is one of {', '.join(KINDS)}")
        if row.get("answer"):
            raise ValueError("it was answered already")
        if row["kind"] == "opt_out" and row["sure"] and not self.roles.can(who, "suppress.lift"):
            self._deny(who, "suppress.lift", f"reply:{rid}", "only a sales manager or RevOps can overrule an opt-out")
        if kind == "later" and not until or until and kind not in ("later", "away"):
            raise ValueError("a date goes with 'away' and 'later'")
        if until:
            try:
                ahead = (date.fromisoformat(until) - self._today()).days
            except (TypeError, ValueError):
                raise ValueError("the date must look like 2026-12-01")
            if not 0 < ahead <= 400:
                raise ValueError("the date must be in the next 400 days")
        r = bare(row)
        key = f"email:{r['email']}"
        sup = self.s.get("suppressions", key)
        if sup and sup["_status"] == "active" and sup.get("source") == rid:
            self.s.put("suppressions", key, {**bare(sup), "lifted_by": who, "note": f"reply {rid} read again"}, status="lifted")
        self._restore(r)
        out = self._settle(r, kind, until, who)
        self.audit.record(who, "reply.corrected", f"reply:{rid}", {"from": row["kind"], "to": kind}, role=self._role(who))
        return out

    def _restore(self, r, paused=False):
        """The sequence as it was before this reply, without un-sending anything."""
        cur = self.s.get("sequences", r["lead"])
        if cur and (cur["_status"] in ("stopped", "paused") and cur.get("by_reply") != r["id"] or cur["state"] == "completed"):
            return                                       # someone or something else stopped it since
        if r["before"] and r["before"]["status"] in LIVE:
            now, seq = {s["n"]: s for s in self.s.get("sequences", r["lead"])["steps"]}, bare(self.s.get("sequences", r["lead"]))
            seq.pop("note", None)
            seq.pop("by_reply", None)
            seq["steps"] = [now[s["n"]] if now[s["n"]]["state"] in ("sent", "failed") else dict(s) for s in r["before"]["steps"]]
            if paused:
                self.s.put("sequences", r["lead"], {**seq, "state": "paused: a reply needs reading", "by_reply": r["id"]}, status="paused")
            elif r["before"]["status"] == "active":
                self._resume(seq)
            else:
                self.s.put("sequences", r["lead"], {**seq, "state": r["before"]["state"]}, status=r["before"]["status"])
            lead = self.s.get("leads", r["lead"])
            if lead["_status"] == "closed" and r["before"]["status"] == "awaiting approval" and not paused:
                status = "needs_edit" if seq["steps"][0]["problems"] else "pending_approval"
                self.s.put("leads", r["lead"], {**bare(lead), "status": status}, status=status)

    def _quiet(self, row):
        """A person dealt with an unclear reply: the automatic emails end there."""
        seq = self.s.get("sequences", row["lead"])
        if not row["sure"] and seq and seq["_status"] in LIVE:
            self._halt(seq, "replied", row["id"])

    def slots(self, rep, country, n=3):
        """Meeting times inside both working days, one per half day, none already offered or booked by this rep."""
        r = self.team["reps"][rep]
        zone, taken = Q.zone(country), set()
        for row in self.s.list("replies"):
            if row["owner"] == rep and row.get("answer"):
                taken |= {s["at"] for s in row["answer"].get("slots", [])}
        out, day = [], self._today(country)
        for _ in range(20):
            day = Q.business_days(day, 1)
            for hours in ((9, 10, 11, 12), (14, 15, 16, 13)):
                for h in hours:
                    at = datetime(day.year, day.month, day.day, h, tzinfo=zone)
                    t = int(at.timestamp() // 60)
                    s = TM.shift(r, TM.local_day(r, t))
                    iso = at.astimezone(timezone.utc).strftime(G.FMT)
                    if s and s[0] <= t and t + 30 <= s[1] and iso not in taken:
                        out.append({"at": iso, "text": f"{at.strftime('%A')} {day.day} {at.strftime('%B')} at {h}:00 ({at.tzname()})"})
                        break
                if len(out) == n:
                    return out
        return out

    @atomic
    def answer(self, who, rid, subject, body, expect_version=None):
        row = self._open_reply(who, rid)
        lead = self.s.get("leads", row["lead"])
        if not isinstance(subject, str) or not isinstance(body, str) or len(subject) > 200 or len(body) > 5000:
            raise ValueError("subject (up to 200 characters) and body (up to 5000) must be text")
        offered = [s for s in self.slots(row["owner"], lead["lead"]["country"]) if s["text"] in body]
        problems = check({"subject": subject, "body": body}, {**lead["lead"], "message": f"{lead['lead']['message']} {row['text']}"}, allow=" ".join(s["text"] for s in offered), reply=True)
        if problems:
            raise ValueError("; ".join(problems))
        sup = self.suppressed(row["email"])
        if sup:
            raise ValueError(f"{sup['value']} is on the do-not-contact list: {sup['reason']}")
        n = row.get("tries", 0) + 1
        job = self.jobs.enqueue("reply.send", {"reply": rid}, key=f"reply:{rid}:{n}", delay=UNDO_SECONDS)
        self._quiet(row)
        rec = {**bare(row), "tries": n, "answer": {"subject": subject, "body": body, "by": who, "at": self._now_iso(), "job": job["id"], "slots": offered}}
        self.s.put("replies", rid, rec, status="answered", expect_version=expect_version)
        self.audit.record(who, "reply.answered", f"reply:{rid}", {"to": row["email"]}, role=self._role(who))
        return rec

    @atomic
    def take_back(self, who, rid):
        """Undo an answer or a dismissal. An answer can be taken back until it leaves the mailbox."""
        row = self._open_reply(who, rid, ("answered", "dismissed"))
        rec = bare(row)
        a = rec.pop("answer", None)
        if a and self.s.x("UPDATE jobs SET status='dropped', finished_at=? WHERE id=? AND status='queued'", (self.s.clock(), a["job"])).rowcount != 1:
            raise ValueError("the email has left already")
        if not rec["sure"]:
            self._restore(rec, paused=True)
        self.s.put("replies", rid, rec, status="open")
        self.audit.record(who, "reply.taken_back", f"reply:{rid}", {}, role=self._role(who))

    @atomic
    def dismiss(self, who, rid, note):
        row = self._open_reply(who, rid)
        self._quiet(row)
        self.s.put("replies", rid, {**bare(row), "note": str(note or "no answer needed")[:200]}, status="dismissed")
        self.audit.record(who, "reply.dismissed", f"reply:{rid}", {"note": str(note)[:200]}, role=self._role(who))

    @atomic
    def refer(self, who, rid, form):
        """Add the person a reply names as a lead, with the company and the source carried over."""
        row = self._open_reply(who, rid)
        old = self.s.get("leads", row["lead"])["lead"]
        if not isinstance(form, dict):
            raise ValueError("a name and an email are needed")
        from .service import clean_form
        lead = clean_form({**{k: form.get(k) for k in ("first_name", "last_name", "email", "title")}, "company": old["company"], "country": old["country"],
                           "page": old["page"], "source": "referral", "message": f"Referred by {row['name']}"})
        made = self._intake({"form": lead, "submission": f"referral {rid}", "by": who})
        known = "is a lead already" if made.get("merged_into") else f"added as {made.get('lead')}"
        self.s.put("replies", rid, {**bare(row), "effect": f"{lead['first_name']} {lead['last_name']} {known}"}, status="done")
        self.audit.record(who, "reply.referred", f"reply:{rid}", made, role=self._role(who))
        return made

    def _send_answer(self, rid):
        row = self.s.get("replies", rid)
        if row is None or row["_status"] != "answered":
            return {"skipped": "taken back"}
        if self.suppressed(row["email"]):
            raise Permanent("the address was added to the do-not-contact list")
        r = self._deliver(f"{row['email']}:reply:{rid}", row["email"], row["owner"])
        with self.s.tx():
            now = self.s.get("replies", rid)
            self.s.put("replies", rid, {**bare(now), "sent": r["ref"]}, status="done")
        return {"sent": r["ref"]}

    def _wake(self):
        """People who asked for later come back to the desk on the day they named."""
        out = []
        for row in self.s.list("replies", status="waiting"):
            if self.suppressed(row["email"]):
                self.s.put("replies", row["id"], {**bare(row), "effect": "On the do-not-contact list"}, status="done")
                continue
            country = self.s.get("leads", row["lead"])["lead"]["country"]
            if date.fromisoformat(row["wake_on"]) <= self._today(country):
                due = SP.due(self._now().replace(tzinfo=None), int(self.s.setting("sla_minutes")), country).strftime("%Y-%m-%dT%H:%M")
                self.s.put("replies", row["id"], {**bare(row), "effect": "Asked us to write again now", "sla": {"minutes": int(self.s.setting("sla_minutes")), "due": due}}, status="open")
                out.append(row["id"])
        return out
