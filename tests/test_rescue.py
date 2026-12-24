"""Next answers: who will be late, and the moves that change it. Same result in Python and on the page."""
import json
import random
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from helpers import FRI, Bench
from leadengine import team as T
from leadengine.demo import demo_run
from leadengine.platform.auth import Forbidden
from leadengine.platform.store import Conflict
from leadengine.qualify import load_icp
from leadengine.sequences import HOLIDAYS

RULES = Path(__file__).resolve().parent.parent / "leadengine" / "web" / "rules.js"
NOW = int(FRI // 60)                                                 # Friday 09:00 UTC: Europe is in, America is not
PLAN = T.base_plan(load_icp())


def item(i, owner, due, **kw):
    return {"id": i, "owner": owner, "due": NOW + due, "terr": "EMEA", "lead": True, "fixed": False, **kw}


def test_one_rep_answers_one_at_a_time_and_the_rest_is_late():
    r = T.rescue([item("a", "luka", 6), item("b", "luka", 8), item("c", "luka", 9)], PLAN, {}, NOW, 5)
    assert (r["now"], r["after"], r["total"]) == (1, 3, 3) and len(r["moves"]) == 2
    assert all(m["from"] == "luka" and m["after"] < m["before"] for m in r["moves"])


def test_moves_respect_room_absence_territory_and_accounts():
    late = [item("a", "priya", 30)]                                  # Priya starts in six hours
    assert T.rescue(late, PLAN, {}, NOW, 5)["after"] == 1
    assert T.rescue([dict(late[0], fixed=True)], PLAN, {}, NOW, 5)["moves"] == []
    assert T.rescue(late, PLAN, {k: 99 for k in PLAN["reps"]}, NOW, 5)["moves"] == []
    away = json.loads(json.dumps(PLAN))
    for r in away["reps"].values():
        r["away"] = [["2026-11-20", "2026-11-20"]]
    assert T.rescue(late, away, {}, NOW, 5)["moves"] == []
    home = json.loads(json.dumps(PLAN))
    home["rules"]["help_across"] = False
    assert all(home["reps"][m["to"]]["territory"] in ("EMEA", "ALL") for m in T.rescue(late, home, {}, NOW, 5)["moves"])


def test_what_is_late_already_stays_and_nothing_is_made_worse():
    r = T.rescue([item("a", "luka", -10), item("b", "luka", 5)], PLAN, {}, NOW, 5)
    assert [m["id"] for m in r["moves"]] == ["b"] and r["after"] == 1
    assert T.rescue([], PLAN, {}, NOW, 5) == {"total": 0, "now": 0, "after": 0, "moves": []}


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_page_and_service_agree():
    rnd, reps, cases = random.Random(3), list(PLAN["reps"]), []
    for _ in range(120):
        t, plan = T.minute(datetime(2026, 10, 20)) + rnd.randrange(80 * 1440), json.loads(json.dumps(PLAN))
        for r in plan["reps"].values():
            r["capacity"], r["away"] = rnd.randrange(7), [["2026-11-02", "2026-11-20"]] if rnd.random() < 0.2 else []
        plan["rules"]["help_across"] = rnd.random() < 0.7
        items = [{"id": f"i{n}", "owner": rnd.choice(reps), "due": t + rnd.randrange(-30, 200), "terr": rnd.choice(["EMEA", "NA", "APAC", None]),
                  "lead": rnd.random() < 0.6, "fixed": rnd.random() < 0.2} for n in range(rnd.randrange(14))]
        cases.append([items, plan, {k: rnd.randrange(5) for k in reps}, t, rnd.choice([3, 5, 12])])
    p = subprocess.run(["node", "-e", "const R = require(process.argv[1]), c = JSON.parse(require('fs').readFileSync(0, 'utf8')); R.setHolidays(c.h); console.log(JSON.stringify(c.c.map(x => R.rescue(...x))))", str(RULES)],
                       input=json.dumps({"h": sorted(HOLIDAYS), "c": cases}), capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    want = [T.rescue(*c) for c in cases]
    assert json.loads(p.stdout) == want and sum(len(w["moves"]) for w in want) > 30
    assert all(w["after"] >= w["now"] + len(w["moves"]) for w in want)


def test_the_moves_are_made_together_and_can_be_taken_back():
    s = demo_run()
    r = s.rescue("nora")
    moves = [{k: m[k] for k in ("lead", "from", "to")} for m in r["moves"]]
    assert r["after"] > r["now"] and moves
    with pytest.raises(Forbidden):
        s.move("amira", moves)
    s.move("nora", moves)
    again = s.rescue("nora")
    assert again["now"] == r["after"]
    for m in moves:
        lead = s.s.get("leads", m["lead"])
        assert lead["route"]["owner"] == m["to"]
    with pytest.raises(Conflict):                                    # the second tab, or a second click
        s.move("nora", moves)
    s.move("nora", [{"lead": m["lead"], "from": m["to"], "to": m["from"]} for m in moves])
    assert s.rescue("nora")["now"] == r["now"]


def test_one_stale_move_stops_all_of_them():
    s = demo_run()
    a, b = s.rescue("nora")["moves"][:2]
    s.reassign("nora", b["lead"], "amira")
    with pytest.raises(Conflict):
        s.move("nora", [{k: m[k] for k in ("lead", "from", "to")} for m in (a, b)])
    assert s.s.get("leads", a["lead"])["route"]["owner"] == a["from"]


def test_over_the_api():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from leadengine.api import make_app
    b = Bench()
    b.s.allow_user_header = True
    lead = b.add()
    c = TestClient(make_app(b.s))
    get = c.get("/api/rescue", headers={"X-User": "ivy"})
    assert get.status_code == 200 and get.json()["total"] == 1
    own = lead["route"]["owner"]
    ok = {"moves": [{"lead": lead["id"], "from": own, "to": "amira"}]}
    assert c.post("/api/leads/move", json=ok, headers={"X-User": "ivy"}).status_code == 403
    for bad in ({}, {"moves": 1}, {"moves": []}, {"moves": [{"lead": lead["id"]}]}, {"moves": ok["moves"] * 2}, {"moves": [dict(ok["moves"][0], to="zoe")]}):
        assert c.post("/api/leads/move", json=bad, headers={"X-User": "nora"}).status_code == 422
    assert c.post("/api/leads/move", json=ok, headers={"X-User": "nora"}).json() == {"moved": 1}
    assert c.post("/api/leads/move", json=ok, headers={"X-User": "nora"}).status_code == 409
