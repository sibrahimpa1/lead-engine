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
from .platform import logs
from .platform.access import sign
from .platform.auth import Forbidden
from .platform.store import Store
from .service import EVENTS, Service

log = logging.getLogger("leads")


MONDAY = 1794816000.0   # 2026-11-16 08:00 UTC
HOOK = "https://hooks.northwind-sales.example/relay"


class Week:
    def __init__(self, path):
        self.clock = [MONDAY]
        self.svc = Service(Store(path, clock=lambda: self.clock[0]), bounce={"liam@fennick.example"})
        self.svc.demo = True

    def run_on(self):
        self.clock = Running(self.clock[0])

    def go(self, seconds):
        self.clock[0] += seconds

    def at(self, stamp):
        self.clock[0] = float(calendar.timegm(time.strptime(stamp, "%Y-%m-%d %H:%M")))

    def work(self, minutes=1):
        """The worker, once a minute."""
        for _ in range(minutes):
            self.svc.schedule()
            self.svc.dispatch()
            self.svc.jobs.run_due()
            self.go(60)

    def signed(self, **ev):
        body, ts = json.dumps(ev).encode(), int(self.clock[0])
        return body, sign(self.svc.s.setting("webhook_secret"), ts, body), ts

    def mail(self, eid, email, text, subject=""):
        return self.svc.webhook(*self.signed(id=eid, type="replied", email=email, text=text, subject=subject))

    def refused(self, fn, *a):
        try:
            fn(*a)
        except (Forbidden, PermissionError) as e:
            log.info("refused", extra={"ctx": {"why": str(e)}})
        else:
            raise AssertionError("the demo expects this to be refused")

    def hubspot_edit(self, email, by, **fields):
        c = self.svc.crm.contacts[email]
        self.svc.crm.contacts[email] = {**c, **fields, "changed_by": by}

    def lead(self, first_name):
        return next(r for r in self.svc.s.list("leads") if r.get("lead") and r["lead"]["first_name"] == first_name and r["id"][0] in "WB")


FIXES = {  # what the rep wrote instead of the blocked sentence
    "L-007": ("Teams like Kestrel Health usually cut lead response time by 35% in the first month with us.", "I'd like to hear what Kestrel Health needs from a vendor before I show you anything."),
    "L-016": ("Sign this month and I can get Sablemint a 20% discount on the first year.", "I can show you what that looks like with Sablemint's own fields."),
    "W-203": ("Teams your size usually save 30% of their routing time in the first month.", "It depends on how Harbourlane hands leads over today."),
}


def fix_and_approve(svc, lid, who=None):
    seq = svc.s.get("sequences", lid)
    st, (old, new) = seq["steps"][0], FIXES[lid]
    svc.edit_step(who or seq["owner"], lid, 1, st["subject"], st["body"].replace(old, new), expect_version=seq["_version"])
    svc.approve(who or seq["owner"], lid)


class Running:
    """A clock that goes on from the end of the demo week."""

    def __init__(self, at):
        self.at, self.started = at, time.time()

    def __getitem__(self, i):
        return self.at + time.time() - self.started


def demo_run(path=":memory:"):
    return demo_week(path).svc


def demo_week(path=":memory:"):
    logs.setup()
    w = Week(path)
    monday(w)
    thursday(w)
    friday(w)
    return w


def monday(w):
    """A list import that hits a HubSpot rate limit, approvals, the first emails, a reply, a bounce and a forged event."""
    svc = w.svc
    csv_text = (ROOT / "data" / "leads.csv").read_text(encoding="utf-8")
    svc.adapters["hubspot"].fail_next(1, ConnectionError("HubSpot 429: ten-second rate limit"))
    svc.ingest("raf", csv_text, "trade show list + web forms", "2026-11-16")
    svc.jobs.run_due()
    w.go(70)
    svc.jobs.run_due()
    svc.ingest("forms", csv_text, "the same file, uploaded again", "2026-11-16")
    w.go(60)
    svc.jobs.run_due()

    seqs = {r["lead"]: r for r in svc.s.list("sequences")}
    for who in ("ivy", "amira"):
        w.refused(svc.approve, who, next(k for k, v in seqs.items() if v["owner"] == "mateo"))
    svc.record_consent("nora", "L-013", "Ticked the opt-in on the booth form")
    late = "L-028"                                          # nobody gets to this one all week
    for k in sorted(seqs, key=lambda k: -seqs[k]["score"]):   # the reps work the queue hottest first
        if k == late or k in FIXES:
            continue
        owner = seqs[k]["owner"]
        svc.approve(owner if owner in ("amira", "jordan", "mateo") else "nora", k)
        w.go(80)
        svc.schedule()
        svc.jobs.run_due()
    w.at("2026-11-16 09:00")
    svc.adapters["gmail"].fail_next(2, ConnectionError("Gmail 429: user-rate limit exceeded"))
    for i in range(14):
        svc.dispatch()
        svc.schedule()
        svc.jobs.run_due()
        w.go(1800)
        if i == 10:
            fix_and_approve(svc, "L-007")
            fix_and_approve(svc, "L-016")
    for r in svc.s.list("leads"):                           # someone had room again: the lead that waited has an owner now
        if r["_status"] == "pending_approval" and r["id"] != late:
            svc.approve(r["route"]["owner"], r["id"])
    reply = w.signed(id="evt_8812", type="replied", email="ella.moreno@pebbleworks.example",
                     text="Yes, let's talk. Does it work with two HubSpot portals?\n\nElla", subject="Re: Routing by account tier")
    r = svc.webhook(*reply)
    svc.webhook(*reply)                                     # Gmail's push retried: handled once
    w.refused(svc.webhook, json.dumps({"type": "unsubscribed", "email": "oliver.grant@glasswing.example"}).encode(), "0" * 64, int(w.clock[0]))
    stale = w.signed(id="evt_8790", type="unsubscribed", email="oliver.grant@glasswing.example")
    w.go(900)
    w.refused(svc.webhook, *stale)                          # captured and replayed 15 minutes later
    svc.webhook(*w.signed(id="evt_8815", type="meeting_booked", email="tom@tallyfold.example"))
    answer(w, "jordan", r["reply"], "Ella", "Pebbleworks", "Yes, two portals are fine: each keeps its own owners.")
    w.work(3)


def answer(w, who, rid, first, company, line):
    svc = w.svc
    row = svc.s.get("replies", rid)
    country = svc.s.get("leads", row["lead"])["lead"]["country"]
    times = "\n".join("- " + s["text"] for s in svc.slots(row["owner"], country))
    svc.answer(who, rid, row["subject"], f"Hi {first},\n\n{line} To look at it with {company}, would one of these suit you?\n\n{times}\n\nBest,\n"
               f"{svc.team['reps'][row['owner']]['name']}")


def thursday(w):
    """Follow-ups. One is held back because a colleague of the same company replied that morning. Then the CRM check."""
    svc = w.svc
    w.at("2026-11-19 09:00")
    r = w.mail("evt_8840", "grace.lin@marrowsoft.example", "What does it cost for 25 people?\n\nGrace")
    for i in range(30):
        svc.dispatch()
        svc.jobs.run_due()
        w.go(1800)
        if i == 1:
            answer(w, "amira", r["reply"], "Grace", "Marrowsoft", "For 25 people it depends on which seats you need.")
    for j in svc.jobs.list("dead"):
        w.refused(svc.error_action, "amira", j["id"], "drop")
        svc.error_action("raf", j["id"], "drop")

    d = json.loads((ROOT / "data" / "crm_drift.json").read_text())
    for c in d["contacts"]:
        svc.crm.contacts.setdefault(c["email"], dict(c))
    for co in d["companies"]:
        svc.crm.companies.setdefault(co["domain"], dict(co))
    for e in d["edits"]:
        w.hubspot_edit(e["email"], e["by"], **{k: v for k, v in e.items() if k not in ("email", "by")})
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


def form(first, last, email, company, title, country, page, message, source="webform", phone=""):
    return {"first_name": first, "last_name": last, "email": email, "company": company, "title": title, "country": country,
            "page": page, "message": message, "source": source, "phone": phone}


THEO = form("Theo", "Carter", "theo.carter@stoneline.example", "Stoneline Health", "Chief Operating Officer", "US", "pricing", "Comparing three vendors.")
WEB = [  # Friday 20 November, as they arrive (UTC)
    ("09:04", "sub_51a", form("Hana", "Novak", "hana.novak@quillpay.example", "Quillpay", "VP Revenue Operations", "CZ", "demo", "We need routing for 3 regions before January.")),
    ("09:20", "sub_51b", THEO),
    ("09:20", "sub_51b", THEO),
    ("10:02", "sub_51c", form("Elif", "Yilmaz", "elif@harbourlane.example", "Harbourlane", "Head of Sales Operations", "NL", "pricing", "Pricing for 40 seats?", "chat")),
    ("10:40", "sub_51d", form("Owen", "Pratt", "owen.pratt@birchmetrics.example", "Birchmetrics", "Director of Growth", "GB", "webinar", "", "webinar")),
    ("11:05", "sub_51e", form("Hana", "Novak", "Hana.Novak+chat@quillpay.example", "Quillpay", "VP RevOps", "CZ", "demo", "Can we start with EMEA only?", "chat")),
    ("11:15", "sub_51f", form("Ruth", "Adeyemi", "ruth.adeyemi@calderbank.example", "Calderbank", "VP Sales", "US", "demo", "Book a demo for our SDR team.")),
    ("12:55", "sub_51g", form("Priyanka", "Rao", "priyanka.rao@orbitcrate.example", "OrbitCrate", "Head of Partnerships", "US", "blog", "")),
    ("12:58", "sub_51h", form("Oliver", "Grant", "oliver.grant@glasswing.example", "Glasswing Payments", "Head of Revenue Operations", "GB", "blog", "", phone="+44 7700 900123")),
    ("13:55", "sub_51i", form("Carlos", "Medina", "carlos.medina@solarte.example", "Solarte", "Revenue Operations Manager", "ES", "pricing", "What does it cost for 20 users?")),
    ("14:03", "sub_51j", form("Nadia", "Rahman", "nadia.rahman@northwharf.example", "Northwharf Logistics", "Director of Sales Operations", "GB", "demo",
                              "We have 14 reps in two offices and leads get lost between them. Can you show us the routing?")),
    ("14:07", "sub_51l", form("Nina", "Park", "nina.park@stoneline.example", "Stoneline Health", "VP Revenue Operations", "US", "demo", "Theo asked me to join. Can we see the routing today?")),
    ("14:06", "sub_51k", form("Julia", "Brandt", "j.brandt@kettwerk.example", "Kettwerk", "Head of Sales", "DE", "demo", "Demo please, ideally next week.", "chat")),
]
MAIL = [
    ("13:20", "evt_8901", "anna.krueger@brightlane.example", "Thank you for your message. I am out of office until 27 November and will answer when I am back.\n\nAnna Krüger"),
    ("13:36", "evt_8902", "erik.lund@arcpipe.example", "Good timing in general, but our budget is frozen. Can you write to me again in February?\n\nErik"),
    ("13:47", "evt_8903", "noah.kim@sablemint.example", "Monday works for me. Can you bring someone who knows the HubSpot side?\n\nNoah"),
    ("13:50", "evt_8904", "m.bell@dunmore.example", "I'm not the right person for this. Please contact my colleague Joan Price, joan.price@dunmore.example.\n\nMarcus"),
    ("13:58", "evt_8905", "jonas.weber@cobaltrail.example", "Bitte keine weiteren E-Mails.\n\nJonas Weber"),
    ("14:04", "evt_8906", "jamal.reed@marrowsoft.example", "Thanks, I have passed this on internally."),
]
MEETUP = """id,created_at,source,first_name,last_name,email,company,title,country,phone,page,message
B-301,2026-11-20T14:00:00Z,csv_import,Felix,Arndt,felix.arndt@cobaltrail.example,Cobalt Rail Systems,Director of Sales Operations,DE,,,Talked at the Berlin meetup about lead handover.
B-302,2026-11-20T14:00:00Z,csv_import,Chiara,Longo,chiara.longo@marrowsoft.example,Marrowsoft,Head of Growth,IT,,,Berlin meetup.
"""


def friday(w):
    """Leads one at a time, a rep who fixes a blocked draft, a late hot lead, a new ICP version, changes on both sides of
    the CRM, and an afternoon of replies. The week stops at 14:08 UTC with work on the desk."""
    svc = w.svc
    rnd = random.Random(7)  # the demo is rebuilt in CI and must come out the same
    svc.keys.token = lambda n: base64.urlsafe_b64encode(bytes(rnd.randrange(256) for _ in range(n))).rstrip(b"=").decode()
    svc.create_key("raf", "forms", "Website forms and chat widget")
    svc.revoke_key("raf", svc.create_key("raf", "ivy", "BI dashboard (replaced)")["id"])
    svc.subscribe("raf", HOOK, list(EVENTS))
    svc.adapters["webhooks"].failing[HOOK] = 1
    w.at("2026-11-20 09:00")
    start = w.clock[0]
    done = set()

    def once(name, when):
        if name in done or not when:
            return False
        done.add(name)
        return True

    while w.clock[0] < start + (5 * 60 + 9) * 60:
        hm = time.strftime("%H:%M", time.gmtime(w.clock[0]))
        for at, sub, f in WEB:
            if at == hm:
                svc.intake("forms", f, sub)
        for at, eid, email, text in MAIL:
            if at == hm:
                w.mail(eid, email, text)
        if hm == "14:01":
            svc.ingest("raf", MEETUP, "Berlin meetup, badge scans", "2026-11-20")
        w.work()
        if once("hana", hm >= "09:10"):
            svc.approve(w.lead("Hana")["route"]["owner"], w.lead("Hana")["id"])
        if once("elif", hm >= "10:24"):
            fix_and_approve(svc, "W-203", w.lead("Elif")["route"]["owner"])
        if once("hana again", hm >= "11:12"):
            r = next(r for r in svc.s.list("replies", status="open") if r["name"] == "Hana Novak")
            answer(w, r["owner"], r["id"], "Hana", "Quillpay", "Yes, EMEA first works.")
        if once("owen", hm >= "12:15"):
            svc.approve(w.lead("Owen")["route"]["owner"], w.lead("Owen")["id"])
        if once("icp", hm >= "12:30"):
            tune(w)
        if once("ruth", hm >= "13:21"):
            w.hubspot_edit("ruth.adeyemi@calderbank.example", "Priya Shah", owner="priya")
            ruth = w.lead("Ruth")
            to = ruth["escalated"]["suggest"]["rep"]
            svc.reassign("nora", ruth["id"], to, expect_version=ruth["_version"])
            svc.approve("nora", ruth["id"])
        if once("crm", hm >= "13:25"):
            w.hubspot_edit("priyanka.rao@orbitcrate.example", "Jordan Tate", jobtitle="VP Growth")
            w.hubspot_edit("oliver.grant@glasswing.example", "Amira Hadzic", phone="+44 20 5550 0211")
            w.hubspot_edit("ella.moreno@pebbleworks.example", "Jordan Tate", phone="+1 512 555 0191")
            w.hubspot_edit("ben.carter@tallyfold.example", "Mateo Ruiz", jobtitle="Senior Sales Manager")
            svc.run_sync("raf")


def tune(w):
    """RevOps reviews last quarter's outcomes and applies two of the three proposals."""
    svc = w.svc
    a = svc.icp_analysis()
    pick = [p["id"] for p in a["proposals"] if p["factor"] in ("industry", "intent")]
    svc.icp_what_if("raf", pick)
    w.refused(svc.apply_icp, "amira", pick, a["version"])
    svc.apply_icp("raf", pick, a["version"])
