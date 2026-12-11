"""python -m leadengine demo      run the synthetic batch twice, print results, build the site
python -m leadengine run FILE.csv [--hubspot] [--claude]   one batch against a real CRM or real drafts
python -m leadengine worker [--once]   background jobs: intake, speed-to-lead checks, Slack alerts,
                                       outgoing webhooks, sends, rescoring (--once for one tick, as in CI)
python -m leadengine tuning   what last quarter's outcomes say about the ICP weights"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .crm import FakeCRM, HubSpotCRM
from .dedupe import load_rows
from .pipeline import ROOT, demo, run


def table(result: dict) -> None:
    print(f"{'lead':<7}{'score':>6}  {'status':<17}{'owner':<10} reason")
    for r in result["results"]:
        reason = r["score"]["disqualified"][0] if r["score"]["disqualified"] else r["route"]["reason"]
        print(f"{r['id']:<7}{r['score']['score']:>6}  {r['status']:<17}{r['route']['owner'] or '-':<10} {reason[:60]}")


def worker(once: bool, every: float) -> int:
    """Each tick: queue the scheduled checks (idempotent per slot), then run whatever is due."""
    import os
    import sys
    import time

    from .platform import logs
    from .platform.store import Store
    from .service import Service

    logs.setup(stream=sys.stdout)
    svc = Service(Store(os.environ.get("LEADS_DB", "var/leads.db")))
    while True:
        svc.schedule()
        svc.dispatch()
        ran = svc.jobs.run_due()
        print(json.dumps({"tick": True, "ran": ran, "jobs": svc.jobs.counts()}, default=str), flush=True)
        if once:
            return 0
        time.sleep(every)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="leadengine")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo")
    d.add_argument("--out", default="out")
    d.add_argument("--site", default="site/index.html")
    r = sub.add_parser("run")
    r.add_argument("csv")
    r.add_argument("--hubspot", action="store_true", help="write to HubSpot (needs HUBSPOT_TOKEN)")
    r.add_argument("--claude", action="store_true", help="draft emails with Claude (needs ANTHROPIC_API_KEY)")
    w = sub.add_parser("worker")
    w.add_argument("--once", action="store_true")
    w.add_argument("--every", type=float, default=30.0)
    sub.add_parser("tuning")
    args = ap.parse_args(argv)
    if args.cmd == "worker":
        return worker(args.once, args.every)
    if args.cmd == "tuning":
        from . import tuning as T
        from .qualify import load_icp
        a = T.analyse(T.history(), load_icp())
        print(f"{a['leads']} past leads, {a['period']}, {round(a['overall'] * 100)}% booked a meeting\n")
        for p in a["proposals"]:
            print(f"{p['factor_label']:<13} {p['value']:<11} {p['from']:>3} -> {p['to']:<3} {p['why']} (n {p['n']}, z {p['z']})")
        return 0
    if args.cmd == "demo":
        out = Path(args.out)
        res = demo(out)
        print("lead engine demo: synthetic leads, fake HubSpot, recorded drafts\n")
        table(res["first"])
        print("\nrun 1:", json.dumps(res["first"]["summary"]["crm"]), "| run 2 (same batch):", json.dumps(res["second"]["summary"]["crm"]))
        (out / "report.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
        if args.site:
            from .site import build
            print("site:", build(res, Path(args.site)))
        return 0
    crm = HubSpotCRM() if args.hubspot else FakeCRM(seed=ROOT / "data" / "crm_seed.json", state=Path("out/crm_state.json"))
    drafter = None
    if args.claude:
        from .drafts import ClaudeDrafter
        drafter = ClaudeDrafter()
    res = run(load_rows(Path(args.csv)), crm, drafter=drafter)
    table(res)
    print(json.dumps(res["summary"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
