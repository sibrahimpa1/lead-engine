"""Build the static live demo from the demo report: one HTML file, inline CSS and JS, no CDNs."""
from __future__ import annotations

import json
from pathlib import Path

from .qualify import load_icp


def ops_payload() -> dict:
    """The service's state after the demo week (fake clock, so it is the same on every build)."""
    from .platform.logs import RECENT
    from .service import demo_run

    RECENT.clear()
    svc = demo_run()
    snap = svc.snapshot()
    for j in snap["jobs"]:
        j["payload"] = {k: v for k, v in j["payload"].items() if k != "csv"}
    snap["logs"] = [{k: v for k, v in line.items() if k != "ts"} for line in list(RECENT)[-80:]]
    snap["sent"] = len(svc.adapters["gmail"].sent)
    return snap


def build(report: dict, out: Path) -> Path:
    data = {"run1": report["first"], "run2": report["second"]["summary"], "icp": load_icp(), "ops": ops_payload()}
    html = TEMPLATE.replace("/*__DATA__*/null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out


TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Relay: sales and CRM automation for HubSpot</title>
<style>
:root{--bg:#f5f4f0;--panel:#fff;--ink:#16171d;--muted:#676459;--line:#e4e1d8;--accent:#0f62fe;--accent-soft:#e7efff;
--ok:#15803d;--ok-soft:#e7f5ec;--warn:#a16207;--warn-soft:#fdf4dc;--bad:#b91c1c;--bad-soft:#fdeaea;--code:#f2f1ec}
*{box-sizing:border-box}html,body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 -apple-system,"Segoe UI",Helvetica,Arial,sans-serif}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
.banner{background:#16171d;color:#f5f4f0;font-size:13px;text-align:center;padding:7px 12px}
header{display:flex;justify-content:space-between;align-items:center;gap:14px;flex-wrap:wrap;padding:16px 28px;background:var(--panel);border-bottom:1px solid var(--line)}
.brand{font-weight:800;font-size:18px}.brand small{display:block;font-weight:500;font-size:13px;color:var(--muted)}
nav a{display:inline-block;padding:7px 12px;border-radius:9px;color:var(--ink);font-weight:600;font-size:14px}nav a.on{background:var(--accent-soft);color:var(--accent)}
main{max-width:1200px;margin:0 auto;padding:24px 28px 60px}
h1{font-size:25px;margin:0 0 6px;letter-spacing:-.02em}h2{font-size:17px;margin:24px 0 10px}.lede{color:var(--muted);max-width:820px;margin:0 0 16px}
.kpis{display:grid;grid-template-columns:repeat(6,1fr);gap:10px;margin:14px 0 20px}.kpi{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.kpi b{display:block;font-size:24px}.kpi span{font-size:12.5px;color:var(--muted)}
table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--line);border-radius:12px;overflow:hidden}
th,td{text-align:left;padding:9px 11px;border-top:1px solid var(--line);font-size:14px;vertical-align:top}th{background:#faf9f6;border-top:0;font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
td.n{text-align:right;font-variant-numeric:tabular-nums}tr.click{cursor:pointer}tr.click:hover td{background:#fafaf7}
.pill{display:inline-block;font-size:12px;font-weight:650;padding:2px 9px;border-radius:999px;white-space:nowrap}
.s-pending_approval{background:var(--accent-soft);color:var(--accent)}.s-needs_edit{background:var(--bad-soft);color:var(--bad)}.s-disqualified{background:#eee;color:#555}
.s-nurture{background:var(--warn-soft);color:var(--warn)}.s-queued{background:var(--warn-soft);color:var(--warn)}.s-sent{background:var(--ok-soft);color:var(--ok)}.s-approved{background:var(--ok-soft);color:var(--ok)}
.bar{height:8px;border-radius:4px;background:#ecebe5;overflow:hidden;width:90px;display:inline-block;vertical-align:middle;margin-right:6px}.bar i{display:block;height:100%;background:var(--accent)}
.grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:18px;align-items:start}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin-bottom:16px}.panel h3{margin:0 0 10px;font-size:15px}
.kv{display:grid;grid-template-columns:130px 1fr;gap:5px 12px;font-size:14px}.kv dt{color:var(--muted)}.kv dd{margin:0}
.parts div{display:flex;justify-content:space-between;border-top:1px solid var(--line);padding:6px 0;font-size:14px}.parts div:first-child{border-top:0}
.pos{color:var(--ok);font-weight:650}.neg{color:var(--bad);font-weight:650}
.mail{background:var(--code);border-radius:10px;padding:12px 14px;white-space:pre-wrap;font-size:14px}
.check{font-size:13.5px;padding:4px 0}.check.bad{color:var(--bad)}.check.ok{color:var(--ok)}
.btns{display:flex;gap:8px;margin-top:12px;flex-wrap:wrap}button{font:inherit;font-weight:650;border-radius:9px;border:1px solid var(--line);background:var(--panel);padding:8px 14px;cursor:pointer}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff}button:disabled{opacity:.45;cursor:not-allowed}
.note{font-size:13px;color:var(--muted)}.src{font-size:12px;color:var(--muted)}
.flow{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0 4px}.flow span{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:7px 11px;font-size:13.5px}.flow i{font-style:normal;color:var(--muted);align-self:center}
.reps{display:grid;grid-template-columns:repeat(5,1fr);gap:10px}.rep{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:12px}
.rep b{display:block}.cap{height:10px;border-radius:5px;background:#ecebe5;overflow:hidden;margin:8px 0 4px}.cap i{display:block;height:100%;background:var(--accent)}
code{font:13px ui-monospace,Menlo,monospace;background:var(--code);padding:1px 5px;border-radius:5px}
.sev-high{background:var(--bad-soft);color:var(--bad)}.sev-medium{background:var(--warn-soft);color:var(--warn)}.sev-low{background:#eee;color:#555}
.q-sent{background:var(--ok-soft);color:var(--ok)}.q-scheduled{background:var(--accent-soft);color:var(--accent)}.q-cancelled{background:#eee;color:#666}.q-failed{background:var(--bad-soft);color:var(--bad)}.q-queued{background:var(--warn-soft);color:var(--warn)}
.q-active{background:var(--accent-soft);color:var(--accent)}.q-stopped{background:#eee;color:#555}.q-awaiting{background:var(--warn-soft);color:var(--warn)}.q-completed{background:var(--ok-soft);color:var(--ok)}
.q-open{background:var(--warn-soft);color:var(--warn)}.q-fixed{background:var(--ok-soft);color:var(--ok)}.q-done{background:var(--ok-soft);color:var(--ok)}.q-dead{background:var(--bad-soft);color:var(--bad)}.q-dropped{background:#eee;color:#555}
.steps{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}.step{border:1px solid var(--line);border-radius:12px;padding:12px;background:#fcfbf8}.step .mail{font-size:13px;max-height:220px;overflow:auto}
.ops2{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:18px;align-items:start}.mono{font:12.5px ui-monospace,Menlo,monospace}
.seqbar{display:flex;gap:4px}.seqbar i{width:22px;height:8px;border-radius:4px;background:#e4e1d8}.seqbar i.sent{background:var(--ok)}.seqbar i.scheduled{background:var(--accent)}.seqbar i.failed{background:var(--bad)}.seqbar i.queued{background:var(--warn)}
.ok{color:var(--ok);font-weight:650}.bad{color:var(--bad);font-weight:650}
@media (max-width:900px){.steps,.ops2{grid-template-columns:1fr}}
@media (max-width:900px){.kpis{grid-template-columns:repeat(2,1fr)}.grid,.reps{grid-template-columns:1fr}main{padding:18px 16px 40px}header{padding:12px 16px}.hide-sm{display:none}}
</style></head><body>
<div class="banner">Demo on synthetic data: made-up companies and people on .example domains, a fake HubSpot, recorded email drafts</div>
<header><div class="brand">Relay<small>Sales and CRM automation for HubSpot: capture, score, route, sequence, reconcile</small></div>
<nav id="nav"><a href="#inbox">Inbox</a><a href="#approvals">Approvals</a><a href="#routing">Routing</a><a href="#runs">Idempotency</a><a href="#sequences">Sequences</a><a href="#reconcile">CRM health</a><a href="#ops">Operations</a></nav></header>
<main id="app"></main>
<script>
const D=/*__DATA__*/null;const R=D.run1.results,S=D.run1.summary;
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const LBL={pending_approval:"waiting for approval",needs_edit:"draft blocked",disqualified:"disqualified",nurture:"nurture",queued:"queued: no free rep",approved:"approved",sent:"sent"};
const ST={};try{Object.assign(ST,JSON.parse(localStorage.getItem("le-approvals")||"{}"))}catch(e){}
const save=()=>{try{localStorage.setItem("le-approvals",JSON.stringify(ST))}catch(e){}};
const status=r=>ST[r.id]||r.status;const pill=s=>`<span class="pill s-${s}">${esc(LBL[s]||s)}</span>`;
const byId=id=>R.find(r=>r.id===id);
function kpis(){return `<div class="kpis"><div class="kpi"><b>${S.rows}</b><span>rows in</span></div><div class="kpi"><b>${S.people}</b><span>people after dedupe</span></div>
<div class="kpi"><b>${S.qualified}</b><span>qualified</span></div><div class="kpi"><b>${S.hot}</b><span>hot (score ${D.icp.hot_threshold}+)</span></div>
<div class="kpi"><b>${S.drafts_pending}</b><span>drafts waiting for a person</span></div><div class="kpi"><b>${S.drafts_blocked}</b><span>drafts blocked by checks</span></div></div>`}
function inbox(){
  const rows=R.slice().sort((a,b)=>b.score.score-a.score.score).map(r=>{const l=r.lead;return `<tr class="click" onclick="location.hash='#lead/${r.id}'">
  <td><a href="#lead/${r.id}">${r.id}</a>${r.merged.length>1?`<div class="src">+${r.merged.length-1} merged</div>`:""}</td><td><b>${esc(l.first_name)} ${esc(l.last_name)}</b><div class="src">${esc(l.title)}</div></td>
  <td>${esc(l.company)}<div class="src">${esc(l.country)}</div></td><td><span class="bar"><i style="width:${r.score.score}%"></i></span>${r.score.score}</td>
  <td>${esc(r.route.owner_name||"-")}</td><td>${pill(status(r))}</td><td class="hide-sm src">${esc(r.crm?r.crm.op:"not written")}</td></tr>`}).join("");
  return `<h1>Inbound leads, handled in one pass</h1><p class="lede">${S.rows} form, webinar, chat and CSV rows become ${S.people} people. Each one is enriched, scored with reasons, routed to an owner, written to the CRM and given a first email that waits for a person to approve it.</p>
  <div class="flow"><span>Rows</span><i>→</i><span>Normalise and dedupe</span><i>→</i><span>Enrich (with source)</span><i>→</i><span>Score in code, with reasons</span><i>→</i><span>Route by account, territory, load</span><i>→</i><span>Upsert to CRM, idempotent</span><i>→</i><span>Model drafts, code checks</span><i>→</i><span>Person approves</span></div>
  ${kpis()}<table><thead><tr><th>Lead</th><th>Person</th><th>Company</th><th>Score</th><th>Owner</th><th>Status</th><th class="hide-sm">CRM</th></tr></thead><tbody>${rows}</tbody></table>`}
function lead(id){
  const r=byId(id);if(!r)return "<p>Unknown lead.</p>";const l=r.lead,st=status(r);
  const en=Object.entries(r.enrichment||{}).map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(Array.isArray(v.value)?v.value.join(", ")||"-":v.value)}<div class="src">${esc(v.source)}</div></dd>`).join("");
  const parts=r.score.disqualified.length?r.score.disqualified.map(d=>`<div><span>${esc(d)}</span><span class="neg">disqualified</span></div>`).join(""):
    r.score.parts.map(p=>`<div><span>${esc(p.label)}</span><span class="${p.points<0?"neg":"pos"}">${p.points>0?"+":""}${p.points}</span></div>`).join("")+`<div><b>Total (0-100)</b><b>${r.score.score}</b></div>`;
  const merged=r.merge_reasons.length?r.merge_reasons.map(m=>`<div class="note">${esc(m)}</div>`).join(""):'<div class="note">No duplicates.</div>';
  const checks=r.draft?(r.draft_problems.length?r.draft_problems.map(p=>`<div class="check bad">✕ ${esc(p)}</div>`).join(""):'<div class="check ok">✓ greets by name and names the company · ✓ every number comes from the lead · ✓ no promises sales can\'t make · ✓ no template leftovers · ✓ under 120 words</div>'):"";
  const blocked=r.draft_problems.length>0;
  const draft=r.draft?`<div class="panel"><h3>First email (drafted by the model, checked by code)</h3><div class="note">Subject: ${esc(r.draft.subject)}</div><div class="mail">${esc(r.draft.body)}</div>${checks}
   <div class="btns"><button class="primary" ${blocked||st!=="pending_approval"?"disabled":""} onclick="act('${r.id}','approved')">Approve</button>
   <button ${st!=="approved"?"disabled":""} onclick="act('${r.id}','sent')">Send</button><button ${ST[r.id]?"":"disabled"} onclick="act('${r.id}',null)">Reset</button></div>
   <p class="note">${blocked?"Blocked: a person edits the draft before it can be approved.":st==="sent"?"Sent once. Sending the same text to the same lead again is refused (idempotency key).":"Nothing is sent until a person approves this exact text."}</p></div>`:
   `<div class="panel"><h3>No email</h3><p class="note">${r.score.disqualified.length?"Disqualified leads get no sales email.":!r.route.owner?"No owner yet, so no email.":"Not qualified: goes to the nurture list."}</p></div>`;
  return `<p><a href="#inbox">← Inbox</a></p><h1>${esc(l.first_name)} ${esc(l.last_name)} · ${esc(l.company)}</h1><p class="lede">${esc(l.title)} · ${esc(l.email)} · ${pill(st)}</p>
  <div class="grid"><div><div class="panel"><h3>Lead after merge</h3><dl class="kv"><dt>Sources</dt><dd>${esc(l.sources.join(", "))}</dd><dt>Rows</dt><dd>${esc(r.merged.join(", "))}</dd><dt>Phone</dt><dd>${esc(l.phone||"-")}</dd><dt>Intent</dt><dd>${esc(l.page||"-")}</dd><dt>Message</dt><dd>${esc(l.message||"-")}</dd></dl>${merged}</div>
  <div class="panel"><h3>Enrichment</h3>${en?`<dl class="kv">${en}</dl>`:'<p class="note">Nothing found (personal email or unknown domain). Nothing is guessed.</p>'}</div>
  <div class="panel"><h3>Routing and CRM</h3><dl class="kv"><dt>Owner</dt><dd>${esc(r.route.owner_name||"none")}</dd><dt>Why</dt><dd>${esc(r.route.reason)}</dd>
  <dt>CRM write</dt><dd>${r.crm?`${esc(r.crm.op)} ${esc(r.crm.id)}${r.crm.fields.length?`<div class="src">fields: ${esc(r.crm.fields.join(", "))}</div>`:""}`:"not written (junk or competitor)"}</dd>
  ${r.existing_contact?`<dt>Already in CRM</dt><dd>${esc(r.existing_contact.id)}, owner ${esc(r.existing_contact.owner)}, ${esc(r.existing_contact.lifecycle)}<div class="src">owner is never overwritten</div></dd>`:""}</dl></div></div>
  <div><div class="panel"><h3>Score</h3><div class="parts">${parts}</div><p class="note">Weights live in icp.json. The model plays no part in the score.</p></div>${draft}</div></div>`}
function act(id,s){if(s)ST[id]=s;else delete ST[id];save();render()}
function approvals(){
  const q=R.filter(r=>r.draft).map(r=>`<tr class="click" onclick="location.hash='#lead/${r.id}'"><td><a href="#lead/${r.id}">${r.id}</a></td><td>${esc(r.lead.first_name)} ${esc(r.lead.last_name)}<div class="src">${esc(r.lead.company)}</div></td>
   <td>${esc(r.draft.subject)}</td><td>${esc(r.route.owner_name)}</td><td>${pill(status(r))}${r.draft_problems.length?`<div class="src">${esc(r.draft_problems[0])}</div>`:""}</td></tr>`).join("");
  return `<h1>Approval queue</h1><p class="lede">Every first email waits here. Drafts that fail a check are blocked before a person ever sees an Approve button. Approve and send work in this demo, and the state stays in your browser.</p>
  <table><thead><tr><th>Lead</th><th>Person</th><th>Subject</th><th>Owner</th><th>Status</th></tr></thead><tbody>${q}</tbody></table>`}
function routing(){
  const reps=D.icp.routing.reps;const load=S.owners;
  const cards=Object.entries(reps).map(([k,v])=>`<div class="rep"><b>${esc(v.name)}</b><span class="note">${esc(v.territory==="ALL"?"senior, all territories":v.territory)}</span>
   <div class="cap"><i style="width:${Math.min(100,load[k]/v.capacity*100)}%"></i></div><span class="note">${load[k]} of ${v.capacity} today</span></div>`).join("");
  const reasons={};R.forEach(r=>{const k=r.route.reason.replace(/\(score \d+\)/,"").trim();reasons[k]=(reasons[k]||0)+1});
  return `<h1>Routing</h1><p class="lede">Rules run in this order: existing account owner, the same company as an earlier lead in the batch, hot leads to the senior rep, then the territory rep with the lowest load. When everyone is full, the lead waits in a queue instead of going to someone over capacity.</p>
  <div class="reps">${cards}</div><h2>Why each lead went where it did</h2><table><thead><tr><th>Reason</th><th>Leads</th></tr></thead><tbody>${Object.entries(reasons).sort((a,b)=>b[1]-a[1]).map(([k,v])=>`<tr><td>${esc(k)}</td><td class="n">${v}</td></tr>`).join("")}</tbody></table>`}
function runs(){
  const a=S.crm,b=D.run2.crm;
  return `<h1>Safe to run twice</h1><p class="lede">The same batch was run twice against the same CRM. Upserts key on the canonical email and send only fields that changed, so the second run writes nothing. Existing owners are never overwritten.</p>
  <table><thead><tr><th>Run</th><th>Created</th><th>Updated</th><th>No change</th></tr></thead><tbody><tr><td>First run</td><td class="n">${a.create}</td><td class="n">${a.update}</td><td class="n">${a.noop}</td></tr><tr><td>Same batch again</td><td class="n">${b.create}</td><td class="n">${b.update}</td><td class="n">${b.noop}</td></tr></tbody></table>
  <h2>Duplicates caught</h2><table><thead><tr><th>Kept</th><th>Merged rows and why</th></tr></thead><tbody>${R.filter(r=>r.merge_reasons.length).map(r=>`<tr><td><a href="#lead/${r.id}">${r.id}</a></td><td>${r.merge_reasons.map(esc).join("<br>")}</td></tr>`).join("")}</tbody></table>`}

const O=D.ops;const qp=s=>{const k=String(s).split(":")[0].split(" ")[0];return `<span class="pill q-${esc(k)}">${esc(s)}</span>`};
const user=u=>(O.users[u]||{name:u}).name;
const SQ={};try{Object.assign(SQ,JSON.parse(localStorage.getItem("le-seq")||"{}"))}catch(e){}
function seqState(q){return SQ[q.lead]||q.state}
function sequences(){
  const rows=O.sequences.map(q=>`<tr class="click" onclick="location.hash='#seq/${q.lead}'"><td><a href="#seq/${q.lead}">${q.lead}</a></td><td><b>${esc(q.name)}</b><div class="src">${esc(q.company)}</div></td>
   <td>${esc(user(q.owner))}</td><td><div class="seqbar">${q.steps.map(s=>`<i class="${s.state}" title="step ${s.n}: ${s.state}"></i>`).join("")}</div></td>
   <td class="src">${esc(q.steps[0].local)}</td><td>${qp(seqState(q))}</td></tr>`).join("");
  const by=k=>O.sequences.filter(q=>seqState(q).startsWith(k)).length;
  return `<h1>Follow-up sequences</h1><p class="lede">Each approved lead gets a three-step sequence: the approved first email, a follow-up on business day 3 and a short last note on day 7. Code sets every send time (09:30 in the lead's timezone, weekends and holidays skipped, never more than a rep's daily cap) and a reply, a booked meeting, an unsubscribe or a bounce stops it at once.</p>
  <div class="kpis"><div class="kpi"><b>${O.sequences.length}</b><span>sequences drafted</span></div><div class="kpi"><b>${by("active")}</b><span>running</span></div><div class="kpi"><b>${by("stopped")}</b><span>stopped by an event</span></div>
  <div class="kpi"><b>${by("awaiting")}</b><span>waiting for approval</span></div><div class="kpi"><b>${O.sent}</b><span>emails sent, each once</span></div><div class="kpi"><b>${O.settings.daily_cap}</b><span>daily cap per rep now</span></div></div>
  <table><thead><tr><th>Lead</th><th>Person</th><th>Owner</th><th>Steps</th><th>First send (local)</th><th>State</th></tr></thead><tbody>${rows}</tbody></table>
  <p class="note">Signed webhooks from Gmail and Calendly stop sequences. An event with a wrong signature is refused and written to the audit log.</p>`}
function seq(id){
  const q=O.sequences.find(x=>x.lead===id);if(!q)return "<p>Unknown sequence.</p>";const st=seqState(q);
  const steps=q.steps.map(s=>`<div class="step"><div style="display:flex;justify-content:space-between"><b>Step ${s.n}</b>${qp(s.state)}</div><div class="src">${esc(s.local)} · ${esc(s.send_at)}</div>
   <div class="note" style="margin:6px 0">Subject: ${esc(s.subject)}</div><div class="mail">${esc(s.body)}</div>
   ${s.problems.length?s.problems.map(p=>`<div class="check bad">✕ ${esc(p)}</div>`).join(""):'<div class="check ok">✓ passes the same checks as the first email</div>'}<div class="src mono">outbox key ${esc(s.key)}${s.message?" · "+esc(s.message):""}</div></div>`).join("");
  const hist=O.audit.filter(a=>a.target==="seq:"+id).map(a=>`<tr><td>${esc(a.actor)}</td><td>${esc(a.role||"")}</td><td>${esc(a.action)}</td><td class="src">${esc(JSON.stringify(a.detail))}</td></tr>`).join("");
  const canApprove=st==="awaiting approval";
  return `<p><a href="#sequences">← Sequences</a></p><h1>${esc(q.name)} · ${esc(q.company)}</h1><p class="lede">Owner ${esc(user(q.owner))} · score ${q.score} · ${qp(st)}${q.approved_by?` · approved by ${esc(user(q.approved_by))}`:""}${q.stopped_at?` · stopped ${esc(q.stopped_at)} UTC`:""}</p>
  <div class="steps">${steps}</div>
  ${canApprove?`<div class="btns"><button class="primary" onclick="seqAct('${id}','active')">Approve as ${esc(user(q.owner))}</button></div><p class="note">Only the owner or a sales manager can approve. In the API, anyone else gets a 403 and a line in the audit log.</p>`:SQ[id]?`<div class="btns"><button onclick="seqAct('${id}',null)">Reset</button></div>`:""}
  <h2>History</h2><table><thead><tr><th>Who</th><th>Role</th><th>Action</th><th>Detail</th></tr></thead><tbody>${hist||'<tr><td colspan="4" class="note">No changes yet.</td></tr>'}</tbody></table>`}
function seqAct(id,s){if(s)SQ[id]=s;else delete SQ[id];try{localStorage.setItem("le-seq",JSON.stringify(SQ))}catch(e){}render()}
const FX={};try{Object.assign(FX,JSON.parse(localStorage.getItem("le-fix")||"{}"))}catch(e){}
function reconcile(){
  const kinds={duplicate:"Duplicate contact",owner_left:"Owner left the team",no_owner:"No owner",account_conflict:"Account owner conflict",stale_score:"Stale lead score",customer_in_sequence:"Customer in a sales sequence",missing_in_crm:"Missing in CRM"};
  const rows=O.issues.map(i=>{const st=FX[i.id]?"fixed":i._status;return `<tr><td class="mono">${esc(i.id)}</td><td><span class="pill sev-${i.severity}">${esc(i.severity)}</span></td><td><b>${esc(kinds[i.kind]||i.kind)}</b><div class="src">${esc(i.target)}</div></td>
   <td>${esc(i.detail)}</td><td>${esc(i.fix)}${i.fixed_by?`<div class="src">${i.note?esc(i.note)+" · ":""}closed by ${esc(user(i.fixed_by))}</div>`:""}</td>
   <td>${st==="fixed"?qp("fixed"):i.safe?`<button onclick="fix('${i.id}')">Apply</button>`:'<span class="src">needs a person in HubSpot</span>'}</td></tr>`}).join("");
  return `<h1>CRM health</h1><p class="lede">People change HubSpot after every batch: contacts typed in by hand, reps who leave, scores edited, deals won. The reconciliation job compares HubSpot with what the engine knows and lists every gap with its fix. Only safe fixes are one click (filling an empty owner, refreshing a score). Merges and owner changes go to a person, because the engine never overwrites an owner.</p>
  <table><thead><tr><th>Issue</th><th>Severity</th><th>What</th><th>Detail</th><th>Fix</th><th></th></tr></thead><tbody>${rows}</tbody></table>
  <p class="note">The customer found in a running sequence was stopped by the sales manager before the next step went out.</p>`}
function fix(id){FX[id]=1;try{localStorage.setItem("le-fix",JSON.stringify(FX))}catch(e){}render()}
function ops(){
  const jobs=O.jobs.map(j=>`<tr><td class="mono">${j.id}</td><td>${esc(j.kind)}</td><td>${qp(j.status)}</td><td class="n">${j.attempts}</td><td class="src" style="white-space:nowrap">${esc(j.payload.seq?j.payload.seq+" · step "+j.payload.n:j.payload.batch?"file "+j.payload.batch.slice(0,8):"all contacts")}</td><td class="src" style="word-break:break-word">${esc(j.last_error||"")}</td></tr>`).join("");
  const audit=O.audit.map(a=>`<tr><td>${esc(a.actor)}</td><td class="src">${esc(a.role||"")}</td><td>${esc(a.action)}</td><td class="src">${esc(a.target||"")}</td><td class="src mono">${esc(JSON.stringify(a.detail))}</td></tr>`).join("");
  const roles=O.roles.roles;const matrix=Object.entries(O.roles.actions).map(([p,v])=>`<tr><td class="mono">${esc(p)}</td>${v.map(x=>`<td>${x?"✓":""}</td>`).join("")}</tr>`).join("");
  const integ=O.integrations.map(i=>`<tr><td><b>${esc(i.name)}</b></td><td>${esc(i.mode)}</td><td class="n">${i.calls}</td><td class="src">${esc(i.needs.join(", "))}</td></tr>`).join("");
  const sets=Object.entries(O.settings).map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
  const logs=O.logs.map(l=>{const {level,logger,msg,...rest}=l;return `<div class="mono"><span class="${level==="warning"||level==="error"?"bad":""}">${esc(level)}</span> ${esc(logger)} ${esc(msg)} <span class="src">${esc(JSON.stringify(rest))}</span></div>`}).join("");
  return `<h1>Operations</h1><p class="lede">Everything the engine does runs as a background job with an idempotency key: the batch (keyed by the file's hash), each send (keyed by email and step), the reconciliation. Failures retry with backoff, and a job that can't succeed lands in the error queue for RevOps. Every action by a person, a service or the system is in a hash-chained audit log.</p>
  <div class="kpis"><div class="kpi"><b>${O.job_counts.done||0}</b><span>jobs done</span></div><div class="kpi"><b>${O.jobs.filter(j=>j.attempts>1&&j.status==="done").length}</b><span>recovered after a retry</span></div>
  <div class="kpi"><b>${O.job_counts.dead||0}</b><span>in the error queue</span></div><div class="kpi"><b>${O.job_counts.dropped||0}</b><span>dropped by RevOps</span></div>
  <div class="kpi"><b>${O.audit.filter(a=>a.action==="denied").length}</b><span>actions refused by role</span></div><div class="kpi"><b class="${O.audit_ok.ok?"ok":"bad"}">${O.audit_ok.ok?"intact":"broken"}</b><span>audit chain</span></div></div>
  <div class="ops2"><div><h2>Jobs</h2><table><thead><tr><th>#</th><th>Kind</th><th>Status</th><th>Tries</th><th>For</th><th>Last error</th></tr></thead><tbody>${jobs}</tbody></table>
  <h2>Audit log</h2><table><thead><tr><th>Who</th><th>Role</th><th>Action</th><th>Target</th><th>Detail</th></tr></thead><tbody>${audit}</tbody></table></div>
  <div><h2>Roles</h2><table><thead><tr><th>Permission</th>${roles.map(r=>`<th>${esc(r)}</th>`).join("")}</tr></thead><tbody>${matrix}</tbody></table>
  <h2>Integrations</h2><table><thead><tr><th>Adapter</th><th>Mode</th><th>Calls</th><th>Live needs</th></tr></thead><tbody>${integ}</tbody></table>
  <div class="panel" style="margin-top:16px"><h3>Settings</h3><dl class="kv">${sets}</dl></div>
  <div class="panel"><h3>Structured logs</h3><div style="max-height:320px;overflow:auto">${logs}</div></div></div></div>`}
function render(){const h=decodeURIComponent(location.hash.slice(1))||"inbox";const [v,arg]=h.split("/");
  const views={inbox,approvals,routing,runs,sequences,reconcile,ops,lead:()=>lead(arg),seq:()=>seq(arg)};document.getElementById("app").innerHTML=(views[v]||inbox)();
  document.querySelectorAll("#nav a").forEach(a=>a.classList.toggle("on",a.getAttribute("href")==="#"+(v==="lead"?"inbox":v==="seq"?"sequences":v)));window.scrollTo(0,0)}
window.addEventListener("hashchange",render);render();
</script></body></html>
"""
