"""Round 2: single-lead intake, speed to lead, ICP tuning, webhooks in and out, keys, exports, migrations."""
import csv
import io
import json
from datetime import datetime

import pytest

from leadengine import speed as SP
from leadengine import tuning as T
from leadengine.platform.access import sign
from leadengine.platform.auth import Forbidden
from leadengine.platform.store import MIGRATIONS, Conflict, Store
from leadengine.qualify import load_icp
from leadengine.service import EVENTS, Service, demo_run

FRI = 1795161600.0 + 3600  # 2026-11-20 09:00 UTC


@pytest.fixture(scope="module")
def svc():
    return demo_run()


def fresh(at=FRI):
    clock = [at]
    s = Service(Store(":memory:", clock=lambda: clock[0]))
    return s, clock


FORM = {"first_name": "Hana", "last_name": "Novak", "email": "hana.novak@quillpay.example", "company": "Quillpay",
        "title": "VP Revenue Operations", "country": "CZ", "page": "demo", "message": "Routing for 3 regions.", "source": "webform"}


# ---------- migrations ----------
def test_migrations_are_ordered_and_rerun_safely(tmp_path):
    db = tmp_path / "l.db"
    s1 = Store(str(db))
    assert s1.schema_version() == MIGRATIONS[-1][0] >= 4
    assert Store(str(db)).migrate() == []


# ---------- single-lead intake ----------
def test_web_lead_goes_through_the_pipeline_once():
    s, clock = fresh()
    r = s.intake("forms", FORM, "sub_1")
    s.intake("forms", FORM, "sub_1")                        # the form retried
    s.jobs.run_due()
    leads = [x for x in s.s.list("leads") if x["id"].startswith("W-")]
    assert len(leads) == 1 and r["status"] == "queued"
    lead = leads[0]
    assert lead["route"]["owner"] and lead["sla"]["minutes"] == 15     # hot: 15-minute target
    assert s.s.get("sequences", lead["id"])["state"] == "awaiting approval"


def test_same_person_from_chat_merges_into_the_stored_lead():
    s, clock = fresh()
    s.intake("forms", FORM, "sub_1")
    s.jobs.run_due()
    s.intake("forms", dict(FORM, email="Hana.Novak@QuillPay.example ", source="chat", message="EMEA first?"), "sub_2")
    s.jobs.run_due()
    leads = [x for x in s.s.list("leads") if x["id"].startswith("W-")]
    assert len(leads) == 1
    assert leads[0]["merged"][-1] == "sub_2" and "EMEA first?" in leads[0]["lead"]["message"]
    assert leads[0]["lead"]["sources"] == ["chat", "webform"]


def test_intake_needs_the_service_role_and_an_email():
    s, _ = fresh()
    with pytest.raises(Forbidden):
        s.intake("amira", FORM, "x")
    with pytest.raises(ValueError):
        s.intake("forms", dict(FORM, email=""), "y")


def test_lead_search_filters_and_pages(svc):
    hot = svc.leads("ivy", hot=True, limit=5)
    assert hot["total"] >= 5 and len(hot["items"]) == 5 and all(i["hot"] for i in hot["items"])
    assert svc.leads("ivy", q="quillpay")["items"][0]["company"] == "Quillpay"
    page2 = svc.leads("ivy", limit=5, offset=5)["items"]
    assert {i["id"] for i in page2}.isdisjoint({i["id"] for i in svc.leads("ivy", limit=5)["items"]})


# ---------- editing a blocked draft ----------
def test_edited_step_is_checked_again_and_unblocks_approval():
    s, _ = fresh()
    form = dict(FORM, first_name="Elif", last_name="Yilmaz", email="elif@harbourlane.example", company="Harbourlane",
                title="Head of Sales Operations", country="NL", page="pricing", message="Pricing for 40 seats?")
    s.intake("forms", form, "sub_e")
    s.jobs.run_due()
    lid = next(x["id"] for x in s.s.list("leads") if x["lead"]["email"] == "elif@harbourlane.example")
    seq = s.s.get("sequences", lid)
    owner = seq["owner"]
    bad = dict(seq["steps"][0], body="Hi Elif, Harbourlane gets a guaranteed 50% discount. Best")
    out = s.edit_step(owner, lid, 1, bad["subject"], bad["body"], expect_version=seq["_version"])
    assert out["steps"][0]["problems"]
    with pytest.raises(ValueError):
        s.approve(owner, lid)
    with pytest.raises(Conflict):
        s.edit_step(owner, lid, 1, "x", "y", expect_version=seq["_version"])
    good = "Hi Elif,\n\nThanks for asking about Harbourlane. Could we talk on Monday?\n\nBest"
    out = s.edit_step(owner, lid, 1, "Harbourlane", good)
    assert out["steps"][0]["problems"] == []
    s.approve(owner, lid)
    assert s.s.get("leads", lid)["responded_at"]


def test_only_owner_or_manager_edits():
    s, _ = fresh()
    s.intake("forms", FORM, "sub_1")
    s.jobs.run_due()
    lid = next(x["id"] for x in s.s.list("leads") if x["id"].startswith("W-"))
    other = next(u for u in ("amira", "jordan", "luka", "priya", "mateo") if u != s.s.get("sequences", lid)["owner"])
    with pytest.raises(Forbidden):
        s.edit_step(other, lid, 1, "a", "b")
    with pytest.raises(Forbidden):
        s.edit_step("raf", lid, 1, "a", "b")


# ---------- speed to lead ----------
def test_business_hour_clock():
    sat = datetime(2026, 11, 21, 22, 0)
    assert SP.due(sat, 15) == datetime(2026, 11, 23, 8, 15)             # Saturday night -> Monday morning
    assert SP.due(datetime(2026, 11, 20, 17, 0), 240) == datetime(2026, 11, 23, 11, 0)
    assert SP.business_minutes(datetime(2026, 11, 20, 17, 50), datetime(2026, 11, 23, 8, 10)) == 20
    assert SP.due(datetime(2026, 12, 24, 17, 0), 120).date().isoformat() == "2026-12-28"  # holidays skipped


def test_breach_escalates_once_with_a_rep_who_has_room():
    s, clock = fresh()
    s.intake("forms", FORM, "sub_1")
    s.jobs.run_due()
    lid = next(x["id"] for x in s.s.list("leads") if x["id"].startswith("W-"))
    clock[0] += 10 * 60
    assert s.check_sla()["escalated"] == []
    clock[0] += 10 * 60
    assert s.check_sla()["escalated"] == [lid]
    assert s.check_sla()["escalated"] == []                              # once
    s.jobs.run_due()
    lead = s.s.get("leads", lid)
    sug = lead["escalated"]["suggest"]
    assert sug["rep"] != lead["route"]["owner"]
    assert any("past the 15-minute target" in c["text"] for c in s.adapters["slack"].calls)


def test_manager_reassigns_and_the_draft_follows():
    s, clock = fresh()
    s.intake("forms", FORM, "sub_1")
    s.jobs.run_due()
    lid = next(x["id"] for x in s.s.list("leads") if x["id"].startswith("W-"))
    old = s.s.get("leads", lid)["route"]["owner_name"]
    with pytest.raises(Forbidden):
        s.reassign("amira", lid, "jordan")
    s.reassign("nora", lid, "amira" if s.s.get("leads", lid)["route"]["owner"] != "amira" else "luka")
    seq = s.s.get("sequences", lid)
    assert old not in seq["steps"][0]["body"] and seq["owner"] in ("amira", "luka")
    assert any(a["action"] == "lead.reassigned" for a in s.audit.entries())


def test_demo_friday_story(svc):
    by = {r["lead"]["first_name"]: r for r in svc.s.list("leads", limit=1000) if r["id"].startswith("W-")}
    assert by["Hana"]["response_minutes"] <= 15 and not by["Hana"].get("escalated")
    assert by["Elif"]["escalated"] and by["Elif"]["responded_at"]
    ruth = by["Ruth"]
    assert ruth["escalated"]["suggest"]["rep"] == ruth["route"]["owner"]  # the suggested rep took it
    assert len(by["Hana"]["merged"]) == 2                                 # form + chat, one lead
    sp = svc.speed()
    assert sp["breached"] >= 3 and sp["median_hot"] is not None


# ---------- ICP tuning (evals with planted signals) ----------
PLANTED = {"industry:healthcare", "size:1000-4999", "intent:webinar"}


def test_tuning_finds_the_planted_signals_on_the_demo_history():
    a = T.analyse(T.history(), load_icp())
    assert {p["id"] for p in a["proposals"]} == PLANTED
    hc = next(p for p in a["proposals"] if p["id"] == "industry:healthcare")
    assert hc["to"] > hc["from"] and hc["n"] >= T.MIN_N and "booked a meeting" in hc["why"]


def test_tuning_eval_over_many_histories():
    """Recall of planted signals and false proposals per history, over 40 seeded histories."""
    icp, found, false = load_icp(), 0, 0
    for seed in range(1, 41):
        ids = {p["id"] for p in T.analyse(T.history(seed=seed), icp)["proposals"]}
        found += len(ids & PLANTED)
        false += len(ids - PLANTED)
    assert found / (3 * 40) >= 0.7
    assert false / 40 <= 0.4


def test_tuning_proposes_nothing_when_weights_match_reality():
    icp = load_icp()
    truth = T.apply(icp, [{"factor": f, "value": v, "to": p} for f, d in T.TRUE.items() for v, p in d.items()])
    false = sum(len(T.analyse(T.history(seed=s), truth)["proposals"]) for s in range(1, 21))
    assert false / 20 <= 0.5


def test_what_if_and_apply_are_versioned_and_rescore(svc):
    assert svc.s.setting("icp_version") == 2
    changed = [a for a in svc.audit.entries() if a["action"] == "icp.changed"]
    assert len(changed) == 1 and changed[0]["actor"] == "raf"
    assert svc.icp["industries"]["healthcare"] > 6
    with pytest.raises(Conflict):
        svc.apply_icp("raf", ["size:1000-4999"], 1)
    w = svc.icp_what_if("ivy", ["size:1000-4999"])
    assert all(c["from"] != c["to"] for c in w["changes"])


# ---------- webhooks in ----------
def test_mailbox_webhook_window_and_once():
    s, clock = fresh()
    secret = s.s.setting("webhook_secret")
    body = json.dumps({"id": "evt_1", "type": "replied", "email": "x@y.example"}).encode()
    ts = int(clock[0])
    assert s.webhook(body, sign(secret, ts, body), ts) == {"stopped": None}
    assert s.webhook(body, sign(secret, ts, body), ts)["duplicate"]
    clock[0] += 301
    other = json.dumps({"id": "evt_2", "type": "replied", "email": "x@y.example"}).encode()
    with pytest.raises(PermissionError, match="limit 300"):
        s.webhook(other, sign(secret, ts, other), ts)
    with pytest.raises(PermissionError, match="timestamp"):
        s.webhook(other, sign(secret, ts, other), None)


# ---------- webhooks out ----------
def test_outgoing_webhooks_are_signed_and_retried(svc):
    sent = [c for c in svc.adapters["webhooks"].calls if c["op"] == "post"]
    events = {c["kw"]["headers"]["X-Relay-Event"] if "kw" in c else c["headers"]["X-Relay-Event"] for c in sent}
    assert {"lead.created", "lead.hot", "sla.breached", "icp.changed"} <= events
    first = sent[0].get("kw", sent[0])
    sub = svc.s.x("SELECT secret FROM subscriptions").fetchone()["secret"]
    assert first["headers"]["X-Relay-Signature"] == sign(sub, first["headers"]["X-Relay-Timestamp"], first["body"].encode())
    assert any(j["kind"] == "webhook.deliver" and j["attempts"] >= 2 for j in svc.jobs.list("done", limit=1000))


def test_subscription_rules():
    s, _ = fresh()
    with pytest.raises(ValueError):
        s.subscribe("raf", "http://insecure.example/x", ["lead.created"])
    with pytest.raises(ValueError):
        s.subscribe("raf", "https://ok.example/x", ["lead.deleted"])
    with pytest.raises(Forbidden):
        s.subscribe("nora", "https://ok.example/x", list(EVENTS))


# ---------- settings, keys, exports ----------
def test_settings_have_ranges():
    s, _ = fresh()
    for key, bad in (("daily_cap", 0), ("daily_cap", 500), ("sla_hot_minutes", 1), ("max_attempts", "lots")):
        with pytest.raises(ValueError):
            s.update_setting("raf", key, bad)
    s.update_setting("raf", "sla_hot_minutes", 10)
    assert s.s.setting("sla_hot_minutes") == 10


def test_exports_are_role_checked_and_audited(svc):
    with pytest.raises(Forbidden):
        svc.export_csv("amira", "leads")
    rows = list(csv.DictReader(io.StringIO(svc.export_csv("nora", "leads"))))
    assert {"id", "score", "owner", "response_minutes", "reasons"} <= set(rows[0])
    assert any(a["action"] == "export" for a in svc.audit.entries())


def test_api_keys_rate_limits_and_new_endpoints():
    from fastapi.testclient import TestClient

    from leadengine.api import make_app

    s, clock = fresh()
    s.allow_user_header = False
    s.limits.per_minute = 30
    c = TestClient(make_app(s))
    raf_key = s.keys.create("raf", "setup", "raf")["key"]
    form_key = c.post("/api/keys", json={"user": "forms", "label": "site"}, headers={"X-API-Key": raf_key}).json()["key"]
    assert c.get("/api/leads", headers={"X-User": "raf"}).status_code == 401
    r = c.post("/api/leads", json=FORM, headers={"X-API-Key": form_key, "Idempotency-Key": "sub_9"})
    assert r.status_code == 202 and r.json()["result"]["status"] == "pending_approval"
    lid = r.json()["result"]["lead"]
    assert c.get("/api/leads?hot=true", headers={"X-API-Key": raf_key}).json()["items"][0]["id"] == lid
    assert c.get(f"/api/leads/{lid}", headers={"X-API-Key": raf_key}).json()["sla"]["minutes"] == 15
    assert c.put("/api/settings/daily_cap", json={"value": 0}, headers={"X-API-Key": raf_key}).status_code == 422
    assert c.get("/api/export/leads.csv", headers={"X-API-Key": raf_key}).text.startswith("id,email")
    assert c.get("/api/icp/analysis", headers={"X-API-Key": raf_key}).json()["proposals"]
    codes = [c.get("/api/speed", headers={"X-API-Key": raf_key}).status_code for _ in range(40)]
    assert 429 in codes
    body = json.dumps({"id": "e1", "type": "replied", "email": "a@b.example"}).encode()
    ts = str(int(clock[0]))
    ok = c.post("/api/events", content=body, headers={"X-Timestamp": ts, "X-Signature": sign(s.s.setting("webhook_secret"), ts, body)})
    assert ok.status_code == 200
    assert c.post("/api/events", content=body, headers={"X-Timestamp": ts, "X-Signature": "0"}).status_code == 401


def test_worker_tick_runs_due_jobs(tmp_path, monkeypatch):
    from leadengine.__main__ import main

    monkeypatch.setenv("LEADS_DB", str(tmp_path / "w.db"))
    assert main(["worker", "--once"]) == 0
