# Round 2 audit: lead-engine (Relay)

Audited 2026-12-11 against the serious-system bar: pulled main, ran the tests and the offline demo,
read the code, the README and the live demo.

## What already holds

- Dedupe, enrichment with sources, scoring with a reason per point, routing with capacity, idempotent
  CRM upserts that never overwrite an owner, drafts checked by code, approval before any send.
- Sequences on business days with a daily cap, stop rules from signed mailbox events.
- Jobs with idempotency keys, backoff and an error queue; a hash-chained audit log; roles enforced in
  the service; CRM reconciliation with one-click fixes.

## Gaps, biggest first

1. **Only batches come in.** A lead from a web form has to be wrapped in a CSV. There is no single-lead
   intake, so speed-to-lead (the thing clients buy this for) can't be measured or enforced.
2. **Nobody watches the clock.** A hot lead can sit unapproved for a day and nothing happens. No
   response-time target, no escalation, no suggestion of who else could take it.
3. **The API can't read leads.** No lead list, no search, filters or paging, no lead detail; the live
   demo's inbox is built from the batch report, not from the service.
4. **A blocked draft can't be fixed.** Approval says "edit it first", but there is no edit endpoint
   that re-runs the checks.
5. **Auth is an X-User header** for people and the web form alike. No API keys, no rate limits.
6. **Mailbox webhooks have no timestamp or event id**: a captured event can be replayed, and a retry
   is processed twice.
7. **No outgoing webhooks or Slack alerts** for hot leads, stopped sequences or missed targets.
8. **The ICP is a static file.** Nothing tells RevOps which weights are wrong, although the outcome
   data (meetings booked) is exactly what would show it.
9. **No exports** (leads, sequences, audit) and **no worker command**: jobs only run inside requests.
10. **One schema list with no versions**; settings take any value.
11. **The demo reads like a report** (top tabs over tables). An SDR's day starts with "who do I answer
    first", and that isn't the first screen.

Tenants are left out on purpose: one sales team per deployment is how this is sold.

## Tonight's plan

1. Versioned migrations, API keys, rate limits, mailbox webhooks signed over timestamp and body with
   a five-minute window and handled once per event id, settings with ranges.
2. Single-lead intake (`POST /api/leads`) through the same pipeline, deduped against leads already in
   the database; lead list with search, filters and paging; lead detail; edit a draft step with the
   checks re-run; CSV exports.
3. Speed-to-lead watch: every qualified lead gets a response target by score (hot leads 15 minutes,
   others 4 business hours); a breach escalates once to the sales manager on Slack and as a webhook,
   with a suggested rep who has capacity in the territory; the manager can reassign (audited).
4. Outgoing webhooks: `lead.created`, `lead.hot`, `sequence.stopped`, `sla.breached`, `icp.changed`,
   signed and retried as jobs.
5. ICP tuning: last quarter's outcomes per scoring factor against the weights in the ICP; code
   proposes weight changes only where the evidence is strong enough, shows what the change would do
   to today's leads (who becomes hot or drops out, whose owner changes), and RevOps approves a new
   ICP version. Evals with planted signals.
6. Worker command and Compose service; the demo opens on the SDR's response desk with a first-run tour,
   plus ICP tuning and webhooks and API views.
