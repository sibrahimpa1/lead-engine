"""The lead engine API (FastAPI). Callers send X-API-Key (keys are hashed, shown once, revocable). Make the first
one on the server with `python -m leadengine key raf`. The X-User header, which anyone can type, works only with
LEADS_AUTH=demo. Every caller is rate-limited (429 with Retry-After), and so are failed sign-ins per address.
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
    POST /api/sequences/{lead}/unapprove   undo, until the first email has left
    GET  /api/replies                 what came back and how it was read; POST /api/replies/{id}/
                                      answer|read-as|refer|dismiss|undo
    GET  /api/suppressions            the do-not-contact list; POST adds, POST /api/suppressions/{id}/lift
    POST /api/leads/{id}/consent      record how an imported lead agreed to be contacted
    GET  /api/team                    the plan: hours, absences, shares, rules; PUT publishes (If-Match)
    POST /api/team/try                the last four weeks again under another plan
    POST /api/team/{rep}/cover        hand a rep's open work to the others; POST /api/team/restore/{version}
    GET  /api/rescue                  who will miss their target in the next hours, and the moves that change it;
                                      POST /api/leads/move makes several moves, all or none
    POST /api/sync                    two-way CRM sync; GET /api/conflicts, POST /api/conflicts/resolve,
                                      POST /api/sync/log/{id}/undo, PUT /api/sync/policy/{field}
    GET  /                            the web page
    GET  /api/state                   everything the web page shows, for the caller's role
    GET  /api/icp/analysis            outcomes per scoring factor and proposed weights
    POST /api/icp/what-if             which leads in the queue would change tier
    POST /api/icp/apply               RevOps applies chosen proposals (If-Match: ICP version)
    POST /api/webhooks                subscribe a URL to lead.created, lead.hot, sequence.stopped, reply.received,
                                      sla.breached, icp.changed (signed X-Relay-Signature)
    POST /api/keys                    create an API key; DELETE /api/keys/{id} revokes it
    GET  /api/export/{leads|sequences|audit}.csv
    POST /api/reconcile               compare HubSpot with the engine; POST /api/issues/{id}/fix
    GET  /api/errors                  the error queue; POST /api/errors/{job}/retry|drop
    GET  /api/health                  the process is up; GET /api/ready: the database takes writes
"""
import os
import json
import time

try:
    from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
except ImportError:
    FastAPI = None

from .platform.access import RateLimit
from .platform.auth import Forbidden
from .platform.store import Conflict
from .site import page
from .service import DEFAULT_SETTINGS, Service, bare


MAX_BODY = 2_000_000  # bytes; a CSV of 5000 leads fits
HEADERS = {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
           "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"}


class Limits:
    """ASGI middleware: refuses bodies over MAX_BODY (declared or streamed) and adds security headers to every answer."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        docs = scope["path"] in ("/docs", "/redoc")   # FastAPI's own pages load scripts from a CDN

        async def send2(message):
            if message["type"] == "http.response.start":
                have = {k.lower() for k, _ in message["headers"]}
                message["headers"] = list(message["headers"]) + [(k.lower().encode(), v.encode()) for k, v in HEADERS.items()
                                                                 if k.lower().encode() not in have and not (docs and k.startswith("Content-Sec"))]
            await send(message)

        body, more = b"", True
        while more:   # read first, so a handler never starts on a body that turns out too large
            m = await receive()
            if m["type"] == "http.disconnect":
                return
            body += m.get("body", b"")
            more = m.get("more_body", False)
            if len(body) > MAX_BODY:
                return await JSONResponse({"detail": f"The request is larger than {MAX_BODY} bytes."}, 413)(scope, receive, send2)
        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        await self.app(scope, replay, send2)


def make_app(svc=None):
    from .platform.logs import RECENT

    svc = svc or Service()
    class Ascii(JSONResponse):
        """Half of an emoji in one message can't be written as UTF-8; escaped, it can't take the whole page down."""
        def render(self, content):
            return json.dumps(content, allow_nan=False, separators=(",", ":")).encode("ascii")

    app = FastAPI(title="Relay lead engine API", version="4.0", default_response_class=Ascii)
    app.add_middleware(Limits)
    strangers = RateLimit(svc.s.clock, per_minute=30)

    def refuse(request, detail):
        """A failed sign-in or a badly signed event: 401, and 429 when one address keeps trying."""
        wait = strangers.take(request.client.host if request.client else "?")
        if wait:
            raise HTTPException(429, "Too many failed requests.", headers={"Retry-After": str(max(1, int(wait + 0.99)))})
        raise HTTPException(401, detail)

    def identity(request: Request, x_api_key: str = Header(None), x_user: str = Header(None)):
        who = svc.keys.verify(x_api_key) if x_api_key else (x_user if svc.allow_user_header else None)
        if not who or who not in svc.roles.users:
            refuse(request, "Send X-API-Key.")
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
        if not if_match:
            return None
        try:
            return int(if_match.strip('"W/'))
        except ValueError:
            raise HTTPException(400, "If-Match must be the version number.")

    def need(body, *keys):
        """Required fields of a JSON body, else 422 naming the missing one."""
        for k in keys:
            if k not in body:
                raise HTTPException(422, f"missing {k}")
            want = {"rep": str, "user": str, "kind": str, "csv": str, "proposals": list}.get(k)
            if want and not isinstance(body[k], want) or want is list and not all(isinstance(x, str) for x in body[k]):
                raise HTTPException(422, f"{k} must be {'text' if want is str else 'a list of text'}")
        return [body[k] for k in keys]

    def read(who):
        guard(svc.roles.require, who, "read")

    @app.get("/", include_in_schema=False)
    def web():
        html, csp = page(live={"demo_auth": bool(svc.allow_user_header)})
        return HTMLResponse(html, headers={"Content-Security-Policy": csp + "; frame-ancestors 'none'"})

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/ready")
    def ready():
        """503 until this process can write to the database (a full disk or a stuck lock shows here)."""
        try:
            svc.s.set_setting("ready_at", svc.s.clock())
        except Exception:
            raise HTTPException(503, "The database does not take writes.")
        return {"ok": True, "schema": svc.s.schema_version()}

    @app.post("/api/batches")
    def batch(body: dict = Body(...), x_user: str = Depends(identity)):
        r = guard(svc.ingest, x_user, need(body, "csv")[0], body.get("source", "api"), body.get("start") or time.strftime("%Y-%m-%d", time.gmtime(svc.s.clock())))
        svc.jobs.run_due()
        return r

    @app.get("/api/sequences")
    def sequences(x_user: str = Depends(identity)):
        read(x_user)
        return [bare(r) | {"version": r["_version"], "_status": r["_status"]} for r in svc.s.list("sequences")]

    @app.post("/api/sequences/{lead}/approve")
    def approve(lead: str, x_user: str = Depends(identity), if_match: str = Header(None)):
        return guard(svc.approve, x_user, lead, expect_version=version(if_match))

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
        body = await request.body()
        try:
            return await run_in_threadpool(svc.webhook, body, x_signature, x_timestamp)
        except PermissionError as e:
            refuse(request, f"Refused: {e}.")
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.post("/api/leads", status_code=202)
    def new_lead(body: dict = Body(...), x_user: str = Depends(identity), idempotency_key: str = Header(None)):
        import hashlib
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
        r = guard(svc.reassign, x_user, lid, need(body, "rep")[0], expect_version=version(if_match))
        svc.jobs.run_due()
        return {"id": lid, "owner": r["route"]["owner"]}

    @app.get("/api/speed")
    def speed(x_user: str = Depends(identity)):
        read(x_user)
        return svc.speed()

    @app.put("/api/sequences/{lead}/steps/{n}")
    def edit_step(lead: str, n: int, body: dict = Body(...), x_user: str = Depends(identity), if_match: str = Header(None)):
        r = guard(svc.edit_step, x_user, lead, n, *need(body, "subject", "body"), expect_version=version(if_match))
        return {"lead": lead, "step": n, "problems": r["steps"][n - 1]["problems"], "version": r["version"]}

    @app.get("/api/icp/analysis")
    def icp_analysis(x_user: str = Depends(identity)):
        read(x_user)
        return svc.icp_analysis()

    @app.post("/api/icp/what-if")
    def icp_what_if(body: dict = Body(...), x_user: str = Depends(identity)):
        return guard(svc.icp_what_if, x_user, need(body, "proposals")[0])

    @app.post("/api/icp/apply")
    def icp_apply(body: dict = Body(...), x_user: str = Depends(identity), if_match: str = Header(None)):
        r = guard(svc.apply_icp, x_user, need(body, "proposals")[0], version(if_match))
        svc.jobs.run_due()
        return r

    @app.post("/api/sequences/{lead}/unapprove")
    def unapprove(lead: str, x_user: str = Depends(identity)):
        guard(svc.unapprove, x_user, lead)
        return {"ok": True}

    @app.get("/api/replies")
    def replies(x_user: str = Depends(identity), status: str = None):
        read(x_user)
        return [bare(r) | {"version": r["_version"], "status": r["_status"]} for r in svc.s.list("replies", status=status)]

    @app.post("/api/replies/{rid}/{what}")
    def reply_action(rid: str, what: str, body: dict = Body(default={}), x_user: str = Depends(identity), if_match: str = Header(None)):
        v = version(if_match)
        if what == "answer":
            guard(svc.answer, x_user, rid, *need(body, "subject", "body"), expect_version=v)
        elif what == "read-as":
            guard(svc.read_as, x_user, rid, need(body, "kind")[0], body.get("until"), expect_version=v)
        elif what == "refer":
            r = guard(svc.refer, x_user, rid, body)
            svc.jobs.run_due()
            return r
        elif what == "dismiss":
            guard(svc.dismiss, x_user, rid, body.get("note", ""))
        elif what == "undo":
            guard(svc.take_back, x_user, rid)
        else:
            raise HTTPException(404, "answer, read-as, refer, dismiss or undo")
        r = svc.s.get("replies", rid)
        return {"id": rid, "status": r["_status"], "kind": r["kind"], "effect": r["effect"], "version": r["_version"]}

    @app.get("/api/suppressions")
    def suppressions(x_user: str = Depends(identity)):
        read(x_user)
        return [bare(r) | {"status": r["_status"]} for r in svc.s.list("suppressions")]

    @app.post("/api/suppressions", status_code=201)
    def suppress(body: dict = Body(...), x_user: str = Depends(identity)):
        return guard(svc.suppress, x_user, *need(body, "value", "reason"))

    @app.post("/api/suppressions/{key}/lift")
    def lift(key: str, body: dict = Body(...), x_user: str = Depends(identity)):
        guard(svc.lift, x_user, key, need(body, "note")[0])
        return {"ok": True}

    @app.post("/api/leads/{lid}/consent")
    def consent(lid: str, body: dict = Body(...), x_user: str = Depends(identity)):
        guard(svc.record_consent, x_user, lid, need(body, "how")[0])
        return {"ok": True}

    @app.get("/api/team")
    def team(x_user: str = Depends(identity)):
        read(x_user)
        return {"plan": svc.team, "version": svc.team_version()}

    @app.put("/api/team")
    def publish(body: dict = Body(...), x_user: str = Depends(identity), if_match: str = Header(None)):
        return guard(svc.publish_plan, x_user, need(body, "plan")[0], version(if_match))

    @app.post("/api/team/try")
    def try_plan(body: dict = Body(...), x_user: str = Depends(identity)):
        return guard(svc.try_plan, x_user, need(body, "plan")[0])

    @app.post("/api/team/restore/{old}")
    def restore(old: int, x_user: str = Depends(identity), if_match: str = Header(None)):
        return guard(svc.restore_plan, x_user, old, version(if_match))

    @app.post("/api/team/{rep}/cover")
    def cover(rep: str, x_user: str = Depends(identity)):
        r = guard(svc.cover, x_user, rep)
        svc.jobs.run_due()
        return r

    @app.get("/api/rescue")
    def rescue(x_user: str = Depends(identity)):
        return guard(svc.rescue, x_user)

    @app.post("/api/leads/move")
    def move(body: dict = Body(...), x_user: str = Depends(identity)):
        r = guard(svc.move, x_user, need(body, "moves")[0])
        svc.jobs.run_due()
        return r

    @app.post("/api/sync")
    def sync(x_user: str = Depends(identity)):
        r = guard(svc.run_sync, x_user)
        svc.jobs.run_due()
        return dict(r, result=(svc.jobs.get(r["id"]) or {}).get("result"))

    @app.get("/api/conflicts")
    def conflicts(x_user: str = Depends(identity)):
        read(x_user)
        return [bare(r) | {"status": r["_status"]} for r in svc.s.list("conflicts")]

    @app.post("/api/conflicts/resolve")
    def resolve(body: dict = Body(...), x_user: str = Depends(identity)):
        r = guard(svc.resolve, x_user, *need(body, "ids", "take"), value=body.get("value"))
        svc.jobs.run_due()
        return r

    @app.post("/api/sync/log/{log_id}/undo")
    def undo_sync(log_id: str, x_user: str = Depends(identity)):
        return guard(svc.undo_sync, x_user, log_id)

    @app.put("/api/sync/policy/{field}")
    def sync_policy(field: str, body: dict = Body(...), x_user: str = Depends(identity)):
        return guard(svc.set_policy, x_user, field, need(body, "policy")[0])

    @app.get("/api/state")
    def state(x_user: str = Depends(identity)):
        read(x_user)
        return svc.state(x_user)

    @app.get("/api/webhooks")
    def hooks(x_user: str = Depends(identity)):
        guard(svc.roles.require, x_user, "webhooks.manage")
        return svc.subscriptions()

    @app.post("/api/webhooks", status_code=201)
    def subscribe(body: dict = Body(...), x_user: str = Depends(identity)):
        return guard(svc.subscribe, x_user, need(body, "url")[0], body.get("events", []))

    @app.delete("/api/webhooks/{sub_id}", status_code=204)
    def unsubscribe(sub_id: int, x_user: str = Depends(identity)):
        guard(svc.unsubscribe, x_user, sub_id)

    @app.post("/api/keys", status_code=201)
    def new_key(body: dict = Body(...), x_user: str = Depends(identity)):
        return guard(svc.create_key, x_user, need(body, "user")[0], str(body.get("label", ""))[:80])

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
        return [bare(r) | {"_status": r["_status"]} for r in svc.s.list("issues")]

    @app.post("/api/issues/{iid}/fix")
    def fix(iid: str, x_user: str = Depends(identity)):
        return guard(svc.apply_fix, x_user, iid)

    @app.post("/api/issues/{iid}/resolve")
    def resolve_issue(iid: str, body: dict = Body(default={}), x_user: str = Depends(identity)):
        guard(svc.resolve_issue, x_user, iid, body.get("note", "handled by hand"))
        return {"ok": True}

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
        guard(svc.update_setting, x_user, key, need(body, "value")[0])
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
    demo = os.environ.get("LEADS_AUTH", "") == "demo"
    svc.allow_user_header = demo
    if os.environ.get("LEADS_RATE_PER_MINUTE"):
        svc.limits.per_minute = int(os.environ["LEADS_RATE_PER_MINUTE"])
    if os.environ.get("LEADS_WEBHOOK_SECRET"):
        svc.s.set_setting("webhook_secret", os.environ["LEADS_WEBHOOK_SECRET"])
    elif not demo and svc.s.setting("webhook_secret") == DEFAULT_SETTINGS["webhook_secret"]:
        svc.s.set_setting("webhook_secret", "")   # the demo secret is public: refuse every event until a real one is set
    return make_app(svc)


app = _service() if FastAPI and os.environ.get("LEADS_SERVICE") == "1" else None
