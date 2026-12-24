"""Edge cases, each one something that went wrong: work that vanished, mail that should not leave, files from Excel."""
import json

import pytest

from helpers import FORM, FRI, Bench, approved
from leadengine import sequences as Q
from leadengine.dedupe import load_rows

HEAD = "id,created_at,source,first_name,last_name,email,company,title,country,phone,page,message\n"


def row(i, first, email, company="Kettwerk", country="CZ", title="VP Sales", page="demo", source="csv_import"):
    return f"{i},2026-11-18T10:00:00Z,{source},{first},Berg,{email},{company},{title},{country},,{page},\n"


def load(b, text, source="list"):
    b.s.ingest("raf", text, source, "2026-11-20")
    b.s.jobs.run_due()
    return b.s.s.list("leads")


def desk(b):
    return [r["id"] for r in b.s.s.list("leads") if r["_status"] in ("pending_approval", "needs_edit")]


# ---------- a draft nobody may send any more leaves the desk ----------
@pytest.mark.parametrize("how", ["by hand", "do not contact", "unsubscribed", "meeting", "reply"])
def test_a_stopped_draft_leaves_the_desk_and_is_never_called_late(how):
    b = Bench()
    lead = b.add()
    lid, owner = lead["id"], lead["route"]["owner"]
    if how == "by hand":
        b.s.stop_sequence(owner, lid, "stopped by hand")
    elif how == "do not contact":
        b.s.suppress("nora", "quillpay.example", "partner")
    elif how == "unsubscribed":
        b.event(id="u1", type="unsubscribed", email=FORM["email"])
    elif how == "meeting":
        b.event(id="m1", type="meeting_booked", email=FORM["email"])
    else:
        b.reply("Not interested, thanks.")
    assert desk(b) == [] and b.s._open_load() == {}
    b.clock[0] += 3 * 86400
    assert b.s.check_sla()["escalated"] == []


def test_reading_a_reply_again_brings_the_draft_back():
    b = Bench()
    lid = b.add()["id"]
    rid = b.reply("Not interested, thanks.")
    assert desk(b) == []
    b.s.read_as("nora", rid, "away", "2026-12-01")
    assert desk(b) == [lid] and b.seq(lid)["_status"] == "awaiting approval"


# ---------- a correction only takes back what that reply did ----------
def test_correcting_an_old_reply_does_not_restart_what_was_stopped_since():
    b, lid = approved()
    rid = b.reply("I am out of office until 27 November.")
    b.s.stop_sequence("nora", lid, "they called us")
    b.s.read_as("nora", rid, "away", "2026-12-04")
    assert b.seq(lid)["_status"] == "stopped"
    b.days(25)
    assert len(b.sent()) == 1


def test_a_second_no_is_not_undone_by_correcting_the_first_reply():
    b, lid = approved()
    first = b.reply("Hm.")
    b.reply("Not interested, thanks.", eid="r2")
    b.s.dismiss("nora", first, "")
    b.s.take_back("nora", first)
    assert b.seq(lid)["_status"] == "stopped"


def test_a_restored_sequence_is_signed_by_the_rep_who_has_the_lead_now():
    b, lid = approved()
    old = b.seq(lid)["owner"]
    rid = b.reply("Not interested, thanks.")
    new = next(r for r in b.s.team["reps"] if r != old)
    b.s.reassign("nora", lid, new)
    b.s.read_as("nora", rid, "away", "2026-12-01")
    names = b.s.team["reps"]
    waiting = [s["body"] for s in b.seq(lid)["steps"] if s["state"] == "scheduled"]
    assert waiting and all(names[new]["name"] in t and names[old]["name"] not in t for t in waiting)
    b.days(20)
    assert len(b.sent()) > 1                                  # the approval still covers the text


def test_someone_who_unsubscribed_does_not_come_back_to_the_desk():
    b, _ = approved()
    rid = b.reply("Not now, please write to me again in February.")
    b.event(id="u1", type="unsubscribed", email=FORM["email"])
    b.clock[0] += 90 * 86400
    b.s.schedule()
    assert b.s.s.get("replies", rid)["_status"] == "done"


# ---------- leads that nobody would have seen ----------
def test_a_nurture_lead_who_asks_for_a_demo_gets_an_owner():
    b = Bench()
    old = load(b, HEAD + row("N-1", "Hana", "hana@fennick.example", "Fennick", title="", page="", country="BR"))[0]
    assert old["_status"] == "nurture" and not old["route"]["owner"]
    b.add(email="hana@fennick.example", company="Fennick", country="GB")
    now = b.s.s.get("leads", "N-1")
    assert len(b.s.s.list("leads")) == 1 and now["_status"] in ("pending_approval", "needs_edit")
    assert now["route"]["owner"] and now["sla"] and b.seq("N-1")["_status"] == "awaiting approval"


def test_a_waiting_lead_given_to_someone_stays_with_them():
    b = Bench()
    plan = json.loads(json.dumps(b.s.team))
    for r in plan["reps"].values():
        r["capacity"] = 0
    b.s.publish_plan("nora", plan, 1)
    lid = b.add(email="hana@northwharf.example", company="Northwharf", country="GB")["id"]
    assert b.s.s.get("leads", lid)["_status"] == "queued"
    b.s.reassign("nora", lid, "priya")
    b.s.schedule()
    now = b.s.s.get("leads", lid)
    assert now["route"]["owner"] == "priya" and now["_status"] == "pending_approval" and b.seq(lid)["owner"] == "priya"


# ---------- ids from a file ----------
def test_an_imported_id_never_overwrites_another_lead():
    b = Bench()
    load(b, HEAD + row("W-202", "Ada", "ada@one.example") + "".join(row("7", n, f"{n}@{n}.example".lower()) for n in ("Bo", "Cy", "Di")))
    b.add()
    assert sorted(r["lead"]["first_name"] for r in b.s.s.list("leads")) == ["Ada", "Bo", "Cy", "Di", "Hana"]
    assert len({r["lead"] for r in b.s.s.list("sequences")}) == len(b.s.s.list("sequences"))


def test_an_imported_id_is_a_plain_word():
    b = Bench()
    for r in load(b, HEAD + row("a/b|<b>", "Ada", "ada@one.example")):
        assert r["id"].replace("-", "").isalnum()


# ---------- files as people have them ----------
@pytest.mark.parametrize("text", ["\ufeffemail,first_name,company\nada@one.example,Ada,One\n", "Email;First Name;Company\nada@one.example;Ada;One\n",
                                  "Email\tFirst name\tCompany\nada@one.example\tAda\tOne\n"], ids=["byte order mark", "semicolons", "tabs"])
def test_files_from_excel(text):
    r = load_rows(None, text=text)
    assert [(x["email"], x["first_name"], x["company"]) for x in r] == [("ada@one.example", "Ada", "One")]


@pytest.mark.parametrize("country", ["Germany", "de", "Deutschland"])
def test_the_opt_in_rule_knows_a_country_by_its_name(country):
    b = Bench()
    lead = load(b, HEAD + row("G-1", "Ada", "ada@one.example", country=country))[0]
    assert lead["lead"]["country"] == "DE"
    with pytest.raises(ValueError, match="opt-in"):
        b.s.approve("nora", "G-1")


def test_hubspot_country_names_are_the_same_country():
    b = Bench()
    load(b, HEAD + row("G-1", "Ada", "ada@one.example", country="DE"))
    b.s.crm.contacts["ada@one.example"] = {**b.s.crm.contacts["ada@one.example"], "country": "Germany"}
    b.s.run_sync("raf")
    b.s.jobs.run_due()
    assert b.s.s.get("leads", "G-1")["lead"]["country"] == "DE" and not b.s.s.list("conflicts")


# ---------- text ----------
def test_follow_ups_read_well_without_a_company_or_a_name():
    b = Bench()
    load(b, HEAD + row("G-1", "", "ada@one.example", company="", title="Chief Revenue Officer", source="webinar"))
    b.add(sub="x", company="")
    for q in b.s.s.list("sequences"):
        for s in q["steps"]:
            assert "about ." not in s["body"] and "If  " not in s["body"] and "Hi ," not in s["body"]


def test_christmas_is_a_holiday_every_year():
    assert {"2027-12-25", "2028-01-01", "2030-12-24"} <= set(Q.HOLIDAYS)


def test_real_arrivals_are_replayed_once_there_are_enough():
    b = Bench()
    assert b.s.arrivals()[1] is True                             # sample
    load(b, HEAD + "".join(row(f"R-{i}", f"A{i}", f"a{i}@northwharf.example", "Northwharf") for i in range(60)))
    got, sample = b.s.arrivals()
    assert sample is False and len(got) == 60 and got[0][0] == int(FRI // 60)
    assert b.s.try_plan("nora", b.s.team)["now"]["leads"] == 60


# ---------- the API ----------
@pytest.fixture
def api():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from leadengine.api import make_app
    b = Bench()
    b.s.allow_user_header = True
    lid = b.add()["id"]
    c = TestClient(make_app(b.s), raise_server_exceptions=False)
    return b, lid, lambda m, p, body=None, who="nora": c.request(m, p, json=body, headers={"X-User": who})


def test_a_field_of_the_wrong_type_is_refused_not_a_crash(api):
    _, lid, call = api
    for m, p, body, who in [("POST", f"/api/leads/{lid}/reassign", {"rep": []}, "nora"), ("POST", "/api/icp/what-if", {"proposals": 5}, "nora"),
                            ("POST", "/api/conflicts/resolve", {"ids": [{}], "take": "relay"}, "nora"), ("POST", "/api/keys", {"user": {}}, "raf"),
                            ("POST", "/api/batches", {"csv": "email\n\0a@b.example\n" + "x" * 140000}, "raf"),
                            ("POST", "/api/batches", {"csv": "email\na@b.example\n", "source": {"a": 1}}, "raf")]:
        assert call(m, p, body, who).status_code in (400, 404, 422), (p, body if len(str(body)) < 99 else "")


def test_half_a_character_in_a_message_does_not_take_the_page_down(api):
    b, _, call = api
    b.s.intake("forms", dict(FORM, email="x@y.example", message="hi \ud83d"), "half")
    b.s.jobs.run_due()
    assert call("GET", "/api/state").status_code == 200 and call("GET", "/api/export/leads.csv").status_code == 200
