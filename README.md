# Relay: a lead response desk with two-way HubSpot sync

New leads and replies on one desk, ordered by the time left to answer. Relay merges, enriches, scores
and routes each lead, drafts the first emails for a person to approve, reads the replies, and keeps the
contact in step with the CRM.

**Live demo: https://sibrahimpa1.github.io/lead-engine/** (synthetic data, runs in the browser, nothing is saved)

![Overview: the lead funnel, the next person waiting, and who gets which leads](docs/screenshots/overview.png)

An open-source MVP. Every company and person is made up and uses the reserved `.example` domain. It
contains no client code.

## What it does

- **Overview.** How far leads get, which region feeds which rep, answers on time, and the person who has
  waited longest.
- **Next answers.** Each rep's queue on a time line, with the answers that will come too late, and the fewest
  moves between reps that save them. A manager makes the moves in one click and can undo them.
- **Desk.** A hot lead is due in 15 minutes, others in 4 business hours, a reply in 30 minutes. Edit the
  draft with the checks running as you type, approve, undo. A lead past its target goes to the sales
  manager once, with a rep who has room.
- **Replies.** Rules read each reply and mark the words they used. An opt-out suppresses the address, an
  absence moves the next email, "ask me in February" comes back that day, a named colleague is offered as
  a lead, and a question goes to the desk with free times. An unclear reply pauses the sequence until a
  person reads it.
- **Send check.** Runs again at the moment of sending: do-not-contact list, opt-in on record, existing
  customer, approved text unchanged, a colleague waiting for an answer, caps and working hours.
- **Team.** Hours, absences, shares and routing rules per rep. Every change replays the last four weeks of
  arrivals, so you see what it does to answer times before you publish. Plans are versioned.
- **CRM.** A three-way merge per field. Changes on one side flow across, changes on both sides wait for a
  person, and each can be undone.
- **Scoring.** Points per industry, size, seniority and intent next to the meetings they led to, proposed
  changes with their evidence, and a what-if on open leads.

![Next answers: two moves put ten of eleven answers on time](docs/screenshots/next-answers.png)

![The desk: a lead with its draft, score and send check](docs/screenshots/desk.png)

![A reply, with the words that decided how it was read](docs/screenshots/reply.png)

![A team plan replayed on past arrivals](docs/screenshots/team.png)

![Fields changed on both sides](docs/screenshots/crm.png)

## Run it

```bash
python -m leadengine demo                 # standard library only: runs the demo week, builds site/index.html

pip install -r requirements-service.txt
python -m leadengine serve                # the same week on the real service, http://127.0.0.1:8000
python -m pytest -q                       # needs pytest, httpx; node for the browser rules
```

With a database, a worker and API keys:

```bash
docker compose up
docker compose exec relay python -m leadengine key raf      # the first key is made on the server
```

Open the page and sign in with the key, or send it as `X-API-Key`. The routes are listed in
[`api.py`](leadengine/api.py); a web form posts to `POST /api/leads` with an `Idempotency-Key`.

## Worth a look

- **Nothing is sent twice.** Each send is claimed in an outbox before the mailbox is called. If the process
  dies in between, the send is parked for a person, not repeated. Imports, CRM writes, incoming events and
  webhooks are keyed the same way.
- **One transaction per action.** The API and the worker share a database; jobs are leased, and a second
  worker can't take a running one.
- **Drafts are checked by code.** Every number must appear in what the lead told us, and discounts or
  guarantees are refused. An approval covers one exact text.
- **The browser runs the same rules.** The draft check, the team replay and the next-answers plan are ported to JavaScript, and a
  test compares both versions on the same cases.
- **Webhooks can't reach inside.** The target must resolve to public addresses, the connection goes to the
  address that was checked, and redirects are not followed. Events both ways are signed with a timestamp.
- **The page allows only its own code.** Its content security policy lists the hashes of its script and
  style, with no `unsafe-inline`.

## Design choices

- **Rules decide, the model writes.** Matching, scoring, routing and reply reading have to be explainable to
  a sales manager. A model writes only draft text, which passes the checks and a person.
- **Unsure means stop.** A reply that no rule recognises pauses the sequence. Emailing someone who said no
  costs more than a short wait.
- **The clock follows the lead.** Targets count business hours in the lead's country, not the office's.
- **Conflicts are shown, not guessed.** "Latest wins" loses work silently. A field can be set to follow one
  side when the team wants that.
- **The first screen names one person.** The longest wait sits next to the numbers, one click from its draft.

## Layout

```
leadengine/normalize.py, dedupe.py, qualify.py   one record per person, enrichment, score, owner
leadengine/drafts.py, sequences.py, gate.py      drafts and checks, follow-ups, the send check
leadengine/replies.py, desk.py                   reading replies, what each one does
leadengine/team.py, teamops.py, speed.py         assignment, replay, plans, targets
leadengine/sync.py, reconcile.py, crm.py         three-way merge, CRM clean-up, HubSpot client
leadengine/tuning.py                             scoring against outcomes
leadengine/service.py, api.py, platform/         the service: jobs, roles, audit, keys, webhooks
leadengine/web/, site.py                         the page, static or on the service
icp.json, team.json                              scoring weights, reps and routing
data/                                            synthetic leads, replies, drafts and CRM edits
```

## Limits

- **Connections are simulated in the service**: HubSpot, Gmail, Slack, the calendar and the company data.
  Webhook delivery is the one real path, and only with `PRODUCT_LIVE=1`. The command line has a HubSpot and
  a Claude client (`python -m leadengine run leads.csv --hubspot --claude`); neither has been run against a
  real account here, and CI does not run them.
- The drafts in the demo are sample text, not model output.
- Reply rules are English only. `data/replies.json` is a regression set, not a measure of accuracy.
- The team replay uses a synthetic month until the desk has 50 leads of its own, and a simple model of how
  long an answer takes. Compare plans with it; don't read it as a forecast.
- "Next answers" assumes every answer takes the same time (a setting, 3 minutes) and that reps work in order of
  due time without breaks. It moves nothing by itself.
- The scoring page compares against a synthetic outcome history on every install.
- The opt-in rule per country is a setting, not legal advice.
- SQLite and one worker suit one team. More would need Postgres.
- Sign-in is by API key. There is no single sign-on.

## License

MIT, see [LICENSE](LICENSE). The page embeds Plus Jakarta Sans (SIL Open Font License) and Lucide icons (ISC);
their licences are in [`leadengine/web/`](leadengine/web/).
