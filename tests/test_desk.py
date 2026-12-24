"""Replies that move a sequence, the do-not-contact list, consent, and the check at send time."""
import json
from datetime import date
from pathlib import Path

import pytest

from helpers import FORM, Bench, approved
from leadengine.platform.auth import Forbidden
from leadengine.platform.store import Conflict
from leadengine.replies import classify, strip

SET = json.loads((Path(__file__).parent.parent / "data" / "replies.json").read_text(encoding="utf-8"))["replies"]
FRIDAY = date(2026, 11, 20)


@pytest.mark.parametrize("case", SET, ids=[c["text"][:40] for c in SET])
def test_reply_set(case):
    c = classify(case["text"], FRIDAY)
    assert c["sure"] == case.get("sure", True)
    if c["sure"]:
        assert c["kind"] == case["kind"]
    assert "until" not in case or c["until"] == case["until"]
    assert all(0 <= a < b <= len(c["text"]) for a, b in c["evidence"])


def test_the_quoted_footer_is_not_an_opt_out():
    raw = "Yes, let's talk.\n\nOn Mon, 16 Nov 2026 at 09:31, Luka wrote:\n> Hi Hana\n> Reply STOP to unsubscribe"
    assert strip(raw) == "Yes, let's talk." and classify(raw, FRIDAY)["kind"] == "answer"


def test_opt_out_is_for_good():
    b, lid = approved()
    b.reply("Please take me off your list.")
    assert b.seq(lid)["_status"] == "stopped" and b.s.suppressed(FORM["email"])
    b.days(12)
    assert len(b.sent()) == 1
    # the same person in a later import gets no email, whatever the sequence says
    b.s.ingest("raf", "id,created_at,source,first_name,last_name,email,company,title,country,phone,page,message\n"
               "Z-1,2026-12-02T10:00:00Z,csv_import,Hana,Novak,hana.novak@quillpay.example,Quillpay,VP RevOps,CZ,,,\n", "list", "2026-12-02")
    b.s.jobs.run_due()
    b.days(10)
    assert len(b.sent()) == 1


def test_away_moves_the_next_email_behind_the_absence():
    b, lid = approved()
    b.reply("I am out of office until 4 December.")
    seq = b.seq(lid)
    assert seq["_status"] == "active" and seq["steps"][1]["local"][:10] == "2026-12-08"   # back on Monday 7, a day to catch up
    b.days(17)
    assert len(b.sent()) == 1
    b.days(2)
    assert len(b.sent()) == 2


def test_later_comes_back_to_the_desk_on_the_day():
    b, lid = approved()
    rid = b.reply("Not now, please write to me again in February.")
    r = b.s.s.get("replies", rid)
    assert (r["_status"], r["wake_on"]) == ("waiting", "2027-02-01") and b.seq(lid)["_status"] == "stopped"
    b.clock[0] += 70 * 86400
    b.s.schedule()
    assert b.s.s.get("replies", rid)["_status"] == "waiting"
    b.clock[0] += 4 * 86400
    b.s.schedule()
    assert b.s.s.get("replies", rid)["_status"] == "open"


def test_an_unsure_reply_waits_for_a_person_and_a_correction_takes_the_effect_back():
    b, lid = approved()
    owner = b.seq(lid)["owner"]
    rid = b.reply("Thanks, passed on.")
    assert b.seq(lid)["_status"] == "paused"
    b.days(8)
    assert len(b.sent()) == 1
    b.s.read_as(owner, rid, "declined")
    assert b.seq(lid)["state"] == "stopped: declined"
    b.s.read_as(owner, rid, "away", "2026-12-07")
    seq = b.seq(lid)
    assert seq["_status"] == "active" and [s["state"] for s in seq["steps"]] == ["sent", "scheduled", "scheduled"]
    b.s.read_as(owner, rid, "opt_out")
    assert b.s.suppressed(FORM["email"])
    with pytest.raises(Forbidden):          # an SDR can't overrule an opt-out
        b.s.read_as(owner, rid, "answer")
    b.s.read_as("nora", rid, "answer")
    assert not b.s.suppressed(FORM["email"])


def test_settling_an_unclear_reply_ends_the_sequence_and_undo_brings_it_back():
    b, lid = approved()
    owner = b.seq(lid)["owner"]
    rid = b.reply("Thanks, passed on.")
    b.s.dismiss(owner, rid, "")
    assert b.seq(lid)["state"] == "stopped: replied"
    b.s.take_back(owner, rid)
    assert b.seq(lid)["_status"] == "paused" and [s["state"] for s in b.seq(lid)["steps"]] == ["sent", "scheduled", "scheduled"]


def test_wrong_person_offers_the_named_colleague():
    b, lid = approved()
    owner = b.seq(lid)["owner"]
    rid = b.reply("I'm not the right person. Please contact my colleague Petr Dvorak, petr.dvorak@quillpay.example.")
    r = b.s.s.get("replies", rid)
    assert r["referral"] == {"email": "petr.dvorak@quillpay.example", "name": "Petr Dvorak"}
    made = b.s.refer(owner, rid, {"first_name": "Petr", "last_name": "Dvorak", "email": r["referral"]["email"], "title": "Head of Sales"})
    lead = b.s.s.get("leads", made["lead"])
    assert lead["lead"]["sources"] == ["referral"] and lead["route"]["owner"] == owner


def test_answer_offers_times_in_both_working_days_and_can_be_taken_back():
    b, lid = approved(country="US", email="hana@sablemint.example")
    owner = b.seq(lid)["owner"]
    rid = b.reply("Can we talk?", email="hana@sablemint.example")
    slots = b.s.slots(owner, "US")
    assert len(slots) == 3 and all("(EST)" in s["text"] for s in slots)
    body = "Hi Hana,\n\nHappy to. Would this suit you?\n\n- " + slots[0]["text"] + "\n\nBest,\nM"
    with pytest.raises(ValueError):         # a time nobody offered is a number the lead never gave
        b.s.answer(owner, rid, "Re: x", body.replace(slots[0]["text"], "Monday 23 November at 3:17 (EST)"))
    b.s.answer(owner, rid, "Re: x", body)
    b.s.take_back(owner, rid)
    b.work(3)
    assert len(b.sent()) == 1
    b.s.answer(owner, rid, "Re: x", body)
    b.work(3)
    assert len(b.sent()) == 2 and b.s.s.get("replies", rid)["_status"] == "done"
    with pytest.raises(ValueError):
        b.s.take_back(owner, rid)
    assert slots[0]["at"] not in [s["at"] for s in b.s.slots(owner, "US")]     # offered once


def test_a_reply_past_its_target_is_escalated_once():
    b, lid = approved()
    rid = b.reply("What does it cost?")
    b.work(45)
    alerts = [c for c in b.s.adapters["slack"].calls if "replied and has waited" in c["text"]]
    assert b.s.s.get("replies", rid)["escalated"] and len(alerts) == 1


def test_approval_sends_within_minutes_and_can_be_undone_until_then():
    b = Bench()
    lid = b.add()["id"]
    owner = b.seq(lid)["owner"]
    b.s.approve(owner, lid)
    b.s.unapprove(owner, lid)
    b.work(5)
    assert b.sent() == [] and b.seq(lid)["state"] == "awaiting approval" and b.s.s.get("leads", lid)["_status"] == "pending_approval"
    b.s.approve(owner, lid)
    b.work(3)
    assert len(b.sent()) == 1
    with pytest.raises(ValueError):
        b.s.unapprove(owner, lid)


# ---------- the gate ----------
def imported(country="DE", email="jan@kettwerk.example", company="Kettwerk"):
    b = Bench()
    b.s.ingest("raf", "id,created_at,source,first_name,last_name,email,company,title,country,phone,page,message\n"
               f"Z-1,2026-11-20T08:00:00Z,csv_import,Jan,Vogel,{email},{company},VP Sales,{country},,,\n", "list", "2026-11-20")
    b.s.jobs.run_due()
    return b


def test_an_import_from_an_opt_in_country_needs_recorded_consent():
    b = imported()
    owner = b.seq("Z-1")["owner"]
    with pytest.raises(ValueError, match="no opt-in"):
        b.s.approve(owner, "Z-1")
    b.s.record_consent(owner, "Z-1", "Asked for the brochure at the stand")
    b.s.approve(owner, "Z-1")


def test_the_gate_runs_at_send_time_not_at_approval():
    b = imported("SE")
    owner = b.seq("Z-1")["owner"]
    b.s.approve(owner, "Z-1")
    b.s.update_setting("raf", "opt_in_countries", "de, se")      # the policy changes while the email waits
    b.days(4)
    assert b.sent() == [] and b.seq("Z-1")["state"] == "paused: no opt-in on record"
    b.s.record_consent(owner, "Z-1", "Signed up at the stand")
    b.days(4)
    assert len(b.sent()) == 1
    b.s.crm.contacts["jan@kettwerk.example"] = {**b.s.crm.contacts["jan@kettwerk.example"], "lifecycle": "customer"}
    b.days(12)
    assert len(b.sent()) == 1 and b.seq("Z-1")["state"] == "stopped: now a customer"


def test_a_colleague_who_waits_for_an_answer_holds_the_company():
    b, first = approved()
    second = b.add("s2", email="petr@quillpay.example", first_name="Petr")["id"]
    owner = b.seq(second)["owner"]
    rid = b.reply("What does it cost?")
    b.s.approve(owner, second)
    b.work(5)
    held = b.seq(second)["steps"][0]["held"]
    assert held["rule"] == "colleague" and len(b.sent()) == 1
    b.s.dismiss(owner, rid, "called back")
    b.days(5)
    assert any(k.startswith("petr@") for k in b.sent())


def test_an_edited_text_never_leaves_on_the_old_approval():
    b, lid = approved()
    seq = {k: v for k, v in b.seq(lid).items() if k not in ("_version", "_status")}
    seq["steps"][1]["body"] += "\nPS"                              # written past the service, say by a script
    b.s.s.put("sequences", lid, seq, status="active")
    b.days(8)
    assert len(b.sent()) == 1 and b.seq(lid)["state"] == "awaiting approval"


def test_domains_and_free_mail():
    b, lid = approved()
    with pytest.raises(ValueError, match="public mail"):
        b.s.suppress("nora", "gmail.com", "no")
    b.s.suppress("nora", "quillpay.example", "legal asked")
    assert b.seq(lid)["state"] == "stopped: do not contact"
    with pytest.raises(Forbidden):
        b.s.lift(b.seq(lid)["owner"], "domain:quillpay.example", "please")
    b.s.lift("nora", "domain:quillpay.example", "legal agreed again")
    assert not b.s.suppressed(FORM["email"])


def test_two_people_answering_one_reply():
    b, lid = approved()
    rid = b.reply("What does it cost?")
    owner, v = b.seq(lid)["owner"], b.s.s.get("replies", rid)["_version"]
    b.s.answer(owner, rid, "Re: x", "Hi Hana,\n\nIt depends on the seats.\n\nBest,\nM", expect_version=v)
    with pytest.raises((Conflict, ValueError)):
        b.s.answer("nora", rid, "Re: x", "Hi Hana,\n\nIt depends.\n\nBest,\nN", expect_version=v)
