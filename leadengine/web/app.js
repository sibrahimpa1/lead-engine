"use strict";
/* The page. In the published demo every action changes a copy of the data in this tab; served by the API
   (python -m leadengine serve) the same actions are requests and the state is read again after each one. */
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const BOOT = JSON.parse($("#data").textContent), LIVE = !!BOOT.live;
const DEMO = () => !LIVE || S.demo;
let S = LIVE ? null : BOOT, down = false, t0 = Date.now(), me = "nora", key = "", busy = false;
const ui = { text: {}, sel: null, all: true, leads: { q: "", status: "", owner: "", stage: "" }, from: "", plan: null, picks: new Set(), rows: new Set(), show: {} };

// ---------- time (UTC unless it says otherwise) ----------
const ms = s => Date.parse(/Z$|[+-]\d\d:\d\d$/.test(s) ? s : s + "Z"), MIN = 60000;
const now = () => ms(S.now) + (Date.now() - t0), stamp = (t = now()) => new Date(t).toISOString().slice(0, 16);
const WD = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"], MO = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const day = s => { const d = new Date(ms(s.slice(0, 10) + "T00:00")); return `${WD[d.getUTCDay()]} ${d.getUTCDate()} ${MO[d.getUTCMonth()]}`; };
const when = s => s ? `${day(s)}, ${s.slice(11, 16)}` : "";
const short = s => s.slice(0, 10) === stamp().slice(0, 10) ? s.slice(11, 16) : `${day(s).slice(0, 3)} ${s.slice(11, 16)}`;
const unix = n => stamp(n * 1000);
const dur = m => m == null ? "" : m === 0 ? "under a minute" : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
const addDays = (iso, n) => { let d = ms(iso + "T00:00") / 864e5; const off = () => (d + 3) % 7 > 4 || S.rules.holidays.includes(Rules.iso(d)); while (off()) d++; while (n > 0) { d++; if (!off()) n--; } return Rules.iso(d); };
const hour = h => `${String(Math.floor(h)).padStart(2, "0")}:${String(Math.round(h % 1 * 60)).padStart(2, "0")}`;

// ---------- looking things up ----------
const lead = id => S.leads.find(l => l.id === id), seqOf = id => S.sequences.find(q => q.lead === id), rep = id => S.replies.find(r => r.id === id);
const user = k => S.users[k]?.name || k || "Nobody", first = k => user(k).split(" ")[0];
const full = l => `${l.lead.first_name} ${l.lead.last_name}`.trim() || l.lead.email;
const role = () => S.users[me]?.role, can = a => S.roles.actions[a]?.[S.roles.roles.indexOf(role())] || false;
const mine = owner => owner === me || can("sequence.approve_any");
const OPEN = ["pending_approval", "needs_edit"], LIVESEQ = ["active", "awaiting approval", "paused"];
const STATUS = { pending_approval: "To approve", needs_edit: "Needs an edit", approved: "In sequence", nurture: "Nurture", disqualified: "Disqualified", queued: "No owner yet", closed: "Stopped" };
const KIND = { answer: "Question or yes", later: "Later", away: "Away", wrong_person: "Wrong person", declined: "No", opt_out: "Opt out" };
const dom = mail => mail.split("@")[1], FACT = { name: "Company", industry: "Industry", employees: "Employees", country: "Country", tech: "Tools" };
const leadStatus = l => { const q = seqOf(l.id); return !["approved", "closed"].includes(l._status) ? STATUS[l._status] : q?.state === "active" ? "In sequence" : q ? cap(q.state.replace("stopped: ", "")) : "Approved"; };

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
const halt = (q, why, by = "") => {              // by: the reply that asked for it; a draft nobody can approve any more leaves the desk
  for (const s of q.steps) if (["scheduled", "queued"].includes(s.state)) s.state = "cancelled";
  set(q, "stopped", { state: "stopped: " + why, by_reply: by }); if (OPEN.includes(lead(q.lead)._status)) set(lead(q.lead), "closed");
};
const liveSeq = id => { const q = seqOf(id); return q && LIVESEQ.includes(q._status) ? q : null; };

function reopen(q, from) {                         // active again, the gaps between the waiting emails kept
  for (const s of q.steps) if (["cancelled", "queued"].includes(s.state)) s.state = "scheduled";
  const wait = q.steps.filter(s => s.state === "scheduled"), gap = [0, 3, 7];
  if (wait.length && (from || ms(wait[0].send_at) <= now())) {
    const start = addDays(from || Rules.iso(now() / 864e5 + 1), 0);
    for (const s of wait) at(s, addDays(start, gap[s.n - 1] - gap[wait[0].n - 1]), lead(q.lead).lead.country);
  }
  set(q, "active", { state: "active", by_reply: "" });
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
  if (kind === "answer") { if (q) halt(q, "replied", r.id); r.effect = "Sequence stopped"; status = "open"; r.sla = { minutes: 30, due: stamp(now() + 30 * MIN) }; }
  else if (kind === "opt_out") { local.suppress(r.email, "asked not to be contacted", r.id); r.effect = "Added to do not contact"; }
  else if (kind === "away") { r.effect = "Nothing was scheduled"; if (q?._status === "paused" && ![undefined, "", r.id].includes(q.by_reply)) r.effect = "Sequence waits"; else if (q && q._status !== "awaiting approval") { reopen(q, addDays(until, 1)); const n = q.steps.find(s => s.state === "scheduled"); if (n) r.effect = "Next email moved to " + n.local.slice(0, 10); } }
  else if (kind === "later") { if (q) halt(q, "asked for later", r.id); r.wake_on = until; r.effect = "Back on the desk on " + until; status = "waiting"; }
  else if (kind === "wrong_person") { if (q) halt(q, "wrong person", r.id); r.effect = "Sequence stopped"; status = r.referral ? "open" : "done"; if (r.referral) r.sla = { minutes: 30, due: stamp(now() + 30 * MIN) }; }
  else { if (q) halt(q, "declined", r.id); r.effect = "Sequence stopped"; }
  set(r, status); recheck();
}
function quiet(r) { const q = liveSeq(r.lead); if (q && !r.sure) { halt(q, "replied", r.id); r.effect = "Sequence stopped"; } }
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
  const sign = steps => { for (const s of steps || []) if (s.state !== "sent" && names[0]) s.body = s.body.replaceAll(names[0], names[1]); };
  if (q) { q.owner = to; sign(q.steps); }
  delete ui.text[l.id]; for (const r of S.replies) if (r.lead === l.id) { sign(r.before?.steps); if (["open", "waiting"].includes(r._status)) { r.owner = to; delete ui.text[r.id]; } }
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
    set(q, "active", { state: "active", approved_by: me }); set(l, "approved", l.responded_at ? {} : { responded_at: stamp(), response_minutes: Rules.deskMinutes(Math.floor(ms(l.received_at) / MIN), Math.floor(now() / MIN), S.rules.tz[l.lead.country] || "UTC") }); log("sequence.approved", "seq:" + id);
  },
  stop(id) { halt(seqOf(id), "stopped by hand"); log("sequence.stopped", "seq:" + id, { why: "stopped by hand" }); },
  reassign(id, to) { const l = lead(id), old = l.route.owner; give(l, to, `reassigned by ${user(me)}`); log("lead.reassigned", "lead:" + id, { from: old, to }); },
  consent(id, how) { lead(id).consent = { how, at: stamp(), by: me }; recheck(); const q = seqOf(id); if (q?.state === "paused: no opt-in on record") reopen(q); log("consent.recorded", "lead:" + id, { how }); },
  suppress(value, reason, source) {
    value = value.trim().toLowerCase().replace(/^@/, "");
    if (!/^([^@\s]+@)?[^@\s]+\.[^@\s]+$/.test(value)) throw Error("Give an email address or a company domain.");
    const id = (value.includes("@") ? "email:" : "domain:") + value, old = S.suppressions.find(s => s.id === id), row = { id, value, reason, by: source ? "system" : me, source: source || "", at: stamp(), _status: "active", version: 1 };
    old ? Object.assign(old, row) : S.suppressions.unshift(row);
    for (const q of S.sequences) if (LIVESEQ.includes(q._status) && [q.email, dom(q.email)].includes(value)) halt(q, source ? "unsubscribed" : "do not contact", source);
    recheck(); log("suppression.added", id, { reason });
  },
  lift(id, note) { set(S.suppressions.find(s => s.id === id), "lifted", { lifted_by: me, note }); recheck(); log("suppression.lifted", id, { note }); },
  answer(id, subject, body) { quiet(rep(id)); set(rep(id), "answered", { answer: { subject, body, by: me, at: stamp() } }); recheck(); log("reply.answered", "reply:" + id); },
  dismiss(id) { quiet(rep(id)); set(rep(id), "dismissed"); recheck(); log("reply.dismissed", "reply:" + id); },
  readAs(id, kind, until) {
    const r = rep(id), q = seqOf(r.lead), s = S.suppressions.find(s => s.source === id && s._status === "active");
    if (r.kind === "opt_out" && r.sure && !can("suppress.lift")) throw Error("Only a sales manager or RevOps can overrule an opt-out.");
    if (s) set(s, "lifted", { lifted_by: me, note: "read again" });
    const ours = q && !(["stopped", "paused"].includes(q._status) && q.by_reply !== r.id) && q.state !== "completed";   // nobody else stopped it since
    if (ours && r.before && LIVESEQ.includes(r.before.status)) { const l = lead(r.lead); if (l._status === "closed" && r.before.status === "awaiting approval") set(l, r.before.steps[0].problems.length ? "needs_edit" : "pending_approval"); q.steps = r.before.steps.map(b => { const n = q.steps.find(x => x.n === b.n); return ["sent", "failed"].includes(n.state) ? n : structuredClone(b); }); set(q, r.before.status, { state: r.before.state, by_reply: "" }); }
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
  move(ms_) {
    for (const m of ms_) { const l = lead(m.lead); if (l.route.owner !== m.from) throw Error(`${full(l)} was moved meanwhile.`); give(l, m.to, `moved by ${user(me)} to answer in time`); log("lead.reassigned", "lead:" + m.lead, { from: m.from, to: m.to }); }
  },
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
  move: moves => call("POST", "/api/leads/move", { moves }), publish: plan => call("PUT", "/api/team", { plan }, S.team.version), cover: async k => (await call("POST", `/api/team/${P(k)}/cover`)).moved.length,
  resolve: (ids, take, value) => call("POST", "/api/conflicts/resolve", { ids, take, value }), undoSync: id => call("POST", `/api/sync/log/${P(id)}/undo`), policy: (f, p) => call("PUT", `/api/sync/policy/${P(f)}`, { policy: p }),
  async sync() { await call("POST", "/api/sync"); await call("POST", "/api/reconcile"); }, fix: id => call("POST", `/api/issues/${P(id)}/${S.issues.find(i => i.id === id).safe ? "fix" : "resolve"}`, {}),
  icp: ids => call("POST", "/api/icp/apply", { proposals: ids }, S.settings.icp_version), setting: (k, value) => call("PUT", `/api/settings/${P(k)}`, { value }),
  revoke: id => call("DELETE", `/api/keys/${id}`), unhook: id => call("DELETE", `/api/webhooks/${id}`), job: (id, what) => call("POST", `/api/errors/${id}/${what}`),
};
const undoRemote = {
  approve: id => call("POST", `/api/sequences/${P(id)}/unapprove`), answer: id => call("POST", `/api/replies/${P(id)}/undo`), dismiss: id => call("POST", `/api/replies/${P(id)}/undo`),
  move: moves => call("POST", "/api/leads/move", { moves: moves.map(m => ({ lead: m.lead, from: m.to, to: m.from })) }), reassign: (id, to, was) => call("POST", `/api/leads/${P(id)}/reassign`, { rep: was }), publish: () => call("POST", `/api/team/restore/${S.team.version - 1}`, null, S.team.version),
  lift: async id => { const s = S.suppressions.find(s => s.id === id); return call("POST", "/api/suppressions", { value: s.value, reason: s.reason }); },
};
async function call(method, path, body, version) {
  const h = { "Content-Type": "application/json" };
  if (key) h["X-API-Key"] = key; else if (BOOT.demo_auth) h["X-User"] = me;
  if (version != null) h["If-Match"] = String(version);
  let r; try { r = await fetch(path, { method, headers: h, body: body == null ? undefined : JSON.stringify(body) }); } catch { throw Object.assign(Error(method === "GET" ? "Relay can't be reached." : "No answer from Relay. Check whether it went through before you try again."), { offline: true }); }
  if (r.status === 204) return null;
  const type = r.headers.get("content-type") || "", out = type.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw Object.assign(Error(typeof out.detail === "string" ? out.detail : "The request was refused."), { status: r.status });
  return out;
}
let asked = 0;
async function load() {                            // an older answer that arrives late never replaces a newer one
  const n = ++asked, s = await call("GET", "/api/state"); if (n !== asked) return;
  S = s; me = S.me; t0 = Date.now(); down = false; Rules.setHolidays(S.rules.holidays);
}

async function act(name, args, said, undone) {
  if (busy) return false;
  const before = LIVE ? null : structuredClone(S), was = name === "reassign" ? lead(args[0]).route.owner : null, at0 = LIVE ? 0 : now();
  busy = true;
  try {
    const out = await (LIVE ? remote : local)[name](...args);
    if (LIVE) await load();
    const undo = LIVE ? undoRemote[name] && (async () => { await undoRemote[name](...args, was); await load(); }) : async () => { const t = now(); S = before; S.now = stamp(t); t0 = Date.now(); };
    toast(typeof said === "function" ? said(out) : said, undo && (async () => { await undo(); undone?.(); })); fresh = true;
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

/* views.js */

// ---------- frame ----------
const VIEWS = { home: "Overview", desk: "Desk", leads: "Leads", team: "Team", crm: "CRM", scoring: "Scoring", admin: "Admin" };
const ICONS = { home: "layout-dashboard", desk: "inbox", leads: "users", team: "split", crm: "refresh-cw", scoring: "target", admin: "settings" };
const OLD = { speed: "team", routing: "team", tuning: "scoring", sequences: "leads", seq: "lead", api: "admin/webhooks", batch: "admin/imports", ops: "admin/jobs" };
function route() {
  let hash = location.hash.slice(1); try { hash = decodeURIComponent(hash); } catch { /* a broken link opens the overview */ }
  let [v, id] = hash.split("/");
  if (OLD[v]) { history_replace("#" + OLD[v] + (v === "seq" && id ? "/" + id : "")); return route(); }
  if (v === "lead") return id ? { v: "leads", id } : { v: "leads" };
  if (v === "admin") return { v, id: SUBS[id] ? id : "contact" };
  return VIEWS[v] ? { v, id } : { v: "home" };
}
const history_replace = h => window.history.replaceState(null, "", h);
const who = () => LIVE && !BOOT.demo_auth ? "" : `<select data-on="me" aria-label="Acting as">${opts(Object.entries(S.users).filter(([k]) => k !== "forms").map(([k, u]) => [k, `${u.name}, ${u.role}`]), me)}</select>`;
function frame() {
  const r = route(), n = { desk: items().length, crm: S.conflicts.filter(c => c._status === "open").length }, logo = `<a class="logo" href="#home"><span class="mark">${ic("route")}</span><span>Relay<small>Lead response</small></span></a>`;
  const card = `<div class="me">${avatar(user(me))}<div><b>${esc(user(me))}</b><span class="role">${esc(role())}</span></div>${who()}</div>`, gear = cls => `<a class="btn sq ${cls}" href="#admin" aria-label="Admin"${r.v === "admin" ? ' aria-current="page"' : ""}>${ic("settings")}</a>`;
  $("#top").innerHTML = `<header class="phone-top">${logo}${gear("")}${card}</header>`;
  $("#side").innerHTML = `${logo}<nav class="nav" aria-label="Main">${Object.entries(VIEWS).filter(([k]) => k !== "admin").map(([k, w]) => `<a href="#${k}"${k === r.v ? ' aria-current="page"' : ""}><span class="ico">${ic(ICONS[k])}</span>${w}${n[k] ? `<span class="count">${n[k]}</span>` : ""}</a>`).join("")}</nav>
  <div class="side-foot"><nav class="nav" aria-label="Admin"><a href="#admin"${r.v === "admin" ? ' aria-current="page"' : ""}><span class="ico">${ic("settings")}</span>Admin</a></nav>${card}<div class="foot-row">${LIVE && !BOOT.demo_auth ? btn("Sign out", "out", "", "sm out", "", "log-out") : `<details class="pop" name="pop"><summary>${ic("info")}Demo data</summary><div>People, companies, replies and drafts are made up. The drafts are sample text. <a href="https://github.com/sibrahimpa1/lead-engine">Source</a></div></details>`}
  <span class="grow"></span><details class="pop keys" name="pop"><summary>${ic("keyboard")}<span class="sr">Keys</span></summary><div><dl><dt>Next, previous</dt><dd><kbd>J</kbd> <kbd>K</kbd></dd><dt>Send</dt><dd><kbd>⌘</kbd> or <kbd>Ctrl</kbd> <kbd>↵</kbd></dd><dt>Switch view</dt><dd><kbd>1</kbd> to <kbd>7</kbd></dd></dl></div></details></div></div>`;
}
const keepText = () => { if (LIVE && S) sessionStorage.setItem("relay-text", JSON.stringify(ui.text)); };   // a reload keeps what was typed
let at_ = "", fresh = false;                      // where the page was drawn last; fresh: an action went through, so its form starts empty
const typed = () => $$("#main form[data-send] [name]").map(e => [e.form.dataset.send + "|" + e.form.dataset.a + "|" + e.name, e]);
function draw() {
  const same = at_ === location.hash, open = same ? $$("#main details[data-keep][open]").map(d => d.dataset.keep) : [], kept = same && !fresh ? typed().filter(([, e]) => e.value !== e.defaultValue).map(([k, e]) => [k, e.value]) : [];
  paint(); at_ = location.hash; fresh = false;
  for (const d of $$("#main details[data-keep]")) if (open.includes(d.dataset.keep)) d.open = true;
  for (const [k, e] of typed()) { const v = kept.find(x => x[0] === k); if (v) e.value = v[1]; }
  keepText();
}
function paint() {
  $("#side").hidden = LIVE && !S; $("#tip").textContent = "";
  if (LIVE && !S && down) { $("#top").innerHTML = ""; $("#main").innerHTML = `<section class="card gate">${empty("plug", "Relay can't be reached", btn("Try again", "again"))}</section>`; return; }
  if (LIVE && !S) { $("#top").innerHTML = ""; $("#main").innerHTML = `<form class="card gate stack" data-send="signin"><span class="mark">${ic("route")}</span><h1>Relay</h1><label class="field"><span>API key</span><input name="key" type="password" autocomplete="off" required></label><button class="btn go">Sign in</button></form>`; return; }
  const r = route(), f = document.activeElement, id = f?.id, a = f?.dataset?.a, on = f?.dataset?.on || f?.dataset?.do, sel = f?.selectionStart, scroll = $(".queue>div:last-child")?.scrollTop;
  if (r.v === "desk" && r.id) ui.sel = r.id;
  document.title = `${VIEWS[r.v]} · Relay`;
  $("#main").innerHTML = { home, desk: () => desk(!!r.id), leads: () => r.id ? leadPage(r.id) : leads(), team, crm, scoring, admin: () => admin(r.id) }[r.v]();
  frame();
  $$("[data-w]").forEach(e => { e.style.width = e.dataset.w * 100 + "%"; }); $$("[data-x]").forEach(e => { e.style.left = e.dataset.x * 100 + "%"; });
  $$("[data-top]").forEach(e => { e.style.top = e.dataset.top + "px"; e.style.height = e.dataset.h + "px"; });
  if (scroll && $(".queue>div:last-child")) $(".queue>div:last-child").scrollTop = scroll;
  const back = id && document.getElementById(id) || on && $$(`[data-on="${on}"],[data-do="${on}"]`).find(e => e.dataset.a === a && e.offsetParent);
  if (back && back !== document.activeElement) { back.focus({ preventScroll: true }); if (sel != null && back.setSelectionRange) try { back.setSelectionRange(sel, sel); } catch { /* number and date inputs */ } }
}
const open_ = v => { ui.sel = v; location.hash === "#desk/" + v ? draw() : location.hash = "#desk/" + v; };
function step(n) { const l = items(), i = l.findIndex(x => x.id === ui.sel); if (l.length) { open_(l[(i + n + l.length) % l.length].id); $(".pick[aria-current]")?.scrollIntoView({ block: "nearest", inline: "nearest" }); } }
async function done(id, name, args, said) {        // act, then show the next one waiting
  const l = items(), i = l.findIndex(x => x.id === id), next = (l[i + 1] || l[i - 1])?.id;
  const text = ui.text[id], undone = () => { if (text) ui.text[id] = text; open_(id); };   // what was typed comes back with the undo
  if (await act(name, args, said, undone) && route().v === "desk") { delete ui.text[id]; if (!items().some(x => x.id === id)) { ui.sel = next || null; history_replace("#desk" + (next ? "/" + next : "")); draw(); } }
}
const editPlan = fn => { const p = structuredClone(plan()); fn(p); ui.plan = JSON.stringify(p) === JSON.stringify(S.team.plan) ? null : p; draw(); };
function csv(name, rows) {
  const cell = v => { v = v == null ? "" : typeof v === "object" ? JSON.stringify(v) : String(v); if (/^ *[=+\-@\t\r\n]/.test(v)) v = "'" + v; return /[",\n\r]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v; };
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
  clear() { ui.leads = { q: "", status: "", owner: "", stage: "" }; draw(); }, status(k) { ui.leads.status = k; ui.leads.show = 0; draw(); }, more() { ui.leads.show = (ui.leads.show || PAGE) + PAGE; draw(); },
  from(k) { ui.from = k; draw(); }, stage(i) { ui.leads = { q: "", status: "", owner: "", stage: +i || "" }; }, whose(k) { ui.leads = { q: "", status: "", owner: k, stage: "" }; },
  away(k) { ui.show.away = k || null; draw(); }, back(a) { const [k, d] = a.split("|"); editPlan(p => { p.reps[k].away = p.reps[k].away.filter(x => x[0] !== d); }); },
  tip(i) { const o = tips(plan())[i]; editPlan(p => Object.assign(p, Rules.change(p, o))); }, discard() { ui.plan = null; draw(); },
  async publish() { if (await act("publish", [ui.plan], "Plan published")) { ui.plan = null; draw(); } },
  async version(v) { const p = S.team.versions.find(x => x.id === v).plan; if (await act("publish", [p], `Back to version ${v}`)) { ui.plan = null; draw(); } },
  mode(k) { ui.moved = k === "1"; draw(); }, move() { const p = rescue(), m = p.moves.map(({ lead, from, to }) => ({ lead, from, to })); ui.moved = false; if (m.length) return act("move", [m], `${m.length} moved, ${p.after} of ${p.total} on time`); }, async again() { try { await load(); } catch (e) { down = !!e.offline; if (down) toast(e.message, null, true); } draw(); },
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
  out() { sessionStorage.removeItem("relay-key"); sessionStorage.removeItem("relay-text"); ui.text = {}; key = ""; S = null; draw(); },
};
const ON = {
  me(e) { me = e.value; ui.plan = null; ui.show = {}; ui.text = {}; if (LIVE) return load().then(draw); draw(); }, reassign(e, id) { if (e.value) DO.reassign(id + "|" + e.value); },
  filter(e, k) { ui.leads[k] = e.value; ui.leads.show = 0; draw(); }, all(e) { ui.rows = new Set(e.checked ? S.conflicts.filter(c => c._status === "open").map(c => c.id) : []); draw(); }, row(e, id) { e.checked ? ui.rows.add(id) : ui.rows.delete(id); draw(); },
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
  async signin(d) { key = d.key.trim(); try { await load(); sessionStorage.setItem("relay-key", key); $("#toast").innerHTML = ""; } catch (e) { key = ""; S = null; toast(e.status === 401 ? "This key is not known or was revoked." : e.message, null, true); } draw(); },
};
document.addEventListener("click", e => { const b = e.target.closest("[data-do]"); if (b && !b.disabled) DO[b.dataset.do](b.dataset.a); $$("details.pop[open]").forEach(d => { if (!d.contains(e.target)) d.open = false; }); });
document.addEventListener("change", e => { const f = ON[e.target.dataset.on]; if (f) f(e.target, e.target.dataset.a); });
document.addEventListener("submit", e => { const f = SEND[e.target.dataset.send]; if (f) { e.preventDefault(); f(Object.fromEntries(new FormData(e.target)), e.target.dataset.a); } });
document.addEventListener("input", e => {
  const k = e.target.dataset.in; if (!k) return;
  if (k === "q") { ui.leads.q = e.target.value; ui.leads.show = 0; return draw(); }
  const x = items().find(x => x.id === ui.sel); ui.text[x.id] = { ...textOf(x), [k]: e.target.value }; keepText(); $("#verdict").innerHTML = verdict(x);
});
document.addEventListener("keydown", e => {
  if (!S) return;
  if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && route().v === "desk") { e.preventDefault(); return DO.send(ui.sel); }
  if (e.key === "Escape") $$("details.pop[open]").forEach(d => { d.open = false; });
  if (e.metaKey || e.ctrlKey || e.altKey || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
  if (route().v === "desk" && "jk".includes(e.key)) step(e.key === "j" ? 1 : -1);
  const v = Object.keys(VIEWS)[e.key - 1]; if (v) location.hash = "#" + v;
});
const tip = e => { const t = e.target.closest?.("[data-tip]"), b = $("#tip"); if (e.pointerType === "touch" && e.type !== "pointerdown") return; if (b.textContent !== (t?.dataset.tip || "")) b.textContent = t?.dataset.tip || ""; if (t) { b.style.left = Math.max(80, Math.min(innerWidth - 80, e.clientX)) + "px"; b.style.top = Math.max(56, e.clientY) + "px"; } };
document.addEventListener("pointermove", tip); document.addEventListener("pointerdown", tip);
addEventListener("hashchange", () => { ui.show = {}; draw(); scrollTo(0, 0); });

function tick() {                                  // the clock moves; approved emails leave when their minute comes
  if (!S || busy) return;
  if (!LIVE) for (const q of S.sequences) if (q.state === "active") for (const s of q.steps) if (s.state === "scheduled" && ms(s.send_at) <= now()) { s.state = "sent"; S.sent++; }
  if (!document.hidden && !$("details.pop[open]") && !document.activeElement?.closest?.("form,select,input[type=number]")) draw();
}
async function poll() { if (!S && down) return DO.again(); if (S && !busy && !document.hidden) { try { await load(); tick(); } catch (e) { if (e.status === 401) { S = null; draw(); } } } }
(async () => {
  if (LIVE) { key = sessionStorage.getItem("relay-key") || ""; if (key || BOOT.demo_auth) try { await load(); ui.text = JSON.parse(sessionStorage.getItem("relay-text") || "{}"); } catch (e) { S = null; down = !!e.offline; } setInterval(poll, 20000); }
  else Rules.setHolidays(S.rules.holidays);
  draw(); setInterval(tick, 30000);
})();
