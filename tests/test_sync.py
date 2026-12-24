"""Two-way CRM sync: who changed what, conflicts, undo."""
import pytest

from helpers import FORM, Bench
from leadengine.platform.auth import Forbidden
from leadengine.platform.store import Conflict
from leadengine.sync import merge

MAIL = FORM["email"]


@pytest.mark.parametrize("base, ours, theirs, policy, want", [
    ("a", "a", "a", "ask", "same"), ("a", "b", "b", "ask", "same"), ("a", "a", "b", "ask", "pull"), ("a", "b", "a", "ask", "push"),
    ("a", "b", "c", "ask", "conflict"), ("a", "b", "c", "relay", "push"), ("a", "b", "c", "hubspot", "pull"),
    ("a", "", "a", "ask", "pull"), ("a", "a", "", "ask", "push"), ("a", "", "b", "relay", "pull"), ("", "", None, "ask", "same")])
def test_merge(base, ours, theirs, policy, want):
    assert merge(base, ours, theirs, policy) == want


def setup():
    b = Bench()
    lid = b.add()["id"]
    return b, lid


def hub(b, **kw):
    b.s.crm.contacts[MAIL] = {**b.s.crm.contacts[MAIL], **kw}


def ours(b, lid, **kw):
    row = b.s.s.get("leads", lid)
    rec = {k: v for k, v in row.items() if k not in ("_version", "_status")}
    rec["lead"].update(kw)
    b.s.s.put("leads", lid, rec, status=row["_status"])


def sync(b):
    b.s.run_sync("raf")
    b.s.jobs.run_due()


def test_one_sided_changes_flow_and_a_second_run_changes_nothing():
    b, lid = setup()
    hub(b, phone="+420 555 010")
    ours(b, lid, title="CRO")
    sync(b)
    assert b.s.s.get("leads", lid)["lead"]["phone"] == "+420 555 010" and b.s.crm.contacts[MAIL]["jobtitle"] == "CRO"
    n = len(b.s.s.list("sync_log"))
    sync(b)
    assert len(b.s.s.list("sync_log")) == n == 2 and not b.s.s.list("conflicts")


def test_conflict_settle_and_undo():
    b, lid = setup()
    hub(b, jobtitle="COO")
    ours(b, lid, title="CRO")
    sync(b)
    cid = f"{lid}:jobtitle"
    with pytest.raises(Forbidden):
        b.s.resolve("amira", [cid], "hubspot")
    r = b.s.resolve("nora", [cid], "hubspot")
    assert b.s.s.get("leads", lid)["lead"]["title"] == "COO" == b.s.crm.contacts[MAIL]["jobtitle"]
    b.s.undo_sync("nora", r["log"][0])
    assert b.s.s.get("leads", lid)["lead"]["title"] == "CRO" and b.s.crm.contacts[MAIL]["jobtitle"] == "COO"
    assert b.s.s.get("conflicts", cid)["_status"] == "open"
    b.s.resolve("nora", [cid], "value", "Chief of Staff")
    assert b.s.crm.contacts[MAIL]["jobtitle"] == "Chief of Staff"
    with pytest.raises(Conflict):
        b.s.resolve("nora", [cid], "relay")


def test_nothing_newer_is_overwritten():
    b, lid = setup()
    hub(b, jobtitle="COO")
    ours(b, lid, title="CRO")
    sync(b)
    hub(b, jobtitle="CEO")                                         # changed again before anyone decided
    with pytest.raises(Conflict):
        b.s.resolve("nora", [f"{lid}:jobtitle"], "relay")
    ours(b, lid, title="CEO")                                       # and then both sides agree by themselves
    sync(b)
    assert b.s.s.get("conflicts", f"{lid}:jobtitle")["_status"] == "gone"


def test_bulk_is_all_or_nothing():
    b, lid = setup()
    hub(b, jobtitle="COO", phone="1")
    ours(b, lid, title="CRO", phone="2")
    sync(b)
    with pytest.raises(KeyError):
        b.s.resolve("nora", [f"{lid}:jobtitle", "nope"], "relay")
    assert b.s.s.get("conflicts", f"{lid}:jobtitle")["_status"] == "open"
    assert len(b.s.resolve("nora", [f"{lid}:jobtitle", f"{lid}:phone"], "relay")["settled"]) == 2


def test_owner_and_customer_changes_do_what_they_mean():
    b, lid = setup()
    now = b.seq(lid)["owner"]
    other = next(r for r in ("amira", "luka") if r != now)
    hub(b, owner=other)
    sync(b)
    assert b.seq(lid)["owner"] == other == b.s.s.get("leads", lid)["route"]["owner"]
    hub(b, owner="someone.else")                                   # not on the team: a person decides
    sync(b)
    assert b.s.s.get("conflicts", f"{lid}:owner")["_status"] == "open" and b.seq(lid)["owner"] == other
    b.s.approve(other, lid)
    hub(b, lifecycle="customer")
    sync(b)
    assert b.seq(lid)["state"] == "stopped: now a customer"


def test_policy_decides_without_asking():
    b, lid = setup()
    b.s.set_policy("raf", "jobtitle", "hubspot")
    hub(b, jobtitle="COO")
    ours(b, lid, title="CRO")
    sync(b)
    assert not b.s.s.list("conflicts") and b.s.s.get("leads", lid)["lead"]["title"] == "COO"
