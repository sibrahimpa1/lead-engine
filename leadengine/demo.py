"""The demo week: what a small sales team did from Monday 16 to Friday 20 November 2026, on a fake clock, so
the page comes out the same on every build. The script decides what people do; the service checks it."""
from __future__ import annotations

import base64
import calendar
import json
import logging
import random
import time

from .pipeline import ROOT
from .platform.access import sign
from .platform.auth import Forbidden
from .platform.store import Store
from .service import EVENTS, OPEN_STATES, Service

log = logging.getLogger("leads")


def _drift(svc):
    """What people changed in HubSpot after the batch: hand-made contacts, a rep who left, a score edit, a deal won."""
    d = json.loads((ROOT / "data" / "crm_drift.json").read_text())
    for c in d["contacts"]:
        svc.crm.contacts.setdefault(c["email"], dict(c))
    for co in d["companies"]:
        svc.crm.companies.setdefault(co["domain"], dict(co))
    for e in d["edits"]:
        svc.crm.contacts[e["email"]] = {**svc.crm.contacts[e["email"]], **{k: v for k, v in e.items() if k not in ("email", "by")}}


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
        if k == leave or any(st["problems"] for st in seqs[k]["steps"]):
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
