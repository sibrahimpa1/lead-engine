# Relay: lead response desk and CRM automation for HubSpot

Lead capture, enrichment, scoring and routing, a response desk that holds every rep to a
speed-to-lead target, follow-up sequences drafted for approval, ICP tuning from real outcomes, and
a reconciliation report against the CRM, all running as a service with background jobs, API keys,
signed webhooks in and out, roles and an audit log.

New leads arrive from web forms, webinars, chat and CSV imports, typed in different ways and
often twice. This engine merges them into one record per person and enriches each record from
company data, with the source kept for every value. It then scores the lead against an ideal
customer profile, with a reason for every point, and routes it to the right owner. Each lead is
upserted into a HubSpot-style CRM. Running the same batch twice changes nothing, and an
existing owner is never overwritten. A model drafts the first email, code checks the draft, and
nothing is sent until a person approves that exact text.

Leads from the website and chat arrive one at a time through the API. Each gets a response target
from its score (15 minutes when hot, 4 business hours otherwise), and the response desk shows the
open ones by time left. A lead past its target is escalated once to the sales manager in Slack,
with a rep in the same territory who has room. Once a quarter's outcomes are in, RevOps sees which
scoring weights the meetings disagree with, checks a what-if on today's leads, and applies a new
ICP version.

**Live demo: https://sibrahimpa1.github.io/lead-engine/**

This is an open-source MVP on synthetic data. Every company and person is made up and uses the
reserved `.example` domain. It contains no client code.

![Response desk](docs/screenshots/desk.png)

## What it does

| Part | What happens |
|---|---|
| Response desk | Open leads by time left on their target; edit a blocked draft with the checks running as you type; approve; escalation with a suggested rep |
| Single-lead intake | `POST /api/leads` with an API key and an Idempotency-Key, deduplicated against every stored lead, through the same scoring and routing |
| Speed to lead | Targets in business hours, one escalation per lead to Slack and a webhook, reassignment by the sales manager, response times per rep |
| Replies | Each reply is read by rules that show the words they used: an opt-out suppresses the address, an absence moves the next email, "ask me in February" comes back that day, a named colleague is offered as a lead, a question goes to the desk with a 30-minute target. Unclear ones wait for a person |
| Send check | At the moment of sending: do-not-contact list, consent on record, customer, approved text, a colleague waiting for an answer, caps, working hours |
| Team plan | Working hours, absences, shares and rules per rep; the last four weeks replayed under a changed plan; versioned publishing; handover of an absent rep's work |
| CRM sync | Per-field three-way merge with HubSpot, conflicts settled by a person, every change undoable |
| ICP tuning | Meeting rates per scoring value against its points, proposals only with enough leads and a clear difference, a what-if on today's queue, versioned apply by RevOps |
| Capture and clean | Form, webinar, chat and CSV rows become one record per person, with the reason for every merge |
| Enrich and score | Company data with its source, and a 0 to 100 score against your ideal customer profile, with a reason for every point |
| Route | Account owner, same company, hot lead to the senior rep, then territory and rep capacity |
| Write to HubSpot | Idempotent upserts by email; an owner or lifecycle stage is never overwritten |
| Sequences | The approved first email, a follow-up on business day 3 and a last note on day 7, sent at 09:30 in the lead's timezone, under a daily cap per rep |
| Stop rules | A reply, a booked meeting, an unsubscribe or a bounce stops the sequence at once (signed with a timestamp, handled once per event) |
| Webhooks out | `lead.created`, `lead.hot`, `sequence.stopped`, `sla.breached`, `icp.changed`, signed with HMAC-SHA256 and retried with backoff |
| CRM health | Duplicates, owners who left, contacts without an owner, account conflicts, stale scores and customers in a sales sequence, each with its fix |
| Operations | Jobs with retries and an error queue, a worker process, API keys and rate limits, ordered migrations, CSV exports, roles, a hash-chained audit log, structured logs |

## Run it

```bash
python -m leadengine demo      # runs the synthetic batch twice, prints every lead, rebuilds site/index.html
python -m leadengine tuning    # what last quarter's outcomes say about the ICP weights
python -m pytest -q            # needs pytest; the engine itself is standard library only
```

The live demo opens on the response desk with a short tour. Use "Acting as" in the sidebar to be
an SDR, the sales manager (reassigns), RevOps (applies an ICP) or a viewer.

The demo needs no API key and no CRM account. It writes to a fake CRM in `out/`, and the email
drafts come from `data/drafts.json`.

Live mode:

```bash
export HUBSPOT_TOKEN=...       # private app with contacts read/write
export ANTHROPIC_API_KEY=...   # see .env.example
python -m leadengine run my_leads.csv --hubspot --claude
```

Live mode is optional and is not run in CI. In HubSpot, the custom properties `lead_score`,
`owner` and `lead_source` must exist before the first run.

## How it works

```
rows → normalise → dedupe and merge → enrich (with source) → score (with reasons)
     → route (account, company, hot, territory, capacity) → CRM upsert → draft → checks → approval → send once
```

- **Normalise and dedupe** (`normalize.py`, `dedupe.py`). Before comparing two rows, the engine
  canonicalises their emails: it trims and lowercases them, drops `+tags`, and removes dots in
  Gmail addresses. It also folds names, so "krüger" matches "Krueger". Two rows are the same
  person when their canonical emails match, or when they share a company domain and a full
  name. When rows merge:
  - the newest value wins for each field;
  - the strongest intent wins (a demo request beats a webinar);
  - all messages are kept;
  - every merge records which rows were joined and why.
- **Enrich** (`qualify.py`). Company data is looked up by domain, and each value keeps its
  source. Personal email addresses and unknown domains get no enrichment, because guessing would
  put wrong data in the CRM.
- **Score** (`qualify.py`, `icp.json`). The score is 0 to 100, built from industry, company
  size, country, seniority, function, tech stack and intent. Every point is listed with its
  reason. Some leads stop with a disqualification reason instead of a score: test submissions,
  competitors, students, and existing customers, who go to their account owner. No model is
  involved in scoring.
- **Route**. The rules run in this order:
  1. an existing account owner;
  2. the same owner as an earlier lead from the same company in this batch;
  3. hot leads to the senior rep;
  4. the territory rep with the lowest load.

  Every rep has a daily capacity. When everyone who could take a lead is full, the lead waits
  in a queue instead of overloading someone. The same input always gives the same owners.
- **CRM upsert** (`crm.py`). Upserts are keyed on the canonical email and send only the fields
  that changed. Owner and lifecycle are never overwritten on an existing contact. Junk and
  competitor leads are never written at all. `FakeCRM` follows HubSpot's contact model, and
  `HubSpotCRM` uses the CRM v3 search, create and update endpoints.
- **Draft, check, approve** (`drafts.py`). A model writes a first reply from the lead's own
  words. Before a person sees the draft, code checks it:
  - it greets the lead by name and names their company;
  - every number in it appears in something the lead told us;
  - it makes no promise that sales can't make (discounts, guarantees);
  - it has no template leftovers;
  - it is 120 words or fewer.

  A draft that fails a check is blocked. Approval binds to that exact text, so editing after
  approval needs a new approval. Sending is keyed on the lead plus a hash of the text, so the
  same email never goes out twice.

![A blocked draft](docs/screenshots/lead-L-016.png)

## What the demo batch shows

- Three duplicate pairs are merged, each for a different reason: email case and spaces, a
  `+events` tag, and a double form submit.
- Two colleagues from the same company stay separate people but get the same owner.
- A competitor and a test submission are never written to the CRM.
- An existing customer goes to their account owner and gets no sales email.
- A lead from a country no rep covers goes to the fallback owner, or waits in the queue when
  that owner is full.
- Two sample drafts are blocked by the checks. One claims "35%", which the lead never said.
  The other offers a 20% discount.
- Running the batch a second time creates nothing, updates nothing, and leaves every record
  unchanged.

![Second run writes nothing](docs/screenshots/runs.png)

## The service

`leadengine/service.py` runs everything as background jobs on the shared platform in
`leadengine/platform` (SQLite store, ready for Postgres; jobs; roles; audit; adapters; logs).

- **API and worker on one database.** Every read-then-write takes the database's write lock first, so a
  click, a webhook and the worker don't overwrite each other. A job is leased: if its worker dies, it
  runs again when the lease ends. An email is claimed in an outbox table before it leaves; when the
  outcome is unknown (a crash or a timeout mid-send) it goes to the error queue for a person to check,
  and is never sent again by itself.

- **Single leads** (`POST /api/leads`). The website and chat widget call with an API key for the
  service account and an Idempotency-Key per submission, so a form retry is a no-op. The lead is
  matched against every lead already stored (canonical email), merged when it's the same person,
  and otherwise scored, routed by current open load and given a sequence to approve.
- **Speed to lead** (`speed.py`). The target comes from the score at arrival: 15 minutes for hot
  leads, 4 hours for other qualified leads (both settings). The clock runs 08:00 to 18:00 UTC on
  business days, so a Saturday-night form is due Monday morning. The worker checks every five
  minutes; a lead past its target is escalated once: a Slack alert, an `sla.breached` webhook and a
  suggested rep in the same territory with room. Only the sales manager reassigns; the owner in
  HubSpot and the draft's signature follow.
- **ICP tuning** (`tuning.py`). For every scoring value, the share of past leads that booked a
  meeting against the points it gets. A change is proposed only with at least 30 leads, a
  two-proportion z-test of 3 or more, and a real shift on that factor's own points scale; each
  proposal carries its evidence. The what-if rescores today's open leads and lists who becomes hot,
  who drops to nurture and whose target changes. Applying is RevOps only, checked against the
  version that was reviewed (409 if someone applied first), and rescoring runs as a job. Response
  targets already set stay. The demo history is synthetic and seeded with three planted wrong
  weights; the evals measure, over 40 seeded histories, how often they are found and how often
  something else is proposed.
- **Batches** are keyed by the file's hash, so the same CSV uploaded twice runs once. The CRM write
  inside a batch is an upsert by email, so a retry after a HubSpot 429 changes nothing that was
  already written.
- **Sequences** (`sequences.py`). Each step passes the same checks as the first email. Code sets
  the send time: 09:30 in the lead's timezone, weekends and holidays skipped, and never more than
  the rep's daily cap (the overflow moves to the next business day). Only the owner or a sales
  manager approves a sequence. Every send has an outbox key (email + step), so a retried send never
  mails twice.
- **Events.** Gmail and Calendly post reply, meeting, unsubscribe and bounce events to
  `/api/events`, signed with HMAC-SHA256 over `<X-Timestamp>.<body>`. An event older than five
  minutes is refused, so a captured request can't be replayed, and a provider retry with the same
  event id is recorded once. A valid event stops the sequence and cancels every waiting step; a
  refused one is audited with the reason.
- **Webhooks out.** The target must resolve to public addresses only, the connection goes to the address
  that was checked, and redirects are not followed. RevOps subscribes an https URL to any of `lead.created`, `lead.hot`,
  `sequence.stopped`, `sla.breached`, `icp.changed`. Each delivery is a job keyed by subscription
  and event id, signed in `X-Relay-Signature` over `<X-Relay-Timestamp>.<body>`, and retried with
  backoff when the receiver fails.
- **API keys and limits.** Keys are stored as hashes, shown once and revocable; each acts as one
  user and can't do more than the person who made it. Every caller is rate-limited (429 with
  Retry-After). The `X-User` header works only with `LEADS_AUTH=demo`. Settings have ranges (422 outside them). The schema is a list of ordered
  migrations, each applied once in its own transaction. A hard bounce during a send stops the
  sequence and parks the send in the error queue.
- **CRM health** (`reconcile.py`). After people change HubSpot, the reconciliation job lists every
  gap with its fix. Only safe fixes are one click (filling an empty owner, refreshing a score);
  merges and owner changes go to a person.
- **Roles.** SDR, Sales manager, RevOps admin, Viewer, and a service account for forms. Refused
  actions are written to the audit log.

| Role | Can |
|---|---|
| SDR | edit, approve and stop their own sequences |
| Sales manager | edit and approve any sequence, reassign leads, close CRM issues, export |
| RevOps admin | run batches and reconciliation, apply CRM fixes and ICP versions, manage API keys and webhooks, retry or drop failed jobs, change settings, export |
| Viewer | read everything |

The demo week (`demo_run`, on a fake clock so the page is the same on every build): a batch that
recovers from a HubSpot rate limit, the same file uploaded again and absorbed, approvals refused for
a viewer and for the wrong rep, sends spread over the daily cap, a Gmail rate limit that recovers, a
bounce, a reply and a booked meeting that stop sequences, a forged event and a replayed one refused,
a provider retry handled once, and a reconciliation that finds a duplicate, a rep who left, an
account conflict, an empty owner, a hand edited score and a customer still in a sequence. Then
Friday: leads from the website and chat one at a time (one person writes twice and stays one lead),
a rep who fixes a blocked draft, hot leads that pass their target and are escalated, one
reassigned by the sales manager, a webhook receiver that fails once, and RevOps applying two of
three ICP proposals after a refused attempt by an SDR.

![Speed to lead](docs/screenshots/speed.png)

![ICP tuning](docs/screenshots/tuning.png)

![Webhooks and API](docs/screenshots/api.png)

![Sequences](docs/screenshots/sequences.png)

![A sequence stopped by a reply](docs/screenshots/sequence-stopped.png)

![CRM health](docs/screenshots/reconcile.png)

![Operations](docs/screenshots/operations.png)

```bash
pip install "fastapi<0.130" "uvicorn<0.40"
LEADS_AUTH=demo LEADS_SERVICE=1 uvicorn leadengine.api:app   # demo mode also accepts X-User
docker compose up                                   # API and worker, API keys only
docker compose exec relay python -m leadengine key raf       # the first key is made on the server
python -m leadengine worker                         # background jobs; --once for one tick
curl -X POST localhost:8000/api/batches -H 'X-User: raf' -H 'Content-Type: application/json' \
     -d "{\"csv\": $(python -c 'import json;print(json.dumps(open("data/leads.csv").read()))')}"
curl localhost:8000/api/sequences -H 'X-User: ivy'
```

| Endpoint | |
|---|---|
| `POST /api/leads` | one web-form or chat lead (Idempotency-Key) |
| `GET /api/leads`, `GET /api/leads/{id}` | search (`q`), filter (`status`, `owner`, `hot`), page (`limit`, `offset`) |
| `POST /api/leads/{id}/reassign` | the sales manager moves a lead (If-Match: version) |
| `GET /api/speed` | response times against target, per rep |
| `PUT /api/sequences/{lead}/steps/{n}` | edit a draft step; the checks run again |
| `GET /api/icp/analysis`, `POST /api/icp/what-if`, `POST /api/icp/apply` | ICP tuning (apply with If-Match: ICP version) |
| `POST /api/webhooks`, `GET /api/webhooks`, `DELETE /api/webhooks/{id}` | outgoing subscriptions |
| `POST /api/keys`, `DELETE /api/keys/{id}` | API keys |
| `GET /api/export/{leads,sequences,audit}.csv` | exports (sales manager, RevOps) |
| `POST /api/batches` | a CSV of leads (once per file) |
| `GET /api/sequences`, `POST /api/sequences/{lead}/approve`, `/stop` | the sequence queue |
| `POST /api/dispatch` | queue every step whose send time has come |
| `POST /api/events` | signed mailbox and calendar events |
| `POST /api/reconcile`, `GET /api/issues`, `POST /api/issues/{id}/fix` | CRM health |
| `GET /api/errors`, `POST /api/errors/{job}/retry`, `/drop` | the error queue |
| `GET /api/audit`, `GET /api/logs`, `GET /api/health` | operations |

Callers send `X-API-Key`; with `LEADS_AUTH=demo` the `X-User` header works too. Live mode for each adapter needs the
variables in `.env.example`.

## Design choices

- **Code decides, the model writes.** Matching, scoring, routing and CRM writes must be right
  every time and must be explainable to a sales manager. The only model output is the email
  draft, and it passes checks and a person before it goes anywhere.
- **Reasons everywhere.** Every merge, score point, routing decision and blocked draft carries
  a sentence that explains it. When a rep asks "why did I get this lead?", the answer is on
  the record.
- **Idempotent by construction.** Retries, re-imports and webhook replays are normal in CRM
  work. Keying on the canonical email and writing only real changes makes them harmless.
- **Never guess data.** Missing enrichment stays missing and costs points. It is never filled
  in by a model.
- **Config, not code, for the sales team.** Weights, thresholds, territories and capacities
  live in `icp.json`, and later versions come from outcomes, with evidence, through RevOps.
- **The clock is the product.** A lead answered in five minutes is worth more than a perfect email
  tomorrow, so the landing page is the queue by time left, not a report.

## Layout

```
leadengine/normalize.py   email, name, company and phone normalisation
leadengine/dedupe.py      grouping and merge policy with reasons
leadengine/qualify.py     enrichment, scoring, routing
leadengine/crm.py         FakeCRM and HubSpotCRM, idempotent upserts
leadengine/drafts.py      model drafts, checks, approvals and the outbox
leadengine/pipeline.py    one batch end to end, and the run-twice demo
leadengine/sequences.py   follow-up steps, business-day scheduling, daily caps, stop rules
leadengine/reconcile.py   CRM drift report with fixes
leadengine/speed.py       business-hour response targets, escalation suggestions
leadengine/tuning.py      ICP outcome analysis, proposals, what-if (seeded history)
leadengine/service.py     intake, jobs, roles, audit, webhooks in and out, keys, exports, the demo week
leadengine/api.py         FastAPI app
leadengine/platform/      store (migrations), jobs, roles, audit, access (keys, limits, signatures), adapters, logs
leadengine/site.py        builds the static demo in site/
icp.json                  ideal customer profile and routing rules
data/                     synthetic leads, company data and CRM seed (make_synthetic.py);
                          crm_drift.json holds the hand edits the reconciliation finds
data/drafts.json          sample drafts for the offline demo
```

## License

MIT, see [LICENSE](LICENSE).
