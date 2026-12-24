"""Background jobs. Enqueue with an idempotency key and the same work is never queued twice.
A worker runs due jobs; a failure is retried with exponential backoff until max_attempts, then it
is parked as dead for a person to retry or drop from the admin view. Errors that can't succeed
on retry (bad input, permission) raise Permanent and go straight to dead. A job is claimed in one
transaction, so two workers never run the same one, and the claim is a lease: if the worker dies, the
job is due again when the lease ends."""
import json
import logging
import traceback

log = logging.getLogger("jobs")


class Permanent(Exception):
    """Retrying won't help."""


LEASE = 300.0  # seconds a worker has to finish a job before another may take it


class Jobs:
    def __init__(self, store, audit=None, base_delay=30.0):
        self.s, self.audit, self.base_delay, self.handlers = store, audit, base_delay, {}

    def handler(self, kind):
        def wrap(fn):
            self.handlers[kind] = fn
            return fn
        return wrap

    def enqueue(self, kind, payload, key=None, max_attempts=4, delay=0.0):
        now = self.s.clock()
        with self.s.tx():
            if key:
                row = self.s.x("SELECT id, status FROM jobs WHERE idempotency_key=?", (key,)).fetchone()
                if row:
                    return {"id": row["id"], "status": row["status"], "duplicate": True}
            cur = self.s.x("INSERT INTO jobs (kind, payload, idempotency_key, status, max_attempts, run_after, created_at) VALUES (?,?,?,?,?,?,?)",
                           (kind, json.dumps(payload), key, "queued", max_attempts, now + delay, now))
            return {"id": cur.lastrowid, "status": "queued", "duplicate": False}

    def get(self, job_id):
        r = self.s.x("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return None if r is None else self._row(r)

    def _row(self, r):
        d = dict(r)
        d["payload"] = json.loads(d["payload"])
        d["result"] = json.loads(d["result"]) if d["result"] else None
        return d

    def list(self, status=None, limit=200):
        q, a = "SELECT * FROM jobs", []
        if status:
            q, a = q + " WHERE status=?", [status]
        return [self._row(r) for r in self.s.x(q + " ORDER BY id DESC LIMIT ?", a + [limit]).fetchall()]

    def counts(self):
        return {r[0]: r[1] for r in self.s.x("SELECT status, COUNT(*) FROM jobs GROUP BY status")}

    def run_due(self, limit=100):
        """Run every job that is due now. Returns what happened, for logs and tests."""
        done = []
        for _ in range(limit):
            now = self.s.clock()
            with self.s.tx():
                r = self.s.x("""SELECT * FROM jobs WHERE (status IN ('queued','retry') AND run_after<=?) OR (status='running' AND lease_until<=?)
                                ORDER BY run_after, id LIMIT 1""", (now, now)).fetchone()
                if not r:
                    break
                self.s.x("UPDATE jobs SET status='running', attempts=attempts+1, lease_until=? WHERE id=?", (now + LEASE, r["id"]))
            job = self._row(r)
            job["attempts"] += 1
            if r["status"] == "running" and r["attempts"] >= r["max_attempts"]:
                done.append(self._fail(job, Permanent("the worker stopped during this job, on its last attempt")))
                continue
            done.append(self._run(job))
        return done

    def _finish(self, job, sql, args):
        """Write the outcome only if this attempt still holds the job."""
        return self.s.x(f"UPDATE jobs SET {sql} WHERE id=? AND status='running' AND attempts=?", (*args, job["id"], job["attempts"])).rowcount == 1

    def _run(self, job):
        fn = self.handlers.get(job["kind"])
        try:
            if fn is None:
                raise Permanent(f"no handler for {job['kind']}")
            result = fn(job["payload"], job)
            self._finish(job, "status='done', result=?, last_error=NULL, finished_at=?", (json.dumps(result), self.s.clock()))
            log.info("job done", extra={"ctx": {"job": job["id"], "kind": job["kind"], "attempt": job["attempts"]}})
            return {"id": job["id"], "status": "done"}
        except Exception as e:  # noqa: BLE001 - every failure is recorded on the job
            return self._fail(job, e)

    def _fail(self, job, e):
        permanent = isinstance(e, Permanent) or job["attempts"] >= job["max_attempts"]
        status = "dead" if permanent else "retry"
        delay = self.base_delay * (2 ** (job["attempts"] - 1))
        self._finish(job, "status=?, last_error=?, run_after=?", (status, f"{type(e).__name__}: {e}", self.s.clock() + delay))
        log.warning("job failed", extra={"ctx": {"job": job["id"], "kind": job["kind"], "attempt": job["attempts"], "status": status, "error": str(e)}})
        if status == "dead" and self.audit:
            self.audit.record("system", "job.dead", f"job:{job['id']}", {"kind": job["kind"], "error": str(e)})
        if not isinstance(e, (Permanent, ConnectionError, TimeoutError, RuntimeError, ValueError, KeyError)):
            log.debug(traceback.format_exc())
        return {"id": job["id"], "status": status, "error": str(e)}

    def retry(self, job_id, actor="system"):
        n = self.s.x("UPDATE jobs SET status='queued', run_after=?, attempts=0 WHERE id=? AND status='dead'", (self.s.clock(), job_id)).rowcount
        if n != 1:
            raise KeyError(job_id)
        if self.audit:
            self.audit.record(actor, "job.retry", f"job:{job_id}")

    def drop(self, job_id, actor="system"):
        if self.s.x("UPDATE jobs SET status='dropped', finished_at=? WHERE id=? AND status IN ('dead','queued','retry')", (self.s.clock(), job_id)).rowcount != 1:
            raise KeyError(job_id)
        if self.audit:
            self.audit.record(actor, "job.drop", f"job:{job_id}")
