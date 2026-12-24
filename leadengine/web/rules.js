"use strict";
/* The rules the page needs without a round trip: the draft check (drafts.py) and the team plan (team.py).
   tests/test_rules_js.py runs both versions on the same cases. */
const Rules = (() => {
  const SUFFIX = /[,.]?\s+(inc|ltd|llc|gmbh|bv|ab|sa|plc|co|corp|limited|& co)\.?$/i;
  const fold = s => (s || "").trim().toLowerCase().replace(/ä/g, "ae").replace(/ö/g, "oe").replace(/ü/g, "ue").replace(/ß/g, "ss")
    .normalize("NFKD").replace(/\p{Mn}/gu, "");
  const company = s => { let n = (s || "").trim(), m; while ((m = SUFFIX.exec(n))) n = n.slice(0, m.index).trim(); return fold(n); };
  const NUMBER = /[0-9][0-9,.]*k?/g, LINK = /https?:\/\/|www\.|\b[a-z0-9-]+\.(?:com|net|org|io|co|example|link|ly)\//i;
  const numbers = s => (s.match(NUMBER) || []).map(n => n.replace(/[.,]+$/, ""));

  function check(d, lead, o) {
    const allow = o.allow || "", body = d.body || "", subject = d.subject || "", text = subject + "\n" + body, low = text.toLowerCase(), out = [];
    if (lead.first_name && !body.toLowerCase().includes(lead.first_name.toLowerCase())) out.push("does not greet the lead by first name");
    const core = company(lead.company);
    if (!o.reply && core && !fold(text).includes(core) && !fold(text).split(/\s+/).includes(core.split(/\s+/)[0])) out.push("does not mention " + lead.company);
    const known = new Set(numbers([lead.message, lead.title, lead.company, allow].join(" ")));
    for (const n of new Set(numbers(text))) if (!known.has(n)) out.push(`number '${n}' is not in anything the lead told us`);
    for (const w of o.banned) if (low.includes(w)) out.push(`makes a promise sales can't make: '${w}'`);
    if (/\{[^}]*\}|\[[A-Z][^\]]*\]/.test(text)) out.push("has an unfilled template placeholder");
    if (LINK.test(text)) out.push("contains a link");
    if (!subject.trim() || /[\x00-\x1f]/.test(subject)) out.push("the subject must be one line");
    const words = body.split(/\s+/).filter(Boolean).length;
    if (words > o.maxWords) out.push(`${words} words, limit is ${o.maxWords}`);
    return out;
  }

  // ---------- calendar: whole minutes since 1970, UTC ----------
  const DAY = 1440, CLOCK = { EMEA: "Europe/Berlin", NA: "America/New_York", APAC: "Australia/Sydney" };
  let HOLIDAYS = new Set();
  const fmts = {}, offs = new Map(), spans = new Map();
  function offset(tz, t) {                         // minutes ahead of UTC; time zones change on whole hours of UTC here
    const key = tz + Math.floor(t / 60);
    if (!offs.has(key)) {
      const f = fmts[tz] = fmts[tz] || new Intl.DateTimeFormat("en-CA", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
      const p = {}, at = Math.floor(t / 60) * 60;
      for (const x of f.formatToParts(new Date(at * 60000))) p[x.type] = +x.value;
      offs.set(key, Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute) / 60000 - at);
    }
    return offs.get(key);
  }
  const dayOf = (tz, t) => Math.floor((t + offset(tz, t)) / DAY);   // the local day, as days since 1970
  const iso = d => new Date(d * DAY * 60000).toISOString().slice(0, 10);
  const weekday = d => (d + 3) % 7;                                  // 0 is Monday
  const isAway = (r, d) => r.away.some(a => a[0] <= iso(d) && iso(d) <= a[1]);
  function backOn(r, d) { while (isAway(r, d)) d++; return iso(d); }
  function wall(tz, d, h) { const w = d * DAY + Math.round(h * 60); return w - offset(tz, w - offset(tz, w)); }
  function shift(r, d) {
    if (!r.days.includes(weekday(d)) || HOLIDAYS.has(iso(d)) || isAway(r, d)) return null;
    const key = r.tz + "|" + r.hours + "|" + d;
    if (!spans.has(key)) spans.set(key, [wall(r.tz, d, r.hours[0]), wall(r.tz, d, r.hours[1])]);
    return spans.get(key);
  }
  function nextOn(r, t) {
    let d = dayOf(r.tz, t);
    for (let i = 0; i < 60; i++, d++) { const s = shift(r, d); if (s && t < s[1]) return Math.max(t, s[0]); }
    return null;
  }
  const desk = tz => ({ tz, days: [0, 1, 2, 3, 4], hours: [8, 18], away: [] });
  function due(t, left, tz) {
    const r = desk(tz);
    for (let d = dayOf(tz, t); ; d++) {
      const s = shift(r, d);
      if (s && t < s[1]) { t = Math.max(t, s[0]); if (left <= s[1] - t) return t + left; left -= s[1] - t; }
    }
  }
  function deskMinutes(a, b, tz) {
    const r = desk(tz); let n = 0;
    for (let d = dayOf(tz, a), last = dayOf(tz, b); d <= last; d++) { const s = shift(r, d); if (s) n += Math.max(0, Math.min(b, s[1]) - Math.max(a, s[0])); }
    return n;
  }

  // ---------- one lead ----------
  const cmp = (a, b) => { for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i] < b[i] ? -1 : 1; return 0; };
  function assign(lead, plan, load, given, t) {
    const reps = plan.reps, look = {};
    for (const k in reps) {
      const r = reps[k], d = dayOf(r.tz, t), on = nextOn(r, t), n = load[k] || 0;
      const state = k === lead.not_rep ? "passed over" : isAway(r, d) ? "away until " + backOn(r, d) : n >= r.capacity ? `full: ${n} of ${r.capacity} open`
        : on === null || on > lead.due ? "starts after this lead is due" : "free";
      const free = state === "free";
      look[k] = { rep: k, ok: free || state === "starts after this lead is due", late: !free, why: state,
        sort: [free ? 0 : 1, free ? 0 : on || 1e10, (given[k] || 0) / r.share, n, k] };
    }
    const pick = (rep, why) => ({ owner: rep, reason: why, considered: Object.values(look).map(v => ({ rep: v.rep, ok: v.rep === rep,
      why: v.rep === rep ? why : v.why !== "free" || [lead.terr, "ALL"].includes(reps[v.rep].territory) ? v.why : "covers " + reps[v.rep].territory })) });
    const own = lead.account, ownAway = own in look && look[own].why.startsWith("away");
    if (own in look && own !== lead.not_rep && !ownAway) return pick(own, "existing account: goes to the account owner");
    if (lead.company in look && look[lead.company].ok) return pick(lead.company, "same company as an earlier lead: same owner");
    if (lead.hot && plan.rules.hot_to_senior) for (const k in reps) if (reps[k].senior && look[k].ok && !look[k].late) return pick(k, "hot lead: senior rep");
    const by = f => Object.values(look).filter(f).sort((a, b) => cmp(a.sort, b.sort));
    const local = by(v => reps[v.rep].territory === lead.terr), able = local.filter(v => v.ok), cover = ownAway ? `, ${reps[own].name} is away` : "";
    if (able.length && (!able[0].late || !plan.rules.help_across)) return pick(able[0].rep, `${lead.terr} territory, ${able[0].late ? "first to start" : "next in turn"}${cover}`);
    if (plan.rules.help_across) {
      const rest = by(v => v.ok && !v.late);
      if (rest.length) return pick(rest[0].rep, `nobody in ${lead.terr || "this territory"} is free before it is due${cover}`);
      if (able.length) return pick(able[0].rep, `${lead.terr} territory, first to start${cover}`);
    }
    if (!local.length) {
      const f = plan.fallback, where = lead.terr || "this country";
      return look[f].ok ? pick(f, `no rep covers ${where}: fallback owner${cover}`) : pick(null, `no rep covers ${where} and the fallback owner is full: waiting in the queue`);
    }
    return pick(null, local.some(v => v.why.startsWith("full")) ? `every ${lead.terr} rep is at capacity: waiting in the queue` : `nobody in ${lead.terr} can take it: waiting in the queue`);
  }

  // ---------- the next hours ----------
  function lane(rep, items, t, work) {
    return [...items].sort((a, b) => cmp([a.due, a.id], [b.due, b.id])).map(i => {
      const on = t === null ? null : nextOn(rep, t);
      t = on === null ? null : on + work;
      return [i, on, t];
    });
  }
  const inTime = rows => rows.filter(([i, , done]) => done !== null && done <= i.due).length;
  function rescue(items, plan, load, t, work, top = 8) {
    const reps = plan.reps, ks = Object.keys(reps), mine = {}, lanes = {}, moves = [], sum = () => ks.reduce((n, k) => n + inTime(lanes[k]), 0);
    const times = () => Object.fromEntries(ks.flatMap(k => lanes[k].map(([i, , done]) => [i.id, done])));
    load = { ...load };
    for (const k of ks) { mine[k] = items.filter(i => i.owner === k); lanes[k] = lane(reps[k], mine[k], t, work); }
    const before = times(), now = sum(), openTo = ks.filter(k => !isAway(reps[k], dayOf(reps[k].tz, t)));
    while (moves.length < top) {
      let best = null; const ends = times();
      for (const a of ks) for (const i of mine[a]) {
        if (i.fixed || i.due <= t || moves.some(m => m.id === i.id)) continue;
        const left = inTime(lane(reps[a], mine[a].filter(x => x !== i), t, work)) - inTime(lanes[a]);
        for (const b of openTo) {
          if (b === a || (load[b] || 0) >= reps[b].capacity || !(plan.rules.help_across || [i.terr, "ALL"].includes(reps[b].territory))) continue;
          const rows = lane(reps[b], [...mine[b], i], t, work), gain = left + inTime(rows) - inTime(lanes[b]), done = rows.find(r => r[0] === i)[2], key = [-gain, +(ends[i.id] !== null && ends[i.id] <= i.due), done, i.id, b];
          if (gain > 0 && done !== null && (!best || cmp(key, best[0]) < 0)) best = [key, i, a, b];
        }
      }
      if (!best) break;
      const [, i, a, b] = best;
      mine[a] = mine[a].filter(x => x !== i); mine[b] = [...mine[b], i];
      if (i.lead) { load[a] = (load[a] || 0) - 1; load[b] = (load[b] || 0) + 1; }
      for (const k of [a, b]) lanes[k] = lane(reps[k], mine[k], t, work);
      moves.push({ id: i.id, from: a, to: b });
    }
    const after = times();
    for (const m of moves) Object.assign(m, { before: before[m.id], after: after[m.id] });
    return { total: Object.keys(before).length, now, after: sum(), moves };
  }

  // ---------- a month again ----------
  function simulate(plan, arrivals, targets) {
    const reps = plan.reps, zero = () => Object.fromEntries(Object.keys(reps).map(k => [k, 0]));
    const queue = Object.fromEntries(Object.keys(reps).map(k => [k, []])), busy = zero(), load = zero(), given = zero(), done = [], events = [];
    let waiting = [], n = 0;
    const end = arrivals.length ? arrivals[arrivals.length - 1][0] + 30 * DAY : 0;
    function push(t, kind, what) {                 // kept in order of time, then of arrival here
      const e = [t, ++n, kind, what]; let a = 0, b = events.length;
      while (a < b) { const m = (a + b) >> 1; if (cmp(events[m], e) > 0) a = m + 1; else b = m; }
      events.splice(a, 0, e);
    }
    function wake(rep, t) {
      if (busy[rep] || !queue[rep].length) return;
      const on = nextOn(reps[rep], t);
      if (on !== null) { busy[rep] = 1; push(on, "start", rep); }
    }
    function place(i, t) {
      const [at, terr, hot, , account] = arrivals[i], d = due(at, targets[hot ? 0 : 1], CLOCK[terr] || "UTC");
      const rep = assign({ terr, hot, due: Math.max(d, t), account }, plan, load, given, t).owner;
      if (rep === null) return false;
      load[rep]++; given[rep]++; queue[rep].push([hot ? 0 : 1, d, i]); wake(rep, t);
      return true;
    }
    arrivals.forEach((a, i) => push(a[0], "lead", i));
    while (events.length) {
      const [t, , kind, what] = events.pop();
      if (t > end) break;
      if (kind === "lead") { if (!place(what, t)) waiting.push(what); }
      else if (kind === "start") { const item = queue[what].sort(cmp).shift(); push(t + arrivals[item[2]][3], "done", [what, item[2]]); }
      else {
        const [rep, i] = what;
        busy[rep] = 0; load[rep]--;
        done.push([i, rep, deskMinutes(arrivals[i][0], t, CLOCK[arrivals[i][1]] || "UTC")]);
        waiting = waiting.filter(w => !place(w, t));
        wake(rep, t);
      }
    }
    const num = (a, b) => a - b, inTime = ([i, , m]) => m <= targets[arrivals[i][2] ? 0 : 1];
    const hot = done.filter(x => arrivals[x[0]][2]).map(x => x[2]).sort(num), rest = done.filter(x => !arrivals[x[0]][2]).map(x => x[2]).sort(num);
    const q = (xs, p) => xs.length ? xs[Math.min(xs.length - 1, Math.floor(xs.length * p))] : null;
    return { leads: arrivals.length, answered: done.length, inside: done.filter(inTime).length, hot_inside: hot.filter(m => m <= targets[0]).length, hot: hot.length,
      hot_median: q(hot, 0.5), hot_p90: q(hot, 0.9), rest_median: q(rest, 0.5), rest_p90: q(rest, 0.9),
      by_rep: Object.fromEntries(Object.keys(reps).map(k => [k, { leads: given[k], inside: done.filter(x => x[1] === k && inTime(x)).length }])) };
  }
  function change(plan, c) {
    const p = structuredClone(plan);
    if (c.kind === "rule") p.rules[c.rule] = c.to; else p.reps[c.rep][c.kind] = c.to;
    return p;
  }
  function options(plan, arrivals, targets, top = 4) {
    const base = simulate(plan, arrivals, targets).inside, tries = Object.keys(plan.rules).sort().map(k => ({ kind: "rule", rule: k, to: !plan.rules[k] }));
    for (const k of Object.keys(plan.reps).sort()) {
      const [a, b] = plan.reps[k].hours;
      for (const d of [-2, -1, 1, 2]) if (a + d >= 0 && b + d <= 24) tries.push({ kind: "hours", rep: k, to: [a + d, b + d] });
      tries.push({ kind: "capacity", rep: k, to: plan.reps[k].capacity + 2 });
    }
    const out = tries.map(c => { const r = simulate(change(plan, c), arrivals, targets); return { ...c, inside: r.inside, gain: r.inside - base, hot_inside: r.hot_inside }; })
      .filter(o => o.gain >= 3).sort((a, b) => b.gain - a.gain);
    const seen = new Set();
    return out.filter(o => { const k = o.kind + (o.rep || o.rule); return !seen.has(k) && seen.add(k); }).slice(0, top);
  }
  return { check, numbers, fold, company, deskMinutes, lane, rescue, assign, simulate, options, change, shift, nextOn, dayOf, isAway, iso, offset, setHolidays: h => { HOLIDAYS = new Set(h); spans.clear(); } };
})();
if (typeof module !== "undefined") module.exports = Rules;
