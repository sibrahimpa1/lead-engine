"""python -m leadengine demo      run the synthetic batch twice, print results, build the site
python -m leadengine run FILE.csv [--hubspot] [--claude]   one batch against a real CRM or real drafts
python -m leadengine worker [--once]   background jobs: intake, speed-to-lead checks, Slack alerts,
                                       outgoing webhooks, sends, rescoring (--once for one tick, as in CI)
python -m leadengine serve [--port N]   the page and the API on the demo week, on this computer only
python -m leadengine key USER [LABEL]   make an API key on the server (the first one can't come from the API)
python -m leadengine tuning   what last quarter's outcomes say about the ICP weights"""
from __future__ import annotations

import argparse
import json
import logging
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
    """Each tick: queue the scheduled checks (idempotent per slot), then run whatever is due. SIGTERM finishes the
    job in hand, then stops; a job cut off harder than that is picked up again when its lease ends."""
    import os
    import signal
    import sys
    import threading

    from .platform import logs
    from .platform.store import Store
    from .service import Service

    logs.setup(stream=sys.stdout)
    svc = Service(Store(os.environ.get("LEADS_DB", "var/leads.db")))
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    while not stop.is_set():
        try:
            svc.schedule()
            svc.dispatch()
            ran = []
            while not stop.is_set():
                batch = svc.jobs.run_due(limit=1)
                if not batch:
                    break
                ran += batch
            print(json.dumps({"tick": True, "ran": ran, "jobs": svc.jobs.counts()}, default=str), flush=True)
        except Exception:  # noqa: BLE001 - a locked database must not end the worker
            logging.getLogger("worker").exception("tick failed")
            if once:
                return 1
        if once:
            return 0
        stop.wait(every)
    return 0


def serve(port: int) -> int:
    """The demo week in memory, going on in real time from where it stopped. Anyone who can open the port can act as
    any demo user, so it listens on this computer only."""
    import threading
    import time

    import uvicorn

    from .api import make_app
    from .demo import demo_week
    week = demo_week()
    week.run_on()
    svc = week.svc
    svc.allow_user_header = True
    svc.limits.per_minute = 600

    def work():
        while True:
            try:
                svc.schedule()
                svc.dispatch()
                svc.jobs.run_due()
            except Exception:  # noqa: BLE001
                logging.getLogger("worker").exception("tick failed")
            time.sleep(5)
    threading.Thread(target=work, daemon=True).start()
    uvicorn.run(make_app(svc), host="127.0.0.1", port=port, log_level="warning")
    return 0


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
    sv = sub.add_parser("serve")
    sv.add_argument("--port", type=int, default=8000)
    sub.add_parser("tuning")
    k = sub.add_parser("key")
    k.add_argument("user")
    k.add_argument("label", nargs="?", default="made on the server")
    args = ap.parse_args(argv)
    if args.cmd == "worker":
        return worker(args.once, args.every)
    if args.cmd == "serve":
        return serve(args.port)
    if args.cmd == "key":
        import os

        from .platform.store import Store
        from .service import USERS, Service
        if args.user not in USERS:
            ap.error(f"unknown user; one of {', '.join(USERS)}")
        svc = Service(Store(os.environ.get("LEADS_DB", "var/leads.db")))
        made = svc.keys.create(args.user, args.label, "server")
        svc.audit.record("server", "key.created", f"key:{made['id']}", {"user": args.user, "label": args.label}, role="system")
        print(made["key"])
        return 0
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
        print("lead engine demo: synthetic leads, fake HubSpot, sample drafts\n")
        table(res["first"])
        print("\nrun 1:", json.dumps(res["first"]["summary"]["crm"]), "| run 2 (same batch):", json.dumps(res["second"]["summary"]["crm"]))
        (out / "report.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
        if args.site:
            from .site import build
            print("site:", build(Path(args.site)))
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
