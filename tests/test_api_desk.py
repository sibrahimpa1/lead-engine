"""The new endpoints: status codes, roles, and what a role may see."""
import pytest

from helpers import FORM, approved

pytest.importorskip("fastapi")
pytest.importorskip("httpx")


def client(b):
    from fastapi.testclient import TestClient

    from leadengine.api import make_app
    b.s.allow_user_header = True
    return TestClient(make_app(b.s))


def test_reply_over_the_api():
    b, lid = approved()
    owner, c = b.seq(lid)["owner"], client(b)
    rid = b.reply("What does it cost?")
    me, other = {"X-User": owner}, {"X-User": "priya" if owner != "priya" else "jordan"}
    row = c.get("/api/replies?status=open", headers=me).json()[0]
    good = {"subject": "Re: x", "body": "Hi Hana,\n\nIt depends on the seats.\n\nBest,\nM"}
    assert c.post(f"/api/replies/{rid}/answer", json=good, headers=other).status_code == 403
    assert c.post(f"/api/replies/{rid}/answer", json={"subject": "x"}, headers=me).status_code == 422
    assert c.post(f"/api/replies/{rid}/answer", json=dict(good, body="We guarantee 30%"), headers=me).status_code == 422
    assert c.post(f"/api/replies/{rid}/answer", json=good, headers={**me, "If-Match": "99"}).status_code == 409
    assert c.post(f"/api/replies/{rid}/answer", json=good, headers={**me, "If-Match": str(row["version"])}).json()["status"] == "answered"
    assert c.post(f"/api/replies/{rid}/undo", headers=me).json()["status"] == "open"
    assert c.post(f"/api/replies/{rid}/explode", headers=me).status_code == 404
    assert c.post("/api/replies/M-999/dismiss", headers=me).status_code == 404


def test_suppression_team_and_sync_over_the_api():
    b, lid = approved()
    c, nora, raf, amira = client(b), {"X-User": "nora"}, {"X-User": "raf"}, {"X-User": "amira"}
    made = c.post("/api/suppressions", json={"value": FORM["email"].upper(), "reason": "asked by phone"}, headers=amira)
    assert made.status_code == 201
    assert c.post(f"/api/suppressions/{made.json()['id']}/lift", json={"note": "x"}, headers=amira).status_code == 403
    assert c.post(f"/api/suppressions/{made.json()['id']}/lift", json={"note": "typo"}, headers=nora).status_code == 200
    t = c.get("/api/team", headers=amira).json()
    t["plan"]["reps"]["luka"]["hours"] = [7, 15.5]
    tried = c.post("/api/team/try", json={"plan": t["plan"]}, headers=amira).json()
    assert tried["plan"]["inside"] != tried["now"]["inside"]
    assert c.put("/api/team", json={"plan": t["plan"]}, headers={**amira, "If-Match": "1"}).status_code == 403
    assert c.put("/api/team", json={"plan": t["plan"]}, headers=nora).status_code == 409      # no version, no publish
    assert c.put("/api/team", json={"plan": t["plan"]}, headers={**nora, "If-Match": "1"}).json()["version"] == 2
    assert c.put("/api/team", json={"plan": {"reps": []}}, headers={**nora, "If-Match": "2"}).status_code == 422
    assert c.post("/api/sync", headers=raf).json()["result"]["conflicts"] == 0
    assert c.put("/api/sync/policy/jobtitle", json={"policy": "coin"}, headers=raf).status_code == 422


def test_state_hides_what_the_role_may_not_open():
    b, _ = approved()
    c = client(b)
    b.s.subscribe("raf", "https://hooks.partner.example/x", ["lead.hot"])
    b.s.create_key("raf", "forms", "site")
    amira, raf = (c.get("/api/state", headers={"X-User": u}).json() for u in ("amira", "raf"))
    assert not amira["keys"] and not amira["subscriptions"] and raf["keys"] and raf["subscriptions"]
    secret = b.s.s.setting("webhook_secret")
    assert secret not in c.get("/api/state", headers={"X-User": "raf"}).text
    assert c.get("/api/state").status_code == 401
