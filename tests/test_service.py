import json

import pytest

from leadengine import reconcile as RC
from leadengine import sequences as Q
from leadengine.platform.auth import Forbidden
from leadengine.service import Service, demo_run, sign
from datetime import date


@pytest.fixture(scope="module")
def svc():
    return demo_run()


def seq(svc, lead):
    return next(r for r in svc.s.list("sequences") if r["lead"] == lead)


def test_business_days_skip_weekends_and_holidays():
    assert Q.business_days(date(2026, 11, 20), 1) == date(2026, 11, 23)      # Friday + 1 = Monday
    assert Q.business_days(date(2026, 12, 23), 1) == date(2026, 12, 28)      # skips 24-26 Dec and the weekend
    assert Q.business_days(date(2026, 11, 21), 0) == date(2026, 11, 23)      # a Saturday start moves to Monday


def test_daily_cap_spreads_sends(svc):
    per = {}
    for r in svc.s.list("sequences"):
        if not r["lead"].startswith("L-"):
            continue   # Friday's web leads arrive after RevOps raised the cap to 40
        for st in r["steps"]:
            per[(r["owner"], st["local"][:10])] = per.get((r["owner"], st["local"][:10]), 0) + 1
    assert max(per.values()) <= Q.DAILY_CAP
    assert seq(svc, "L-008")["steps"][0]["local"].startswith("2026-11-17")   # amira's fourth lead moves a day


def test_batch_is_idempotent_and_survives_rate_limit(svc):
    batches = [b for b in svc.s.list("batches") if b["source"] == "trade show list + web forms"]
    assert len(batches) == 1
    job = min((j for j in svc.jobs.list() if j["kind"] == "batch.run"), key=lambda j: j["id"])
    assert job["status"] == "done" and job["attempts"] == 2
    assert any(a["action"] == "batch.duplicate" for a in svc.audit.entries())


def test_sends_once_per_outbox_key(svc):
    sent = svc.adapters["gmail"].sent
    assert len(sent) == len(set(sent.values()))
    assert all(j["attempts"] <= 2 for j in svc.jobs.list() if j["kind"] == "sequence.send" and j["status"] == "done")


def test_events_stop_sequences(svc):
    assert seq(svc, "L-014")["state"] == "stopped: replied"
    assert seq(svc, "L-003")["state"] == "stopped: booked a meeting"
    assert seq(svc, "L-008")["state"] == "stopped: bounced"
    for lead in ("L-014", "L-003", "L-008"):
        assert all(s["state"] != "scheduled" for s in seq(svc, lead)["steps"])


def test_forged_event_is_rejected_and_audited(svc):
    assert seq(svc, "L-021")["_status"] == "active"
    assert any(a["action"] == "webhook.rejected" for a in svc.audit.entries())


def test_signature_check():
    s = Service()
    body = json.dumps({"type": "replied", "email": "x@y.example"}).encode()
    ts = int(s.s.clock())
    assert s.webhook(body, sign(s.s.setting("webhook_secret"), ts, body), ts) == {"stopped": None}
    with pytest.raises(PermissionError):
        s.webhook(body, sign("wrong", ts, body), ts)


def test_approval_rules(svc):
    denied = [a for a in svc.audit.entries() if a["action"] == "denied"]
    who = {a["actor"] for a in denied}
    assert {"ivy", "amira"} <= who
    assert seq(svc, "L-028")["_status"] == "awaiting approval"
    with pytest.raises(Forbidden):
        svc.approve("jordan", "L-028")
    with pytest.raises(ValueError):
        svc.approve("amira", "L-021")   # already active


def test_bounce_parks_job_and_only_revops_drops_it(svc):
    dead = [j for j in svc.jobs.list() if j["kind"] == "sequence.send" and "550" in (j["last_error"] or "")]
    assert dead and dead[0]["status"] == "dropped"
    assert any(a["action"] == "job.drop" and a["actor"] == "raf" for a in svc.audit.entries())


def test_reconcile_finds_drift_and_fixes_only_safe(svc):
    issues = {r["kind"]: r for r in svc.s.list("issues")}
    assert {"duplicate", "owner_left", "account_conflict", "no_owner", "stale_score", "customer_in_sequence"} <= set(issues)
    assert issues["no_owner"]["_status"] == "fixed" and svc.crm.contacts["olivia@cartwheel.example"]["owner"] == "jordan"
    assert issues["duplicate"]["_status"] == "open"
    with pytest.raises(ValueError):
        svc.apply_fix("raf", issues["duplicate"]["id"])
    with pytest.raises(Forbidden):
        svc.apply_fix("nora", issues["owner_left"]["id"])
    assert seq(svc, "L-015")["state"] == "stopped: now a customer"


def test_reconcile_never_suggests_overwriting_an_owner():
    contacts = [{"email": "a@x.example", "firstname": "A", "lastname": "B", "owner": "amira", "lifecycle": "lead"}]
    companies = [{"domain": "x.example", "owner": "luka"}]
    out = RC.run(contacts, companies, [], {"amira": {}, "luka": {}})
    assert [i["kind"] for i in out] == ["account_conflict"] and not out[0]["safe"]


def test_audit_chain_and_secret_hidden(svc):
    assert svc.audit.verify()["ok"]
    assert svc.snapshot()["settings"]["webhook_secret"] == "(set)"
    assert not any("demo-secret" in json.dumps(a) for a in svc.audit.entries())


def test_api_smoke():
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from leadengine.api import make_app
    from leadengine.pipeline import ROOT

    svc = Service()
    svc.allow_user_header = True
    c = TestClient(make_app(svc))
    csv_text = (ROOT / "data" / "leads.csv").read_text(encoding="utf-8")
    assert c.post("/api/batches", json={"csv": csv_text, "start": "2026-11-16"}, headers={"X-User": "ivy"}).status_code == 403
    r = c.post("/api/batches", json={"csv": csv_text, "start": "2026-11-16"}, headers={"X-User": "raf"})
    assert r.status_code == 200
    seqs = c.get("/api/sequences", headers={"X-User": "ivy"}).json()
    mine = next(s for s in seqs if s["owner"] == "amira")
    assert c.post(f"/api/sequences/{mine['lead']}/approve", headers={"X-User": "jordan"}).status_code == 403
    assert c.post(f"/api/sequences/{mine['lead']}/approve", headers={"X-User": "amira"}).status_code == 200
    assert c.post("/api/events", content=b'{"type":"replied","email":"x"}', headers={"X-Signature": "bad"}).status_code == 401
    assert c.get("/api/health").json() == {"ok": True}      # no job counts or audit state for strangers
    assert c.get("/api/ready").json()["ok"]
    assert c.get("/api/audit", headers={"X-User": "ivy"}).json()["verify"]["ok"]
