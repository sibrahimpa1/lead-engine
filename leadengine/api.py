"""The lead engine API (FastAPI). Callers send X-API-Key (keys are hashed, shown once, revocable);
X-User is accepted too unless LEADS_AUTH=keys. Every caller is rate-limited (429 with Retry-After).
Start it with LEADS_SERVICE=1 uvicorn leadengine.api:app

    POST /api/leads                   one web-form or chat lead (Idempotency-Key makes a retry a no-op)
    GET  /api/leads                   search, filter (status, owner, hot) and page; GET /api/leads/{id}
    POST /api/leads/{id}/reassign     a sales manager moves a lead (If-Match: version)
    GET  /api/speed                   response times against target, per rep
    POST /api/batches                 a CSV of leads; the same file twice runs once
    GET  /api/sequences               drafted sequences; POST /api/sequences/{lead}/approve|stop
    PUT  /api/sequences/{lead}/steps/{n}   edit a draft step; the checks run again
    POST /api/events                  reply, meeting, unsubscribe, bounce: HMAC-SHA256 over
                                      "<X-Timestamp>.<body>" in X-Signature, 5-minute window, once per id
    GET  /api/icp/analysis            outcomes per scoring factor and proposed weights
    POST /api/icp/what-if             which leads in the queue would change tier
    POST /api/icp/apply               RevOps applies chosen proposals (If-Match: ICP version)
    POST /api/webhooks                subscribe a URL to lead.created, lead.hot, sequence.stopped,
                                      sla.breached, icp.changed (signed X-Relay-Signature)
    POST /api/keys                    create an API key; DELETE /api/keys/{id} revokes it
    GET  /api/export/{leads|sequences|audit}.csv
    POST /api/reconcile               compare HubSpot with the engine; POST /api/issues/{id}/fix
    GET  /api/errors                  the error queue; POST /api/errors/{job}/retry|drop
"""
import os
import time

try:
    from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request
    from fastapi.responses import PlainTextResponse
except ImportError:
    FastAPI = None

from .platform.auth import Forbidden
from .platform.store import Conflict
from .service import Service


def make_app(svc=None):
    from .platform.logs import RECENT

    svc = svc or Service()
    app = FastAPI(title="Relay lead engine API", version="3.0")

    def identity(x_api_key: str = Header(None), x_user: str = Header(None)):
        who = svc.keys.verify(x_api_key) if x_api_key else (x_user if svc.allow_user_header else None)
        if not who or who not in svc.roles.users:
            raise HTTPException(401, "Send X-API-Key (or X-User in demo mode).")
        wait = svc.limits.take(who)
        if wait:
            raise HTTPException(429, "Too many requests.", headers={"Retry-After": str(max(1, int(wait + 0.99)))})
        return who

    def guard(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except Forbidden as e:
            raise HTTPException(403, str(e))
        except Conflict as e:
            raise HTTPException(409, str(e))
        except KeyError:
            raise HTTPException(404, "Not found.")
        except ValueError as e:
            raise HTTPException(422, str(e))

    def version(if_match):
        return int(if_match.strip('"W/')) if if_match else None

    def read(who):
        guard(svc.roles.require, who, "read")

    @app.get("/api/health")
    def health():
        return {"ok": True, "schema": svc.s.schema_version(), "jobs": svc.jobs.counts(), "audit": svc.audit.verify()}

    @app.post("/api/batches")
    def batch(body: dict = Body(...), x_user: str = Depends(identity)):
        r = guard(svc.ingest, x_user, body["csv"], body.get("source", "api"), body.get("start") or time.strftime("%Y-%m-%d", time.gmtime(svc.s.clock())))
        svc.jobs.run_due()
        return r

    @app.get("/api/sequences")
    def sequences(x_user: str = Depends(identity)):
        read(x_user)
        return svc.snapshot()["sequences"]

    @app.post("/api/sequences/{lead}/approve")
    def approve(lead: str, x_user: str = Depends(identity)):
        return guard(svc.approve, x_user, lead)

    @app.post("/api/sequences/{lead}/stop")
    def stop(lead: str, body: dict = Body(default={}), x_user: str = Depends(identity)):
        return guard(svc.stop_sequence, x_user, lead, body.get("why", "stopped by hand"))

    @app.post("/api/dispatch")
    def dispatch(x_user: str = Depends(identity)):
        guard(svc.roles.require, x_user, "errors.manage")
        n = svc.dispatch()
        svc.jobs.run_due()
        return {"queued": n}

    @app.post("/api/events")
    async def events(request: Request, x_signature: str = Header(default=""), x_timestamp: str = Header(default=None)):
        try:
            return svc.webhook(await request.body(), x_signature, x_timestamp)
        except PermissionError as e:
            raise HTTPException(401, f"Refused: {e}.")

    @app.post("/api/leads", status_code=202)
    def new_lead(body: dict = Body(...), x_user: str = Depends(identity), idempotency_key: str = Header(None)):
        import hashlib
        import json
        sub = idempotency_key or "sub_" + hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
        r = guard(svc.intake, x_user, body, sub)
        svc.jobs.run_due()
        job = svc.jobs.get(r["id"])
        return dict(r, result=(job or {}).get("result"))

    @app.get("/api/leads")
    def leads(x_user: str = Depends(identity), status: str = None, owner: str = None, hot: bool = None, q: str = None,
              limit: int = 50, offset: int = 0):
        return guard(svc.leads, x_user, status=status, owner=owner, hot=hot, q=q, limit=limit, offset=offset)

    @app.get("/api/leads/{lid}")
    def lead(lid: str, x_user: str = Depends(identity)):
        return guard(svc.lead, x_user, lid)

    @app.post("/api/leads/{lid}/reassign")
    def reassign(lid: str, body: dict = Body(...), x_user: str = Depends(identity), if_match: str = Header(None)):
        r = guard(svc.reassign, x_user, lid, body["rep"], expect_version=version(if_match))
        svc.jobs.run_due()
        return {"id": lid, "owner": r["route"]["owner"]}

    @app.get("/api/speed")
    def speed(x_user: str = Depends(identity)):
        read(x_user)
        return svc.speed()

    @app.put("/api/sequences/{lead}/steps/{n}")
    def edit_step(lead: str, n: int, body: dict = Body(...), x_user: str = Depends(identity), if_match: str = Header(None)):
        r = guard(svc.edit_step, x_user, lead, n, body["subject"], body["body"], expect_version=version(if_match))
        return {"lead": lead, "step": n, "problems": r["steps"][n - 1]["problems"], "version": r["version"]}

    @app.get("/api/icp/analysis")
    def icp_analysis(x_user: str = Depends(identity)):
        read(x_user)
        return svc.icp_analysis()

    @app.post("/api/icp/what-if")
    def icp_what_if(body: dict = Body(...), x_user: str = Depends(identity)):
        return guard(svc.icp_what_if, x_user, body["proposals"])

    @app.post("/api/icp/apply")
    def icp_apply(body: dict = Body(...), x_user: str = Depends(identity), if_match: str = Header(None)):
        r = guard(svc.apply_icp, x_user, body["proposals"], version(if_match))
        svc.jobs.run_due()
        return r

    @app.get("/api/webhooks")
    def hooks(x_user: str = Depends(identity)):
        guard(svc.roles.require, x_user, "webhooks.manage")
        return svc.subscriptions()

    @app.post("/api/webhooks", status_code=201)
    def subscribe(body: dict = Body(...), x_user: str = Depends(identity)):
        return guard(svc.subscribe, x_user, body["url"], body.get("events", []))

    @app.delete("/api/webhooks/{sub_id}", status_code=204)
    def unsubscribe(sub_id: int, x_user: str = Depends(identity)):
        guard(svc.unsubscribe, x_user, sub_id)

    @app.post("/api/keys", status_code=201)
    def new_key(body: dict = Body(...), x_user: str = Depends(identity)):
        return guard(svc.create_key, x_user, body["user"], body.get("label", ""))

    @app.delete("/api/keys/{key_id}", status_code=204)
    def revoke_key(key_id: int, x_user: str = Depends(identity)):
        guard(svc.revoke_key, x_user, key_id)

    @app.get("/api/export/{what}.csv")
    def export(what: str, x_user: str = Depends(identity)):
        return PlainTextResponse(guard(svc.export_csv, x_user, what), media_type="text/csv",
                                 headers={"Content-Disposition": f'attachment; filename="{what}.csv"'})

    @app.post("/api/reconcile")
    def reconcile(x_user: str = Depends(identity)):
        r = guard(svc.run_reconcile, x_user, time.strftime("%Y-%m-%dT%H", time.gmtime(svc.s.clock())))
        svc.jobs.run_due()
        return r

    @app.get("/api/issues")
    def issues(x_user: str = Depends(identity)):
        read(x_user)
        return svc.snapshot()["issues"]

    @app.post("/api/issues/{iid}/fix")
    def fix(iid: str, x_user: str = Depends(identity)):
        return guard(svc.apply_fix, x_user, iid)

    @app.get("/api/errors")
    def errors(x_user: str = Depends(identity)):
        read(x_user)
        return svc.jobs.list("dead")

    @app.post("/api/errors/{job_id}/{what}")
    def error_action(job_id: int, what: str, x_user: str = Depends(identity)):
        if what not in ("retry", "drop"):
            raise HTTPException(404, "retry or drop")
        return guard(svc.error_action, x_user, job_id, what)

    @app.put("/api/settings/{key}")
    def setting(key: str, body: dict = Body(...), x_user: str = Depends(identity)):
        guard(svc.update_setting, x_user, key, body["value"])
        return {"ok": True}

    @app.get("/api/audit")
    def audit(x_user: str = Depends(identity)):
        read(x_user)
        return {"verify": svc.audit.verify(), "entries": svc.audit.entries()}

    @app.get("/api/logs")
    def logs(x_user: str = Depends(identity)):
        guard(svc.roles.require, x_user, "errors.manage")
        return list(RECENT)[-200:]

    app.state.service = svc
    return app


def _service():
    import sys

    from .platform import logs
    from .platform.store import Store

    logs.setup(stream=sys.stdout)
    svc = Service(Store(os.environ.get("LEADS_DB", "var/leads.db")))
    svc.allow_user_header = os.environ.get("LEADS_AUTH", "") != "keys"
    if os.environ.get("LEADS_RATE_PER_MINUTE"):
        svc.limits.per_minute = int(os.environ["LEADS_RATE_PER_MINUTE"])
    if os.environ.get("LEADS_WEBHOOK_SECRET"):
        svc.s.set_setting("webhook_secret", os.environ["LEADS_WEBHOOK_SECRET"])
    return make_app(svc)


app = _service() if FastAPI and os.environ.get("LEADS_SERVICE") == "1" else None
