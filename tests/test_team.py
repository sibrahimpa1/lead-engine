"""The team plan: who gets a lead, what another plan would have done, and publishing it."""
import copy
from datetime import datetime

import pytest

from helpers import Bench
from leadengine import team as T
from leadengine.platform.auth import Forbidden
from leadengine.platform.store import Conflict
from leadengine.qualify import load_icp

PLAN = T.base_plan(load_icp())
FRI_10 = T.minute(datetime(2026, 11, 20, 10))


def pick(plan=PLAN, load=None, given=None, t=FRI_10, **lead):
    return T.assign({"terr": "EMEA", "hot": False, "due": t + 240, "account": None, **lead}, plan, load or {}, given or {}, t)


def edit(**reps):
    p = copy.deepcopy(PLAN)
    for k, v in reps.items():
        p["reps"][k].update(v)
    return p


def test_turns_follow_the_share():
    p, given = edit(amira={"share": 2}), {}
    for _ in range(30):
        r = pick(p, given=given)["owner"]
        given[r] = given.get(r, 0) + 1
    assert given == {"amira": 20, "luka": 10}


def test_away_full_and_hours():
    p = edit(luka={"away": [["2026-11-20", "2026-11-27"]]})
    a = pick(p, account="luka")
    assert a["owner"] == "amira" and "is away" in a["reason"]
    assert next(c for c in a["considered"] if c["rep"] == "luka")["why"] == "away until 2026-11-28"
    assert pick(load={"amira": 99, "luka": 99})["owner"] is None
    assert pick(hot=True)["owner"] == "mateo" and pick(hot=True, load={"mateo": 99})["owner"] in ("amira", "luka")
    assert pick(company="luka", given={"luka": 50})["owner"] == "luka"
    early = T.minute(datetime(2026, 11, 20, 8, 5))     # 09:05 in Zagreb and Sarajevo
    assert pick(edit(amira={"hours": [12, 17]}), given={"luka": 9}, t=early, due=early + 15)["owner"] == "luka"


def test_shift_follows_the_clock_change():
    r = PLAN["reps"]["jordan"]                         # 09:00 in New York
    assert T.next_on(r, T.minute(datetime(2026, 10, 30, 5, 0))) == T.minute(datetime(2026, 10, 30, 13, 0))
    assert T.next_on(r, T.minute(datetime(2026, 11, 2, 6, 0))) == T.minute(datetime(2026, 11, 2, 14, 0))


def test_simulation_loses_nobody_and_reacts():
    a = T.past_arrivals()
    base = T.simulate(PLAN, a)
    assert base["answered"] == base["leads"] == len(a) == sum(r["leads"] for r in base["by_rep"].values())
    away = {"away": [["2026-10-19", "2026-11-30"]]}
    gone = T.simulate(edit(luka=away, amira=away), a)
    assert gone["by_rep"]["luka"]["leads"] == 0 and gone["inside"] < base["inside"]
    best = T.options(PLAN, a)[0]
    assert T.simulate(T.change(PLAN, best), a)["inside"] == base["inside"] + best["gain"] > base["inside"]


@pytest.mark.parametrize("bad", [{"hours": [17, 9]}, {"hours": ["9", 17]}, {"tz": "Mars/Base"}, {"capacity": -1}, {"capacity": True}, {"share": 0},
                                 {"away": [["2026-12-02", "2026-12-01"]]}, {"days": [7]}, {"days": ["0"]}, {"name": "x"}, {"extra": 1}, {"territory": "MOON"}])
def test_bad_plans_are_refused(bad):
    with pytest.raises(ValueError):
        T.check_plan(edit(amira=bad), PLAN)


def test_publish_versions_restore_and_roles():
    b = Bench()
    new = edit(luka={"away": [["2026-11-20", "2026-11-27"]]})
    with pytest.raises(Forbidden):
        b.s.publish_plan("amira", new, 1)
    assert b.s.publish_plan("nora", new, 1)["version"] == 2
    with pytest.raises(Conflict):
        b.s.publish_plan("nora", PLAN, 1)
    assert b.add(title="Sales Manager", page="blog", message="")["route"]["owner"] != "luka"
    b.s.restore_plan("nora", 1, 2)
    assert b.s.team == PLAN and b.s.team_version() == 3
    assert [e["action"] for e in b.s.audit.entries(limit=50)].count("team.published") == 2


def test_cover_hands_over_open_work_with_the_signature():
    b = Bench()
    rows = [b.add(f"s{i}", email=f"p{i}@firm{i}.example", company=f"Firm {i}", country="GB", first_name=f"P{i}") for i in range(4)]
    rep = rows[0]["route"]["owner"]
    mine = [r["id"] for r in b.s.s.list("leads") if r["route"]["owner"] == rep]
    out = b.s.cover("nora", rep)
    assert sorted(m["lead"] for m in out["moved"]) == sorted(mine) and not out["left"]
    seq = b.seq(mine[0])
    assert seq["owner"] != rep and b.s.team["reps"][rep]["name"] not in seq["steps"][0]["body"]
    assert b.s.crm.contacts[seq["email"]]["owner"] == seq["owner"]


def test_a_queued_lead_is_placed_when_someone_has_room():
    b = Bench()
    full = copy.deepcopy(PLAN)
    for r in full["reps"].values():
        r["capacity"] = 0
    b.s.publish_plan("nora", full, 1)
    lid = b.add(email="hana@solarte.example", company="Solarte")["id"]          # no account owner to fall back on
    assert b.s.s.get("leads", lid)["_status"] == "queued"
    b.s.restore_plan("nora", 1, 2)
    b.s.schedule()
    assert b.s.s.get("leads", lid)["_status"] == "pending_approval" and b.seq(lid)


def test_a_sample_draft_never_goes_to_another_lead_with_the_same_id():
    b = Bench()
    row = b.add(email="ana@solarte.example", company="Solarte", first_name="Ana")
    assert row["id"] == "W-201" and "Hana" not in row["draft"]["body"] and "Ana" in row["draft"]["body"]
