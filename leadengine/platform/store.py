"""SQLite store, shared by the API process and the worker process. Every read-then-write runs inside tx(), which takes
SQLite's write lock first (BEGIN IMMEDIATE), so two processes can't both act on the same old value. Ordered migrations, each applied once in its own transaction; the same SQL runs on Postgres with the
types noted in schema comments. Records are JSON documents in typed collections, so each product
keeps its own domain model and still gets history, search by status and a single backup file."""
import contextlib
import functools
import json
import os
import sqlite3
import threading
import time

MIGRATIONS = [
    (1, [
        """CREATE TABLE IF NOT EXISTS records (
            collection TEXT NOT NULL, id TEXT NOT NULL, status TEXT, data TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, updated_at REAL NOT NULL,
            PRIMARY KEY (collection, id))""",
        "CREATE INDEX IF NOT EXISTS records_status ON records (collection, status)",
        """CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, payload TEXT NOT NULL,
            idempotency_key TEXT UNIQUE, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 4, run_after REAL NOT NULL, last_error TEXT,
            result TEXT, created_at REAL NOT NULL, finished_at REAL)""",
        "CREATE INDEX IF NOT EXISTS jobs_due ON jobs (status, run_after)",
        """CREATE TABLE IF NOT EXISTS audit (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, actor TEXT NOT NULL, role TEXT,
            action TEXT NOT NULL, target TEXT, detail TEXT, prev_hash TEXT NOT NULL, hash TEXT NOT NULL)""",
        "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL NOT NULL)",
    ]),
    (2, [  # machine access and webhook bookkeeping
        """CREATE TABLE IF NOT EXISTS api_keys (
            id INTEGER PRIMARY KEY AUTOINCREMENT, prefix TEXT NOT NULL, hash TEXT NOT NULL UNIQUE, user_id TEXT NOT NULL,
            label TEXT, created_by TEXT, created_at REAL NOT NULL, last_used_at REAL, revoked_at REAL)""",
        """CREATE TABLE IF NOT EXISTS webhook_events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, source TEXT NOT NULL, event_id TEXT,
            outcome TEXT NOT NULL, reason TEXT)""",
        "CREATE UNIQUE INDEX IF NOT EXISTS webhook_once ON webhook_events (source, event_id) WHERE outcome='accepted'",
        """CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL, events TEXT NOT NULL, secret TEXT NOT NULL,
            created_by TEXT NOT NULL, created_at REAL NOT NULL, disabled_at REAL)""",
    ]),
    (3, [  # lead lists are read newest first; the old single-number schema table is dropped
        "CREATE INDEX IF NOT EXISTS records_updated ON records (collection, updated_at)",
        "DROP TABLE IF EXISTS schema_version",
    ]),
    (4, [  # a worker that dies mid-job gives the job back; an email is claimed before it is sent
        "ALTER TABLE jobs ADD COLUMN lease_until REAL",
        """CREATE TABLE IF NOT EXISTS outbox (
            key TEXT PRIMARY KEY, state TEXT NOT NULL, ref TEXT, at REAL NOT NULL)""",
    ]),
    (5, [  # the send gate counts emails per mailbox and per company
        "ALTER TABLE outbox ADD COLUMN sender TEXT",
        "ALTER TABLE outbox ADD COLUMN domain TEXT",
        "CREATE INDEX IF NOT EXISTS outbox_sender ON outbox (sender, at)",
        "CREATE INDEX IF NOT EXISTS outbox_domain ON outbox (domain, at)",
    ]),
]


class Conflict(Exception):
    """Someone else saved the record first."""


class Result:
    def __init__(self, cur):
        self.rows, self.rowcount, self.lastrowid = cur.fetchall(), cur.rowcount, cur.lastrowid

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def __iter__(self):
        return iter(self.rows)


class Store:
    def __init__(self, path=":memory:", clock=time.time):
        self.path, self.clock = path, clock
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        if path != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")
        self.lock = threading.RLock()
        self._depth = 0
        self.migrate()

    @contextlib.contextmanager
    def tx(self):
        """One transaction across threads and processes; nested calls join the outer one. Everything is rolled back on
        an error, except one marked keep_writes (a refused action must stay in the audit log)."""
        with self.lock:
            outer = self._depth == 0
            if outer:
                self.db.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self
            except BaseException as e:
                if outer:
                    self.db.execute("COMMIT" if getattr(e, "keep_writes", False) else "ROLLBACK")
                raise
            else:
                if outer:
                    self.db.execute("COMMIT")
            finally:
                self._depth -= 1

    def migrate(self):
        """Apply every migration newer than the database, in order, each in its own transaction."""
        with self.lock:
            self.db.execute("CREATE TABLE IF NOT EXISTS migrations (version INTEGER PRIMARY KEY, applied_at REAL NOT NULL)")
            applied = []
            for version, statements in MIGRATIONS:
                self.db.execute("BEGIN IMMEDIATE")  # the API and the worker may start at the same moment
                try:
                    if self.db.execute("SELECT 1 FROM migrations WHERE version=?", (version,)).fetchone():
                        self.db.execute("COMMIT")
                        continue
                    for sql in statements:
                        self.db.execute(sql)
                    self.db.execute("INSERT INTO migrations VALUES (?,?)", (version, self.clock()))
                    self.db.execute("COMMIT")
                except Exception:
                    self.db.execute("ROLLBACK")
                    raise
                applied.append(version)
            return applied

    def schema_version(self):
        return self.x("SELECT MAX(version) FROM migrations").fetchone()[0]

    def x(self, sql, args=()):
        """Run one statement and read all its rows while holding the lock. Threads share the connection, and the same SQL
        run by a second thread resets a cursor the first is still reading: a setting would come back as missing."""
        with self.lock:
            return Result(self.db.execute(sql, args))

    # records
    def put(self, collection, id, data, status=None, expect_version=None):
        now = self.clock()
        with self.tx():
            row = self.db.execute("SELECT version FROM records WHERE collection=? AND id=?", (collection, id)).fetchone()
            if row is None:
                self.db.execute("INSERT INTO records VALUES (?,?,?,?,1,?,?)", (collection, id, status, json.dumps(data), now, now))
                return 1
            if expect_version is not None and row["version"] != expect_version:
                raise Conflict(f"{collection}/{id} changed (version {row['version']}, you had {expect_version})")
            self.db.execute("UPDATE records SET data=?, status=?, version=version+1, updated_at=? WHERE collection=? AND id=?",
                            (json.dumps(data), status, now, collection, id))
            return row["version"] + 1

    def get(self, collection, id):
        row = self.x("SELECT * FROM records WHERE collection=? AND id=?", (collection, id)).fetchone()
        return None if row is None else dict(json.loads(row["data"]), _status=row["status"], _version=row["version"])

    def delete(self, collection, id):
        return self.x("DELETE FROM records WHERE collection=? AND id=?", (collection, id)).rowcount == 1

    def list(self, collection, status=None, limit=1000000):
        q, a = "SELECT * FROM records WHERE collection=?", [collection]
        if status:
            q, a = q + " AND status=?", a + [status]
        rows = self.x(q + " ORDER BY created_at, id LIMIT ?", a + [limit]).fetchall()
        return [dict(json.loads(r["data"]), _status=r["status"], _version=r["version"]) for r in rows]

    def page(self, collection, status=None, where=None, limit=50, offset=0, newest_first=True):
        """One page of a collection plus the total, filtered by status and by a predicate on the record."""
        q, a = "SELECT * FROM records WHERE collection=?", [collection]
        if status:
            q, a = q + " AND status=?", a + [status]
        rows = self.x(q + f" ORDER BY created_at {'DESC' if newest_first else 'ASC'}, id {'DESC' if newest_first else 'ASC'}", a).fetchall()
        items = [dict(json.loads(r["data"]), _status=r["status"], _version=r["version"]) for r in rows]
        if where:
            items = [i for i in items if where(i)]
        return {"total": len(items), "offset": offset, "limit": limit, "items": items[offset:offset + limit]}

    def counts(self, collection):
        return {r[0] or "none": r[1] for r in self.x("SELECT status, COUNT(*) FROM records WHERE collection=? GROUP BY status", (collection,))}

    # settings
    def setting(self, key, default=None):
        row = self.x("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return default if row is None else json.loads(row[0])

    def set_setting(self, key, value):
        self.x("INSERT INTO settings VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
               (key, json.dumps(value), self.clock()))


def atomic(fn):
    """Read, decide and write in one transaction, so a click, a webhook and the worker never overwrite each other."""
    @functools.wraps(fn)
    def run_in_tx(self, *a, **kw):
        with self.s.tx():
            return fn(self, *a, **kw)
    return run_in_tx


def bare(row):
    return {k: v for k, v in row.items() if not k.startswith("_")}
