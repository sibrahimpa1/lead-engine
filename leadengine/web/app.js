"use strict";
/* The page. In the published demo every action changes a copy of the data in this tab; served by the API
   (python -m leadengine serve) the same actions are requests and the state is read again after each one. */
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const BOOT = JSON.parse($("#data").textContent), LIVE = !!BOOT.live;
let S = LIVE ? null : BOOT, t0 = Date.now(), me = "nora", key = "", busy = false;
const ui = { text: {}, sel: null, all: true, leads: { q: "", status: "", owner: "" }, plan: null, picks: new Set(), rows: new Set(), show: {} };

// ---------- time (UTC unless it says otherwise) ----------
const ms = s => Date.parse(/Z$|[+-]\d\d:\d\d$/.test(s) ? s : s + "Z"), MIN = 60000;
const now = () => ms(S.now) + (Date.now() - t0), stamp = (t = now()) => new Date(t).toISOString().slice(0, 16);
const WD = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"], MO = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const day = s => { const d = new Date(ms(s.slice(0, 10) + "T00:00")); return `${WD[d.getUTCDay()]} ${d.getUTCDate()} ${MO[d.getUTCMonth()]}`; };
const when = s => s ? `${day(s)}, ${s.slice(11, 16)}` : "";
const short = s => s.slice(0, 10) === stamp().slice(0, 10) ? s.slice(11, 16) : `${day(s).slice(0, 3)} ${s.slice(11, 16)}`;
const unix = n => stamp(n * 1000);
const dur = m => m == null ? "" : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
const addDays = (iso, n) => { let d = ms(iso + "T00:00") / 864e5; const off = () => (d + 3) % 7 > 4 || S.rules.holidays.includes(Rules.iso(d)); while (off()) d++; while (n > 0) { d++; if (!off()) n--; } return Rules.iso(d); };
const hour = h => `${String(Math.floor(h)).padStart(2, "0")}:${String(Math.round(h % 1 * 60)).padStart(2, "0")}`;

// ---------- looking things up ----------
const lead = id => S.leads.find(l => l.id === id), seqOf = id => S.sequences.find(q => q.lead === id), rep = id => S.replies.find(r => r.id === id);
const user = k => S.users[k]?.name || k || "Nobody", first = k => user(k).split(" ")[0];
const full = l => `${l.lead.first_name} ${l.lead.last_name}`.trim() || l.lead.email;
const role = () => S.users[me]?.role, can = a => S.roles.actions[a]?.[S.roles.roles.indexOf(role())] || false;
const mine = owner => owner === me || can("sequence.approve_any");
const OPEN = ["pending_approval", "needs_edit"], LIVESEQ = ["active", "awaiting approval", "paused"];
const STATUS = { pending_approval: "To approve", needs_edit: "Needs an edit", approved: "In sequence", nurture: "Nurture", disqualified: "Disqualified", queued: "No owner yet" };
const KIND = { answer: "Question or yes", later: "Later", away: "Away", wrong_person: "Wrong person", declined: "No", opt_out: "Opt out" };
const dom = mail => mail.split("@")[1], FACT = { name: "Company", industry: "Industry", employees: "Employees", country: "Country", tech: "Tools" };
const leadStatus = l => { const q = seqOf(l.id); return l._status !== "approved" ? STATUS[l._status] : q?.state === "active" ? "In sequence" : q ? q.state[0].toUpperCase() + q.state.slice(1).replace("stopped: ", "") : "Approved"; };

function items() {
  const out = [];
  for (const l of S.leads) if (OPEN.includes(l._status) && seqOf(l.id)) out.push({ id: l.id, type: "lead", lead: l, owner: l.route.owner, due: l.sla?.due, tag: l._status === "needs_edit" ? "Needs an edit" : l.score.hot ? "New, hot" : "New" });
  for (const r of S.replies) if (r._status === "open") out.push({ id: r.id, type: "reply", r, lead: lead(r.lead), owner: r.owner, due: r.sla?.due, tag: r.sure ? { wrong_person: "Referral", later: "Asked for now" }[r.kind] || "Reply" : "Reply, unclear" });
  for (const x of out) x.left = x.due ? Math.ceil((ms(x.due) - now()) / MIN) : 1e6;
  return out.filter(x => ui.all && can("sequence.approve_any") || !["SDR"].includes(role()) || x.owner === me).sort((a, b) => a.left - b.left);
}
const LANES = [["Late", x => x.left < 0], ["15 minutes", x => x.left <= 15], ["This hour", x => x.left <= 60], ["Today", x => x.due.slice(0, 10) === stamp().slice(0, 10)], ["Next days", () => true]];
const left = x => x.left < 0 ? (x.left > -120 ? `${-x.left} min late` : `since ${short(x.due)}`) : x.left <= 60 ? `${x.left} min` : short(x.due);

// ---------- actions ----------
const log = (action, target, detail = {}) => S.audit.unshift({ seq: (S.audit[0]?.seq || 0) + 1, at: now() / 1000, actor: me, role: role(), action, target, detail });
const set = (row, status, more = {}) => Object.assign(row, more, { _status: status, version: row.version + 1 });
const halt = (q, why) => { for (const s of q.steps) if (["scheduled", "queued"].includes(s.state)) s.state = "cancelled"; set(q, "stopped", { state: "stopped: " + why }); };
const liveSeq = id => { const q = seqOf(id); return q && LIVESEQ.includes(q._status) ? q : null; };

function reopen(q, from) {                         // active again, the gaps between the waiting emails kept
  for (const s of q.steps) if (["cancelled", "queued"].includes(s.state)) s.state = "scheduled";
  const wait = q.steps.filter(s => s.state === "scheduled"), gap = [0, 3, 7];
  if (wait.length && (from || ms(wait[0].send_at) <= now())) {
    const start = addDays(from || Rules.iso(now() / 864e5 + 1), 0);
    for (const s of wait) at(s, addDays(start, gap[s.n - 1] - gap[wait[0].n - 1]), lead(q.lead).lead.country);
  }
  set(q, "active", { state: "active" });
}
function at(s, iso, country) {
  const tz = S.rules.tz[country] || "UTC", w = ms(iso + "T09:30") / MIN, t = w - Rules.offset(tz, w);
  s.send_at = stamp(t * MIN) + "Z"; s.local = `${iso} 09:30`;
}
function later(id) {                               // the days of the follow-ups when the first email is approved now
  const s = seqOf(id).steps, g = S.desk[id]?.gate, from = g?.verdict === "hold" ? g.until : lead(id).batch === "forms" || ms(s[0].send_at) <= now() ? stamp() : s[0].local;
  return s.slice(1).map(x => addDays(from.slice(0, 10), { 2: 3, 3: 7 }[x.n]));
}
function settle(r, kind, until) {
  const q = liveSeq(r.lead); let status = "done";
  Object.assign(r, { kind, sure: true, until: until || null, wake_on: null, sla: null });
  if (kind === "answer") { if (q) halt(q, "replied"); r.effect = "Sequence stopped"; status = "open"; r.sla = { minutes: 30, due: stamp(now() + 30 * MIN) }; }
  else if (kind === "opt_out") { local.suppress(r.email, "asked not to be contacted", r.id); r.effect = "Added to do not contact"; }
  else if (kind === "away") { r.effect = "Nothing was scheduled"; if (q) { reopen(q, addDays(until, 1)); const n = q.steps.find(s => s.state === "scheduled"); if (n) r.effect = "Next email moved to " + n.local.slice(0, 10); } }
  else if (kind === "later") { if (q) halt(q, "asked for later"); r.wake_on = until; r.effect = "Back on the desk on " + until; status = "waiting"; }
  else if (kind === "wrong_person") { if (q) halt(q, "wrong person"); r.effect = "Sequence stopped"; status = r.referral ? "open" : "done"; if (r.referral) r.sla = { minutes: 30, due: stamp(now() + 30 * MIN) }; }
  else { if (q) halt(q, "declined"); r.effect = "Sequence stopped"; }
  set(r, status); recheck();
}
function quiet(r) { const q = liveSeq(r.lead); if (q && !r.sure) { halt(q, "replied"); r.effect = "Sequence stopped"; } }
function recheck() {                               // what the send check says changes with replies and consent
  for (const [id, c] of Object.entries(S.desk)) {
    const l = lead(id); if (!c.gate || !l) continue;
    const other = S.replies.find(r => r._status === "open" && r.email !== l.lead.email && dom(r.email) === dom(l.lead.email));
    for (const k of c.gate.checks) {
      if (k.rule === "colleague") { k.ok = !other; k.why = other ? `${other.name} at the same company replied and is not settled yet` : "Nobody else there is waiting for us"; }
      if (k.rule === "consent" && l.consent) { k.ok = true; k.why = "May be contacted: " + l.consent.how; }
      if (k.rule === "suppressed") { const s = S.suppressions.find(s => s._status === "active" && [l.lead.email, dom(l.lead.email)].includes(s.value)); k.ok = !s; k.why = s ? `${s.value}: ${s.reason}` : "Not on the do-not-contact list"; }
    }
    const bad = c.gate.checks.filter(k => !k.ok), b = bad.find(k => k.does === "block") || bad[0];
    Object.assign(c.gate, { verdict: b ? b.does : "send", rule: b?.rule || null, why: b?.why || "" });
  }
}
function give(l, to, why) {
  const old = l.route.owner, q = seqOf(l.id), names = [S.team.plan.reps[old]?.name, S.team.plan.reps[to].name];
  l.route = { owner: to, owner_name: names[1], reason: why + (names[0] ? ` from ${names[0]}` : ""), considered: [] };
  if (q) { q.owner = to; for (const s of q.steps) if (s.state !== "sent" && names[0]) s.body = s.body.replaceAll(names[0], names[1]); }
  delete ui.text[l.id]; for (const r of S.replies) if (r.lead === l.id && r._status === "open") { r.owner = to; delete ui.text[r.id]; }
  l.version++;
}
const openLoad = () => { const n = {}; for (const l of S.leads) if (OPEN.includes(l._status) && l.route.owner) n[l.route.owner] = (n[l.route.owner] || 0) + 1; return n; };
const terr = c => Object.entries(S.icp.routing.territories).find(([, v]) => v.includes(c))?.[0] || null;
function apply(l, f, v) {
  const FIELD = { jobtitle: "title", company: "company", phone: "phone", country: "country" };
  if (FIELD[f]) l.lead[FIELD[f]] = v; else if (f === "owner" && l.route.owner !== v) give(l, v, "owner agreed in the CRM sync");
}

const local = {
  approve(id, text) {
    const l = lead(id), q = seqOf(id), g = S.desk[id]?.gate;
    if (g?.verdict === "block") throw Error(g.why);
    if (text) Object.assign(q.steps[0], text, { problems: [] });
    const held = g?.verdict === "hold", soon = l.batch === "forms" || ms(q.steps[0].send_at) <= now(), days = later(id);
    if (held) q.steps[0].held = { rule: g.rule, why: g.why };
    if (held || soon) { const t = held ? g.until : stamp(now() + MIN) + "Z", tz = S.rules.tz[l.lead.country] || "UTC"; q.steps[0].send_at = t; q.steps[0].local = stamp(ms(t) + Rules.offset(tz, ms(t) / MIN) * MIN).replace("T", " "); }
    q.steps.slice(1).forEach((s, i) => at(s, days[i], l.lead.country));
    set(q, "active", { state: "active", approved_by: me }); set(l, "approved", { responded_at: stamp() }); log("sequence.approved", "seq:" + id);
  },
  stop(id) { halt(seqOf(id), "stopped by hand"); if (OPEN.includes(lead(id)._status)) set(lead(id), "approved"); log("sequence.stopped", "seq:" + id, { why: "stopped by hand" }); },
  reassign(id, to) { const l = lead(id), old = l.route.owner; give(l, to, `reassigned by ${user(me)}`); log("lead.reassigned", "lead:" + id, { from: old, to }); },
  consent(id, how) { lead(id).consent = { how, at: stamp(), by: me }; recheck(); const q = seqOf(id); if (q?.state === "paused: no opt-in on record") reopen(q); log("consent.recorded", "lead:" + id, { how }); },
  suppress(value, reason, source) {
    value = value.trim().toLowerCase().replace(/^@/, "");
    if (!/^([^@\s]+@)?[^@\s]+\.[^@\s]+$/.test(value)) throw Error("Give an email address or a company domain.");
    const id = (value.includes("@") ? "email:" : "domain:") + value, old = S.suppressions.find(s => s.id === id), row = { id, value, reason, by: source ? "system" : me, source: source || "", at: stamp(), _status: "active", version: 1 };
    old ? Object.assign(old, row) : S.suppressions.unshift(row);
    for (const q of S.sequences) if (LIVESEQ.includes(q._status) && [q.email, dom(q.email)].includes(value)) { halt(q, source ? "unsubscribed" : "do not contact"); const l = lead(q.lead); if (OPEN.includes(l._status)) set(l, "approved"); }
    recheck(); log("suppression.added", id, { reason });
  },
  lift(id, note) { set(S.suppressions.find(s => s.id === id), "lifted", { lifted_by: me, note }); recheck(); log("suppression.lifted", id, { note }); },
  answer(id, subject, body) { quiet(rep(id)); set(rep(id), "answered", { answer: { subject, body, by: me, at: stamp() } }); recheck(); log("reply.answered", "reply:" + id); },
  dismiss(id) { quiet(rep(id)); set(rep(id), "dismissed"); recheck(); log("reply.dismissed", "reply:" + id); },
  readAs(id, kind, until) {
    const r = rep(id), q = seqOf(r.lead), s = S.suppressions.find(s => s.source === id && s._status === "active");
    if (r.kind === "opt_out" && r.sure && !can("suppress.lift")) throw Error("Only a sales manager or RevOps can overrule an opt-out.");
    if (s) set(s, "lifted", { lifted_by: me, note: "read again" });
    if (r.before && LIVESEQ.includes(r.before.status)) { q.steps = r.before.steps.map(b => { const n = q.steps.find(x => x.n === b.n); return ["sent", "failed"].includes(n.state) ? n : structuredClone(b); }); set(q, r.before.status, { state: r.before.state }); }
    const from = r.kind; settle(r, kind, until); log("reply.corrected", "reply:" + id, { from, to: kind });
  },
  refer(id, f) {
    const r = rep(id), old = lead(r.lead), n = "W-" + (201 + S.leads.filter(l => l.id.startsWith("W-")).length), o = old.route.owner, rp = S.team.plan.reps[o];
    const known = S.leads.find(l => l.lead.email === f.email.toLowerCase());
    if (known) { set(r, "done", { effect: `${full(known)} is a lead already` }); return; }
    const L = { ...f, email: f.email.toLowerCase(), company: old.lead.company, country: old.lead.country, page: "", phone: "", message: `Referred by ${r.name}`, sources: ["referral"], id: n };
    const steps = [0, 3, 7].map((d, i) => { const s = { n: i + 1, subject: i ? `Re: A note after ${r.name}'s` : `${r.name} pointed me to you`, state: "scheduled", problems: [],
      body: i === 0 ? `Hi ${f.first_name},\n\n${r.name} told me you look after this at ${L.company}. Would a short call next week help?\n\nBest,\n${rp.name}` : `Hi ${f.first_name},\n\n${i === 1 ? "Is this still worth a short call at" : "I'll leave it here for"} ${L.company}${i === 1 ? "?" : "."}\n\nBest,\n${rp.name}` }; at(s, addDays(stamp().slice(0, 10), d), L.country); return s; });
    S.leads.push({ id: n, batch: "forms", received_at: stamp(), sla: { minutes: 240, due: stamp(now() + 240 * MIN) }, lead: L, score: { ...old.score, parts: old.score.parts.filter(p => /industry|size|country|uses/.test(p.label)) }, route: { owner: o, owner_name: rp.name, reason: "same company as an earlier lead: same owner", considered: [] }, enrichment: old.enrichment, merged: [], merge_reasons: [], _status: "pending_approval", version: 1 });
    const l = lead(n); l.score.score = l.score.parts.reduce((a, p) => a + p.points, 0); l.score.hot = l.score.score >= S.icp.hot_threshold;
    S.sequences.push({ lead: n, email: L.email, name: full(l), company: L.company, owner: o, score: l.score.score, state: "awaiting approval", steps, _status: "awaiting approval", version: 1 });
    S.desk[n] = { gate: { verdict: "send", rule: null, why: "", checks: [{ rule: "suppressed", ok: true, why: "Not on the do-not-contact list", does: "block" }, { rule: "consent", ok: true, why: "May be contacted: referred by a colleague", does: "block" }, { rule: "colleague", ok: true, why: "Nobody else there is waiting for us", does: "hold" }] } };
    set(r, "done", { effect: `${full(l)} added as ${n}` }); recheck(); log("reply.referred", "reply:" + id, { lead: n });
  },
  publish(plan) { const v = S.team.version + 1; if (!S.team.versions.length) S.team.versions.push({ id: "1", plan: S.team.plan, by: "", at: "" }); S.team.plan = plan; S.team.version = v; S.team.versions.push({ id: String(v), plan, by: me, at: stamp() }); log("team.published", "team:v" + v); },
  cover(k) {
    const load = openLoad(), given = { ...S.team.given }, t = Math.floor(now() / MIN), waiting = new Set(S.replies.filter(r => r._status === "open" && r.owner === k).map(r => r.lead)); let n = 0;
    for (const l of S.leads.filter(l => l.route.owner === k && (OPEN.includes(l._status) || waiting.has(l.id)))) {
      const a = Rules.assign({ terr: terr(l.lead.country), hot: l.score.hot, due: t + 240, account: null, not_rep: k }, S.team.plan, load, given, t);
      if (!a.owner) continue;
      give(l, a.owner, `covering for ${S.team.plan.reps[k].name}`); load[a.owner] = (load[a.owner] || 0) + 1; given[a.owner] = (given[a.owner] || 0) + 1; n++;
    }
    log("team.covered", "rep:" + k, { moved: n }); return n;
  },
  resolve(ids, take, value) {
    for (const id of ids) {
      const c = S.conflicts.find(c => c.id === id), v = take === "value" ? value : c[take];
      if (c.field === "owner" && !S.team.plan.reps[v]) throw Error(v + " is not on the team.");
      apply(lead(c.lead), c.field, v); set(c, "settled", { settled_by: me, value: v });
      S.sync_log.push({ id: "S-" + String(S.sync_log.length + 1).padStart(4, "0"), at: stamp(), by: me, how: "settled", lead: c.lead, name: c.name, field: c.field, value: v, was: { relay: c.relay, hubspot: c.hubspot, base: c.base }, _status: "done", version: 1 });
    }
    log("crm.settled", "conflicts", { take, ids });
  },
  undoSync(id) { const e = S.sync_log.find(e => e.id === id); apply(lead(e.lead), e.field, e.was.relay); set(e, "undone"); const c = S.conflicts.find(c => c.id === `${e.lead}:${e.field}`); if (c?._status === "settled") set(c, "open"); log("crm.undone", "sync:" + id); },
  policy(f, p) { S.sync.policy[f] = p; log("crm.policy", f, { to: p }); },
  sync() { S.sync.at = stamp(); log("crm.synced", "crm"); },
  fix(id) { const i = S.issues.find(i => i.id === id); set(i, "fixed", { fixed_by: me }); log(i.safe ? "crm.fixed" : "issue.resolved", "issue:" + id); },
  icp(ids) {
    const v = S.settings.icp_version + 1, props = S.icp_analysis.proposals.filter(p => ids.includes(p.id));
    for (const c of S.whatif[[...ids].sort().join(",")] || []) { const l = lead(c.id); l.score.score = c.to; l.score.hot = c.to >= S.icp.hot_threshold; }
    for (const p of props) { const r = S.icp_analysis.factors.find(f => f.factor === p.factor)?.rows.find(r => r.value === p.value); if (r) r.points = p.to; }
    S.icp_analysis.proposals = S.icp_analysis.proposals.filter(p => !ids.includes(p.id)); S.settings.icp_version = v;
    log("icp.changed", "icp:v" + v, { changes: props.map(p => ({ id: p.id, from: p.from, to: p.to })) });
  },
  setting(k, v) {
    const lim = S.limits[k];
    if (lim) { v = Number(v); if (!Number.isInteger(v) || v < lim[0] || v > lim[1]) throw Error(`Between ${lim[0]} and ${lim[1]}.`); }
    if (k === "opt_in_countries") { if (!/^\s*([a-z]{2}(\s*,\s*[a-z]{2})*)?\s*$/i.test(v)) throw Error("Two-letter country codes, like DE, AT."); v = v.toUpperCase(); }
    S.settings[k] = v; log("settings.changed", k, { new: v });
  },
  revoke(id) { S.keys.find(k => k.id === id).revoked_at = now() / 1000; log("key.revoked", "key:" + id); },
  unhook(id) { S.subscriptions.find(k => k.id === id).disabled_at = now() / 1000; log("webhook.removed", "webhook:" + id); },
  job(id, what) { const j = S.jobs.find(j => j.id === id); j.status = what === "retry" ? "queued" : "dropped"; log("job." + what, "job:" + id); },
};

const P = encodeURIComponent, remote = {          // the same actions against the API: method, path, body, If-Match
  async approve(id, text) { if (text) { const r = await call("PUT", `/api/sequences/${P(id)}/steps/1`, text, seqOf(id).version); if (r.problems.length) throw Error(r.problems.join("; ")); return call("POST", `/api/sequences/${P(id)}/approve`, null, r.version); } return call("POST", `/api/sequences/${P(id)}/approve`, null, seqOf(id).version); },
  stop: id => call("POST", `/api/sequences/${P(id)}/stop`, {}), reassign: (id, to) => call("POST", `/api/leads/${P(id)}/reassign`, { rep: to }, lead(id).version),
  consent: (id, how) => call("POST", `/api/leads/${P(id)}/consent`, { how }), suppress: (value, reason) => call("POST", "/api/suppressions", { value, reason }), lift: (id, note) => call("POST", `/api/suppressions/${P(id)}/lift`, { note }),
  answer: (id, subject, body) => call("POST", `/api/replies/${P(id)}/answer`, { subject, body }, rep(id).version), dismiss: id => call("POST", `/api/replies/${P(id)}/dismiss`, {}),
  readAs: (id, kind, until) => call("POST", `/api/replies/${P(id)}/read-as`, { kind, until }, rep(id).version), refer: (id, f) => call("POST", `/api/replies/${P(id)}/refer`, f),
  publish: plan => call("PUT", "/api/team", { plan }, S.team.version), cover: async k => (await call("POST", `/api/team/${P(k)}/cover`)).moved.length,
  resolve: (ids, take, value) => call("POST", "/api/conflicts/resolve", { ids, take, value }), undoSync: id => call("POST", `/api/sync/log/${P(id)}/undo`), policy: (f, p) => call("PUT", `/api/sync/policy/${P(f)}`, { policy: p }),
  async sync() { await call("POST", "/api/sync"); await call("POST", "/api/reconcile"); }, fix: id => call("POST", `/api/issues/${P(id)}/${S.issues.find(i => i.id === id).safe ? "fix" : "resolve"}`, {}),
  icp: ids => call("POST", "/api/icp/apply", { proposals: ids }, S.settings.icp_version), setting: (k, value) => call("PUT", `/api/settings/${P(k)}`, { value }),
  revoke: id => call("DELETE", `/api/keys/${id}`), unhook: id => call("DELETE", `/api/webhooks/${id}`), job: (id, what) => call("POST", `/api/errors/${id}/${what}`),
};
const undoRemote = {
  approve: id => call("POST", `/api/sequences/${P(id)}/unapprove`), answer: id => call("POST", `/api/replies/${P(id)}/undo`), dismiss: id => call("POST", `/api/replies/${P(id)}/undo`),
  reassign: (id, to, was) => call("POST", `/api/leads/${P(id)}/reassign`, { rep: was }), publish: () => call("POST", `/api/team/restore/${S.team.version - 1}`, null, S.team.version),
  lift: async id => { const s = S.suppressions.find(s => s.id === id); return call("POST", "/api/suppressions", { value: s.value, reason: s.reason }); },
};
async function call(method, path, body, version) {
  const h = { "Content-Type": "application/json" };
  if (key) h["X-API-Key"] = key; else if (BOOT.demo_auth) h["X-User"] = me;
  if (version != null) h["If-Match"] = String(version);
  const r = await fetch(path, { method, headers: h, body: body == null ? undefined : JSON.stringify(body) });
  if (r.status === 204) return null;
  const type = r.headers.get("content-type") || "", out = type.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw Object.assign(Error(typeof out.detail === "string" ? out.detail : "The request was refused."), { status: r.status });
  return out;
}
async function load() { S = await call("GET", "/api/state"); me = S.me; t0 = Date.now(); Rules.setHolidays(S.rules.holidays); }

async function act(name, args, said) {
  if (busy) return false;
  const before = LIVE ? null : structuredClone(S), was = name === "reassign" ? lead(args[0]).route.owner : null, at0 = LIVE ? 0 : now();
  busy = true;
  try {
    const out = await (LIVE ? remote : local)[name](...args);
    if (LIVE) await load();
    const undo = LIVE ? undoRemote[name] && (async () => { await undoRemote[name](...args, was); await load(); }) : async () => { const t = now(); S = before; S.now = stamp(t); t0 = Date.now(); };
    toast(typeof said === "function" ? said(out) : said, undo);
    return true;
  } catch (e) {
    if (!LIVE) { S = before; S.now = stamp(at0); t0 = Date.now(); }
    if (e.status === 401) { S = null; key = ""; }
    else if (LIVE) await load().catch(() => {});
    toast(e.status === 409 ? "Someone changed this first. It is up to date now." : e.message.replace(/^[a-z]+(_[a-z]+)+ /, "it ").replace(/^./, c => c.toUpperCase()), null, true);
    return false;
  } finally { busy = false; draw(); }
}
let timer;
function toast(text, undo, bad) {
  const t = $("#toast"); clearTimeout(timer);
  t.innerHTML = `<div class="${bad ? "bad" : ""}"><span>${esc(text)}</span>${undo ? "<button>Undo</button>" : ""}</div>`;
  if (undo) $("button", t).onclick = async () => { t.innerHTML = ""; try { await undo(); toast("Undone"); } catch (e) { toast(e.message, null, true); } draw(); };
  timer = setTimeout(() => { t.innerHTML = ""; }, bad ? 9000 : 12000);
}

// ---------- pieces ----------
const btn = (label, fn, a = "", cls = "", off = "") => `<button type="button" class="${cls}" data-do="${fn}" data-a="${esc(a)}"${off ? ` disabled title="${esc(off)}"` : ""}>${esc(label)}</button>`;
const bar = (share, mark) => `<span class="track"><i data-w="${Math.max(0, Math.min(1, share))}"></i>${mark == null ? "" : `<u data-x="${mark}"></u>`}</span>`;
const opts = (list, v) => list.map(([k, t]) => `<option value="${esc(k)}"${String(k) === String(v) ? " selected" : ""}>${esc(t)}</option>`).join("");
const reps = () => Object.keys(S.team.plan.reps).map(k => [k, user(k)]);
const link = id => `<a href="#lead/${esc(id)}">${esc(full(lead(id)))}</a>`;
function marked(r) {
  const c = Array.from(r.text); let i = 0, out = "";
  for (const [a, b] of r.evidence) { out += esc(c.slice(i, a).join("")) + `<mark>${esc(c.slice(a, b).join(""))}</mark>`; i = b; }
  return out + esc(c.slice(i).join(""));
}
const NAMES = { "lead.received": "Arrived", "lead.merged": "Wrote again, merged", "lead.placed": "Got an owner", "lead.reassigned": "Reassigned", "sequence.approved": "Approved", "sequence.unapproved": "Approval undone", "sequence.edited": "Draft edited", "sequence.stopped": "Sequence stopped",
  "sla.breached": "Went past its target", "consent.recorded": "Opt-in recorded", "reply.answered": "Answered", "reply.corrected": "Reply read again", "reply.dismissed": "No answer needed", "reply.referred": "Referral added", "reply.taken_back": "Answer taken back", "send.held": "Email held", "send.blocked": "Email blocked" };
function past(id) {
  const rs = S.replies.filter(r => r.lead === id), t = ["lead:" + id, "seq:" + id, ...rs.map(r => "reply:" + r.id)], q = seqOf(id);
  const rows = S.audit.filter(a => t.includes(a.target) && NAMES[a.action]).map(a => [unix(a.at), NAMES[a.action], a.detail.why || a.detail.how || (a.detail.to && S.users[a.detail.to] ? "to " + first(a.detail.to) : "") || (a.detail.late_minutes ? dur(a.detail.late_minutes) + " late" : ""), a.actor]);
  for (const r of rs) rows.push([r.received_at, "Replied", r.sure ? KIND[r.kind].toLowerCase() : "unclear", ""]);
  for (const s of q?.steps || []) if (s.state === "sent") rows.push([s.send_at, `Email ${s.n} sent`, "", ""]);
  if (!rows.some(r => r[1] === "Arrived")) rows.push([lead(id).received_at, "Arrived", "", ""]);
  return `<ul class="hist">${rows.sort((a, b) => a[0] < b[0] ? 1 : -1).map(r => `<li><time>${esc(short(r[0]))}</time><span>${esc(r[1])}${r[2] ? `, ${esc(r[2])}` : ""}${S.users[r[3]] && !["forms"].includes(r[3]) ? ` <span class="muted">${esc(first(r[3]))}</span>` : ""}</span></li>`).join("")}</ul>`;
}
const score = l => `<div><h3>Score ${l.score.score}${l.score.hot ? ", hot" : ""}</h3><ul class="pts">${l.score.parts.map(p => `<li><span>${esc(p.label[0].toUpperCase() + p.label.slice(1))}</span>${bar(p.points / 20)}<span class="num">${p.points}</span></li>`).join("")}${(l.score.disqualified || []).map(d => `<li class="late">${esc(d)}</li>`).join("")}</ul></div>`;
function owner(l) {
  const c = (l.route.considered || []).filter(x => !x.ok);
  return `<div class="tight"><h3>${l.route.owner ? esc(user(l.route.owner)) : "No owner"}</h3><p class="muted">${esc(l.route.reason[0].toUpperCase() + l.route.reason.slice(1))}</p>${c.length ? `<details class="more"><summary>Others</summary><dl class="facts">${c.map(x => `<dt>${esc(first(x.rep))}</dt><dd>${esc(x.why)}</dd>`).join("")}</dl></details>` : ""}
  ${l.escalated?.suggest && l.route.owner !== l.escalated.suggest.rep && OPEN.includes(l._status) && can("lead.reassign") ? `<p>${btn(`Give to ${first(l.escalated.suggest.rep)}`, "reassign", l.id + "|" + l.escalated.suggest.rep)}</p>` : ""}
  ${l.route.owner && can("lead.reassign") ? `<label class="field"><span class="sr">Reassign</span><select data-on="reassign" data-a="${l.id}">${opts([["", "Reassign to"], ...reps().filter(r => r[0] !== l.route.owner)], "")}</select></label>` : ""}</div>`;
}
function gate(l) {
  const g = S.desk[l.id]?.gate; if (!g) return "";
  const bad = g.checks.filter(c => !c.ok), good = g.checks.filter(c => c.ok && c.rule !== "approved"), need = g.checks.some(c => c.rule === "consent" && !c.ok);
  return `<div><h3>Send check</h3>${bad.length ? `<ul class="checks">${bad.map(c => `<li class="${c.does === "block" ? "no" : "hold"}">${esc(c.why)}</li>`).join("")}</ul>` : ""}<details class="more"><summary>${bad.length ? `${good.length} others pass` : "Clear to send"}</summary><ul class="checks">${good.map(c => `<li>${esc(c.why)}</li>`).join("")}</ul></details>
  ${g.verdict === "hold" ? `<p class="wait">Would leave ${esc(when(g.until))} UTC</p>` : ""}
  ${need ? `<form data-send="consent" data-a="${l.id}" class="stack"><label class="field"><span>How did they opt in?</span><input name="how" required minlength="3" maxlength="200"></label><button${mine(l.route.owner) ? "" : " disabled"}>Record opt-in</button></form>` : ""}</div>`;
}
function facts(l) {
  const e = l.enrichment || {}, val = v => Array.isArray(v) ? v.join(", ") : v;
  return `<div><h3>Facts</h3><dl class="facts"><dt>Email</dt><dd>${esc(l.lead.email)}</dd>${l.lead.phone ? `<dt>Phone</dt><dd>${esc(l.lead.phone)}</dd>` : ""}${Object.entries(e).filter(([, v]) => v && v.value !== "" && v.value != null && String(v.value)).map(([k, v]) => `<dt>${esc(FACT[k] || k)}</dt><dd title="${esc(v.source)}">${esc(val(v.value))}</dd>`).join("")}<dt>Source</dt><dd>${esc(l.lead.sources.join(", "))}${l.lead.page ? `, ${esc(l.lead.page)} page` : ""}</dd></dl>
  ${(l.merge_reasons || []).map(m => `<p class="sub">${esc(m)}</p>`).join("")}</div>`;
}

// ---------- desk ----------
function textOf(x) {
  if (ui.text[x.id]) return ui.text[x.id];
  if (x.type === "lead") { const s = seqOf(x.id).steps[0]; return { subject: s.subject, body: s.body }; }
  const r = x.r, slots = S.desk[x.id]?.slots?.[x.owner] || [], ask = r.kind !== "wrong_person";
  return { subject: r.subject, body: `Hi ${x.lead.lead.first_name},\n\n${ask ? "Thanks for coming back to me. Would one of these suit you for a short call?\n\n" + slots.map(s => "- " + s.text).join("\n") : "Thanks for telling me who to talk to."}\n\nBest,\n${S.team.plan.reps[x.owner]?.name || user(x.owner)}` };
}
const problems = (x, t) => Rules.check(t, x.type === "lead" ? x.lead.lead : { ...x.lead.lead, message: x.lead.lead.message + " " + x.r.text },
  { banned: S.rules.banned, maxWords: S.rules.max_words, reply: x.type === "reply", allow: x.type === "reply" ? (S.desk[x.id]?.slots?.[x.owner] || []).map(s => s.text).join(" ") : "" });
function verdict(x) {
  const bad = problems(x, textOf(x)), g = x.type === "lead" ? S.desk[x.id]?.gate : null, my = mine(x.owner), act = x.type === "lead" ? "sequence.approve" : "reply.handle";
  const off = !can(act) ? `${role()} can't send` : !my ? `Only ${first(x.owner)} or a sales manager can send this` : bad.length ? "Fix the draft first" : g?.verdict === "block" ? g.why : "";
  const label = x.type === "reply" ? "Send answer" : g?.verdict === "hold" ? "Approve, send later" : x.lead.batch === "forms" || ms(seqOf(x.id).steps[0].send_at) <= now() ? "Approve and send" : "Approve";
  return `<ul class="checks">${bad.length ? bad.map(b => `<li class="no">${esc(b[0].toUpperCase() + b.slice(1))}</li>`).join("") : "<li>Draft passes its checks</li>"}</ul>
  <div class="row apart"><div class="row"><button type="button" class="go" data-do="send" data-a="${x.id}"${off ? " disabled" : ""}>${label}</button>${off && !bad.length ? `<span class="muted">${esc(off)}</span>` : ""}</div>
  <div class="row">${x.type === "reply" ? btn("No answer needed", "dismiss", x.id, "link", my && can(act) ? "" : "Not yours") : btn("Stop sequence", "stop", x.id, "link", can("sequence.stop") && (my || can("sequence.stop_any")) ? "" : "Not yours")}</div></div>`;
}
function composer(x) {
  const t = textOf(x), slots = x.type === "reply" && x.r.kind !== "wrong_person" ? S.desk[x.id]?.slots?.[x.owner] || [] : [], ro = mine(x.owner) && can("sequence.edit") ? "" : " readonly", rest = x.type === "lead" ? seqOf(x.id).steps.slice(1) : [], days = rest.length ? later(x.id) : [];
  return `<div class="stack"><label class="field"><span>Subject</span><input id="subject" data-in="subject" value="${esc(t.subject)}" maxlength="200"${ro}></label>
  <label class="field"><span>Message</span><textarea id="body" data-in="body" rows="${Math.min(16, Math.max(9, t.body.split("\n").length + 3))}" maxlength="5000"${ro}>${esc(t.body)}</textarea></label>
  ${slots.length && !ro ? `<fieldset class="row times"><legend class="sr">Times to offer</legend>${slots.map((s, i) => `<label><input type="checkbox" data-on="slot" data-a="${i}"${t.body.includes(s.text) ? " checked" : ""}>${esc(s.text)}</label>`).join("")}</fieldset>` : ""}
  <div id="verdict" class="stack">${verdict(x)}</div>
  ${rest.length ? `<details class="more"><summary>Follow-ups ${days.map(day).join(" and ")}</summary>${rest.map(s => `<div class="mail"><b>${esc(s.subject)}</b>\n${esc(s.body)}</div>`).join("")}</details>` : ""}</div>`;
}
function readAs(r) {
  const off = !mine(r.owner) || !can("reply.handle") || r.answer, k = ui.show.kind?.id === r.id ? ui.show.kind.kind : null;
  return `<div class="stack"><div class="kinds" role="group" aria-label="What the reply means">${Object.entries(KIND).map(([v, t]) => `<button type="button" data-do="kind" data-a="${r.id}|${v}" aria-pressed="${k ? k === v : r.sure && r.kind === v}"${off ? " disabled" : ""}>${t}</button>`).join("")}</div>
  ${k ? `<form class="row" data-send="kind" data-a="${r.id}|${k}"><label class="row"><span>${k === "away" ? "Back on" : "Write again on"}</span><input type="date" name="until" required min="${stamp(now() + 864e5).slice(0, 10)}" value="${esc(r.until || "")}"></label><button>Save</button>${btn("Cancel", "kind", "", "link")}</form>` : ""}</div>`;
}
function referral(r) {
  const n = (r.referral?.name || "").split(" ");
  return `<form data-send="refer" data-a="${r.id}" class="stack"><h2>Add the person they named</h2><div class="row"><label class="field"><span>First name</span><input name="first_name" required value="${esc(n[0])}"></label><label class="field"><span>Last name</span><input name="last_name" value="${esc(n.slice(1).join(" "))}"></label></div>
  <label class="field"><span>Email</span><input name="email" type="email" required value="${esc(r.referral?.email || "")}"></label><label class="field"><span>Job title</span><input name="title" maxlength="100"></label>
  <div class="row apart"><button class="go"${mine(r.owner) && can("reply.handle") ? "" : " disabled"}>Add as a lead</button>${btn("Leave it", "dismiss", r.id, "link")}</div></form>`;
}
function desk() {
  const list = items(), x = list.find(i => i.id === ui.sel) || list[0];
  if (!x) return `<div class="nobody"><h2>Nothing is waiting</h2><p class="muted">New leads and replies appear here by themselves.</p></div>`;
  ui.sel = x.id;
  const l = x.lead, r = x.r, last = r && [...seqOf(l.id)?.steps || []].reverse().find(s => s.state === "sent");
  return `<div class="work"><section aria-label="Lead"><div class="who"><h2>${esc(full(l))}</h2><p>${esc(l.lead.title)}</p><p><a href="#lead/${l.id}">${esc(l.lead.company)}</a>, ${esc(l.lead.country)}</p></div>
  <p class="${x.left < 0 ? "late" : "muted"}">${r ? "Replied" : "Arrived"} ${esc(short(r ? r.received_at : l.received_at))}, ${x.left < 0 ? "was due" : "due"} ${esc(short(x.due))}</p>
  ${r ? `<div class="said">${marked(r)}</div>` : l.lead.message ? `<div class="said">${esc(l.lead.message)}</div>` : `<p class="said">No message</p>`}
  ${r ? readAs(r) + `<p class="muted sub">${r.sure ? esc(r.effect) : "Sequence waits until you choose"}</p>` : ""}
  ${last ? `<details class="more"><summary>Our last email</summary><div class="mail"><b>${esc(last.subject)}</b>\n${esc(last.body)}</div></details>` : ""}<div class="sect past"><h3>History</h3>${past(l.id)}</div></section>
  <section aria-label="Answer">${r?.kind === "wrong_person" && r.sure ? referral(r) : composer(x)}</section>
  <section aria-label="Details" class="stack">${x.type === "lead" ? gate(l) : ""}${owner(l)}${score(l)}${x.type === "lead" ? "" : facts(l)}</section></div>`;
}
function runway() {
  const list = items(), lanes = LANES.map(() => []);
  for (const x of list) lanes[LANES.findIndex(l => l[1](x))].push(x);
  const on = list.find(x => x.id === ui.sel)?.id || list[0]?.id;
  return `<div class="run" role="navigation" aria-label="Waiting, by time left">${LANES.map(([t], i) => `<div class="lane${lanes[i].length > 3 ? " many" : lanes[i].length ? "" : " none"}"><h3><span>${t}</span><span>${lanes[i].length || ""}</span></h3><ul>${lanes[i].map(x => `<li><a class="chip" href="#desk/${x.id}"${x.id === on ? ' aria-current="true"' : ""}><b>${esc(full(x.lead))}</b><span class="${x.left < 0 ? "late" : ""}">${esc(left(x))}</span><span>${esc(x.tag)}</span><span>${can("sequence.approve_any") ? esc(first(x.owner)) : ""}</span></a></li>`).join("")}</ul></div>`).join("")}</div>`;
}

// ---------- leads ----------
function leads() {
  const f = ui.leads, q = f.q.toLowerCase(), rows = S.leads.filter(l => (!f.owner || l.route.owner === f.owner) && (!f.status || l._status === f.status) && (!q || [full(l), l.lead.company, l.lead.email, l.lead.title].join(" ").toLowerCase().includes(q))).sort((a, b) => b.received_at < a.received_at ? -1 : 1);
  return `<div class="tools"><input type="search" id="q" data-in="q" placeholder="Name, company or email" aria-label="Search leads" value="${esc(f.q)}"><select data-on="filter" data-a="status" aria-label="Status">${opts([["", "Any status"], ...Object.entries(STATUS)], f.status)}</select><select data-on="filter" data-a="owner" aria-label="Owner">${opts([["", "Any owner"], ...reps()], f.owner)}</select><span class="muted grow">${rows.length} of ${S.leads.length}</span>${btn("Export CSV", "export", "leads", "", can("export") ? "" : `${role()} can't export`)}</div>
  ${rows.length ? `<table class="fold"><thead><tr><th>Lead</th><th>Company</th><th class="num">Score</th><th>Status</th><th>Owner</th><th>Emails</th><th>Arrived</th></tr></thead><tbody>${rows.map(l => { const q = seqOf(l.id); return `<tr><td><a href="#lead/${l.id}">${esc(full(l))}</a><small>${esc(l.lead.title)}</small></td><td>${esc(l.lead.company)}<small>${esc(l.lead.country)}</small></td><td class="num" data-l="Score">${l.score.score}</td><td data-l="Status">${esc(leadStatus(l))}</td><td data-l="Owner">${l.route.owner ? esc(first(l.route.owner)) : "–"}</td><td data-l="Emails" class="nw wide">${q ? `${q.steps.filter(s => s.state === "sent").length} of ${q.steps.length}` : "–"}</td><td data-l="Arrived" class="nw wide">${esc(when(l.received_at))}</td></tr>`; }).join("")}</tbody></table>` : `<div class="nobody"><h2>No lead matches</h2>${btn("Clear filters", "clear")}</div>`}`;
}
const STEP = { sent: "Sent", scheduled: "Waits until", queued: "Leaving now", cancelled: "Cancelled", failed: "Not delivered" };
function leadPage(id) {
  const l = lead(id); if (!l) return `<div class="nobody"><h2>No such lead</h2><p><a href="#leads">All leads</a></p></div>`;
  const q = seqOf(id), rs = S.replies.filter(r => r.lead === id), it = items().find(x => x.id === id || x.r?.lead === id), sup = S.suppressions.find(s => s._status === "active" && [l.lead.email, dom(l.lead.email)].includes(s.value));
  const live = q && LIVESEQ.includes(q._status);
  return `<div class="tools"><a href="#leads">All leads</a><span class="grow"></span>${it ? `<a href="#desk/${it.id}">Open on the desk</a>` : ""}${live ? btn("Stop sequence", "stop", id, "", can("sequence.stop") && (mine(q.owner) || can("sequence.stop_any")) ? "" : "Not yours") : ""}${sup ? btn("Allow contact again", "lift", sup.id, "", can("suppress.lift") ? "" : `${role()} can't change this`) : btn("Do not contact", "dnc", l.lead.email, "", can("suppress.add") ? "" : `${role()} can't change this`)}</div>
  <div class="work"><section aria-label="Lead"><div class="who"><h2>${esc(full(l))}</h2><p>${esc(l.lead.title)}</p><p>${esc(l.lead.company)}, ${esc(l.lead.country)}</p></div><p><b>${esc(leadStatus(l))}</b></p>${sup ? `<p class="late">Do not contact: ${esc(sup.reason)}</p>` : ""}${l.lead.message ? `<div class="said">${esc(l.lead.message)}</div>` : ""}<div class="sect past"><h3>History</h3>${past(id)}</div></section>
  <section aria-label="Emails"><h2>Emails</h2>${q ? q.steps.map(s => `<div class="sect"><div class="row apart"><h3>${esc(s.subject)}</h3><span class="${s.state === "failed" ? "late" : "muted"}">${s.state === "sent" ? "Sent " + esc(when(s.send_at)) : s.state === "scheduled" ? (q._status === "active" ? "Leaves " : "Planned for ") + esc(when(s.local)) + " local" : STEP[s.state]}</span></div>${s.held ? `<p class="wait">Held: ${esc(s.held.why)}</p>` : ""}<div class="mail">${esc(s.body)}</div></div>`).join("") : `<p class="muted">${l._status === "queued" ? "Planned once someone has room for this lead." : "None: this lead is not contacted."}</p>`}
  ${rs.map(r => `<div class="sect"><div class="row apart"><h3>Reply</h3><span class="muted">${esc(when(r.received_at))}</span></div><div class="said">${marked(r)}</div>${readAs(r)}<p class="sub">${esc(r.effect)}</p>${r.answer ? `<div class="mail"><b>Answer from ${esc(first(r.answer.by))}</b>\n${esc(r.answer.body)}</div>` : ""}</div>`).join("")}</section>
  <section aria-label="Details" class="stack">${owner(l)}${score(l)}${facts(l)}</section></div>`;
}

// ---------- team ----------
const plan = () => ui.plan || S.team.plan, targets = () => [S.settings.sla_hot_minutes, S.settings.sla_minutes];
const memo = {}, sim = p => { const k = JSON.stringify([p, targets()]); return memo[k] || (memo[k] = Rules.simulate(p, S.team.arrivals, targets())); };
const tips = p => { const k = "o" + JSON.stringify([p, targets()]); return memo[k] || (memo[k] = Rules.options(p, S.team.arrivals, targets())); };
function strip(r, hist) {
  const d = Rules.dayOf(r.tz, Math.floor(now() / MIN)), any = { ...r, away: [], days: [0, 1, 2, 3, 4, 5, 6] };
  let n = d, s; while (!(s = Rules.shift(any, n))) n++;                 // today, or the next day that is not a holiday
  const base = (Math.floor(now() / 864e5) + n - d) * 1440, max = Math.max(...hist);
  const x = [(s[0] - base) / 60, (s[1] - base) / 60], bars = [[x[0], x[1]], [x[0] + 24, x[1] + 24], [x[0] - 24, x[1] - 24]].map(([a, b]) => [Math.max(0, a), Math.min(24, b)]).filter(([a, b]) => b > a), gone = Rules.isAway(r, d);
  return `<svg class="shift" viewBox="0 0 240 28" preserveAspectRatio="none" role="img" aria-label="Works ${bars.map(b => `${hour(b[0])} to ${hour(b[1])}`).join(" and ")} UTC">${hist.map((n, i) => `<rect x="${i * 10 + 1}" y="${20 - 20 * n / max}" width="8" height="${20 * n / max}" fill="#cfe0de"/>`).join("")}<rect x="0" y="21" width="240" height="7" fill="#eef4f3"/>${bars.map(([a, b]) => `<rect x="${a * 10}" y="21" width="${(b - a) * 10}" height="7" fill="${gone ? "#9db3b0" : "#0a6e68"}"/>`).join("")}<rect x="${(now() % 864e5) / 36e4}" y="0" width="1" height="28" fill="#08302e"/></svg>`;
}
function team() {
  const p = plan(), edit = can("team.edit"), base = sim(S.team.plan), mineR = ui.plan ? sim(p) : base, load = openLoad(), off = edit ? "" : " disabled", half = [...Array(49)].map((_, i) => [i / 2, hour(i / 2)]);
  const hist = t => { const h = Array(24).fill(0); for (const a of S.team.arrivals) if (t === "ALL" || a[1] === t) h[Math.floor(a[0] / 60) % 24]++; return h; };
  const d = (a, b, down) => a === b ? "" : `<b class="${(b > a) !== !!down ? "ok" : "late"}">${b > a ? "+" : "−"}${Math.abs(b - a)}</b>`;
  const line = (t, k, fmt = v => v, down) => `<span>${t}</span><span class="num">${fmt(mineR[k])}</span><span class="num">${ui.plan ? d(base[k], mineR[k], down) : ""}</span>`;
  const say = o => o.kind === "rule" ? `${o.to ? "Turn on" : "Turn off"}: ${RULE[o.rule].toLowerCase()}` : o.kind === "hours" ? `${first(o.rep)} from ${hour(o.to[0])} to ${hour(o.to[1])}` : `${first(o.rep)}: ${o.to} open leads`;
  return `<div class="two"><div><table class="fold team"><thead><tr><th>Rep</th><th class="hrs">Arrivals and shift, UTC</th><th>Hours, local</th><th>Open</th><th>Share</th><th>Away</th><th class="num">Answer time</th><th><span class="sr">Actions</span></th></tr></thead><tbody>${Object.entries(p.reps).map(([k, r]) => { const today = stamp().slice(0, 10), aw = r.away.filter(a => a[1] >= today), n = (load[k] || 0) + S.replies.filter(x => x.owner === k && x._status === "open").length;
    return `<tr><td class="full nw"><b>${esc(user(k))}</b><small>${esc({ EMEA: "Europe", NA: "Americas", APAC: "Asia Pacific", ALL: "All regions" }[r.territory])}${r.senior ? ", senior" : ""}</small></td><td class="hrs full">${strip(r, hist(r.territory))}</td>
    <td data-l="Hours, local" class="nw"><select data-on="plan" data-a="${k}|hours|0" aria-label="${esc(first(k))} starts"${off}>${opts(half.filter(h => h[0] < r.hours[1]), r.hours[0])}</select> <select data-on="plan" data-a="${k}|hours|1" aria-label="${esc(first(k))} ends"${off}>${opts(half.filter(h => h[0] > r.hours[0]), r.hours[1])}</select><small>${esc(r.tz.split("/")[1].replace("_", " "))}</small></td>
    <td data-l="Open" class="nw">${load[k] || 0} of <input type="number" min="0" max="50" value="${r.capacity}" data-on="plan" data-a="${k}|capacity" aria-label="${esc(first(k))}, most open leads"${off}></td>
    <td data-l="Share"><select data-on="plan" data-a="${k}|share" aria-label="${esc(first(k))}, share of leads"${off}>${opts([[0.5, "Half"], [1, "Full"], [1.5, "1.5×"], [2, "Double"]], r.share)}</select></td>
    <td data-l="Away">${aw.map(a => `<span class="nw">${esc(day(a[0]).slice(4))} to ${esc(day(a[1]).slice(4))}</span> ${edit ? btn("Remove", "back", k + "|" + a[0], "link") : ""}<br>`).join("")}${ui.show.away === k ? `<form data-send="away" data-a="${k}" class="stack"><label class="field"><span>First day</span><input type="date" name="a" required value="${today}"></label><label class="field"><span>Last day</span><input type="date" name="b" required value="${today}"></label><div class="row"><button>Add</button>${btn("Cancel", "away", "", "link")}</div></form>` : edit ? btn("Add", "away", k, "link") : aw.length ? "" : "–"}</td>
    <td class="num" data-l="Answer time">${S.speed.by_rep[k] ? dur(S.speed.by_rep[k].median) : "–"}<small>median</small></td><td class="nw">${n && can("lead.reassign") ? btn("Hand over", "cover", k) : ""}</td></tr>`; }).join("")}</tbody></table>
    <fieldset class="sect"><legend class="sr">Rules</legend>${Object.entries(p.rules).map(([k, v]) => `<p><label><input type="checkbox" data-on="rule" data-a="${k}"${v ? " checked" : ""}${off}>${RULE[k]}</label></p>`).join("")}</fieldset>
    ${S.team.versions.length ? `<div class="sect"><h2>Versions</h2><table><tbody>${[...S.team.versions].reverse().map(v => `<tr><td>Version ${v.id}</td><td>${v.by ? esc(user(v.by)) : "At the start"}</td><td class="nw">${esc(when(v.at))}</td><td class="num">${+v.id === S.team.version ? "Current" : btn("Use this one", "version", v.id, "link", edit ? "" : "Sales managers only")}</td></tr>`).join("")}</tbody></table></div>` : ""}</div>
  <div class="stack"><div><h2>Last four weeks${ui.plan ? " under this plan" : ""}</h2></div><div class="delta">${line("Answered in time", "inside", v => `${v} of ${base.leads}`)}${line("Hot, in time", "hot_inside", v => `${v} of ${base.hot}`)}${line("Hot, typical wait", "hot_median", dur, 1)}${line("Hot, slowest tenth", "hot_p90", dur, 1)}${line("Others, typical wait", "rest_median", dur, 1)}</div><p class="sub">Past arrivals routed again${ui.plan ? " with your changes" : " with today's plan"}.</p>
  ${ui.plan ? `<div class="row"><button type="button" class="go" data-do="publish">Publish plan</button>${btn("Discard", "discard")}</div>` : ""}
  ${edit ? `<div><h3>Would help most</h3><ul class="tips" aria-label="Changes that would help">${tips(p).map((o, i) => `<li><button type="button" data-do="tip" data-a="${i}"><span>${esc(say(o))}</span><b class="ok">+${o.gain}</b></button></li>`).join("") || "<li class=\"muted\">No single change helps</li>"}</ul></div>` : `<p class="muted">Sales managers change the plan.</p>`}</div></div>`;
}
const RULE = { hot_to_senior: "Hot leads go to the senior rep", help_across: "Other regions help when nobody is free in time" };

// ---------- CRM ----------
const ISSUE = { duplicate: "Duplicate contact", owner_left: "Owner left", account_conflict: "Two owners, one company", stale_score: "Old score", no_owner: "No owner", customer_in_sequence: "Customer in a sequence" };
const val = (f, v) => f === "owner" ? user(v) : v || "Empty";
function crm() {
  const open = S.conflicts.filter(c => c._status === "open"), iss = S.issues.filter(i => i._status === "open"), ok = can("crm.resolve"), logs = [...S.sync_log].reverse().slice(0, 12), sel = open.filter(c => ui.rows.has(c.id));
  const no = ok ? "" : `${role()} can't settle these`;
  return `<div class="row apart"><h2>Changed on both sides</h2><div class="row"><span class="muted">${S.sync.at ? "Synced " + esc(short(S.sync.at)) : "Not synced yet"}</span>${btn("Sync now", "sync", "", "", can("crm.fix") ? "" : `${role()} can't start a sync`)}</div></div>
  ${open.length ? `<table class="fold pick"><thead><tr><th><input type="checkbox" data-on="all" aria-label="Select all"${sel.length === open.length ? " checked" : ""}></th><th>Contact</th><th>Field</th><th>Before</th><th>Relay</th><th>HubSpot</th><th>Other</th></tr></thead><tbody>${open.map(c => `<tr><td><input type="checkbox" data-on="row" data-a="${esc(c.id)}" aria-label="Select ${esc(c.name)}, ${esc(S.sync.fields[c.field])}"${ui.rows.has(c.id) ? " checked" : ""}></td><td>${link(c.lead)}<small>${esc(c.company)}</small></td><td data-l="Field">${esc(S.sync.fields[c.field])}</td><td data-l="Before">${esc(val(c.field, c.base))}</td><td class="side2" data-l="Relay">${btn(val(c.field, c.relay), "take", c.id + "|relay", "choice", no)}</td><td class="side2" data-l="HubSpot">${btn(val(c.field, c.hubspot), "take", c.id + "|hubspot", "choice", no)}<small>${esc(c.hubspot_by)}</small></td>
  <td class="full">${ui.show.value === c.id ? `<form class="row" data-send="value" data-a="${esc(c.id)}">${c.field === "owner" ? `<select name="v" aria-label="Owner">${opts(reps(), c.relay)}</select>` : `<input name="v" required maxlength="120" aria-label="New value" value="${esc(c.relay)}">`}<button>Save</button></form>` : btn("Type one", "value", c.id, "link", no)}</td></tr>`).join("")}</tbody></table>${sel.length ? `<div class="row sect"><span>${sel.length} selected</span>${btn("Keep Relay", "takeall", "relay", "", no)}${btn("Keep HubSpot", "takeall", "hubspot", "", no)}</div>` : ""}` : `<p class="muted">Both sides agree.</p>`}
  <div class="sect"><h2>Records to clean up</h2>${iss.length ? `<table class="fold"><thead><tr><th>Problem</th><th>Contact</th><th>What to do</th><th></th></tr></thead><tbody>${iss.map(i => `<tr><td>${esc(ISSUE[i.kind] || i.kind)}</td><td>${esc(i.target)}<small>${esc(i.detail[0].toUpperCase() + i.detail.slice(1))}</small></td><td class="full">${esc(i.fix[0].toUpperCase() + i.fix.slice(1))}</td><td class="num">${btn(i.safe ? "Fix" : "Mark as done", "fix", i.id, "", can("crm.fix") || !i.safe && can("sequence.approve_any") ? "" : `${role()} can't change CRM records`)}</td></tr>`).join("")}</tbody></table>` : `<p class="muted">Nothing to clean up.</p>`}</div>
  <div class="two sect"><div><h2>Recent changes</h2>${logs.length ? `<table class="fold"><thead><tr><th>When</th><th>Contact</th><th>Change</th><th></th></tr></thead><tbody>${logs.map(e => `<tr><td class="nw">${esc(short(e.at))}</td><td>${link(e.lead)}</td><td class="full">${esc(S.sync.fields[e.field])}: ${esc(val(e.field, e.how === "push" ? e.was.hubspot : e.was.relay))} → ${esc(val(e.field, e.value))}<small>${{ pull: "From HubSpot", push: "To HubSpot", settled: "Settled by " + esc(first(e.by)) }[e.how] || ""}</small></td><td class="num">${e._status === "undone" ? "Undone" : btn("Undo", "undosync", e.id, "link", no)}</td></tr>`).join("")}</tbody></table>` : `<p class="muted">No changes yet.</p>`}</div>
  <div><h2>When both sides change</h2><dl class="facts">${Object.entries(S.sync.fields).map(([f, t]) => `<dt><label for="p-${f}">${esc(t)}</label></dt><dd><select id="p-${f}" data-on="policy" data-a="${f}"${can("crm.fix") ? "" : " disabled"}>${opts([["ask", "Ask a person"], ["relay", "Relay wins"], ["hubspot", "HubSpot wins"]], S.sync.policy[f])}</select></dd>`).join("")}</dl></div></div>`;
}

// ---------- scoring ----------
function scoring() {
  const a = S.icp_analysis, ids = [...ui.picks].filter(i => a.proposals.some(p => p.id === i)).sort(), ch = ui.show.what?.ids === ids.join(",") ? ui.show.what.rows : S.whatif?.[ids.join(",")], ok = can("icp.tune"), pct = x => Math.round(x * 100) + "%", top = Math.max(...a.factors.flatMap(f => f.rows.map(r => r.rate)), .01);
  const old = S.audit.filter(e => e.action === "icp.changed");
  return `<div class="two"><div><div class="row apart"><h2>Points and meetings</h2><span class="muted">${a.leads} leads, ${esc(day(a.period.slice(0, 10)).slice(4))} to ${esc(day(a.period.slice(-10)).slice(4))}</span></div>${a.factors.map(f => `<table class="sect"><caption class="sr">${esc(f.label)}</caption><thead><tr><th>${esc(f.label)}</th><th class="num">Points</th><th class="num">Leads</th><th class="num">Met</th><th></th></tr></thead><tbody>${f.rows.map(r => `<tr><td>${esc(r.value || "None")}</td><td class="num">${r.points}</td><td class="num">${r.n}</td><td class="num">${pct(r.rate)}</td><td class="meet">${bar(r.rate / top, a.overall / top)}</td></tr>`).join("")}</tbody></table>`).join("")}</div>
  <div class="stack"><h2>Suggested changes</h2>${a.proposals.length ? `<ul>${a.proposals.map(p => `<li><label><input type="checkbox" data-on="pick" data-a="${esc(p.id)}"${ui.picks.has(p.id) ? " checked" : ""}><b>${esc(p.factor_label)} ${esc(p.value)}</b>: ${p.from} → ${p.to}</label><p class="sub">${esc(p.why)}, ${p.n} leads</p></li>`).join("")}</ul>` : `<p class="muted">The points match what happened.</p>`}
  ${ids.length ? `<div><h3>Open and nurtured leads that change</h3>${!ch ? "<p class=\"muted\">Working it out</p>" : ch.length ? `<table><tbody>${ch.map(c => `<tr><td><a href="#lead/${c.id}">${esc(c.name)}</a><small>${esc(c.company)}</small></td><td class="num nw">${c.from} → ${c.to}<small>${c.tier_from === c.tier_to ? "stays " + esc(c.tier_to) : `${esc(c.tier_from)} → ${esc(c.tier_to)}`}</small></td></tr>`).join("")}</tbody></table>` : "<p class=\"muted\">None.</p>"}</div>` : ""}
  ${a.proposals.length ? `<div class="row"><button type="button" class="go" data-do="icp"${ids.length && ok ? "" : " disabled"}>Apply</button>${ok ? "" : `<span class="muted">RevOps applies changes</span>`}</div>` : ""}
  <div><h3>Version ${S.settings.icp_version}</h3><ul class="hist">${old.map(e => `<li><time>${esc(short(unix(e.at)))}</time><span>${e.detail.changes.map(c => `${esc(c.id.replace(":", " "))} ${c.from} → ${c.to}`).join("<br>")} <span class="muted">${esc(first(e.actor))}</span></span></li>`).join("")}</ul></div></div></div>`;
}

// ---------- admin ----------
const SUBS = { contact: "Do not contact", settings: "Settings", imports: "Imports", keys: "API keys", webhooks: "Webhooks", jobs: "Jobs", audit: "Audit log", roles: "Roles", connections: "Connections" };
const SET = { sla_hot_minutes: "Answer hot leads within, minutes", sla_minutes: "Answer other leads within, minutes", sla_reply_minutes: "Answer replies within, minutes", daily_cap: "Emails per mailbox a day", company_week_max: "Emails to one company a week", opt_in_countries: "Imports need an opt-in in", alert_channel: "Slack channel for alerts", max_attempts: "Tries before a job fails", webhook_tolerance_seconds: "Oldest event accepted, seconds", rate_per_minute: "API requests per minute and user" };
const table = (head, rows, none) => rows.length ? `<div class="scroll"><table><thead><tr>${head.map(h => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>` : `<p class="muted">${none}</p>`;
const admins = {
  contact: () => `<form class="tools" data-send="dnc"><input name="value" required placeholder="Email or company domain" aria-label="Email or company domain" maxlength="254"><input name="reason" required placeholder="Reason" aria-label="Reason" maxlength="200"><button class="go"${can("suppress.add") ? "" : " disabled"}>Add</button></form>` +
    table(["Address", "Reason", "Since", "Added by", ""], S.suppressions.filter(s => s._status === "active").map(s => [`<code>${esc(s.value)}</code>`, esc(s.reason[0].toUpperCase() + s.reason.slice(1)), `<span class="nw">${esc(when(s.at))}</span>`, s.by === "system" || !S.users[s.by] ? "Relay" : esc(user(s.by)), btn("Allow again", "lift", s.id, "link", can("suppress.lift") ? "" : `${role()} can't change this`)]), "Nobody is on the list."),
  settings: () => `<ul class="set">${Object.entries(SET).map(([k, t]) => `<li><label for="s-${k}">${t}</label><input id="s-${k}" data-on="setting" data-a="${k}" value="${esc(S.settings[k])}"${S.limits[k] ? ` type="number" min="${S.limits[k][0]}" max="${S.limits[k][1]}"` : ""}${can("settings.edit") ? "" : " disabled"}></li>`).join("")}</ul>`,
  imports: () => (LIVE ? `<div class="tools"><label class="field"><span>CSV file</span><input type="file" accept=".csv,text/csv" data-on="file"${can("batch.run") ? "" : " disabled"}></label></div>` : "") + table(["File", "Rows", "People", "Merged", "Qualified", "Hot"], S.batches.map(b => [esc(b.source), b.summary.rows, b.summary.people, b.summary.duplicates_merged, b.summary.qualified, b.summary.hot]), "No imports yet.") +
    `<div class="sect"><h2>Merged people</h2>${table(["Kept", "Why"], S.leads.filter(l => l.merge_reasons?.length).map(l => [link(l.id), l.merge_reasons.map(esc).join("<br>")]), "None.")}</div>`,
  keys: () => !can("keys.manage") ? nope("keys.manage") : table(["Key", "Used by", "Acts as", "Made", ""], S.keys.map(k => [`<code>${esc(k.prefix)}…</code>`, esc(k.label), esc(user(k.user_id)), esc(when(unix(k.created_at))), k.revoked_at ? "Revoked" : btn("Revoke", "revoke", k.id, "link")]), "No keys."),
  webhooks: () => !can("webhooks.manage") ? nope("webhooks.manage") : `<h2>Sent to</h2>${table(["Address", "Events", ""], S.subscriptions.map(s => [`<code>${esc(s.url)}</code>`, esc(s.events.join(", ")), s.disabled_at ? "Removed" : btn("Remove", "unhook", s.id, "link")]), "No subscriptions.")}<div class="sect"><h2>Received</h2>${table(["Time", "Event", "Result", "Reason"], S.webhook_events.map(e => [esc(when(unix(e.at))), `<code>${esc(e.event_id)}</code>`, e.outcome === "rejected" ? `<span class="late">Refused</span>` : esc(e.outcome[0].toUpperCase() + e.outcome.slice(1)), esc(e.reason)]), "No events yet.")}</div>`,
  jobs: () => { const bad = S.jobs.filter(j => j.status === "dead"); return `<h2>Failed</h2>${table(["Job", "Error", ""], bad.map(j => [`<code>${esc(j.kind)}</code>`, esc(j.last_error), btn("Retry", "job", j.id + "|retry", "", can("errors.manage") ? "" : "RevOps only") + " " + btn("Drop", "job", j.id + "|drop", "link", can("errors.manage") ? "" : "RevOps only")]), "None.")}<div class="sect"><h2>Latest</h2>${table(["Time", "Job", "Result", "Tries"], S.jobs.slice(0, 60).map(j => [esc(when(unix(j.created_at))), `<code>${esc(j.kind)}</code>`, esc(j.status) + (j.last_error ? `<small>${esc(j.last_error)}</small>` : ""), `${j.attempts} of ${j.max_attempts}`]), "None.")}</div>`; },
  audit: () => `<div class="tools"><span class="grow ${S.audit_ok.ok ? "ok" : "late"}">${S.audit_ok.ok ? "Chain intact" : "Broken at entry " + esc(S.audit_ok.broken_at)}</span>${btn("Export CSV", "export", "audit", "", can("export") ? "" : `${role()} can't export`)}</div>` + table(["Time", "Who", "Action", "On", "Details"], S.audit.map(a => [`<span class="nw">${esc(when(unix(a.at)))}</span>`, esc(S.users[a.actor] ? user(a.actor) : a.actor), esc(a.action), `<code>${esc(a.target)}</code>`, `<span class="sub">${esc(Object.entries(a.detail).filter(([, v]) => v != null && typeof v !== "object").map(([k, v]) => `${k.replace(/_/g, " ")} ${v}`).join(", "))}</span>`]), "Empty."),
  roles: () => table(["Action", ...S.roles.roles.map(esc)], Object.entries(S.roles.actions).map(([a, v]) => [`<code>${esc(a)}</code>`, ...v.map(x => x ? "Yes" : "")]), ""),
  connections: () => table(["Service", "Mode", "Calls", "Needs"], S.integrations.map(i => [esc(i.name), i.mode === "mock" ? "Simulated" : esc(i.mode), i.calls, i.needs.map(n => `<code>${esc(n)}</code>`).join(" ")]), ""),
};
const nope = a => `<div class="nobody"><h2>Not open to ${esc(role())}s</h2><p class="muted">Ask ${esc(S.roles.roles.filter((r, i) => S.roles.actions[a][i]).join(" or "))}.</p></div>`;
const admin = sub => `<div class="sub-nav"><nav aria-label="Admin">${Object.entries(SUBS).map(([k, t]) => `<a href="#admin/${k}"${k === sub ? ' aria-current="page"' : ""}>${t}</a>`).join("")}</nav><div>${admins[sub]()}</div></div>`;

// ---------- frame ----------
const VIEWS = { desk: "Desk", leads: "Leads", team: "Team", crm: "CRM", scoring: "Scoring", admin: "Admin" };
const OLD = { speed: "team", routing: "team", tuning: "scoring", sequences: "leads", seq: "lead", api: "admin/webhooks", batch: "admin/imports", ops: "admin/jobs" };
function route() {
  let hash = location.hash.slice(1); try { hash = decodeURIComponent(hash); } catch { /* a broken link opens the desk */ }
  let [v, id] = hash.split("/");
  if (OLD[v]) { history_replace("#" + OLD[v] + (v === "seq" && id ? "/" + id : "")); return route(); }
  if (v === "lead") return id ? { v: "leads", id } : { v: "leads" };
  if (v === "admin") return { v, id: SUBS[id] ? id : "contact" };
  return VIEWS[v] ? { v, id } : { v: "desk" };
}
const history_replace = h => window.history.replaceState(null, "", h);
function top_() {
  const r = route(), n = items().length, c = S.conflicts.filter(c => c._status === "open").length, t = stamp();
  return `<header class="band"><div class="bar"><nav class="words" aria-label="Main">${Object.entries(VIEWS).map(([k, w]) => `<a href="#${k}"${k === r.v ? ' aria-current="page"' : ""}>${w}${k === "desk" && n ? `<sup>${n}</sup>` : k === "crm" && c ? `<sup>${c}</sup>` : ""}</a>`).join("")}</nav>
  <div class="side"><details class="pop keys" name="pop"><summary>Keys</summary><div><dl><dt>J, K</dt><dd>Next, previous</dd><dt>⌘ or Ctrl, Enter</dt><dd>Send</dd><dt>1 to 6</dt><dd>Switch view</dd></dl></div></details>
  ${LIVE && !BOOT.demo_auth ? "" : `<details class="pop" name="pop"><summary>Demo data</summary><div>People, companies, replies and drafts are made up. The drafts are sample text.<br><a href="https://github.com/sibrahimpa1/lead-engine">Source on GitHub</a></div></details>`}<time datetime="${t}">${WD[new Date(now()).getUTCDay()]} ${t.slice(11)} UTC</time>
  ${LIVE && !BOOT.demo_auth ? `<span>${esc(user(me))}</span>${btn("Sign out", "out")}` : `<select data-on="me" aria-label="Acting as">${opts(Object.entries(S.users).filter(([k]) => k !== "forms").map(([k, u]) => [k, `${u.name}, ${u.role}`]), me)}</select>`}</div></div>${r.v === "desk" ? runway() : '<div class="pad"></div>'}</header>`;
}
function draw() {
  if (LIVE && !S) { $("#top").innerHTML = ""; $("#main").innerHTML = `<form class="gate stack" data-send="signin"><h2>Relay</h2><label class="field"><span>API key</span><input name="key" type="password" autocomplete="off" required></label><button class="go">Sign in</button></form>`; return; }
  const r = route(), f = document.activeElement, id = f?.id, a = f?.dataset?.a, on = f?.dataset?.on || f?.dataset?.do, sel = f?.selectionStart, scroll = $$(".lane ul,.run").map(e => [e.scrollTop, e.scrollLeft]);
  if (r.v === "desk" && r.id) ui.sel = r.id;
  document.title = `${VIEWS[r.v]} · Relay`;
  $("#main").innerHTML = { desk, leads: () => r.id ? leadPage(r.id) : leads(), team, crm, scoring, admin: () => admin(r.id) }[r.v]();
  $("#top").innerHTML = top_();
  $$("[data-w]").forEach(e => { e.style.width = e.dataset.w * 100 + "%"; }); $$("[data-x]").forEach(e => { e.style.left = e.dataset.x * 100 + "%"; });
  $$(".lane ul,.run").forEach((e, i) => { if (scroll[i]) [e.scrollTop, e.scrollLeft] = scroll[i]; });
  const back = id && document.getElementById(id) || on && $$(`[data-on="${on}"],[data-do="${on}"]`).find(e => e.dataset.a === a);
  if (back && back !== document.activeElement) { back.focus({ preventScroll: true }); if (sel != null && back.setSelectionRange) try { back.setSelectionRange(sel, sel); } catch { /* number and date inputs */ } }
}
const open_ = v => { ui.sel = v; location.hash === "#desk/" + v ? draw() : location.hash = "#desk/" + v; };
function step(n) { const l = items(), i = l.findIndex(x => x.id === ui.sel); if (l.length) { open_(l[(i + n + l.length) % l.length].id); $(".chip[aria-current]")?.scrollIntoView({ block: "nearest", inline: "nearest" }); } }
async function done(id, name, args, said) {        // act, then show the next one waiting
  const l = items(), i = l.findIndex(x => x.id === id), next = (l[i + 1] || l[i - 1])?.id;
  if (await act(name, args, said) && route().v === "desk") { delete ui.text[id]; if (!items().some(x => x.id === id)) { ui.sel = next || null; history_replace("#desk" + (next ? "/" + next : "")); draw(); } }
}
const editPlan = fn => { const p = structuredClone(plan()); fn(p); ui.plan = JSON.stringify(p) === JSON.stringify(S.team.plan) ? null : p; draw(); };
function csv(name, rows) {
  const cell = v => { v = v == null ? "" : typeof v === "object" ? JSON.stringify(v) : String(v); if (/^[=+\-@\t\r]/.test(v)) v = "'" + v; return /[",\n\r]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v; };
  save(name, rows.map(r => r.map(cell).join(",")).join("\r\n"));
}
function save(name, text) { const u = URL.createObjectURL(new Blob([text], { type: "text/csv" })), a = document.createElement("a"); a.href = u; a.download = name + ".csv"; a.click(); setTimeout(() => URL.revokeObjectURL(u), 1000); }

const DO = {
  async send(id) {
    const x = items().find(x => x.id === id); if (!x || $("[data-do=send]")?.disabled) return;
    const t = textOf(x), g = S.desk[id]?.gate;
    if (x.type === "reply") return done(id, "answer", [id, t.subject, t.body], `Answer to ${full(x.lead)} leaves in a minute`);
    const s = seqOf(id).steps[0], changed = t.subject !== s.subject || t.body !== s.body || s.problems?.length;
    return done(id, "approve", [id, changed ? t : null], g?.verdict === "hold" ? `Approved. Held until ${when(g.until)}` : x.lead.batch === "forms" || ms(s.send_at) <= now() ? `Email to ${full(x.lead)} leaves in a minute` : `Approved. Leaves ${when(s.local)} local`);
  },
  stop: id => done(id, "stop", [id], "Sequence stopped"), dismiss: id => done(id, "dismiss", [id], "Closed without an answer"),
  reassign(a) { const [id, to] = a.split("|"); return act("reassign", [id, to], `${full(lead(id))} is with ${first(to)} now`); },
  kind(a) { const [id, k] = a.split("|"); if (!id) { ui.show.kind = null; return draw(); } if (k === "away" || k === "later") { ui.show.kind = { id, kind: k }; return draw(); } ui.show.kind = null; const r = rep(id); if (r.sure && r.kind === k) return draw(); return done(id, "readAs", [id, k, null], () => rep(id).effect); },
  dnc: v => act("suppress", [v, "added by hand"], `${v} is on the do-not-contact list`), lift: id => act("lift", [id, "allowed again by hand"], "Contact is allowed again"),
  clear() { ui.leads = { q: "", status: "", owner: "" }; draw(); },
  away(k) { ui.show.away = k || null; draw(); }, back(a) { const [k, d] = a.split("|"); editPlan(p => { p.reps[k].away = p.reps[k].away.filter(x => x[0] !== d); }); },
  tip(i) { const o = tips(plan())[i]; editPlan(p => Object.assign(p, Rules.change(p, o))); }, discard() { ui.plan = null; draw(); },
  async publish() { if (await act("publish", [ui.plan], "Plan published")) { ui.plan = null; draw(); } },
  async version(v) { const p = S.team.versions.find(x => x.id === v).plan; if (await act("publish", [p], `Back to version ${v}`)) { ui.plan = null; draw(); } },
  cover: k => act("cover", [k], n => n ? `${n} handed over from ${first(k)}` : "Nobody has room"),
  take(a) { const i = a.lastIndexOf("|"), id = a.slice(0, i), t = a.slice(i + 1); return act("resolve", [[id], t], `${t === "relay" ? "Relay" : "HubSpot"} value kept`); },
  async takeall(t) { const ids = S.conflicts.filter(c => c._status === "open" && ui.rows.has(c.id)).map(c => c.id); if (await act("resolve", [ids, t], `${ids.length} settled`)) ui.rows.clear(); draw(); },
  value(id) { ui.show.value = id; draw(); $("form[data-send=value] [name=v]")?.focus(); }, undosync: id => act("undoSync", [id], "Both sides are back as they were"), fix: id => act("fix", [id], "Done"), sync: () => act("sync", [], () => { const n = S.conflicts.filter(c => c._status === "open").length; return n ? `Synced, ${n} to settle` : "Synced"; }),
  async icp() { const ids = [...ui.picks]; if (await act("icp", [ids], () => `Version ${S.settings.icp_version} is in use`)) ui.picks.clear(); draw(); },
  revoke: id => act("revoke", [+id], "Key revoked"), unhook: id => act("unhook", [+id], "Removed"), job(a) { const [id, w] = a.split("|"); return act("job", [+id, w], w === "retry" ? "Queued again" : "Dropped"); },
  async export(what) {
    if (LIVE) { try { save(what, await call("GET", `/api/export/${what}.csv`)); } catch (e) { toast(e.message, null, true); } return; }
    if (what === "audit") csv(what, [["time", "actor", "action", "target", "detail"], ...S.audit.map(a => [unix(a.at), a.actor, a.action, a.target, a.detail])]);
    else csv(what, [["id", "name", "email", "company", "country", "score", "status", "owner", "received"], ...S.leads.map(l => [l.id, full(l), l.lead.email, l.lead.company, l.lead.country, l.score.score, leadStatus(l), l.route.owner, l.received_at])]);
  },
  out() { sessionStorage.removeItem("relay-key"); key = ""; S = null; draw(); },
};
const ON = {
  me(e) { me = e.value; ui.plan = null; ui.show = {}; ui.text = {}; if (LIVE) return load().then(draw); draw(); }, reassign(e, id) { if (e.value) DO.reassign(id + "|" + e.value); },
  filter(e, k) { ui.leads[k] = e.value; draw(); }, all(e) { ui.rows = new Set(e.checked ? S.conflicts.filter(c => c._status === "open").map(c => c.id) : []); draw(); }, row(e, id) { e.checked ? ui.rows.add(id) : ui.rows.delete(id); draw(); },
  policy: (e, f) => act("policy", [f, e.value], "Saved"), setting: (e, k) => act("setting", [k, e.value], "Saved"), rule: (e, k) => editPlan(p => { p.rules[k] = e.checked; }),
  plan(e, a) { const [k, f, i] = a.split("|"), v = Number(e.value); if (e.value === "" || f === "capacity" && (!Number.isInteger(v) || v < 0 || v > 50)) return draw(); editPlan(p => { if (f === "hours") p.reps[k].hours[i] = v; else p.reps[k][f] = v; }); },
  async pick(e, id) { e.checked ? ui.picks.add(id) : ui.picks.delete(id); draw(); if (LIVE && ui.picks.size) { const ids = [...ui.picks].sort(); try { ui.show.what = { ids: ids.join(","), rows: (await call("POST", "/api/icp/what-if", { proposals: ids })).changes }; } catch (x) { toast(x.message, null, true); } draw(); } },
  slot(e, i) {
    const x = items().find(x => x.id === ui.sel), all = S.desk[x.id].slots[x.owner], t = textOf(x), s = all[i], lines = t.body.split("\n");
    if (e.checked) { const j = lines.findLastIndex(l => all.some(o => l.includes(o.text))), sign = lines.findLastIndex(l => /^Best,/.test(l)); lines.splice(j >= 0 ? j + 1 : sign >= 0 ? sign : lines.length, 0, "- " + s.text, ...(j >= 0 ? [] : [""])); }
    const body = (e.checked ? lines : lines.filter(l => l.trim() !== "- " + s.text)).join("\n"); ui.text[x.id] = { ...t, body }; draw();
  },
  async file(e) { const f = e.files[0]; if (!f) return; try { await call("POST", "/api/batches", { csv: await f.text(), source: f.name }); await load(); toast("Imported"); } catch (x) { toast(x.message, null, true); } draw(); },
};
const SEND = {
  consent: (d, id) => act("consent", [id, d.how], "Opt-in recorded"), dnc: d => act("suppress", [d.value, d.reason], `${d.value} is on the do-not-contact list`), refer: (d, id) => done(id, "refer", [id, d], () => rep(id).effect),
  kind(d, a) { const [id, k] = a.split("|"); ui.show.kind = null; return done(id, "readAs", [id, k, d.until], () => rep(id).effect); }, value: (d, id) => { ui.show.value = null; return act("resolve", [[id], "value", d.v.trim()], "Saved on both sides"); },
  away(d, k) { if (d.b < d.a) return toast("The last day is before the first.", null, true); ui.show.away = null; editPlan(p => { p.reps[k].away.push([d.a, d.b]); }); },
  async signin(d) { key = d.key.trim(); try { await load(); sessionStorage.setItem("relay-key", key); } catch (e) { key = ""; S = null; toast(e.status === 401 ? "This key is not known or was revoked." : e.message, null, true); } draw(); },
};
document.addEventListener("click", e => { const b = e.target.closest("[data-do]"); if (b && !b.disabled) DO[b.dataset.do](b.dataset.a); $$("details.pop[open]").forEach(d => { if (!d.contains(e.target)) d.open = false; }); });
document.addEventListener("change", e => { const f = ON[e.target.dataset.on]; if (f) f(e.target, e.target.dataset.a); });
document.addEventListener("submit", e => { const f = SEND[e.target.dataset.send]; if (f) { e.preventDefault(); f(Object.fromEntries(new FormData(e.target)), e.target.dataset.a); } });
document.addEventListener("input", e => {
  const k = e.target.dataset.in; if (!k) return;
  if (k === "q") { ui.leads.q = e.target.value; return draw(); }
  const x = items().find(x => x.id === ui.sel); ui.text[x.id] = { ...textOf(x), [k]: e.target.value }; $("#verdict").innerHTML = verdict(x);
});
document.addEventListener("keydown", e => {
  if (!S) return;
  if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && route().v === "desk") { e.preventDefault(); return DO.send(ui.sel); }
  if (e.key === "Escape") $$("details.pop[open]").forEach(d => { d.open = false; });
  if (e.metaKey || e.ctrlKey || e.altKey || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
  if (route().v === "desk" && "jk".includes(e.key)) step(e.key === "j" ? 1 : -1);
  const v = Object.keys(VIEWS)[e.key - 1]; if (v) location.hash = "#" + v;
});
addEventListener("hashchange", () => { ui.show = {}; draw(); scrollTo(0, 0); });

function tick() {                                  // the clock moves; approved emails leave when their minute comes
  if (!S || busy) return;
  if (!LIVE) for (const q of S.sequences) if (q.state === "active") for (const s of q.steps) if (s.state === "scheduled" && ms(s.send_at) <= now()) { s.state = "sent"; S.sent++; }
  if (!document.hidden && !$("details.pop[open]") && !document.activeElement?.closest?.("form,select,input[type=number]")) draw();
}
async function poll() { if (S && !busy && !document.hidden) { try { await load(); tick(); } catch (e) { if (e.status === 401) { S = null; draw(); } } } }
(async () => {
  if (LIVE) { key = sessionStorage.getItem("relay-key") || ""; if (key || BOOT.demo_auth) try { await load(); } catch { S = null; } setInterval(poll, 20000); }
  else Rules.setHolidays(S.rules.holidays);
  draw(); setInterval(tick, 30000);
})();
