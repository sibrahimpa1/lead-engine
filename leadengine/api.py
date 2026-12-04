"""The lead engine API (FastAPI). Web forms and the CSV importer authenticate as a service account;
people use X-User (swap for your SSO). Start it with LEADS_SERVICE=1 uvicorn leadengine.api:app

    POST /api/batches                 a CSV of leads; the same file twice runs once
    GET  /api/sequences               drafted sequences; POST /api/sequences/{lead}/approve|stop
    POST /api/events                  reply, meeting, unsubscribe, bounce (HMAC-SHA256 in X-Signature)
    POST /api/reconcile               compare HubSpot with the engine; POST /api/issues/{id}/fix
    GET  /api/errors                  the error queue; POST /api/errors/{job}/retry|drop
"""
import os
import time

try:
    from fastapi import Body, FastAPI, Header, HTTPException, Request
except ImportError:
    FastAPI = None

from .platform.auth import Forbidden
from .service import Service


def make_app(svc=None):
    from .platform.logs import RECENT

    svc = svc or Service()
    app = FastAPI(title="Lead engine API", version="2.0")

    def guard(fn, *a):
        try:
            return fn(*a)
        except Forbidden as e:
            raise HTTPException(403, str(e))
        except KeyError:
            raise HTTPException(404, "Not found.")
        except ValueError as e:
            raise HTTPException(409, str(e))

    def read(who):
        guard(svc.roles.require, who, "read")

    @app.get("/api/health")
    def health():
        return {"ok": True, "jobs": svc.jobs.counts(), "audit": svc.audit.verify()}

    @app.post("/api/batches")
    def batch(body: dict = Body(...), x_user: str = Header(...)):
        r = guard(svc.ingest, x_user, body["csv"], body.get("source", "api"), body.get("start") or time.strftime("%Y-%m-%d", time.gmtime(svc.s.clock())))
        svc.jobs.run_due()
        return r

    @app.get("/api/sequences")
    def sequences(x_user: str = Header(...)):
        read(x_user)
        return svc.snapshot()["sequences"]

    @app.post("/api/sequences/{lead}/approve")
    def approve(lead: str, x_user: str = Header(...)):
        return guard(svc.approve, x_user, lead)

    @app.post("/api/sequences/{lead}/stop")
    def stop(lead: str, body: dict = Body(default={}), x_user: str = Header(...)):
        return guard(svc.stop_sequence, x_user, lead, body.get("why", "stopped by hand"))

    @app.post("/api/dispatch")
    def dispatch(x_user: str = Header(...)):
        guard(svc.roles.require, x_user, "errors.manage")
        n = svc.dispatch()
        svc.jobs.run_due()
        return {"queued": n}

    @app.post("/api/events")
    async def events(request: Request, x_signature: str = Header(default="")):
        try:
            return svc.webhook(await request.body(), x_signature)
        except PermissionError:
            raise HTTPException(401, "Bad signature.")

    @app.post("/api/reconcile")
    def reconcile(x_user: str = Header(...)):
        r = guard(svc.run_reconcile, x_user, time.strftime("%Y-%m-%dT%H", time.gmtime(svc.s.clock())))
        svc.jobs.run_due()
        return r

    @app.get("/api/issues")
    def issues(x_user: str = Header(...)):
        read(x_user)
        return svc.snapshot()["issues"]

    @app.post("/api/issues/{iid}/fix")
    def fix(iid: str, x_user: str = Header(...)):
        return guard(svc.apply_fix, x_user, iid)

    @app.get("/api/errors")
    def errors(x_user: str = Header(...)):
        read(x_user)
        return svc.jobs.list("dead")

    @app.post("/api/errors/{job_id}/{what}")
    def error_action(job_id: int, what: str, x_user: str = Header(...)):
        if what not in ("retry", "drop"):
            raise HTTPException(404, "retry or drop")
        return guard(svc.error_action, x_user, job_id, what)

    @app.put("/api/settings/{key}")
    def setting(key: str, body: dict = Body(...), x_user: str = Header(...)):
        guard(svc.update_setting, x_user, key, body["value"])
        return {"ok": True}

    @app.get("/api/audit")
    def audit(x_user: str = Header(...)):
        read(x_user)
        return {"verify": svc.audit.verify(), "entries": svc.audit.entries()}

    @app.get("/api/logs")
    def logs(x_user: str = Header(...)):
        guard(svc.roles.require, x_user, "errors.manage")
        return list(RECENT)[-200:]

    app.state.service = svc
    return app


def _service():
    import sys

    from .platform import logs
    from .platform.store import Store

    logs.setup(stream=sys.stdout)
    return make_app(Service(Store(os.environ.get("LEADS_DB", "var/leads.db"))))


app = _service() if FastAPI and os.environ.get("LEADS_SERVICE") == "1" else None
