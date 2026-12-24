"""The page's own copy of the rules (web/rules.js) gives the same answers as the Python it was ported from."""
import json
import random
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from leadengine import team as T
from leadengine.drafts import BANNED, MAX_WORDS, check
from leadengine.qualify import load_icp
from leadengine.sequences import HOLIDAYS

ROOT = Path(__file__).resolve().parent.parent
RUN = """
const R = require(process.argv[1]), c = JSON.parse(require('fs').readFileSync(0, 'utf8')); R.setHolidays(c.holidays);
const o = {check: c.check.map(x => R.check(x[0], x[1], {allow: x[2], reply: x[3], banned: c.banned, maxWords: c.max})),
  assign: c.assign.map(x => R.assign(...x)), sim: c.plans.map(p => R.simulate(p, c.arrivals, [15, 240])),
  options: R.options(c.plans[0], c.arrivals, [15, 240])};
console.log(JSON.stringify(o));
"""


def plans(rnd, base, n):
    out = [base]
    while len(out) < n:
        p = json.loads(json.dumps(base))
        for r in p["reps"].values():
            a = rnd.choice([6, 7.5, 8, 9, 12.25])
            r.update(hours=[a, a + rnd.choice([4, 8, 9.5])], capacity=rnd.choice([0, 1, 3, 8]), share=rnd.choice([0.5, 1, 2]),
                     senior=rnd.random() < 0.3, days=sorted(rnd.sample(range(7), 5)), territory=rnd.choice(["EMEA", "NA", "APAC", "ALL"]))
            if rnd.random() < 0.4:
                r["away"] = [["2026-10-26", "2026-11-04"]]
        p["rules"] = {k: rnd.random() < 0.5 for k in p["rules"]}
        out.append(p)
    return out


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_page_rules_match_python():
    rnd = random.Random(5)
    base = T.base_plan(load_icp())
    pl, arrivals, reps = plans(rnd, base, 9), T.past_arrivals(), list(base["reps"])
    assigns = []
    for _ in range(400):
        t = T.minute(datetime(2026, 10, 20)) + rnd.randrange(90 * 1440)          # over the clock change and the holidays
        assigns.append([{"terr": rnd.choice(["EMEA", "NA", "APAC", None]), "hot": rnd.random() < 0.5, "due": t + rnd.choice([15, 240, 1440]),
                         "account": rnd.choice([None, None, *reps]), "company": rnd.choice([None, None, *reps]), "not_rep": rnd.choice([None, *reps])},
                        rnd.choice(pl), {r: rnd.randrange(9) for r in reps}, {r: rnd.randrange(9) for r in reps}, t])
    lead = {"first_name": "Zoë", "company": "Müller Söhne GmbH", "title": "VP, 2nd region", "message": "We have 1,200 parcels and 40 seats."}
    bodies = ["Hi Zoë,\n\nMueller can route 1,200 parcels with 40 seats.", "Hi Zoe, a 20% discount, guaranteed. See www.x.io/ now", "{first} [Company] 240", "Hi zoë\n" + "word " * 130 + "müller 2nd", ""]
    checks = [[{"subject": s, "body": b}, lead, a, r] for b in bodies for s in ("Hello", "", "a\nb") for a in ("", "240 or 20") for r in (True, False)]
    given = {"holidays": sorted(HOLIDAYS), "banned": BANNED, "max": MAX_WORDS, "check": checks, "assign": assigns, "plans": pl, "arrivals": arrivals}
    p = subprocess.run(["node", "-e", RUN, str(ROOT / "leadengine" / "web" / "rules.js")], input=json.dumps(given), capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    js = json.loads(p.stdout)
    assert js["check"] == [check(d, le, allow=a, reply=r) for d, le, a, r in checks]
    for got, args in zip(js["assign"], assigns):
        assert got == T.assign(*args)
    assert js["sim"] == [T.simulate(p, arrivals) for p in pl]
    assert js["options"] == T.options(pl[0], arrivals)
