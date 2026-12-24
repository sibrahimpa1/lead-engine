"""Problems found in the security and reliability review, each with the case that used to go wrong."""
import csv
import io
import json
import threading

import pytest

from leadengine.drafts import check
from leadengine.platform import outbound
from leadengine.platform.access import RateLimit, sign
from leadengine.platform.auth import Forbidden
from leadengine.platform.jobs import LEASE, Jobs
from leadengine.platform.store import Conflict, Store
from leadengine.sequences import at_local
from leadengine.service import Service
from datetime import date

FRI = 1795165200.0  # 2026-11-20 09:00 UTC
FORM = {"first_name": "Hana", "last_name": "Novak", "email": "hana.novak@quillpay.example", "company": "Quillpay",
        "title": "VP Revenue Operations", "country": "CZ", "page": "demo", "message": "Routing for 3 regions.", "source": "webform"}


def fresh(path=":memory:"):
    clock = [FRI]
    return Service(Store(str(path), clock=lambda: clock[0])), clock


def add(s, sub="s1", **kw):
    s.intake("forms", dict(FORM, **kw), sub)
    s.jobs.run_due()
    return s.s.list("leads")[-1]


def event(s, clock, **ev):
    body = json.dumps(ev).encode()
    ts = int(clock[0])
    return s.webhook(body, sign(s.s.setting("webhook_secret"), ts, body), ts)


def client(s, **kw):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from leadengine.api import make_app
    s.allow_user_header = True
    return TestClient(make_app(s), **kw)


# ---------- two processes, one database ----------
def test_two_workers_never_run_the_same_job(tmp_path):
    ran, stores = [], [Store(str(tmp_path / "j.db")) for _ in range(4)]
    workers = [Jobs(s) for s in stores]
    for j in workers:
        j.handler("x")(lambda p, job: ran.append(p["n"]))
    for n in range(60):
        workers[0].enqueue("x", {"n": n}, key=f"x{n}")
    threads = [threading.Thread(target=j.run_due) for j in workers]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(ran) == list(range(60))


def test_parallel_requests_share_the_connection_safely(tmp_path):
    s = Store(str(tmp_path / "t.db"))
    s.set_setting("k", 1)
    seen = []
    threads = [threading.Thread(target=lambda: seen.extend(s.setting("k") for _ in range(400))) for _ in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert set(seen) == {1} and len(seen) == 4800


def test_audit_chain_survives_parallel_writers(tmp_path):
    svcs = [Service(Store(str(tmp_path / "a.db"))) for _ in range(3)]
    threads = [threading.Thread(target=lambda s=s: [s.audit.record("x", "y") for _ in range(30)]) for s in svcs]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert svcs[0].audit.verify()["ok"] and len(svcs[0].audit.entries(limit=1000)) == 90


def test_job_of_a_dead_worker_runs_again_after_its_lease():
    s, clock = fresh()
    done = []
    s.jobs.handler("x")(lambda p, job: done.append(1))
    j = s.jobs.enqueue("x", {})
    s.s.x("UPDATE jobs SET status='running', attempts=1, lease_until=? WHERE id=?", (clock[0] + LEASE, j["id"]))
    s.jobs.run_due()
    assert not done
    clock[0] += LEASE + 1
    s.jobs.run_due()
    assert done and s.jobs.get(j["id"])["status"] == "done"


def test_the_worker_scores_with_the_icp_the_api_applied(tmp_path):
    api, worker = Service(Store(str(tmp_path / "i.db"))), Service(Store(str(tmp_path / "i.db")))
    p = api.icp_analysis()["proposals"][0]
    api.apply_icp("raf", [p["id"]], 1)
    assert worker.icp == api.icp and worker.icp_analysis()["version"] == 2


def test_contacts_survive_a_restart(tmp_path):
    s, _ = fresh(tmp_path / "c.db")
    add(s)
    again, _ = fresh(tmp_path / "c.db")
    assert again.crm.contacts["hana.novak@quillpay.example"]["firstname"] == "Hana"


# ---------- sending ----------
def ready_to_send(s, clock):
    lead = add(s)
    s.approve(lead["route"]["owner"], lead["id"])
    clock[0] += 3 * 3600
    s.dispatch()
    return lead["id"]


def test_a_crash_while_sending_never_mails_twice():
    s, clock = fresh()
    lid = ready_to_send(s, clock)
    s._claim(s.s.get("sequences", lid)["steps"][0]["key"], "luka", FORM["email"])                                   # the worker wrote its claim, sent, and died
    s.jobs.run_due()
    assert s.adapters["gmail"].sent == {}
    dead = s.jobs.list("dead")[0]
    assert "sent folder" in dead["last_error"]
    s.error_action("raf", dead["id"], "retry")         # a person checked: it was not sent
    s.jobs.run_due()
    assert len(s.adapters["gmail"].sent) == 1


def test_a_timeout_from_the_mailbox_is_not_retried_blindly():
    s, clock = fresh()
    ready_to_send(s, clock)
    s.adapters["gmail"].fail_next(1, TimeoutError("no answer"))
    s.jobs.run_due()
    assert s.jobs.list("dead") and s.s.x("SELECT state FROM outbox").fetchone()[0] == "sending"


def test_a_reply_during_the_send_keeps_the_sequence_stopped():
    s, clock = fresh()
    lid = ready_to_send(s, clock)
    real = s.adapters["gmail"].call

    def slow(op, **kw):
        event(s, clock, id="e1", type="replied", email=FORM["email"])
        return real(op, **kw)
    s.adapters["gmail"].call = slow
    s.jobs.run_due()
    seq = s.s.get("sequences", lid)
    assert seq["_status"] == "stopped" and [x["state"] for x in seq["steps"]] == ["sent", "cancelled", "cancelled"]


def test_approval_is_for_the_text_you_read():
    s, _ = fresh()
    lead = add(s)
    seq = s.s.get("sequences", lead["id"])
    s.edit_step(seq["owner"], lead["id"], 1, "Quillpay", "Hi Hana, could we talk about Quillpay?")
    with pytest.raises(Conflict):
        s.approve(seq["owner"], lead["id"], expect_version=seq["_version"])


def test_a_rep_stops_only_their_own_sequence():
    s, _ = fresh()
    lead = add(s)
    other = next(u for u in ("amira", "luka", "jordan") if u != lead["route"]["owner"])
    with pytest.raises(Forbidden):
        s.stop_sequence(other, lead["id"], "x")
    assert s.audit.entries()[0]["action"] == "denied"   # the refusal is kept although the call failed
    s.stop_sequence("nora", lead["id"], "x")


def test_send_time_follows_daylight_saving():
    assert at_local(date(2026, 7, 1), "DE")["send_at"] == "2026-07-01T07:30Z"
    assert at_local(date(2026, 12, 1), "DE")["send_at"] == "2026-12-01T08:30Z"


# ---------- mailbox events ----------
def test_events_match_the_address_however_it_is_typed():
    s, clock = fresh()
    lead = add(s)
    assert event(s, clock, id="e1", type="unsubscribed", email=" Hana.Novak+x@QuillPay.example")["stopped"] == lead["id"]


def test_a_malformed_event_is_refused_and_can_be_sent_again_correctly():
    s, clock = fresh()
    lead = add(s)
    for bad in ({"id": "e1", "type": "exploded", "email": FORM["email"]}, {"id": "e1", "type": "replied"}, ["x"]):
        body = json.dumps(bad).encode()
        with pytest.raises(ValueError):
            s.webhook(body, sign(s.s.setting("webhook_secret"), int(clock[0]), body), int(clock[0]))
    assert event(s, clock, id="e1", type="replied", email=FORM["email"])["stopped"] == lead["id"]


def test_no_secret_means_no_events():
    s, clock = fresh()
    s.s.set_setting("webhook_secret", "")
    with pytest.raises(PermissionError, match="secret"):
        event(s, clock, id="e1", type="replied", email="x@y.example")


# ---------- intake and imports ----------
@pytest.mark.parametrize("bad", [{"email": "nobody"}, {"email": "a@b.example\nBcc: x@y.example"}, {"first_name": {"$ne": 1}},
                                 {"message": "x" * 5000}, {"email": "<img src=x>@y.example"}])
def test_intake_refuses_bad_values(bad):
    s, _ = fresh()
    with pytest.raises(ValueError):
        s.intake("forms", dict(FORM, **bad), "s1")


def test_a_reused_submission_id_with_other_data_is_a_conflict():
    s, _ = fresh()
    s.intake("forms", FORM, "s1")
    with pytest.raises(Conflict):
        s.intake("forms", dict(FORM, email="other@quillpay.example"), "s1")


def csv_of(*rows):
    head = ["id", "created_at", "source", "first_name", "last_name", "email", "company", "title", "country", "phone", "page", "message"]
    return "\n".join([",".join(head)] + [",".join(r.get(k, "") for k in head) for r in rows])


def test_a_second_file_with_the_same_row_ids_overwrites_nobody():
    s, _ = fresh()
    a = {"id": "1", "first_name": "Ann", "last_name": "Lee", "email": "ann@tallyfold.example", "company": "Tallyfold", "title": "VP Sales", "country": "GB"}
    b = dict(a, first_name="Bo", last_name="Ray", email="bo@pebbleworks.example", company="Pebbleworks")
    s.ingest("raf", csv_of(a), "one", "2026-11-20")
    s.ingest("raf", csv_of(b, a), "two", "2026-11-20")
    s.jobs.run_due()
    leads = s.s.list("leads")
    assert sorted(r["lead"]["email"] for r in leads) == ["ann@tallyfold.example", "bo@pebbleworks.example"]
    assert len({q["email"] for q in s.s.list("sequences")}) == len(s.s.list("sequences"))


def test_rows_without_an_address_are_skipped_not_merged_together():
    s, _ = fresh()
    s.ingest("raf", csv_of({"id": "1", "first_name": "Ann", "email": "none"}, {"id": "2", "first_name": "Bo", "email": ""}), "x", "2026-11-20")
    s.jobs.run_due()
    assert s.s.list("leads") == [] and s.s.list("batches")[0]["summary"]["skipped"] == 2


def test_a_blocked_draft_from_an_import_can_be_edited():
    from leadengine.pipeline import ROOT
    s, _ = fresh()
    s.ingest("raf", (ROOT / "data" / "leads.csv").read_text(encoding="utf-8"), "x", "2026-11-20")
    s.jobs.run_due()
    seq = s.s.get("sequences", "L-016")
    assert seq["steps"][0]["problems"]
    s.edit_step(seq["owner"], "L-016", 1, "Sablemint", "Hi Noah, yes, Sablemint can use Salesforce with us. Shall we talk?")
    assert s.approve(seq["owner"], "L-016")["state"] == "active"


def test_exports_cannot_run_formulas():
    s, _ = fresh()
    add(s, company='=HYPERLINK("https://evil.example")')
    row = next(csv.DictReader(io.StringIO(s.export_csv("nora", "leads"))))
    assert row["company"].startswith("'=")


# ---------- drafts ----------
LEAD = {"first_name": "Ann", "company": "Tallyfold", "title": "", "message": "We have 240 seats."}


def test_part_of_a_number_is_still_an_invented_number():
    assert any("'24'" in p for p in check({"subject": "x", "body": "Ann, Tallyfold saves 24 hours."}, LEAD))
    assert check({"subject": "x", "body": "Ann, 240 seats at Tallyfold."}, LEAD) == []


def test_drafts_carry_no_links_and_no_extra_headers():
    assert "contains a link" in check({"subject": "x", "body": "Ann, Tallyfold: see https://evil.example/pay"}, LEAD)
    assert any("one line" in p for p in check({"subject": "x\nBcc: a@b.example", "body": "Ann, Tallyfold"}, LEAD))


# ---------- outgoing webhooks ----------
def dns(*ips):
    return lambda host, port, type=None: [(2, 1, 6, "", (ip, port)) for ip in ips]


@pytest.mark.parametrize("url", ["http://ok.com/x", "https://user:pw@ok.com/", "https://ok.com:22/", "https://ok.com/a b", "file:///etc/passwd", "https:///x", 7])
def test_webhook_urls_are_restricted(url):
    with pytest.raises(outbound.Refused):
        outbound.allowed(url, dns("93.184.216.34"))


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "192.168.1.1", "::1", "fd00::1", "::ffff:10.0.0.1", "0.0.0.0", "100.64.0.1"])
def test_webhooks_never_reach_a_private_address(ip):
    with pytest.raises(outbound.Refused):
        outbound.allowed("https://ok.com/x", dns("93.184.216.34", ip))


def test_delivery_connects_to_the_address_it_checked_and_ignores_redirects():
    seen = {}

    class Conn:
        def __init__(self, host, port, address, context):
            seen.update(host=host, address=address)

        def request(self, *a, **kw):
            pass

        def getresponse(self):
            return type("R", (), {"status": 302, "read": lambda self, n: b""})()

        def close(self):
            seen["closed"] = True
    with pytest.raises(ConnectionError, match="302"):
        outbound.post("https://ok.com/x", "{}", {}, dns("93.184.216.34"), Conn)
    assert seen == {"host": "ok.com", "address": "93.184.216.34", "closed": True}


# ---------- CRM report ----------
def test_new_problems_are_never_hidden_by_old_ones():
    s, _ = fresh()
    bad = {"id": "C-1", "email": "z@vantor.example", "firstname": "Z", "lastname": "Z", "owner": "nils", "lifecycle": "lead"}
    s.crm.contacts[bad["email"]] = bad
    s._reconcile()
    s.crm.contacts["a@vantor.example"] = {**bad, "id": "C-2", "email": "a@vantor.example", "firstname": "A"}
    s._reconcile()
    assert {i["target"] for i in s.s.list("issues", status="open")} == {"a@vantor.example", "z@vantor.example"}
    s.crm.contacts["a@vantor.example"] = {**bad, "id": "C-2", "email": "a@vantor.example", "firstname": "A", "owner": "luka"}
    s._reconcile()
    assert {i["target"] for i in s.s.list("issues", status="open")} == {"z@vantor.example"}


# ---------- API ----------
def test_the_service_asks_for_keys_unless_told_it_is_a_demo(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from leadengine import api
    monkeypatch.setenv("LEADS_DB", str(tmp_path / "x.db"))
    for mode, header in (("", False), ("keys", False), ("demo", True)):
        monkeypatch.setenv("LEADS_AUTH", mode)
        assert api._service().state.service.allow_user_header is header
    monkeypatch.setenv("LEADS_AUTH", "")
    monkeypatch.setenv("LEADS_DB", str(tmp_path / "y.db"))
    assert api._service().state.service.s.setting("webhook_secret") == ""   # the demo secret is public


def test_a_key_cannot_do_more_than_the_person_who_made_it():
    s, _ = fresh()
    with pytest.raises(Forbidden):
        s.create_key("raf", "nora", "borrowed rights")
    assert s.create_key("raf", "forms", "site")["key"]


def test_bad_requests_are_answers_not_crashes():
    s, _ = fresh()
    c, h = client(s, raise_server_exceptions=False), {"X-User": "raf"}
    assert c.post("/api/batches", json={}, headers=h).status_code == 422
    assert c.post("/api/batches", json={"csv": "a,b\n1,2"}, headers=h).status_code == 422
    assert c.post("/api/batches", json={"csv": csv_of(), "start": "soon"}, headers=h).status_code == 422
    assert c.post("/api/leads/L-1/reassign", json={"rep": "amira"}, headers={"X-User": "nora", "If-Match": "abc"}).status_code == 400
    assert c.post("/api/issues/R-9/fix", headers=h).status_code == 404
    assert c.post("/api/errors/99/retry", headers=h).status_code == 404
    assert c.post("/api/webhooks", json={"url": "https://127.0.0.1/x", "events": ["lead.hot"]}, headers=h).status_code == 422


def test_large_bodies_are_refused_and_headers_are_set():
    s, _ = fresh()
    c = client(s)
    assert c.post("/api/batches", content=b"x" * 2_100_000, headers={"X-User": "raf"}).status_code == 413
    r = c.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff" and "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_failed_sign_ins_are_slowed_down():
    s, _ = fresh()
    c = client(s)
    codes = [c.get("/api/leads", headers={"X-API-Key": f"rl_{i}"}).status_code for i in range(40)]
    assert codes[0] == 401 and codes[-1] == 429
    assert c.get("/api/leads", headers={"X-User": "ivy"}).status_code == 200   # people who are signed in are not affected


def test_rate_limit_memory_is_bounded(monkeypatch):
    monkeypatch.setattr(RateLimit, "MAX", 50)
    now = [0.0]
    r = RateLimit(lambda: now[0], per_minute=10)
    for i in range(500):
        now[0] += 1
        r.take(f"ip{i}")
    assert len(r.buckets) <= 61


def test_the_first_key_is_made_on_the_server(tmp_path, monkeypatch, capsys):
    from leadengine.__main__ import main
    monkeypatch.setenv("LEADS_DB", str(tmp_path / "k.db"))
    assert main(["key", "raf"]) == 0
    key = capsys.readouterr().out.strip()
    assert Service(Store(str(tmp_path / "k.db"))).keys.verify(key) == "raf"
