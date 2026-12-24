// ---------- pieces ----------
const ic = (n, small) => `<svg class="i${small ? " s" : ""}" aria-hidden="true"><use href="#i-${n}"/></svg>`;
const btn = (label, fn, a = "", cls = "", off = "", icon = "") => `<button type="button" class="btn ${cls}" data-do="${fn}" data-a="${esc(a)}"${off ? ` disabled title="${esc(off)}"` : ""}>${icon ? ic(icon) : ""}${esc(label)}</button>`;
const badge = (text, tone = "", icon = "") => `<span class="badge ${tone}">${icon ? ic(icon, 1) : ""}${esc(text)}</span>`;
const chip = (icon, text, as = "h2") => `<${as} class="chip"><span class="coin">${ic(icon)}</span>${esc(text)}</${as}>`;
const cardHead = (icon, text, end = "") => `<div class="card-head">${chip(icon, text)}${end}</div>`;
const initials = n => (n || "?").split(/[\s@.]+/).filter(Boolean).slice(0, 2).map(w => Array.from(w)[0].toUpperCase()).join("");
const avatar = (name, small) => `<span class="avatar${small ? " sm" : ""}" aria-hidden="true">${esc(initials(name))}</span>`;
const TERM = { saas: "SaaS", vp: "VP" }, term = s => TERM[s] || cap(s);
const cap = s => s ? Array.from(s)[0].toUpperCase() + Array.from(s).slice(1).join("") : "";
const bar = (share, mark, over) => `<span class="track${over ? " over" : ""}"><i data-w="${Math.max(0, Math.min(1, share || 0))}"></i>${mark == null ? "" : `<u data-x="${mark}"></u>`}</span>`;
function ring(share, text, size = 44, cold, label = "") {
  const w = size > 80 ? 13 : 4.5, r = (size - w) / 2, c = size / 2, v = Math.round(Math.max(0, Math.min(1, share)) * 100);
  return `<span class="ring${size > 80 ? " big" : ""}${cold ? " cold" : ""}"${label ? ` role="img" aria-label="${esc(label)}"` : ""}><svg width="${size}" height="${size}" aria-hidden="true"><circle cx="${c}" cy="${c}" r="${r}" stroke-width="${w}"/>${v ? `<circle cx="${c}" cy="${c}" r="${r}" stroke-width="${w}" pathLength="100" stroke-dasharray="${v} 100"/>` : ""}</svg><b>${text}</b></span>`;
}
const opts = (list, v) => list.map(([k, t]) => `<option value="${esc(k)}"${String(k) === String(v) ? " selected" : ""}>${esc(t)}</option>`).join("");
const reps = () => Object.keys(S.team.plan.reps).map(k => [k, user(k)]);
const link = id => lead(id) ? `<a href="#lead/${esc(id)}">${esc(full(lead(id)))}</a>` : esc(id);
const seg = (label, list, on, does) => `<div class="seg" role="group" aria-label="${label}">${list.map(([k, t]) => `<button type="button" data-do="${does}" data-a="${esc(k)}" aria-pressed="${String(k) === String(on)}">${esc(t)}</button>`).join("")}</div>`;
const empty = (icon, title, more = "") => `<div class="empty"><span class="coin">${ic(icon)}</span><h2>${title}</h2>${more}</div>`;
const head = (title, end = "", sub = "") => `<div class="head"><div class="grow"><h1 class="title">${title}</h1>${sub ? `<p>${sub}</p>` : ""}</div>${end}</div>`;
const check = (tone, text) => `<li class="${tone}"><span>${ic(tone === "no" ? "x" : tone === "hold" ? "clock" : "check")}</span><span>${esc(text)}</span></li>`;
const statusTone = t => /^(In sequence|Approved|Booked a meeting|Completed)$/.test(t) ? "good" : /^(To approve|Replied)$/.test(t) ? "accent" : /^(Needs an edit|No owner yet|Paused|Asked for later)/.test(t) ? "warn" : /^(Bounced|Unsubscribed|Do not contact)$/.test(t) ? "bad" : "";
const statusBadge = l => badge(leadStatus(l), statusTone(leadStatus(l)));
const timeBadge = (x, brief) => badge(brief && x.left <= -120 ? "Late" : left(x), x.left < 0 ? "bad" : x.left <= 15 ? "warn" : "", x.left < 0 ? "triangle-alert" : "");

function curve(pts) {                              // a smooth line through the points that never overshoots them
  let d = `M${pts[0][0]} ${pts[0][1]}`;
  for (let i = 1; i < pts.length; i++) { const [a, b] = pts[i - 1], [x, y] = pts[i], m = (a + x) / 2; d += `C${m} ${b} ${m} ${y} ${x} ${y}`; }
  return d;
}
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
  return `<section class="card">${cardHead("history", "History")}<ul class="hist">${rows.sort((a, b) => a[0] < b[0] ? 1 : -1).map(r => { const by = S.users[r[3]] && r[3] !== "forms" ? first(r[3]) : "", more = [r[2], by].filter(Boolean).join(", "); return `<li><span>${esc(r[1])}${more ? `<small class="sub"><br>${esc(cap(more))}</small>` : ""}</span><time>${esc(short(r[0]))}</time></li>`; }).join("")}</ul></section>`;
}
const score = l => `<section class="card"><div class="card-head">${chip("target", "Score")}${l.score.hot ? `<span class="end">${badge("Hot", "warn", "flame")}</span>` : ""}</div><div class="stack">
  <div class="who">${ring(l.score.score / 100, l.score.score, 56, !l.score.hot)}<div><b>${l.score.hot ? "Answer first" : l.score.score >= S.icp.qualify_threshold ? "Qualified" : "Below the bar"}</b><small>Hot from ${S.icp.hot_threshold}</small></div></div>
  <ul class="pts">${l.score.parts.map(p => `<li><span>${esc(cap(p.label).replace(/\b(saas|vp)\b/g, m => TERM[m]))}</span>${bar(p.points / 20)}<span class="r">${p.points}</span></li>`).join("")}${(l.score.disqualified || []).map(d => `<li class="late">${esc(d)}</li>`).join("")}</ul></div></section>`;
function owner(l) {
  const c = (l.route.considered || []).filter(x => !x.ok), sug = l.escalated?.suggest;
  return `<section class="card stack">${`<div class="who">${avatar(l.route.owner ? user(l.route.owner) : "?")}<div><b>${l.route.owner ? esc(user(l.route.owner)) : "No owner"}</b><small>${esc(cap(l.route.reason))}</small></div></div>`}
  ${sug && l.route.owner !== sug.rep && OPEN.includes(l._status) && can("lead.reassign") ? btn(`Give to ${first(sug.rep)}`, "reassign", l.id + "|" + sug.rep, "", "", "hand-helping") : ""}
  ${l.route.owner && can("lead.reassign") ? `<label><span class="sr">Reassign</span><select data-on="reassign" data-a="${esc(l.id)}">${opts([["", "Reassign to"], ...reps().filter(r => r[0] !== l.route.owner)], "")}</select></label>` : ""}
  ${c.length ? `<details class="more" data-keep="others"><summary>Why not the others</summary><dl class="facts">${c.map(x => `<dt>${esc(first(x.rep))}</dt><dd>${esc(cap(x.why))}</dd>`).join("")}</dl></details>` : ""}</section>`;
}
function gate(l) {
  const g = S.desk[l.id]?.gate; if (!g) return "";
  const bad = g.checks.filter(c => !c.ok), good = g.checks.filter(c => c.ok && c.rule !== "approved"), need = g.checks.some(c => c.rule === "consent" && !c.ok);
  return `<section class="card"><div class="card-head">${chip(g.verdict === "block" ? "shield-ban" : "shield-check", "Send check")}<span class="end">${g.verdict === "block" ? badge("Blocked", "bad") : g.verdict === "hold" ? badge("Held", "warn") : badge("Clear", "good")}</span></div><div class="stack">
  ${bad.length ? `<ul class="checks">${bad.map(c => check(c.does === "block" ? "no" : "hold", c.why)).join("")}</ul>` : ""}${g.verdict === "hold" ? `<p class="wait">Would leave ${esc(when(g.until))} UTC</p>` : ""}
  ${need ? `<form data-send="consent" data-a="${esc(l.id)}" class="stack"><label class="field"><span>How did they opt in?</span><input name="how" required minlength="3" maxlength="200"></label><button class="btn"${mine(l.route.owner) && can("sequence.edit") ? "" : " disabled"}>Record opt-in</button></form>` : ""}
  <details class="more" data-keep="checks"><summary>${good.length} checks pass</summary><ul class="checks">${good.map(c => check("", c.why)).join("")}</ul></details></div></section>`;
}
function facts(l) {
  const e = l.enrichment || {}, val = v => Array.isArray(v) ? v.join(", ") : v;
  return `<section class="card">${cardHead("building-2", "Company")}<dl class="facts"><dt>Email</dt><dd>${esc(l.lead.email).replace("@", "<wbr>@")}</dd>${l.lead.phone ? `<dt>Phone</dt><dd>${esc(l.lead.phone)}</dd>` : ""}${Object.entries(e).filter(([, v]) => v && v.value !== "" && v.value != null && String(v.value)).map(([k, v]) => `<dt>${esc(FACT[k] || k)}</dt><dd title="${esc(v.source)}">${esc(val(v.value))}</dd>`).join("")}<dt>Source</dt><dd>${esc(l.lead.sources.join(", "))}${l.lead.page ? `, ${esc(l.lead.page)} page` : ""}</dd></dl>
  ${(l.merge_reasons || []).map(m => `<p class="sub">${esc(m)}</p>`).join("")}</section>`;
}

// ---------- overview ----------
const STAGES = ["Arrived", "Qualified", "Contacted", "Replied", "Interested"];
function depth(l) {                                // how far a lead got
  if (["disqualified", "nurture"].includes(l._status)) return 0;
  if (!seqOf(l.id)?.steps.some(s => s.state === "sent")) return 1;
  const rs = S.replies.filter(r => r.lead === l.id), met = /booked a meeting/.test(seqOf(l.id).state);
  return met || rs.some(r => r.kind === "answer" && r.sure) ? 4 : rs.length ? 3 : 2;
}
const fromWeb = l => l.batch === "forms", chosen = () => S.leads.filter(l => ui.from === "" || fromWeb(l) === (ui.from === "web"));
function funnel(rows) {
  const n = STAGES.map((_, i) => rows.filter(l => depth(l) >= i).length), max = Math.max(...n, 1), H = 178, half = v => v ? Math.max(4, v / max * (H / 2 - 12)) : 1.5;
  const shape = k => { const up = [[0, 0]], w = 200; up.length = 0; n.forEach((v, i) => up.push([i * w + (i ? 34 : 0), H / 2 - half(v) * k], [i * w + w - 34 + (i === 4 ? 34 : 0), H / 2 - half(v) * k])); return curve(up) + "L" + curve(up.map(([x, y]) => [x, H - y]).reverse()).slice(1) + "Z"; };
  return `<section class="card">${cardHead("funnel", "Lead funnel", `<span class="end">${seg("Which leads", [["", "All"], ["web", "Web"], ["import", "Imports"]], ui.from, "from")}</span>`)}
  <div class="stages">${n.map((v, i) => `<a href="#leads" data-do="stage" data-a="${i}" data-tip="${esc(`${v} ${STAGES[i].toLowerCase()}`)}"><span>${STAGES[i]}</span><b>${v}</b>${i && n[i - 1] ? `<em>${badge(Math.round(v / n[i - 1] * 100) + "%", "accent")}</em>` : ""}</a>`).join("")}
  <svg class="flow" viewBox="0 0 1000 ${H}" preserveAspectRatio="none" aria-hidden="true"><path d="${shape(1.12)}" fill="url(#flow)" opacity=".22"/><path d="${shape(1)}" fill="url(#flow)"/></svg></div></section>`;
}
function nextUp(list) {
  const x = list[0];
  if (!x) return `<section class="card hero next"><span>${badge("All clear", "", "check")}</span><h2>Nothing is waiting</h2><p>New leads and replies appear here by themselves.</p></section>`;
  const l = x.lead;
  return `<section class="card hero next"><span>${badge(x.tag, "", x.type === "reply" ? "reply" : l.score.hot ? "flame" : "user-round")}</span><h2>${esc(full(l))}</h2><p>${esc([l.lead.title, l.lead.company].filter(Boolean).join(", "))}</p><p class="quote"><span>${esc(x.type === "reply" ? x.r.text : l.lead.message || textOf(x).body.split("\n").find((s, i) => i && s.trim()) || "")}</span></p>
  <p class="big">${esc(x.left < 0 ? "Late" : x.left <= 60 ? `${x.left} min left` : `Due ${short(x.due)}`)}</p><div class="row"><a class="btn" href="#desk/${esc(x.id)}">${x.type === "reply" ? "Answer" : "Open draft"}${ic("arrow-right")}</a>${x.left < 0 ? `<span>since ${esc(short(x.due))}</span>` : ""}</div></section>`;
}
const REGION = { EMEA: "Europe", NA: "Americas", APAC: "Asia Pacific", ALL: "All regions", "": "Elsewhere" };
const localHour = (r, t = now()) => { const m = (t / MIN + Rules.offset(r.tz, Math.floor(t / MIN))) % 1440; return (m + 1440) % 1440 / 60; };
function onShift(r) {                              // [working now, words]
  const t = Math.floor(now() / MIN), d = Rules.dayOf(r.tz, t), s = Rules.shift(r, d), utc = m => stamp(m * MIN);
  if (s && s[0] <= t && t < s[1]) return [true, `Until ${utc(s[1]).slice(11)}`];
  if (Rules.isAway(r, d)) return [false, "Away"];
  const n = Rules.nextOn(r, t); return [false, n == null ? "Off" : `From ${short(utc(n))}`];
}
function routing(rows) {
  const reps_ = Object.keys(S.team.plan.reps), got = rows.filter(l => l.route?.owner && S.team.plan.reps[l.route.owner]), load = openLoad(), H = reps_.length * 70;
  const from = ["EMEA", "NA", "APAC", ""].map(t => [t, got.filter(l => (terr(l.lead.country) || "") === t)]).filter(f => f[1].length), total = got.length || 1, gap = 18, scale = (H - 24 - gap * (from.length - 1)) / total;
  let y = 12; const ribs = [], nodes = [], names = [], right = {};
  reps_.forEach((k, i) => { const n = got.filter(l => l.route.owner === k).length, h = Math.min(56, n * scale); right[k] = { y: i * 70 + 35 - h / 2, f: n ? h / n : 0 }; if (n) nodes.push([994, right[k].y, h]); });
  for (const [t, ls] of from) {
    const h = ls.length * scale; names.push([t, ls.length, y, h]); nodes.push([0, y, h]);
    for (const k of reps_) for (const hot of [true, false]) {
      const n = ls.filter(l => l.route.owner === k && !!l.score.hot === hot).length; if (!n) continue;
      const a = n * scale, b = n * right[k].f, r = right[k];
      ribs.push(`<path class="rib${hot ? " hot" : ""}" data-tip="${esc(`${REGION[t]} to ${first(k)}: ${n} ${hot ? "hot" : "other"}`)}" d="M6 ${y}C500 ${y} 500 ${r.y} 994 ${r.y}L994 ${r.y + b}C500 ${r.y + b} 500 ${y + a} 6 ${y + a}Z"/>`); y += a; r.y += b;
    }
    y += gap;
  }
  return `<section class="card">${cardHead("split", "Routing", `<span class="legend end"><span><i></i>Hot</span><span><i class="b"></i>Others</span></span>`)}
  ${got.length ? `<div class="routes"><div class="from">${names.map(([t, n, y_, h]) => `<div data-top="${y_}" data-h="${h}"><b>${n}</b><small>${REGION[t]}</small></div>`).join("")}</div>
  <svg viewBox="0 0 1000 ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(names.map(([t, n]) => `${n} leads from ${REGION[t]}`).join(", "))}">${ribs.join("")}${nodes.map(([x, y_, h]) => `<rect class="node" x="${x}" y="${y_}" width="6" height="${h}" rx="2"/>`).join("")}</svg>
  <div class="to">${reps_.map(k => { const r = S.team.plan.reps[k], [on, txt] = onShift(r), n = load[k] || 0; return `<a href="#leads" data-do="whose" data-a="${k}">${avatar(user(k))}<span><b>${esc(user(k))}</b><small><i class="live${on ? " on" : ""}"></i>${esc(txt)}</small></span><span class="load"><small>${n} of ${r.capacity} open</small>${bar(n / (r.capacity || 1), null, n > r.capacity)}</span></a>`; }).join("")}</div></div>` : empty("split", "No lead has an owner yet")}</section>`;
}
function answered(rows) {
  const done = rows.filter(l => l.response_minutes != null && l.sla), good = done.filter(l => l.response_minutes <= l.sla.minutes).length, mid = xs => { xs = xs.map(l => l.response_minutes).sort((a, b) => a - b); return xs.length ? dur(xs[Math.floor(xs.length / 2)]) : "–"; };
  return `<section class="card mid">${cardHead("clock", "Answered in time")}<div class="row fit-row">${ring(done.length ? good / done.length : 0, done.length ? Math.round(good / done.length * 100) + "%" : "–", 132, false, `${good} of ${done.length} in time`)}
  <ul class="delta grow"><li>In time<b>${good} of ${done.length}</b></li><li>Hot, typical wait<b>${mid(done.filter(l => l.score.hot))}</b></li><li>Others<b>${mid(done.filter(l => !l.score.hot))}</b></li></ul></div></section>`;
}
function arrivals() {
  const src = S.team.sample && !DEMO() ? S.leads.map(l => [Math.floor(ms(l.received_at) / MIN), "", l.score.hot]) : S.team.arrivals;
  const days = {}; for (const a of src) { const d = Rules.iso(a[0] / 1440 | 0); (days[d] = days[d] || [0, 0])[0]++; if (a[2]) days[d][1]++; }
  const ds = Object.keys(days).sort().filter(d => (ms(d + "T00:00") / 864e5 + 3) % 7 < 5); if (ds.length < 2) return `<section class="card">${cardHead("trending-up", "Arrivals")}${empty("trending-up", "Not enough days yet")}</section>`;
  const max = Math.max(...ds.map(d => days[d][0])), X = i => i / (ds.length - 1) * 1000, Y = v => 184 - v / max * 164, pts = j => ds.map((d, i) => [X(i), Y(days[d][j])]), up = curve(pts(0));
  return `<section class="card">${cardHead("trending-up", "Arrivals, four weeks", `<span class="legend end"><span><i></i>All</span><span><i class="b"></i>Hot</span></span>`)}
  <div class="chart"><svg viewBox="0 0 1000 190" preserveAspectRatio="none" role="img" aria-label="${ds.length} days, at most ${max} leads a day">${[20, 75, 130, 184].map(y => `<path class="rule" d="M0 ${y}H1000"/>`).join("")}<path class="area" d="${up}L1000 184L0 184Z"/><path class="line b" d="${curve(pts(1))}"/><path class="line" d="${up}"/></svg>
  <div class="hit">${ds.map(d => `<i data-tip="${esc(`${day(d)}\n${days[d][0]} leads, ${days[d][1]} hot`)}"></i>`).join("")}</div></div><div class="axis"><span>${day(ds[0]).slice(4)}</span><span>${day(ds[ds.length >> 1]).slice(4)}</span><span>${day(ds[ds.length - 1]).slice(4)}</span></div></section>`;
}
function waiting() {                               // everything on the desk, for everyone, as the forecast needs it
  const n = {}, out = [], minute = s => Math.floor(ms(s) / MIN), add = (id, l, own, due, isLead) => { n[l.id] = (n[l.id] || 0) + 1; out.push({ id, of: l.id, owner: own, due: minute(due), terr: terr(l.lead.country), lead: isLead, fixed: l.route.reason.startsWith("existing account") }); };
  for (const l of S.leads) if (OPEN.includes(l._status) && l.sla && seqOf(l.id)) add(l.id, l, l.route.owner, l.sla.due, true);
  for (const r of S.replies) if (r._status === "open" && r.sla) add(r.id, lead(r.lead), r.owner, r.sla.due, false);
  for (const i of out) if (n[i.of] > 1) i.fixed = true;
  return out;
}
function rescue() {
  const list = waiting(), t = Math.floor(now() / MIN), p = Rules.rescue(list, S.team.plan, openLoad(), t, +S.settings.handling_minutes || 3);
  for (const m of p.moves) m.lead = list.find(i => i.id === m.id).of;
  return { ...p, list, t };
}
function board() {                                 // each rep's next answers on a time line, before and after the moves
  const p = rescue(); if (!p.total) return "";
  const on = ui.moved && p.moves.length, list = p.list.map(i => { const m = on && p.moves.find(m => m.id === i.id); return m ? { ...i, owner: m.to, moved: true } : i; }), reps_ = S.team.plan.reps, work = +S.settings.handling_minutes || 3;
  const lanes = Object.keys(reps_).map(k => [k, Rules.lane(reps_[k], list.filter(i => i.owner === k), p.t, work)]), ends = lanes.flatMap(([, rows]) => rows.map(r => r[2] - p.t)).filter(m => m > 0 && m <= 120), span = Math.max(30, Math.ceil(Math.max(0, ...ends) / 15) * 15);
  const utc = m => stamp(m * MIN), name = i => full(lead(i.of)), n = on ? p.after : p.now, word = n === p.total ? "Everyone is answered on time" : `${p.total - n} will be late`;
  return `<section class="card board">${cardHead("clock", "Next answers", p.moves.length ? `<span class="end">${seg("Plan", [["", "As it is"], ["1", `With ${p.moves.length} ${p.moves.length === 1 ? "move" : "moves"}`]], on ? "1" : "", "mode")}</span>` : "")}
  <div class="board-in"><div class="stack"><p class="score"><b>${n}</b> of ${p.total} on time${on ? badge(`+${p.after - p.now}`, "good") : ""}</p><p class="${n === p.total ? "ok" : "late"}">${word}</p>
  ${p.moves.length ? `<ul class="moves">${p.moves.map(m => `<li><b>${esc(name(p.list.find(i => i.id === m.id)))}</b><span>${esc(first(m.from))}${ic("arrow-right", 1)}${esc(first(m.to))}</span><small>${m.before == null ? "–" : esc(short(utc(m.before)))} → ${esc(short(utc(m.after)))}</small></li>`).join("")}</ul>${btn(p.moves.length === 1 ? "Make the move" : `Make ${p.moves.length} moves`, "move", "", "go", can("lead.reassign") ? "" : "A sales manager moves leads", "zap")}` : ""}</div>
  <div class="lanes${work / span < 0.045 ? " tiny" : ""}">${lanes.map(([k, rows]) => { const s = Rules.nextOn(reps_[k], p.t), off = s == null ? span : Math.min(span, s - p.t), seen = rows.filter(r => r[2] != null && r[2] - p.t <= span), more = rows.length - seen.length;
    return `<div class="lane"><a class="who" href="#leads" data-do="whose" data-a="${esc(k)}">${avatar(user(k), 1)}<span>${esc(first(k))}</span></a><div class="rail">${off > 0 ? `<i class="off" data-w="${off / span}" data-tip="${esc(first(k))} ${s == null ? "is away" : `starts ${esc(short(utc(s)))}`}"></i>` : ""}${seen.map(([i, a, d]) => `<a class="blk${d > i.due ? " late" : ""}${i.moved ? " moved" : ""}" href="#desk/${esc(i.id)}" data-x="${(a - p.t) / span}" data-w="${(d - a) / span}" data-tip="${esc(`${name(i)}\nAnswered ${short(utc(d))}, due ${short(utc(i.due))}`)}" aria-label="${esc(`${name(i)}, answered ${short(utc(d))}, due ${short(utc(i.due))}`)}"><span>${esc(initials(name(i)))}</span></a>`).join("")}</div><small>${more ? `${more} later` : ""}</small></div>`; }).join("")}
  <div class="lane ticks"><span></span><div class="rail">${[0, 1, 2, 3].map(i => `<span data-x="${i / 3}">${utc(p.t + Math.round(span * i / 3)).slice(11)}</span>`).join("")}</div><small></small></div>
  <div class="legend"><span><i></i>On time</span><span><i class="l"></i>Late</span><span><i class="o"></i>Off shift</span></div></div></div></section>`;
}
function home() {
  const list = items(), rows = chosen(), idle = S.leads.filter(l => l._status === "queued").length, c = S.conflicts.filter(c => c._status === "open").length, dead = S.jobs.filter(j => j.status === "dead").length, more = list.slice(1, 6);
  return `${head("Overview", "", `${esc(cap(day(stamp())))}, ${stamp().slice(11)} UTC`)}
  <div class="grid wide fit">${funnel(rows)}${nextUp(list)}</div>
  ${board()}
  <div class="grid wide fit">${routing(rows)}<section class="card flush">${cardHead("list-checks", "Needs you", list.length ? `<a class="btn sm plain end" href="#desk">All ${list.length}</a>` : "")}<div class="list">${more.map(x => `<a class="item" href="#desk/${esc(x.id)}">${avatar(full(x.lead))}<span class="grow"><b>${esc(full(x.lead))}</b><br><small>${esc(x.tag)}</small></span>${timeBadge(x)}</a>`).join("")}
  ${idle ? `<a class="item" href="#leads" data-do="status" data-a="queued"><span class="avatar">${ic("user-round")}</span><span class="grow"><b>No owner yet</b><br><small>Everyone was full</small></span>${badge(idle, "warn")}</a>` : ""}${c ? `<a class="item" href="#crm"><span class="avatar">${ic("refresh-cw")}</span><span class="grow"><b>CRM conflicts</b><br><small>Changed on both sides</small></span>${badge(c, "accent")}</a>` : ""}${dead ? `<a class="item" href="#admin/jobs"><span class="avatar">${ic("triangle-alert")}</span><span class="grow"><b>Failed jobs</b></span>${badge(dead, "bad")}</a>` : ""}${more.length || c || dead || idle ? "" : `<p class="none">Nothing else</p>`}</div></section></div>
  <div class="grid wide rev fit">${answered(rows)}${arrivals()}</div>`;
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
  return `<ul class="checks">${bad.length ? bad.map(b => check("no", cap(b))).join("") : check("", "Draft passes its checks")}</ul>${off && !bad.length ? `<p class="muted">${esc(off)}</p>` : ""}
  <div class="row apart"><button type="button" class="btn go" data-do="send" data-a="${esc(x.id)}"${off ? " disabled" : ""}>${ic("send")}${label}</button>
  ${x.type === "reply" ? btn("No answer needed", "dismiss", x.id, "plain", my && can(act) ? "" : "Not yours") : btn("Stop sequence", "stop", x.id, "plain", can("sequence.stop") && (my || can("sequence.stop_any")) ? "" : "Not yours")}</div>`;
}
function composer(x) {
  const t = textOf(x), slots = x.type === "reply" && x.r.kind !== "wrong_person" ? S.desk[x.id]?.slots?.[x.owner] || [] : [], ro = mine(x.owner) && can("sequence.edit") ? "" : " readonly", rest = x.type === "lead" ? seqOf(x.id).steps.slice(1) : [], days = rest.length ? later(x.id) : [];
  return `<section class="card" aria-label="Answer">${cardHead("pencil", x.type === "reply" ? "Your answer" : "First email")}<div class="stack"><label class="field"><span>Subject</span><input id="subject" data-in="subject" value="${esc(t.subject)}" maxlength="200"${ro}></label>
  <label class="field"><span>Message</span><textarea id="body" data-in="body" rows="${Math.min(16, Math.max(9, t.body.split("\n").length + 2))}" maxlength="5000"${ro}>${esc(t.body)}</textarea></label>
  ${slots.length && !ro ? `<fieldset class="times"><legend class="sr">Times to offer</legend>${slots.map((s, i) => `<label><input type="checkbox" data-on="slot" data-a="${i}"${t.body.includes(s.text) ? " checked" : ""}>${esc(s.text)}</label>`).join("")}</fieldset>` : ""}
  <div id="verdict" class="stack">${verdict(x)}</div>
  ${rest.length ? `<details class="more" data-keep="rest"><summary>Follow-ups ${days.map(d => day(d)).join(" and ")}</summary><div class="stack">${rest.map(s => `<div class="well mail"><b>${esc(s.subject)}</b>\n${esc(s.body)}</div>`).join("")}</div></details>` : ""}</div></section>`;
}
function readAs(r) {
  const off = !mine(r.owner) || !can("reply.handle") || r.answer, k = ui.show.kind?.id === r.id ? ui.show.kind.kind : null;
  return `<div class="stack"><div class="kinds" role="group" aria-label="What the reply means">${Object.entries(KIND).map(([v, t]) => `<button type="button" data-do="kind" data-a="${esc(r.id)}|${v}" aria-pressed="${k ? k === v : r.sure && r.kind === v}"${off ? " disabled" : ""}>${t}</button>`).join("")}</div>
  ${k ? `<form class="row well" data-send="kind" data-a="${esc(r.id)}|${k}"><label class="field grow"><span>${k === "away" ? "Back on" : "Write again on"}</span><input type="date" name="until" required min="${stamp(now() + 864e5).slice(0, 10)}" value="${esc(r.until || "")}"></label><button class="btn go">Save</button>${btn("Cancel", "kind", "", "plain")}</form>` : ""}</div>`;
}
function referral(r) {
  const n = (r.referral?.name || "").split(" ");
  return `<section class="card" aria-label="Answer">${cardHead("user-plus", "Add the person they named")}<form data-send="refer" data-a="${esc(r.id)}" class="stack"><div class="pair"><label class="field"><span>First name</span><input name="first_name" required maxlength="80" value="${esc(n[0])}"></label><label class="field"><span>Last name</span><input name="last_name" maxlength="80" value="${esc(n.slice(1).join(" "))}"></label></div>
  <label class="field"><span>Email</span><input name="email" type="email" required maxlength="254" value="${esc(r.referral?.email || "")}"></label><label class="field"><span>Job title</span><input name="title" maxlength="100"></label>
  <div class="row apart"><button class="btn go"${mine(r.owner) && can("reply.handle") ? "" : " disabled"}>${ic("user-plus")}Add as a lead</button>${btn("Leave it", "dismiss", r.id, "plain", mine(r.owner) && can("reply.handle") ? "" : "Not yours")}</div></form></section>`;
}
function queue(list, on) {
  const lanes = LANES.map(() => []); for (const x of list) lanes[LANES.findIndex(l => l[1](x))].push(x);
  return `<section class="card flush queue" role="navigation" aria-label="Waiting, by time left"><div class="card-head">${chip("inbox", "Waiting")}<span class="end">${badge(list.length)}</span></div><div>${LANES.map(([t], i) => lanes[i].length ? `<h3><span>${t}</span><span>${lanes[i].length}</span></h3>${lanes[i].map(x => `<a class="pick" href="#desk/${esc(x.id)}"${x.id === on ? ' aria-current="true"' : ""}>${avatar(full(x.lead))}<span><b>${esc(full(x.lead))}</b><small>${esc(x.tag)}${can("sequence.approve_any") ? `, ${esc(first(x.owner))}` : ""}</small></span>${timeBadge(x, 1)}</a>`).join("")}` : "").join("")}</div></section>`;
}
function desk(open) {
  const list = items(), x = list.find(i => i.id === ui.sel) || list[0];
  if (!x) return head("Desk") + `<section class="card">${empty("check", "Nothing is waiting", `<p class="muted">New leads and replies appear here by themselves.</p>`)}</section>`;
  ui.sel = x.id;
  const l = x.lead, r = x.r, last = r && [...seqOf(l.id)?.steps || []].reverse().find(s => s.state === "sent");
  return `<h1 class="sr">Desk</h1><div class="desk${open ? " open" : ""}">${queue(list, x.id)}
  <div class="stack"><a class="btn sm back" href="#desk">${ic("arrow-left")}Waiting</a><section class="card stack" aria-label="Lead"><div class="row"><div class="who grow">${avatar(full(l))}<div><h2><a href="#lead/${esc(l.id)}">${esc(full(l))}</a></h2><small>${esc([l.lead.title, l.lead.company, l.lead.country].filter(Boolean).join(", "))}</small></div></div>${timeBadge(x)}</div>
  ${r ? `<div class="said">${marked(r)}</div>${readAs(r)}<p class="sub">${r.sure ? esc(r.effect) : "The sequence waits until you choose"}</p>` : l.lead.message ? `<div class="said">${esc(l.lead.message)}</div>` : `<p class="muted">${l.lead.page ? `Came from the ${esc(l.lead.page)} page, no message` : "No message"}</p>`}
  ${last ? `<details class="more" data-keep="last"><summary>Our last email</summary><div class="well mail"><b>${esc(last.subject)}</b>\n${esc(last.body)}</div></details>` : ""}</section>
  ${r?.kind === "wrong_person" && r.sure ? referral(r) : composer(x)}</div>
  <div class="stack details" aria-label="Details">${x.type === "lead" ? gate(l) : ""}${owner(l)}${score(l)}${x.type === "lead" ? "" : facts(l)}${past(l.id)}</div></div>`;
}

// ---------- leads ----------
const PAGE = 20;
function leads() {
  const f = ui.leads, q = f.q.toLowerCase().trim(), rows = S.leads.filter(l => (!f.owner || l.route.owner === f.owner) && (!f.status || l._status === f.status) && (!f.stage || depth(l) >= f.stage) && (!q || [full(l), l.lead.company, l.lead.email, l.lead.title].join(" ").toLowerCase().includes(q))).sort((a, b) => b.received_at < a.received_at ? -1 : 1);
  const some = Object.entries(STATUS).filter(([k]) => k === f.status || S.leads.some(l => l._status === k)), cut = rows.slice(0, f.show || PAGE);
  return `${head("Leads", btn("Export CSV", "export", "leads", "", can("export") ? "" : `${role()} can't export`, "download"))}
  <div class="row"><div class="search grow">${ic("search")}<input type="search" id="q" data-in="q" placeholder="Name, company or email" aria-label="Search leads" value="${esc(f.q)}"></div><div class="narrow"><select data-on="filter" data-a="stage" aria-label="Stage">${opts([["", "Any stage"], ...STAGES.map((s, i) => [i, s]).slice(1)], f.stage)}</select></div><div class="narrow"><select data-on="filter" data-a="owner" aria-label="Owner">${opts([["", "Any owner"], ...reps()], f.owner)}</select></div></div>
  <section class="card flush"><div class="card-head">${seg("Status", [["", "All"], ...some], f.status, "status")}<span class="muted small end">${rows.length} of ${S.leads.length}</span></div>
  ${rows.length ? `<table class="fold"><thead><tr><th>Lead</th><th>Company</th><th>Score</th><th>Status</th><th>Owner</th><th class="hide-m">Emails</th><th class="r">Arrived</th></tr></thead><tbody>${cut.map(l => { const q = seqOf(l.id), next = q && LIVESEQ.includes(q._status) ? q.steps.find(s => s.state === "scheduled") : null, sent = q ? q.steps.filter(s => s.state === "sent").length : 0; return `<tr><td><div class="who">${avatar(full(l))}<div><a href="#lead/${esc(l.id)}"><b>${esc(full(l))}</b></a><small>${esc(l.lead.title)}</small></div></div></td><td class="off">${esc(l.lead.company)}<small>${esc(l.lead.country)}</small></td><td class="off">${ring(l.score.score / 100, l.score.score, 42, !l.score.hot)}</td><td>${statusBadge(l)}</td><td class="off">${l.route.owner ? `<div class="who">${avatar(user(l.route.owner), 1)}<span>${esc(first(l.route.owner))}</span></div>` : `<span class="muted">–</span>`}</td><td class="off hide-m">${q ? `<span class="steps" role="img" aria-label="${sent} of ${q.steps.length} sent">${q.steps.map(s => `<i class="${s.state === "sent" || s.state === "failed" ? s.state : s === next ? "next" : ""}"></i>`).join("")}</span>` : `<span class="muted">–</span>`}</td><td class="off r nw muted">${esc(short(l.received_at))}</td></tr>`; }).join("")}</tbody></table>${rows.length > cut.length ? `<div class="none">${btn(`Show ${Math.min(PAGE, rows.length - cut.length)} more`, "more")}</div>` : ""}` : S.leads.length ? empty("search", "No lead matches", btn("Clear filters", "clear")) : empty("users", "No leads yet")}</section>`;
}
const STEP = { sent: "Sent", scheduled: "Waits until", queued: "Leaving now", cancelled: "Cancelled", failed: "Not delivered" };
function leadPage(id) {
  const l = lead(id); if (!l) return head("Leads") + `<section class="card">${empty("search", "No such lead", `<a class="btn" href="#leads">All leads</a>`)}</section>`;
  const q = seqOf(id), rs = S.replies.filter(r => r.lead === id), it = items().find(x => x.id === id || x.r?.lead === id), sup = S.suppressions.find(s => s._status === "active" && [l.lead.email, dom(l.lead.email)].includes(s.value));
  const live = q && LIVESEQ.includes(q._status), msg = (icon, tone, title, end, body) => `<div class="msg ${tone}"><span class="dot">${ic(icon)}</span><div class="stack tight"><div class="row apart"><h3>${title}</h3>${end}</div>${body}</div></div>`;
  return `<div class="head"><a class="btn sq" href="#leads" aria-label="All leads">${ic("arrow-left")}</a>${avatar(full(l))}<div class="grow"><h1>${esc(full(l))}</h1><p>${esc([l.lead.title, l.lead.company, l.lead.country].filter(Boolean).join(", "))}</p></div>${statusBadge(l)}
  ${live ? btn("Stop sequence", "stop", id, "", can("sequence.stop") && (mine(q.owner) || can("sequence.stop_any")) ? "" : "Not yours", "ban") : ""}${sup ? btn("Allow contact again", "lift", sup.id, "", can("suppress.lift") ? "" : `${role()} can't change this`, "undo-2") : btn("Do not contact", "dnc", l.lead.email, "", can("suppress.add") ? "" : `${role()} can't change this`, "shield-ban")}${it ? `<a class="btn go" href="#desk/${esc(it.id)}">${ic("inbox")}Open on the desk</a>` : ""}</div>
  <div class="lead"><div class="stack">${sup ? `<div class="card row">${badge("Do not contact", "bad", "shield-ban")}<span>${esc(cap(sup.reason))}</span></div>` : ""}<section class="card">${cardHead("mail", "Conversation")}<div class="thread">
  ${l.lead.message ? msg("message-square", "", "They wrote", `<small>${esc(when(l.received_at))}</small>`, `<div class="said">${esc(l.lead.message)}</div>`) : ""}
  ${q ? q.steps.map(s => msg(s.state === "sent" ? "mail-check" : s.state === "failed" ? "triangle-alert" : s.state === "cancelled" ? "ban" : "clock", s.state === "sent" ? "on" : s.state === "failed" ? "bad" : "", esc(s.subject), `<small>${s.state === "sent" ? "Sent " + esc(when(s.send_at)) : s.state === "scheduled" ? (q._status === "active" ? "Leaves " : "Planned for ") + esc(when(s.local)) + " local" : STEP[s.state]}</small>`, `${s.held ? `<p class="wait">Held: ${esc(s.held.why)}</p>` : ""}${s.state === "cancelled" ? `<details class="more" data-keep="step${s.n}"><summary>Read it</summary><div class="well mail">${esc(s.body)}</div></details>` : `<div class="well mail">${esc(s.body)}</div>`}`)).join("") : `<p class="muted">${l._status === "queued" ? "Emails are planned once someone has room for this lead." : "This lead is not contacted."}</p>`}
  ${rs.map(r => msg("reply", "", "Reply", `<small>${esc(when(r.received_at))}</small>`, `<div class="stack"><div class="said">${marked(r)}</div>${readAs(r)}<p class="sub">${esc(r.effect)}</p></div>`) + (r.answer ? msg("send", "on", `Answer from ${esc(first(r.answer.by))}`, `<small>${esc(when(r.answer.at))}</small>`, `<div class="well mail">${esc(r.answer.body)}</div>`) : "")).join("")}</div></section></div>
  <div class="stack details" aria-label="Details">${owner(l)}${score(l)}${facts(l)}${past(id)}</div></div>`;
}

// ---------- team ----------
const plan = () => ui.plan || S.team.plan, targets = () => [S.settings.sla_hot_minutes, S.settings.sla_minutes];
const memo = {}, sim = p => { const k = JSON.stringify([p, targets(), S.team.arrivals.length, S.team.arrivals[0]]); return memo[k] || (memo[k] = Rules.simulate(p, S.team.arrivals, targets())); };
const tips = p => { const k = "o" + JSON.stringify([p, targets(), S.team.arrivals.length, S.team.arrivals[0]]); return memo[k] || (memo[k] = Rules.options(p, S.team.arrivals, targets())); };
const RULE = { hot_to_senior: "Hot leads go to the senior rep", help_across: "Other regions help when nobody is free in time" };
function strip(r, hist) {
  const d = Rules.dayOf(r.tz, Math.floor(now() / MIN)), any = { ...r, away: [], days: [0, 1, 2, 3, 4, 5, 6] };
  let n = d, s; while (!(s = Rules.shift(any, n))) n++;                 // today, or the next day that is not a holiday
  const base = (Math.floor(now() / 864e5) + n - d) * 1440, max = Math.max(...hist, 1);
  const x = [(s[0] - base) / 60, (s[1] - base) / 60], bars = [[x[0], x[1]], [x[0] + 24, x[1] + 24], [x[0] - 24, x[1] - 24]].map(([a, b]) => [Math.max(0, a), Math.min(24, b)]).filter(([a, b]) => b > a), gone = Rules.isAway(r, d), t = bars.map(b => `${hour(b[0])} to ${hour(b[1])}`).join(" and ");
  return `<svg class="shift" viewBox="0 0 240 46" preserveAspectRatio="none" role="img" aria-label="Works ${t} UTC">${hist.map((n, i) => `<rect class="${!gone && bars.some(b => b[0] <= i && i < b[1]) ? "in" : "h"}" data-tip="${hour(i)} UTC\n${n} arrivals in four weeks" x="${i * 10 + 1}" y="${36 - 34 * n / max}" width="8" height="${34 * n / max}" rx="1.5"/>`).join("")}<rect class="rail" x="0" y="39" width="240" height="7" rx="2"/>${bars.map(([a, b]) => `<rect class="bar${gone ? " off" : ""}" data-tip="${t} UTC" x="${a * 10}" y="39" width="${(b - a) * 10}" height="7" rx="2"/>`).join("")}<rect class="now" x="${(now() % 864e5) / 36e4}" y="0" width=".9" height="46"/></svg>`;
}
function team() {
  const p = plan(), edit = can("team.edit"), base = sim(S.team.plan), mineR = ui.plan ? sim(p) : base, load = openLoad(), off = edit ? "" : " disabled", half = [...Array(49)].map((_, i) => [i / 2, hour(i / 2)]);
  const hist = t => { const h = Array(24).fill(0); for (const a of S.team.arrivals) if (t === "ALL" || a[1] === t) h[Math.floor(a[0] / 60) % 24]++; return h; };
  const d = (a, b, down) => a === b || a == null || b == null ? "" : badge(`${b > a ? "+" : "−"}${Math.abs(b - a)}`, (b > a) !== !!down ? "good" : "bad");
  const line = (t, k, fmt = v => v, down) => `<li>${t}<b>${fmt(mineR[k]) || "–"}</b>${ui.plan ? d(base[k], mineR[k], down) : ""}</li>`;
  const say = o => o.kind === "rule" ? `${o.to ? "Turn on" : "Turn off"}: ${RULE[o.rule].toLowerCase()}` : o.kind === "hours" ? `${first(o.rep)} from ${hour(o.to[0])} to ${hour(o.to[1])}` : `${first(o.rep)}: ${o.to} open leads`;
  return `${head("Team")}<div class="grid wide"><div class="stack">${Object.entries(p.reps).map(([k, r]) => { const today = stamp().slice(0, 10), aw = r.away.filter(a => a[1] >= today), n = (load[k] || 0) + S.replies.filter(x => x.owner === k && x._status === "open").length, [on, txt] = onShift(r), med = S.speed.by_rep[k];
    return `<section class="card rep" aria-label="${esc(user(k))}"><div class="top">${avatar(user(k))}<div class="grow"><h2>${esc(user(k))}</h2><small class="muted">${esc(REGION[r.territory])}, ${esc(r.tz.split("/").pop().replace(/_/g, " "))}</small></div>${r.senior ? badge("Senior", "accent") : ""}${badge(on ? `On shift, u${txt.slice(1)}` : txt, on ? "good" : txt === "Away" ? "warn" : "")}${med ? badge(`Answers in ${dur(med.median)}`, "", "clock") : ""}${n && can("lead.reassign") ? btn("Hand over", "cover", k, "sm", "", "hand-helping") : ""}</div>
    ${strip(r, hist(r.territory))}
    <div class="ctl"><div><span>Hours, local</span><div class="pair"><select class="sm-in" data-on="plan" data-a="${k}|hours|0" aria-label="${esc(first(k))} starts"${off}>${opts(half.filter(h => h[0] < r.hours[1]), r.hours[0])}</select><select class="sm-in" data-on="plan" data-a="${k}|hours|1" aria-label="${esc(first(k))} ends"${off}>${opts(half.filter(h => h[0] > r.hours[0]), r.hours[1])}</select></div></div>
    <div><span>Open, ${load[k] || 0} now</span><input class="sm-in" type="number" min="0" max="50" value="${r.capacity}" data-on="plan" data-a="${k}|capacity" aria-label="${esc(first(k))}, most open leads"${off}></div>
    <div><span>Share</span><select class="sm-in" data-on="plan" data-a="${k}|share" aria-label="${esc(first(k))}, share of leads"${off}>${opts([[0.5, "Half"], [1, "Full"], [1.5, "1.5×"], [2, "Double"]], r.share)}</select></div>
    <div><span>Away</span><div class="days">${aw.map(a => `<span class="badge warn">${esc(day(a[0]).slice(4))}${a[1] !== a[0] ? ` to ${esc(day(a[1]).slice(4))}` : ""}${edit ? `<button type="button" data-do="back" data-a="${k}|${a[0]}" aria-label="Remove">${ic("x")}</button>` : ""}</span>`).join("")}${edit ? btn("Add", "away", k, "sm plain", "", "plus") : aw.length ? "" : `<span class="muted">–</span>`}</div></div></div>
    ${ui.show.away === k ? `<form data-send="away" data-a="${k}" class="row well"><label class="field grow"><span>First day</span><input type="date" name="a" required value="${today}"></label><label class="field grow"><span>Last day</span><input type="date" name="b" required value="${today}"></label><button class="btn go">Add</button>${btn("Cancel", "away", "", "plain")}</form>` : ""}</section>`; }).join("")}
    ${S.team.versions.length ? `<section class="card flush">${cardHead("history", "Versions")}<div class="list">${[...S.team.versions].reverse().map(v => `<div><span class="grow"><b>Version ${v.id}</b><br><small>${v.by ? `${esc(user(v.by))}, ${esc(when(v.at))}` : "At the start"}</small></span>${+v.id === S.team.version ? badge("Current", "good") : btn("Use this one", "version", v.id, "sm", edit ? "" : "Sales managers only")}</div>`).join("")}</div></section>` : ""}</div>
  <div class="stack sticky">${ui.plan ? `<section class="card hero stack"><span>${badge("Not published")}</span><p class="big">${mineR.inside >= base.inside ? "+" : "−"}${Math.abs(mineR.inside - base.inside)} answered in time</p><div class="row"><button type="button" class="btn" data-do="publish">Publish plan</button>${btn("Discard", "discard", "", "quiet")}</div></section>` : ""}
  <section class="card">${cardHead("history", ui.plan ? `${DEMO() || !S.team.sample ? "Last four weeks" : "Sample month"}, replayed` : DEMO() || !S.team.sample ? "Last four weeks" : "Sample month")}<div class="stack"><div class="who">${ring(mineR.inside / (base.leads || 1), Math.round(mineR.inside / (base.leads || 1) * 100) + "%", 112, false, `${mineR.inside} of ${base.leads} in time`)}<div><p class="big">${mineR.inside}</p><small>of ${base.leads} answered in time</small>${ui.plan ? d(base.inside, mineR.inside) : ""}</div></div><ul class="delta">${line("Hot, in time", "hot_inside", v => `${v} of ${base.hot}`)}${line("Hot, typical wait", "hot_median", dur, 1)}${line("Hot, slowest tenth", "hot_p90", dur, 1)}${line("Others, typical wait", "rest_median", dur, 1)}</ul></div></section>
  ${edit ? `<section class="card">${cardHead("wand-sparkles", "Would help most")}<ul class="tips" aria-label="Changes that would help">${tips(p).map((o, i) => `<li><button type="button" data-do="tip" data-a="${i}"><span>${esc(say(o))}</span>${badge("+" + o.gain, "good")}</button></li>`).join("") || "<li class=\"muted\">No single change helps</li>"}</ul></section>` : ""}
  <section class="card">${cardHead("split", "Rules")}<div class="stack">${Object.entries(p.rules).map(([k, v]) => `<label class="switch"><input type="checkbox" role="switch" data-on="rule" data-a="${k}"${v ? " checked" : ""}${off}>${RULE[k]}</label>`).join("")}</div></section></div></div>`;
}

// ---------- CRM ----------
const ISSUE = { duplicate: "Duplicate contact", owner_left: "Owner left", account_conflict: "Two owners, one company", stale_score: "Old score", no_owner: "No owner", customer_in_sequence: "Customer in a sequence" };
const val = (f, v) => f === "owner" ? user(v) : v || "Empty";
function crm() {
  const open = S.conflicts.filter(c => c._status === "open"), iss = S.issues.filter(i => i._status === "open"), ok = can("crm.resolve"), logs = [...S.sync_log].reverse().slice(0, 12), sel = open.filter(c => ui.rows.has(c.id));
  const no = ok ? "" : `${role()} can't settle these`, side = (c, w, name, by) => `<button type="button" class="side2" data-do="take" data-a="${esc(c.id)}|${w}"${no ? ` disabled title="${esc(no)}"` : ""}><small>${name}${by ? `, ${esc(by)}` : ""}</small><b>${esc(val(c.field, c[w]))}</b></button>`;
  return `${head("CRM", btn("Sync now", "sync", "", "go", can("crm.fix") ? "" : `${role()} can't start a sync`, "refresh-cw"), S.sync.at ? `Synced with HubSpot ${esc(short(S.sync.at))}` : "Not synced yet")}
  <section class="card flush"><div class="card-head">${chip("git-merge", "Changed on both sides")}${open.length ? `<label class="row end small"><input type="checkbox" data-on="all"${sel.length === open.length ? " checked" : ""}>Select all</label>` : ""}</div>
  ${sel.length ? `<div class="bulk"><b class="grow">${sel.length} selected</b>${btn("Keep Relay", "takeall", "relay", "sm", no)}${btn("Keep HubSpot", "takeall", "hubspot", "sm", no)}</div>` : ""}
  ${open.length ? open.map(c => `<div class="clash"><input type="checkbox" data-on="row" data-a="${esc(c.id)}" aria-label="Select ${esc(c.name)}, ${esc(S.sync.fields[c.field])}"${ui.rows.has(c.id) ? " checked" : ""}><div class="who">${avatar(c.name)}<div><b>${link(c.lead)}</b><small>${esc(S.sync.fields[c.field])}, was ${esc(val(c.field, c.base))}</small></div></div>${side(c, "relay", "Relay")}${side(c, "hubspot", "HubSpot", c.hubspot_by)}
  ${ui.show.value === c.id ? `<form class="row" data-send="value" data-a="${esc(c.id)}">${c.field === "owner" ? `<select name="v" aria-label="Owner">${opts(reps(), c.relay)}</select>` : `<input name="v" required maxlength="120" aria-label="New value" value="${esc(c.relay)}">`}<button class="btn go">Save</button></form>` : `<button type="button" class="btn sm sq" data-do="value" data-a="${esc(c.id)}" aria-label="Type another value"${no ? " disabled" : ""}>${ic("pencil")}</button>`}</div>`).join("") : `<p class="none">Both sides agree</p>`}</section>
  <div class="grid wide"><div class="stack"><section class="card flush">${cardHead("wand-sparkles", "Records to clean up", `<span class="end">${badge(iss.length)}</span>`)}<div class="list">${iss.map(i => `<div><span class="grow"><b>${esc(ISSUE[i.kind] || i.kind)}</b><br><small>${esc(i.target)}: ${esc(i.detail)}</small><br><small>${esc(cap(i.fix))}</small></span>${btn(i.safe ? "Fix" : "Mark as done", "fix", i.id, "sm", can("crm.fix") || !i.safe && can("sequence.approve_any") ? "" : `${role()} can't change CRM records`)}</div>`).join("") || `<p class="none">Nothing to clean up</p>`}</div></section>
  <section class="card flush">${cardHead("arrow-up-right", "Recent changes")}<div class="list">${logs.map(e => `<div><span class="grow"><b>${link(e.lead)}</b> <small>${esc(S.sync.fields[e.field])}, ${esc(short(e.at))}</small><br><span class="move"><s>${esc(val(e.field, e.how === "push" ? e.was.hubspot : e.was.relay))}</s>${ic("arrow-right", 1)}${esc(val(e.field, e.value))}</span></span>${badge({ pull: "From HubSpot", push: "To HubSpot", settled: "By " + first(e.by) }[e.how] || e.how, e.how === "settled" ? "accent" : "")}${e._status === "undone" ? badge("Undone") : btn("Undo", "undosync", e.id, "sm", no)}</div>`).join("") || `<p class="none">No changes yet</p>`}</div></section></div>
  <section class="card">${cardHead("sliders-horizontal", "When both sides change")}<div class="stack">${Object.entries(S.sync.fields).map(([f, t]) => `<label class="field"><span>${esc(t)}</span><select id="p-${f}" data-on="policy" data-a="${f}"${can("crm.fix") ? "" : " disabled"}>${opts([["ask", "Ask a person"], ["relay", "Relay wins"], ["hubspot", "HubSpot wins"]], S.sync.policy[f])}</select></label>`).join("")}</div></section></div>`;
}

// ---------- scoring ----------
function scoring() {
  const a = S.icp_analysis, ids = [...ui.picks].filter(i => a.proposals.some(p => p.id === i)).sort(), ch = ui.show.what?.ids === ids.join(",") ? ui.show.what.rows : S.whatif?.[ids.join(",")], ok = can("icp.tune"), pct = x => Math.round(x * 100) + "%", top = Math.max(...a.factors.flatMap(f => f.rows.map(r => r.rate)), .01);
  const old = S.audit.filter(e => e.action === "icp.changed");
  return `${head("Scoring", badge(`Version ${S.settings.icp_version}`, "accent"), `${a.leads} leads, ${esc(day(a.period.slice(0, 10)).slice(4))} to ${esc(day(a.period.slice(-10)).slice(4))}`)}
  <div class="grid wide"><div class="stack"><p class="legend"><span><i></i>Share that led to a meeting</span><span>Average ${pct(a.overall)}, marked on each bar</span></p>${a.factors.map(f => `<section class="card">${cardHead({ industry: "building-2", size: "users", employees: "users", seniority: "user-round", intent: "zap" }[f.factor] || "target", f.label)}<ul class="factor">${f.rows.map(r => `<li data-tip="${esc(`${term(r.value || "None")}\n${pct(r.rate)} of ${r.n} leads met`)}"><span>${esc(term(r.value || "None"))}</span>${bar(r.rate / top, a.overall / top)}<b class="r">${pct(r.rate)}</b><span class="r">${badge(`${r.points} points`)}</span></li>`).join("")}</ul></section>`).join("")}</div>
  <div class="stack sticky"><section class="card">${cardHead("wand-sparkles", "Suggested changes")}<div class="stack">${a.proposals.length ? a.proposals.map(p => `<label class="prop"><input type="checkbox" data-on="pick" data-a="${esc(p.id)}"${ui.picks.has(p.id) ? " checked" : ""}><span><b>${esc(p.factor_label)}: ${esc(term(p.value))}</b><br><small>${esc(cap(p.why))}, ${p.n} leads</small></span>${badge(`${p.from} → ${p.to}`, p.to > p.from ? "good" : "warn")}</label>`).join("") : `<p class="muted">The points match what happened.</p>`}
  ${a.proposals.length ? `<div class="row"><button type="button" class="btn go" data-do="icp"${ids.length && ok ? "" : " disabled"}>Apply</button>${ok ? "" : `<span class="muted">RevOps applies changes</span>`}</div>` : ""}</div></section>
  ${ids.length ? `<section class="card flush">${cardHead("users", "Leads that change", ch ? `<span class="end">${badge(ch.length)}</span>` : "")}<div class="list">${!ch ? `<p class="none">Working it out</p>` : ch.map(c => `<a class="item" href="#lead/${esc(c.id)}"><span class="grow"><b>${esc(c.name)}</b><br><small>${esc(c.company)}</small></span><span class="r"><b>${c.from} → ${c.to}</b><br><small>${c.tier_from === c.tier_to ? "Stays " + esc(c.tier_to) : `${esc(cap(c.tier_from))} → ${esc(c.tier_to)}`}</small></span></a>`).join("") || `<p class="none">No open lead changes</p>`}</div></section>` : ""}
  ${old.length ? `<section class="card">${cardHead("history", "Applied")}<ul class="hist">${old.map(e => `<li><span>${e.detail.changes.map(c => `${esc(cap(c.id.replace(":", " ")))} ${c.from} → ${c.to}`).join("<br>")}<small class="sub"><br>${esc(first(e.actor))}</small></span><time>${esc(short(unix(e.at)))}</time></li>`).join("")}</ul></section>` : ""}</div></div>`;
}

// ---------- admin ----------
const SUBS = { contact: "Do not contact", settings: "Settings", imports: "Imports", keys: "API keys", webhooks: "Webhooks", jobs: "Jobs", audit: "Audit log", roles: "Roles", connections: "Connections" };
const SET = { handling_minutes: "One answer takes, minutes", sla_hot_minutes: "Answer hot leads within, minutes", sla_minutes: "Answer other leads within, minutes", sla_reply_minutes: "Answer replies within, minutes", daily_cap: "Emails per mailbox a day", company_week_max: "Emails to one company a week", opt_in_countries: "Imports need an opt-in in", alert_channel: "Slack channel for alerts", max_attempts: "Tries before a job fails", webhook_tolerance_seconds: "Oldest event accepted, seconds", rate_per_minute: "API requests per minute and user" };
const panel = (icon, title, body, end = "") => `<section class="card flush">${cardHead(icon, title, end ? `<span class="end">${end}</span>` : "")}${body}</section>`;
const table = (head, rows, none) => rows.length ? `<div class="scroll"><table><thead><tr>${head.map(h => `<th>${h || '<span class="sr">Action</span>'}</th>`).join("")}</tr></thead><tbody>${rows.map(r => `<tr>${r.map((c, i) => `<td${head[i] ? "" : ' class="r"'}>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>` : `<p class="none">${none}</p>`;
const admins = {
  contact: () => `<section class="card"><form class="row" data-send="dnc"><input class="grow basis" name="value" required placeholder="Email or company domain" aria-label="Email or company domain" maxlength="254"><input class="grow basis" name="reason" required placeholder="Reason" aria-label="Reason" maxlength="200"><button class="btn go"${can("suppress.add") ? "" : " disabled"}>${ic("plus")}Add</button></form></section>` +
    panel("shield-ban", "Do not contact", table(["Address", "Reason", "Since", "Added by", ""], S.suppressions.filter(s => s._status === "active").map(s => [`<b>${esc(s.value)}</b>`, esc(cap(s.reason)), `<span class="nw">${esc(when(s.at))}</span>`, s.by === "system" || !S.users[s.by] ? "Relay" : esc(user(s.by)), btn("Allow again", "lift", s.id, "sm", can("suppress.lift") ? "" : `${role()} can't change this`)]), "Nobody is on the list")),
  settings: () => panel("settings", "Settings", `<ul class="set list">${Object.entries(SET).map(([k, t]) => `<li><label for="s-${k}">${t}</label><input id="s-${k}" data-on="setting" data-a="${k}" value="${esc(S.settings[k])}"${S.limits[k] ? ` type="number" min="${S.limits[k][0]}" max="${S.limits[k][1]}"` : ""}${can("settings.edit") ? "" : " disabled"}></li>`).join("")}</ul>`),
  imports: () => (LIVE ? `<section class="card"><label class="field"><span>CSV file</span><input type="file" accept=".csv,text/csv" data-on="file"${can("batch.run") ? "" : " disabled"}></label></section>` : "") + panel("file-up", "Imports", table(["File", "Rows", "People", "Merged", "Qualified", "Hot"], S.batches.map(b => [`<b>${esc(b.source)}</b>`, b.summary.rows, b.summary.people, b.summary.duplicates_merged, b.summary.qualified, b.summary.hot]), "No imports yet")) +
    panel("merge", "Merged people", table(["Kept", "Why"], S.leads.filter(l => l.merge_reasons?.length).map(l => [`<b>${link(l.id)}</b>`, l.merge_reasons.map(esc).join("<br>")]), "None")),
  keys: () => !can("keys.manage") ? nope("keys.manage") : panel("key-round", "API keys", table(["Key", "Used by", "Acts as", "Made", ""], S.keys.map(k => [`<code>${esc(k.prefix)}…</code>`, `<b>${esc(k.label)}</b>`, esc(user(k.user_id)), esc(when(unix(k.created_at))), k.revoked_at ? badge("Revoked") : btn("Revoke", "revoke", k.id, "sm")]), "No keys")),
  webhooks: () => !can("webhooks.manage") ? nope("webhooks.manage") : panel("webhook", "Sent to", table(["Address", "Events", ""], S.subscriptions.map(s => [`<code>${esc(s.url)}</code>`, `<span class="row">${s.events.map(e => badge(e)).join("")}</span>`, s.disabled_at ? badge("Removed") : btn("Remove", "unhook", s.id, "sm")]), "No subscriptions")) + panel("inbox", "Received", table(["Time", "Event", "Result", "Reason"], S.webhook_events.map(e => [`<span class="nw">${esc(when(unix(e.at)))}</span>`, `<code>${esc(e.event_id)}</code>`, badge(e.outcome === "rejected" ? "Refused" : cap(e.outcome), e.outcome === "rejected" ? "bad" : "good"), esc(e.reason)]), "No events yet")),
  jobs: () => { const bad = S.jobs.filter(j => j.status === "dead"), tone = { done: "good", dead: "bad", queued: "accent", running: "accent" }; return panel("triangle-alert", "Failed", table(["Job", "Error", ""], bad.map(j => [`<b>${esc(j.kind)}</b>`, esc(j.last_error), `<span class="row">${btn("Retry", "job", j.id + "|retry", "sm", can("errors.manage") ? "" : "RevOps only")}${btn("Drop", "job", j.id + "|drop", "sm plain", can("errors.manage") ? "" : "RevOps only")}</span>`]), "None")) + panel("activity", "Latest", table(["Time", "Job", "Result", "Tries"], S.jobs.slice(0, 60).map(j => [`<span class="nw">${esc(when(unix(j.created_at)))}</span>`, `<b>${esc(j.kind)}</b>`, badge(cap(j.status), tone[j.status] || "") + (j.last_error ? `<small>${esc(j.last_error)}</small>` : ""), `${j.attempts} of ${j.max_attempts}`]), "None")); },
  audit: () => panel("scroll-text", "Audit log", table(["Time", "Who", "Action", "On", "Details"], S.audit.map(a => [`<span class="nw">${esc(when(unix(a.at)))}</span>`, `<span class="nw">${esc(S.users[a.actor] ? user(a.actor) : a.actor)}</span>`, `<b>${esc(a.action)}</b>`, esc(a.target), `<small>${esc(Object.entries(a.detail).filter(([, v]) => v != null && typeof v !== "object").map(([k, v]) => `${k.replace(/_/g, " ")} ${v}`).join(", "))}</small>`]), "Empty"), (S.audit_ok.ok ? badge("Chain intact", "good", "lock") : badge("Broken at entry " + S.audit_ok.broken_at, "bad", "triangle-alert")) + " " + btn("Export CSV", "export", "audit", "sm", can("export") ? "" : `${role()} can't export`, "download")),
  roles: () => panel("users", "Roles", table(["Action", ...S.roles.roles.map(esc)], Object.entries(S.roles.actions).map(([a, v]) => [`<b>${esc(cap(a.replace(/[._]/g, " ")).replace("Crm", "CRM").replace("Icp", "ICP"))}</b>`, ...v.map(x => x ? `<span class="ok">${ic("check")}<span class="sr">Yes</span></span>` : "")]), "")),
  connections: () => panel("plug", "Connections", table(["Service", "Mode", "Calls", "Needs"], S.integrations.map(i => [`<b>${esc(i.name)}</b>`, badge(i.mode === "mock" ? "Simulated" : cap(i.mode), i.mode === "mock" ? "" : "good"), i.calls, i.needs.map(n => `<code>${esc(n)}</code>`).join(" ")]), "")),
};
const nope = a => `<section class="card">${empty("lock", `Not open to ${esc(role())}s`, `<p class="muted">Ask a ${esc(S.roles.roles.filter((r, i) => S.roles.actions[a][i]).join(" or "))}.</p>`)}</section>`;
const admin = sub => `${head("Admin")}<nav class="seg" aria-label="Admin">${Object.entries(SUBS).map(([k, t]) => `<a href="#admin/${k}"${k === sub ? ' aria-current="page"' : ""}>${t}</a>`).join("")}</nav>${admins[sub]()}`;
