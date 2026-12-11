"""Build the static live demo from the demo report: one HTML file, inline CSS and JS, no CDNs."""
from __future__ import annotations

import json
from pathlib import Path

from .qualify import load_icp


def ops_payload() -> dict:
    """The service's state after the demo week (fake clock, so it is the same on every build)."""
    from . import tuning as T
    from .drafts import BANNED, MAX_WORDS
    from .platform.logs import RECENT
    from .qualify import score as score_fn
    from .service import OPEN_STATES, demo_run

    RECENT.clear()
    svc = demo_run()
    snap = svc.snapshot()
    for j in snap["jobs"]:
        j["payload"] = {k: v for k, v in j["payload"].items() if k not in ("csv", "form")}
    snap["logs"] = [{k: v for k, v in line.items() if k != "ts"} for line in list(RECENT)[-80:]]
    snap["sent"] = len(svc.adapters["gmail"].sent)
    snap["now"] = svc._now_iso()
    snap["checks"] = {"banned": BANNED, "max_words": MAX_WORDS}
    # ICP tuning as RevOps reviewed it (version 1), with a what-if for every combination of proposals
    icp0 = load_icp()
    review = T.analyse(svc.history, icp0)
    pool = []
    for r in snap["leads"]:
        if r["_status"] in OPEN_STATES + ("nurture", "approved") and r.get("lead") and not r["score"].get("disqualified"):
            pool.append(dict(r, score=score_fn(r["lead"], r.get("enrichment") or {}, icp0, r.get("existing_contact"))))
    ids = [p["id"] for p in review["proposals"]]
    whatif = {}
    for mask in range(1, 2 ** len(ids)):
        pick = [p for i, p in enumerate(review["proposals"]) if mask >> i & 1]
        whatif[",".join(sorted(p["id"] for p in pick))] = T.what_if(pool, T.apply(icp0, pick), score_fn)
    snap["tuning"] = {"review": review, "whatif": whatif, "applied": [a for a in snap["audit"] if a["action"] == "icp.changed"]}
    snap.pop("icp_analysis", None)
    return snap


def build(report: dict, out: Path) -> Path:
    data = {"run1": report["first"], "run2": report["second"]["summary"], "icp": load_icp(), "ops": ops_payload()}
    html = TEMPLATE.replace("/*__DATA__*/null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out


TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Relay: lead response desk for HubSpot teams</title>
<style>
:root{--bg:#f6f5f1;--panel:#fff;--ink:#14201d;--muted:#5f6b66;--line:#e2e4dd;--accent:#0d7a6b;--accent-soft:#e2f2ee;--rail:#10231f;--rail-ink:#c9d8d2;--lime:#d4f36b;
--ok:#15803d;--ok-soft:#e7f5ec;--warn:#a16207;--warn-soft:#fdf4dc;--bad:#c2410c;--bad-soft:#fdeee5;--code:#f1f2ed}
*{box-sizing:border-box}html,body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 -apple-system,"Segoe UI",Helvetica,Arial,sans-serif}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
.shell{display:grid;grid-template-columns:232px minmax(0,1fr);min-height:100vh}
.rail{background:var(--rail);color:var(--rail-ink);padding:18px 14px;display:flex;flex-direction:column;gap:4px;position:sticky;top:0;height:100vh;overflow:auto}
.logo{display:flex;align-items:center;gap:10px;margin:0 6px 14px}.logo i{width:30px;height:30px;border-radius:9px;background:var(--lime);display:grid;place-items:center;font-style:normal;font-weight:900;color:var(--rail)}
.logo b{color:#fff;font-size:17px;display:block;line-height:1.1}.logo small{font-size:12px;color:#8fa59d}
.grp{font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:#6f877f;margin:12px 8px 4px}
.rail a{display:flex;justify-content:space-between;align-items:center;color:var(--rail-ink);padding:7px 10px;border-radius:9px;font-weight:600;font-size:14px}
.rail a:hover{background:#1b3530;text-decoration:none}.rail a.on{background:var(--lime);color:var(--rail)}.rail a em{font-style:normal;font-size:11.5px;background:#c2410c;color:#fff;border-radius:999px;padding:0 7px}
.rail .foot{margin-top:auto;padding:12px 8px 0;border-top:1px solid #23403a;font-size:12px;color:#8fa59d}
.rail select{width:100%;margin:4px 0 10px;font:inherit;font-size:13.5px;padding:6px 8px;border-radius:8px;border:1px solid #2c4a43;background:#173029;color:#fff}
.clock{font:600 13px ui-monospace,Menlo,monospace;color:var(--lime)}
main{padding:22px 28px 60px;max-width:1360px;width:100%}
h1{font-size:24px;margin:0 0 6px;letter-spacing:-.02em}h2{font-size:16px;margin:22px 0 10px}.lede{color:var(--muted);max-width:860px;margin:0 0 16px}
.kpis{display:grid;grid-template-columns:repeat(6,1fr);gap:10px;margin:14px 0 18px}.kpi{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.kpi b{display:block;font-size:23px}.kpi span{font-size:12.5px;color:var(--muted)}
table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--line);border-radius:12px;overflow:hidden}
th,td{text-align:left;padding:9px 11px;border-top:1px solid var(--line);font-size:14px;vertical-align:top}th{background:#fafaf7;border-top:0;font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
td.n{text-align:right;font-variant-numeric:tabular-nums}tr.click{cursor:pointer}tr.click:hover td{background:#f8faf8}
.pill{display:inline-block;font-size:12px;font-weight:650;padding:2px 9px;border-radius:999px;white-space:nowrap}
.s-pending_approval{background:var(--accent-soft);color:var(--accent)}.s-needs_edit{background:var(--bad-soft);color:var(--bad)}.s-disqualified{background:#eee;color:#555}
.s-nurture{background:var(--warn-soft);color:var(--warn)}.s-queued{background:var(--warn-soft);color:var(--warn)}.s-sent{background:var(--ok-soft);color:var(--ok)}.s-approved{background:var(--ok-soft);color:var(--ok)}
.bar{height:8px;border-radius:4px;background:#e9ebe4;overflow:hidden;width:90px;display:inline-block;vertical-align:middle;margin-right:6px}.bar i{display:block;height:100%;background:var(--accent)}
.grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:18px;align-items:start}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin-bottom:14px}.panel h3{margin:0 0 10px;font-size:14.5px}
.kv{display:grid;grid-template-columns:120px 1fr;gap:5px 12px;font-size:14px}.kv dt{color:var(--muted)}.kv dd{margin:0}
.parts div{display:flex;justify-content:space-between;border-top:1px solid var(--line);padding:5px 0;font-size:13.5px}.parts div:first-child{border-top:0}
.pos{color:var(--ok);font-weight:650}.neg{color:var(--bad);font-weight:650}
.mail{background:var(--code);border-radius:10px;padding:12px 14px;white-space:pre-wrap;font-size:14px}
.check{font-size:13.5px;padding:3px 0}.check.bad{color:var(--bad)}.check.ok{color:var(--ok)}
.btns{display:flex;gap:8px;margin-top:12px;flex-wrap:wrap;align-items:center}button{font:inherit;font-weight:650;border-radius:9px;border:1px solid var(--line);background:var(--panel);padding:8px 14px;cursor:pointer;color:var(--ink)}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff}button:disabled{opacity:.45;cursor:not-allowed}
.note{font-size:13px;color:var(--muted)}.src{font-size:12px;color:var(--muted)}
.reps{display:grid;grid-template-columns:repeat(5,1fr);gap:10px}.rep{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:12px}
.rep b{display:block}.cap{height:10px;border-radius:5px;background:#e9ebe4;overflow:hidden;margin:8px 0 4px}.cap i{display:block;height:100%;background:var(--accent)}
code{font:13px ui-monospace,Menlo,monospace;background:var(--code);padding:1px 5px;border-radius:5px}
pre{font:12.5px/1.55 ui-monospace,Menlo,monospace;background:#10231f;color:#d8e6e0;border-radius:12px;padding:14px 16px;overflow:auto;margin:0}
.sev-high{background:var(--bad-soft);color:var(--bad)}.sev-medium{background:var(--warn-soft);color:var(--warn)}.sev-low{background:#eee;color:#555}
.q-sent,.q-done,.q-fixed,.q-completed,.q-accepted{background:var(--ok-soft);color:var(--ok)}.q-scheduled,.q-active{background:var(--accent-soft);color:var(--accent)}.q-cancelled,.q-stopped,.q-dropped,.q-duplicate,.q-revoked{background:#eee;color:#555}
.q-failed,.q-dead,.q-rejected{background:var(--bad-soft);color:var(--bad)}.q-queued,.q-awaiting,.q-open{background:var(--warn-soft);color:var(--warn)}
.steps{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}.step{border:1px solid var(--line);border-radius:12px;padding:12px;background:#fcfcfa}.step .mail{font-size:13px;max-height:220px;overflow:auto}
.ops2{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:18px;align-items:start}.mono{font:12.5px ui-monospace,Menlo,monospace}
.seqbar{display:flex;gap:4px}.seqbar i{width:22px;height:8px;border-radius:4px;background:#e2e4dd}.seqbar i.sent{background:var(--ok)}.seqbar i.scheduled{background:var(--accent)}.seqbar i.failed{background:var(--bad)}.seqbar i.queued{background:var(--warn)}
.ok{color:var(--ok);font-weight:650}.bad{color:var(--bad);font-weight:650}
/* response desk */
.desk{display:grid;grid-template-columns:300px minmax(0,1fr) 290px;gap:16px;align-items:start}
.queue{background:var(--panel);border:1px solid var(--line);border-radius:14px;overflow:hidden}
.queue h3{margin:0;padding:12px 14px;font-size:13px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);border-bottom:1px solid var(--line);display:flex;justify-content:space-between}
.qi{display:grid;grid-template-columns:44px 1fr;gap:10px;padding:11px 14px;border-bottom:1px solid var(--line);cursor:pointer;align-items:center}
.qi:hover{background:#f7faf8}.qi.on{background:var(--accent-soft);box-shadow:inset 3px 0 0 var(--accent)}.qi b{font-size:14px;display:block;line-height:1.25}.qi .src{line-height:1.3}
.ring{width:44px;height:44px;position:relative}.ring svg{transform:rotate(-90deg)}.ring span{position:absolute;inset:0;display:grid;place-items:center;font:700 10.5px ui-monospace,Menlo,monospace;text-align:center;line-height:1.05}
.tag{display:inline-block;font-size:11.5px;font-weight:650;border-radius:6px;padding:1px 6px;margin-right:4px;background:#eef0ea;color:#4a5651}.tag.hot{background:#fde3d3;color:#9a3412}.tag.blocked{background:var(--bad-soft);color:var(--bad)}.tag.esc{background:#fff1c2;color:#854d0e}
.work .head{display:flex;justify-content:space-between;gap:12px;align-items:flex-start;flex-wrap:wrap}
.said{border-left:3px solid var(--accent);background:#f7faf8;padding:8px 12px;border-radius:0 10px 10px 0;font-size:14px;margin:10px 0}
.editor input,.editor textarea{width:100%;font:inherit;font-size:14px;border:1px solid var(--line);border-radius:10px;padding:9px 11px;background:#fcfcfa;color:var(--ink)}
.editor textarea{min-height:190px;resize:vertical;line-height:1.5}.editor input:focus,.editor textarea:focus{outline:2px solid var(--accent-soft);border-color:var(--accent)}
.checks{display:grid;grid-template-columns:1fr 1fr;gap:2px 14px;margin-top:8px}
.clockcard .big{font:700 26px ui-monospace,Menlo,monospace;letter-spacing:-.02em}.clockcard .big.over{color:var(--bad)}
.toast{position:fixed;right:22px;bottom:22px;background:var(--rail);color:#fff;padding:11px 16px;border-radius:12px;font-size:14px;box-shadow:0 10px 30px rgba(0,0,0,.18);z-index:60}
/* leads list */
.filters{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0 0 12px}.filters input{font:inherit;padding:8px 12px;border-radius:10px;border:1px solid var(--line);min-width:260px}
.chip{border-radius:999px;padding:6px 12px;font-size:13px}.chip.on{background:var(--rail);color:#fff;border-color:var(--rail)}.filters select{font:inherit;padding:7px 10px;border-radius:10px;border:1px solid var(--line);background:#fff}
.pager{display:flex;gap:8px;align-items:center;justify-content:flex-end;margin-top:10px;font-size:13px;color:var(--muted)}
/* tuning */
.factor{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.rate{display:flex;align-items:center;gap:8px}.rate .bar{width:120px}.rate .bar i{background:#5b8f84}
.prop{display:grid;grid-template-columns:22px 1fr auto;gap:10px;align-items:start;border:1px solid var(--line);border-radius:12px;padding:12px;background:#fff;margin-bottom:8px}
.prop.applied{background:#f4f8f6}.prop input{margin-top:4px;width:16px;height:16px}.arrow{font:700 18px ui-monospace,Menlo,monospace;white-space:nowrap}
/* coach */
.coach{position:absolute;z-index:70;width:330px;background:#fff;border:1px solid var(--line);border-radius:14px;box-shadow:0 18px 50px rgba(16,35,31,.25);padding:14px 16px}
.coach b{display:block;margin-bottom:4px}.coach .note{margin:0 0 10px}.coach .row{display:flex;justify-content:space-between;align-items:center}
.glow{outline:3px solid var(--lime);outline-offset:3px;border-radius:12px}
@media (max-width:1180px){.desk{grid-template-columns:270px minmax(0,1fr)}.desk .ctx{grid-column:1/-1;display:grid;grid-template-columns:repeat(2,1fr);gap:14px}}
@media (max-width:900px){.shell{grid-template-columns:1fr}.rail{position:static;height:auto;flex-direction:row;flex-wrap:nowrap;overflow-x:auto;padding:10px 12px;gap:6px;align-items:center}
.rail .grp,.rail .foot,.logo small{display:none}.logo{margin:0 8px 0 0}.rail a{white-space:nowrap}main{padding:16px 14px 40px}
.desk,.desk .ctx,.grid,.ops2,.steps,.factor,.reps{grid-template-columns:1fr}.kpis{grid-template-columns:repeat(2,1fr)}.checks{grid-template-columns:1fr}.hide-sm{display:none}.coach{width:calc(100vw - 32px)}}
</style></head><body>
<div class="shell"><aside class="rail" id="rail">
<div class="logo"><i>R</i><div><b>Relay</b><small>Lead response desk</small></div></div>
<div class="grp">Work</div><a href="#desk" data-v="desk" data-g="nav-desk">Response desk<em id="cnt-open"></em></a><a href="#leads" data-v="leads">Leads</a><a href="#sequences" data-v="sequences">Sequences</a>
<div class="grp">Team</div><a href="#speed" data-v="speed">Speed to lead</a><a href="#routing" data-v="routing">Routing</a><a href="#tuning" data-v="tuning" data-g="nav-tuning">ICP tuning</a>
<div class="grp">Systems</div><a href="#crm" data-v="crm">CRM health</a><a href="#api" data-v="api">Webhooks and API</a><a href="#batch" data-v="batch">Batch import</a><a href="#ops" data-v="ops">Operations</a>
<div class="foot">Acting as<select id="as"></select><div class="clock" id="clock"></div><div style="margin-top:8px">Synthetic data: made-up people on .example domains, a fake HubSpot, recorded drafts. <a href="#" onclick="tour(0);return false" style="color:var(--lime)">Show the tour</a></div></div>
</aside><main id="app"></main></div>
<script>
const D=/*__DATA__*/null;const R=D.run1.results,S=D.run1.summary,O=D.ops,CH=O.checks,NOW=O.now;
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const LBL={pending_approval:"waiting for approval",needs_edit:"draft blocked",disqualified:"disqualified",nurture:"nurture",queued:"queued: no free rep",approved:"approved",sent:"sent"};
const ls=(k,d)=>{try{return JSON.parse(localStorage.getItem(k)||"null")||d}catch(e){return d}};const lsw=(k,v)=>{try{localStorage.setItem(k,JSON.stringify(v))}catch(e){}};
const DK=ls("relay-desk",{});const saveDK=()=>lsw("relay-desk",DK);
let AS=ls("relay-as","priya");
const user=u=>(O.users[u]||{name:u}).name;const role=u=>(O.users[u]||{}).role||"";
const pill=s=>`<span class="pill s-${s}">${esc(LBL[s]||s)}</span>`;
const qp=s=>{const k=String(s).split(":")[0].split(" ")[0];return `<span class="pill q-${esc(k)}">${esc(s)}</span>`};
const L=O.leads.filter(r=>r.lead);const byId=id=>L.find(r=>r.id===id);
const st=r=>(DK[r.id]&&DK[r.id].state)||r._status;
const owner=r=>(DK[r.id]&&DK[r.id].owner)||(r.route||{}).owner;
const reps=D.icp.routing.reps;
const t=s=>new Date(s.length===16?s+":00Z":s).getTime();
function fmtMins(m){m=Math.round(m);const a=Math.abs(m);if(a<60)return a+"m";if(a<1440)return Math.floor(a/60)+"h"+(a%60?String(a%60).padStart(2,"0"):"");return Math.floor(a/1440)+"d"}
function toast(msg){const d=document.createElement("div");d.className="toast";d.textContent=msg;document.body.appendChild(d);setTimeout(()=>d.remove(),3200)}
// the same checks drafts.check() runs in Python, so an edit is judged as you type
const fold=x=>String(x||"").trim().toLowerCase().replace(/ä/g,"ae").replace(/ö/g,"oe").replace(/ü/g,"ue").replace(/ß/g,"ss").normalize("NFKD").replace(/[̀-ͯ]/g,"");
function core(name){let n=String(name||"").trim(),re=/[,.]?\s+(inc|ltd|llc|gmbh|bv|ab|sa|plc|co|corp|limited|& co)\.?$/i;while(re.test(n))n=n.replace(re,"").trim();return fold(n)}
function check(subject,body,l){const text=subject+"\n"+body,low=text.toLowerCase(),p=[];
  if(l.first_name&&!body.toLowerCase().includes(l.first_name.toLowerCase()))p.push("does not greet the lead by first name");
  const c=core(l.company),ft=fold(text);if(c&&!ft.includes(c)&&!ft.split(/\s+/).includes(c.split(" ")[0]))p.push(`does not mention ${l.company}`);
  const known=`${l.message} ${l.title} ${l.company}`;(text.match(/\d[\d,.]*k?/g)||[]).forEach(n=>{n=n.replace(/[.,]+$/,"");if(!known.includes(n))p.push(`number '${n}' is not in anything the lead told us`)});
  CH.banned.forEach(w=>{if(low.includes(w))p.push(`makes a promise sales can't make: '${w}'`)});
  if(/\{[^}]*\}|\[[A-Z][^\]]*\]/.test(text))p.push("has an unfilled template placeholder");
  const w=body.split(/\s+/).filter(Boolean).length;if(w>CH.max_words)p.push(`${w} words, limit is ${CH.max_words}`);return p}
const RULES=[["greets by first name","first name"],["names the company","does not mention"],["numbers come from the lead","number"],["no promises sales can't make","promise"],["no template leftovers","placeholder"],["under "+CH.max_words+" words","words, limit"]];

function openLeads(){return L.filter(r=>["pending_approval","needs_edit"].includes(st(r))&&r.sla).sort((a,b)=>t(a.sla.due)-t(b.sla.due)||(a._status==="needs_edit"?-1:1)-(b._status==="needs_edit"?-1:1)||b.score.score-a.score.score)}
function ring(r){const total=r.sla.minutes,left=(t(r.sla.due)-t(NOW))/60000,frac=Math.max(0,Math.min(1,left/total)),over=left<0;
  const C=2*Math.PI*18;return `<div class="ring"><svg width="44" height="44"><circle cx="22" cy="22" r="18" fill="none" stroke="#e9ebe4" stroke-width="5"/><circle cx="22" cy="22" r="18" fill="none" stroke="${over?"#c2410c":"#0d7a6b"}" stroke-width="5" stroke-dasharray="${over?C:C*frac} ${C}" stroke-linecap="round"/></svg><span style="color:${over?"#c2410c":"#0d7a6b"}">${over?"+"+fmtMins(-left):fmtMins(left)}</span></div>`}
function tags(r){return `${r.score.hot?'<span class="tag hot">hot '+r.score.score+'</span>':'<span class="tag">score '+r.score.score+'</span>'}${r._status==="needs_edit"&&!DK[r.id]?'<span class="tag blocked">draft blocked</span>':""}${r.escalated?'<span class="tag esc">escalated</span>':""}${r.score_before!=null?'<span class="tag">was '+r.score_before+' before ICP v2</span>':""}`}
let SEL=null;
function desk(arg){
  const q=openLeads();if(arg)SEL=arg;if(!SEL||!byId(SEL))SEL=(q[0]||{}).id;const r=byId(SEL);
  const items=q.map(x=>`<div class="qi ${x.id===SEL?"on":""}" onclick="location.hash='#desk/${x.id}'">${ring(x)}<div><b>${esc(x.lead.first_name)} ${esc(x.lead.last_name)}</b><div class="src">${esc(x.lead.company)} · ${esc(user(owner(x)))}</div><div style="margin-top:3px">${tags(x)}</div></div></div>`).join("")||'<div class="qi"><div></div><div class="note">Nothing waiting. Every lead has an answer.</div></div>';
  const done=L.filter(x=>x.id.startsWith("W-")&&(x.responded_at||DK[x.id])).map(x=>{const m=x.response_minutes;const ok=m!=null&&m<=x.sla.minutes;return `<div class="qi" onclick="location.hash='#lead/${x.id}'"><div class="ring"><span style="color:${ok?"#15803d":"#c2410c"}">${m!=null?m+"m":"now"}</span></div><div><b>${esc(x.lead.first_name)} ${esc(x.lead.last_name)}</b><div class="src">${esc(x.lead.company)} · ${m!=null?(ok?"inside":"over")+" the "+x.sla.minutes+"-minute target":"approved here"}</div></div></div>`}).join("");
  document.getElementById("cnt-open").textContent=q.length||"";
  return `<h1>Response desk</h1><p class="lede">Every qualified lead from the website, chat and imports lands here with a response target from its score: 15 minutes for hot leads, 4 business hours for the rest. The rep answers by approving the first email; code checks the draft before an Approve button exists.</p>
  <div class="desk"><div><div class="queue" data-g="queue"><h3><span>Waiting for an answer</span><span>${q.length}</span></h3>${items}</div>
  <div class="queue" style="margin-top:14px"><h3><span>Answered today</span></h3>${done}</div></div>
  ${r?work(r):'<div class="panel">Select a lead.</div>'}</div>`}
function work(r){
  const l=r.lead,seq=O.sequences.find(q=>q.lead===r.id),d=DK[r.id]||{};const step=seq?seq.steps[0]:r.draft||{subject:"",body:""};
  const subj=d.subject!=null?d.subject:step.subject,body=d.body!=null?d.body:step.body;const probs=check(subj,body,l);
  const ow=owner(r),can=AS===ow||role(AS)==="Sales manager",approved=st(r)==="approved";
  const rules=RULES.map(([label,key])=>{const bad=probs.filter(p=>p.includes(key));return `<div class="check ${bad.length?"bad":"ok"}">${bad.length?"✕ "+esc(bad.join("; ")):"✓ "+esc(label)}</div>`}).join("");
  const why=!can?`${user(AS)} (${role(AS)}) can't approve: only ${user(ow)} or a sales manager. The API answers 403 and writes it to the audit log.`:probs.length?"Fix the failing checks and Approve unlocks.":"Approving schedules this email and two follow-ups; a reply, booking or unsubscribe stops them.";
  const later=seq?seq.steps.slice(1).map(s=>`<div class="src">Step ${s.n} · ${esc(s.local)} · ${esc(s.subject)}</div>`).join(""):"";
  const late=(t(NOW)-t(r.sla.due))/60000,esc_=r.escalated,sug=esc_&&esc_.suggest;
  const canRe=role(AS)==="Sales manager";const moved=d.owner&&d.owner!==r.route.owner;
  return `<div class="work"><div class="panel"><div class="head"><div><h1 style="font-size:21px">${esc(l.first_name)} ${esc(l.last_name)} · ${esc(l.company)}</h1>
   <div class="note">${esc(l.title)} · ${esc(l.country)} · ${esc(l.sources.join(", "))} · <a href="#lead/${r.id}">${r.id}</a></div></div><div>${tags(r)}${approved?pill("approved"):""}</div></div>
   ${l.message?`<div class="said">“${esc(l.message)}”</div>`:'<p class="note">No message: they only filled in the form.</p>'}
   <div class="editor" data-g="editor"><div class="note" style="margin:6px 0 4px">First email, drafted by the model${d.subject!=null||d.body!=null?", edited here":""}</div>
   <input id="ed-s" value="${esc(subj)}" ${approved?"disabled":""} oninput="edit('${r.id}')"><div style="height:8px"></div><textarea id="ed-b" ${approved?"disabled":""} oninput="edit('${r.id}')">${esc(body)}</textarea>
   <div class="checks" id="checks">${rules}</div>
   <div class="btns"><button class="primary" id="ap" ${probs.length||!can||approved?"disabled":""} onclick="approve('${r.id}')">${approved?"Approved by "+esc(user(d.by||ow)):"Approve and schedule"}</button>${d.subject!=null||d.body!=null||d.state?`<button onclick="resetLead('${r.id}')">Reset</button>`:""}<span class="note" id="why">${approved?"Scheduled. Nothing else to do here.":esc(why)}</span></div></div>
   ${later?`<div style="margin-top:12px"><div class="note">Then, if there's no reply</div>${later}</div>`:""}</div></div>
  <div class="ctx"><div class="panel clockcard"><h3>Response clock</h3><div class="big ${late>0?"over":""}">${late>0?"+"+fmtMins(late)+" late":fmtMins(-late)+" left"}</div>
   <dl class="kv" style="grid-template-columns:90px 1fr;margin-top:8px"><dt>Arrived</dt><dd>${esc(r.received_at.replace("T"," "))} UTC</dd><dt>Target</dt><dd>${r.sla.minutes} min${r.score.hot?" (hot)":""}, business hours</dd><dt>Due</dt><dd>${esc(r.sla.due.replace("T"," "))} UTC</dd></dl></div>
   ${esc_?`<div class="panel" data-g="escalation"><h3>Escalated to the sales manager</h3><p class="note" style="margin:0 0 8px">${esc(esc_.at.replace("T"," "))} UTC, ${esc_.late_minutes} min past target. Slack alert to ${esc(O.settings.alert_channel)} and the <code>sla.breached</code> webhook.</p>
     ${sug?`<div><b>${esc(sug.name)}</b> has room<div class="src">${esc(sug.why)}</div></div><div class="btns"><button ${!canRe||moved?"disabled":""} onclick="reassign('${r.id}','${sug.rep}')">${moved?"Reassigned to "+esc(user(d.owner)):"Reassign to "+esc(sug.name)}</button></div><p class="note">${canRe?"Ownership, the draft's signature and HubSpot follow the lead.":"Only a sales manager reassigns. Switch Acting as to Nora."}</p>`:'<p class="note">No rep with room in this territory.</p>'}</div>`:`<div class="panel" data-g="escalation"><h3>Escalation</h3><p class="note" style="margin:0">If this lead passes its target, the sales manager gets a Slack alert with a rep who has room, once.</p></div>`}
   <div class="panel"><h3>Why score ${r.score.score}</h3><div class="parts">${r.score.parts.map(p=>`<div><span>${esc(p.label)}</span><span class="${p.points<0?"neg":"pos"}">${p.points>0?"+":""}${p.points}</span></div>`).join("")}</div>
   <p class="note" style="margin-bottom:0">Owner ${esc(user(ow))}: ${esc(moved?"reassigned on the desk":r.route.reason)}</p></div></div>`}
function edit(id){const r=byId(id),s=document.getElementById("ed-s").value,b=document.getElementById("ed-b").value;DK[id]=Object.assign(DK[id]||{},{subject:s,body:b});saveDK();
  const probs=check(s,b,r.lead),ow=owner(r),can=AS===ow||role(AS)==="Sales manager";
  document.getElementById("checks").innerHTML=RULES.map(([label,key])=>{const bad=probs.filter(p=>p.includes(key));return `<div class="check ${bad.length?"bad":"ok"}">${bad.length?"✕ "+esc(bad.join("; ")):"✓ "+esc(label)}</div>`}).join("");
  document.getElementById("ap").disabled=probs.length>0||!can;document.getElementById("why").textContent=!can?`${user(AS)} can't approve this lead.`:probs.length?"Fix the failing checks and Approve unlocks.":"All checks pass. Approve to schedule it."}
function approve(id){DK[id]=Object.assign(DK[id]||{},{state:"approved",by:AS});saveDK();toast(`Approved by ${user(AS)}: first email scheduled, follow-ups queued.`);render()}
function reassign(id,rep){DK[id]=Object.assign(DK[id]||{},{owner:rep});saveDK();toast(`Reassigned to ${user(rep)} by ${user(AS)}. Audited, and HubSpot's owner follows.`);render()}
function resetLead(id){delete DK[id];saveDK();render()}
const LF=Object.assign({q:"",f:"all",owner:"",page:0},ls("relay-lf",{}));
function leads(){
  return `<h1>Leads</h1><p class="lede">Every lead the engine has seen, from the Monday import and from the website and chat since. Search runs over name, company, email, title and message, the same as <code>GET /api/leads?q=</code>.</p>
  <div class="filters"><input id="lq" placeholder="Search leads" value="${esc(LF.q)}" oninput="LF.q=this.value;LF.page=0;lsw('relay-lf',LF);drawLeads()">
  ${[["all","All"],["hot","Hot"],["waiting","Waiting"],["blocked","Blocked"],["answered","Answered"],["nurture","Nurture"],["disqualified","Disqualified"]].map(([k,v])=>`<button class="chip ${LF.f===k?"on":""}" onclick="LF.f='${k}';LF.page=0;lsw('relay-lf',LF);render()">${v}</button>`).join("")}
  <select onchange="LF.owner=this.value;LF.page=0;lsw('relay-lf',LF);drawLeads()"><option value="">Any owner</option>${Object.keys(reps).map(k=>`<option value="${k}" ${LF.owner===k?"selected":""}>${esc(reps[k].name)}</option>`).join("")}</select></div>
  <div id="lt"></div>`}
function drawLeads(){
  const words=LF.q.toLowerCase().split(/\s+/).filter(Boolean);
  const f={all:()=>true,hot:r=>r.score.hot,waiting:r=>st(r)==="pending_approval",blocked:r=>st(r)==="needs_edit",answered:r=>["approved","sent"].includes(st(r)),nurture:r=>st(r)==="nurture",disqualified:r=>st(r)==="disqualified"}[LF.f];
  const rows=L.filter(r=>f(r)&&(!LF.owner||owner(r)===LF.owner)&&words.every(w=>[r.id,r.lead.first_name,r.lead.last_name,r.lead.company,r.lead.email,r.lead.title,r.lead.message].join(" ").toLowerCase().includes(w)))
    .sort((a,b)=>(b.received_at||"").localeCompare(a.received_at||"")||b.score.score-a.score.score);
  const per=12,pages=Math.max(1,Math.ceil(rows.length/per));LF.page=Math.min(LF.page,pages-1);
  const body=rows.slice(LF.page*per,LF.page*per+per).map(r=>{const l=r.lead;return `<tr class="click" onclick="location.hash='#lead/${r.id}'"><td><a href="#lead/${r.id}">${r.id}</a>${r.merged&&r.merged.length>1?`<div class="src">+${r.merged.length-1} merged</div>`:""}</td>
   <td><b>${esc(l.first_name)} ${esc(l.last_name)}</b><div class="src">${esc(l.title)}</div></td><td>${esc(l.company)}<div class="src">${esc(l.country)} · ${esc(l.sources.join(", "))}</div></td>
   <td><span class="bar"><i style="width:${r.score.score}%"></i></span>${r.score.score}</td><td>${esc(owner(r)?user(owner(r)):"-")}</td><td>${pill(st(r))}</td>
   <td class="hide-sm src">${r.response_minutes!=null?r.response_minutes+" min":r.sla?"due "+esc(r.sla.due.slice(5).replace("T"," ")):""}</td></tr>`}).join("");
  document.getElementById("lt").innerHTML=`<table><thead><tr><th>Lead</th><th>Person</th><th>Company</th><th>Score</th><th>Owner</th><th>Status</th><th class="hide-sm">Response</th></tr></thead><tbody>${body||'<tr><td colspan="7" class="note">No leads match.</td></tr>'}</tbody></table>
  <div class="pager">${rows.length} leads · page ${LF.page+1} of ${pages} <button ${LF.page?"":"disabled"} onclick="LF.page--;drawLeads()">Previous</button><button ${LF.page<pages-1?"":"disabled"} onclick="LF.page++;drawLeads()">Next</button></div>`}
function lead(id){
  const r=byId(id);if(!r)return "<p>Unknown lead.</p>";const l=r.lead,s=st(r);
  const en=Object.entries(r.enrichment||{}).map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(Array.isArray(v.value)?v.value.join(", ")||"-":v.value)}<div class="src">${esc(v.source)}</div></dd>`).join("");
  const parts=r.score.disqualified.length?r.score.disqualified.map(d=>`<div><span>${esc(d)}</span><span class="neg">disqualified</span></div>`).join(""):
    r.score.parts.map(p=>`<div><span>${esc(p.label)}</span><span class="${p.points<0?"neg":"pos"}">${p.points>0?"+":""}${p.points}</span></div>`).join("")+`<div><b>Total (0-100)</b><b>${r.score.score}</b></div>`;
  const merged=(r.merge_reasons||[]).length?r.merge_reasons.map(m=>`<div class="note">${esc(m)}</div>`).join(""):'<div class="note">No duplicates.</div>';
  const draft=r.draft?`<div class="panel"><h3>First email</h3><div class="note">Subject: ${esc(r.draft.subject)}</div><div class="mail">${esc(r.draft.body)}</div>
   ${r.draft_problems.length?r.draft_problems.map(p=>`<div class="check bad">✕ ${esc(p)}</div>`).join(""):'<div class="check ok">✓ passes every check</div>'}
   ${["pending_approval","needs_edit"].includes(s)&&r.sla?`<div class="btns"><a href="#desk/${r.id}"><button class="primary">Open on the response desk</button></a></div>`:""}</div>`:
   `<div class="panel"><h3>No email</h3><p class="note">${r.score.disqualified.length?"Disqualified leads get no sales email.":!r.route.owner?"No owner yet, so no email.":"Not qualified: goes to the nurture list."}</p></div>`;
  const clock=r.sla?`<div class="panel"><h3>Response</h3><dl class="kv"><dt>Arrived</dt><dd>${esc(r.received_at.replace("T"," "))} UTC</dd><dt>Target</dt><dd>${r.sla.minutes} min, due ${esc(r.sla.due.replace("T"," "))}</dd>
   <dt>Answered</dt><dd>${r.responded_at?esc(r.responded_at.replace("T"," "))+` (${r.response_minutes} business min)`:"not yet"}</dd>${r.escalated?`<dt>Escalated</dt><dd>${esc(r.escalated.at.replace("T"," "))}, ${r.escalated.late_minutes} min late${r.escalated.suggest?`, suggested ${esc(r.escalated.suggest.name)}`:""}</dd>`:""}</dl></div>`:"";
  return `<p><a href="#leads">← Leads</a></p><h1>${esc(l.first_name)} ${esc(l.last_name)} · ${esc(l.company)}</h1><p class="lede">${esc(l.title)} · ${esc(l.email)} · ${pill(s)}</p>
  <div class="grid"><div><div class="panel"><h3>Lead after merge</h3><dl class="kv"><dt>Sources</dt><dd>${esc(l.sources.join(", "))}</dd><dt>Rows</dt><dd>${esc((r.merged||[r.id]).join(", "))}</dd><dt>Phone</dt><dd>${esc(l.phone||"-")}</dd><dt>Intent</dt><dd>${esc(l.page||"-")}</dd><dt>Message</dt><dd>${esc(l.message||"-")}</dd></dl>${merged}</div>
  <div class="panel"><h3>Enrichment</h3>${en?`<dl class="kv">${en}</dl>`:'<p class="note">Nothing found (personal email or unknown domain). Nothing is guessed.</p>'}</div>
  <div class="panel"><h3>Routing and CRM</h3><dl class="kv"><dt>Owner</dt><dd>${esc(r.route.owner_name||"none")}</dd><dt>Why</dt><dd>${esc(r.route.reason)}</dd>
  <dt>CRM write</dt><dd>${r.crm?`${esc(r.crm.op)} ${esc(r.crm.id)}${r.crm.fields.length?`<div class="src">fields: ${esc(r.crm.fields.join(", "))}</div>`:""}`:"not written (junk or competitor)"}</dd>
  ${r.existing_contact?`<dt>Already in CRM</dt><dd>${esc(r.existing_contact.id)}, owner ${esc(r.existing_contact.owner)}, ${esc(r.existing_contact.lifecycle)}<div class="src">owner is never overwritten</div></dd>`:""}</dl></div></div>
  <div>${clock}<div class="panel"><h3>Score${r.score_before!=null?` (was ${r.score_before} before ICP v2)`:""}</h3><div class="parts">${parts}</div><p class="note">Weights live in the ICP (now version ${O.settings.icp_version||2}). The model plays no part in the score.</p></div>${draft}</div></div>`}

function speed(){
  const sp=O.speed,W=L.filter(r=>r.id.startsWith("W-")&&r.sla);const t0=t(NOW.slice(0,10)+"T09:00"),t1=t(NOW.slice(0,10)+"T12:45"),w=860,x=v=>40+(v-t0)/(t1-t0)*(w-60);
  const ticks=[9,10,11,12].map(h=>`<line x1="${x(t0+(h-9)*36e5)}" x2="${x(t0+(h-9)*36e5)}" y1="10" y2="${30+W.length*34}" stroke="#e2e4dd"/><text x="${x(t0+(h-9)*36e5)}" y="${44+W.length*34}" font-size="11" fill="#5f6b66" text-anchor="middle">${h}:00</text>`).join("");
  const rows=W.map((r,i)=>{const y=24+i*34,a=t(r.received_at),due=t(r.sla.due),end=r.responded_at?t(r.responded_at):t(NOW);
    return `<text x="0" y="${y+4}" font-size="12" fill="#14201d">${esc(r.lead.first_name)}</text><rect x="${x(a)}" y="${y-6}" width="${Math.max(2,x(Math.min(end,due))-x(a))}" height="12" rx="3" fill="#0d7a6b"/>
    ${end>due?`<rect x="${x(due)}" y="${y-6}" width="${Math.max(2,x(end)-x(due))}" height="12" rx="3" fill="#c2410c"/>`:""}<line x1="${x(due)}" x2="${x(due)}" y1="${y-10}" y2="${y+10}" stroke="#14201d" stroke-dasharray="2 2"/>
    <text x="${Math.min(w-4,x(end)+6)}" y="${y+4}" font-size="11" fill="#5f6b66">${r.responded_at?r.response_minutes+" min"+(String(r.route.reason).startsWith("reassigned")?" · reassigned":""):"waiting"}</text>`}).join("");
  const by=Object.entries(sp.by_rep).map(([k,v])=>`<tr><td>${esc(user(k))}</td><td class="n">${v.median} min</td><td class="n">${v.count}</td><td>${esc(reps[k]?reps[k].territory:"")}</td></tr>`).join("");
  const al=O.alerts.map(a=>`<tr><td class="mono">${esc(a.key)}</td><td>${esc(a.text)}</td></tr>`).join("");
  return `<h1>Speed to lead</h1><p class="lede">Time from a lead arriving to the rep's approved first email, counted in business hours (08:00 to 18:00 UTC, weekdays, holidays skipped). A lead past its target is escalated once to the sales manager, with a rep who has room in the same territory.</p>
  <div class="kpis"><div class="kpi"><b>${sp.median_hot} min</b><span>median, hot leads</span></div><div class="kpi"><b>${sp.median_other} min</b><span>median, other qualified</span></div><div class="kpi"><b>${sp.within_target} of ${sp.responded}</b><span>answered inside target</span></div>
  <div class="kpi"><b>${sp.breached}</b><span>escalations</span></div><div class="kpi"><b>${O.settings.sla_hot_minutes} / ${O.settings.sla_minutes}</b><span>target minutes, hot / other</span></div><div class="kpi"><b>${openLeads().length}</b><span>waiting now</span></div></div>
  <div class="panel"><h3>Friday morning, lead by lead</h3><svg viewBox="0 0 ${w} ${54+W.length*34}" width="100%" role="img" aria-label="Response timeline">${ticks}${rows}</svg>
  <p class="note" style="margin:6px 0 0">Green: inside the target. Orange: past it. Dashed line: the due time. Hana wrote twice (form, then chat) and is one lead.</p></div>
  <div class="grid"><div><h2>By rep</h2><table><thead><tr><th>Rep</th><th>Median</th><th>Answered</th><th>Territory</th></tr></thead><tbody>${by}</tbody></table></div>
  <div><h2>Alerts sent to ${esc(O.settings.alert_channel)}</h2><table><thead><tr><th>Key</th><th>Message</th></tr></thead><tbody>${al}</tbody></table><p class="note">Each alert has an idempotency key, so a retry never posts twice.</p></div></div>`}

let PICK=null;
function tuning(){
  const T=O.tuning,rv=T.review,applied=new Set((T.applied[0]||{detail:{changes:[]}}).detail.changes.map(c=>c.id));
  if(!PICK)PICK=rv.proposals.filter(p=>!applied.has(p.id)).map(p=>p.id);
  const key=PICK.slice().sort().join(","),wi=PICK.length?T.whatif[key]||[]:[];
  const props=rv.proposals.map(p=>`<label class="prop ${applied.has(p.id)?"applied":""}"><input type="checkbox" ${PICK.includes(p.id)?"checked":""} onchange="togglePick('${p.id}')">
   <div><b>${esc(p.factor_label)}: ${esc(p.value)}</b><div class="note">${esc(p.why)}. ${p.n} leads, z ${p.z}.</div>${applied.has(p.id)?'<div class="src">Applied by Raf in version 2</div>':'<div class="src">Not applied yet</div>'}</div>
   <div class="arrow">${p.from} → <span style="color:${p.to>p.from?"#15803d":"#c2410c"}">${p.to}</span></div></label>`).join("");
  const facs=rv.factors.map(f=>`<div class="panel"><h3>${esc(f.label)}</h3><table><thead><tr><th>Value</th><th>Points</th><th>Booked a meeting</th><th class="hide-sm">Leads</th><th>Deserves</th></tr></thead><tbody>${f.rows.map(r=>`<tr><td>${esc(r.value)}</td><td class="n">${r.points}</td>
   <td><div class="rate"><span class="bar"><i style="width:${Math.round((r.rate||0)*100)}%"></i></span>${r.rate!=null?Math.round(r.rate*100)+"%":"-"}</div><div class="src">${esc(r.why)}</div></td><td class="n hide-sm">${r.n}</td><td class="n">${r.deserves==null?"-":`<b class="${Math.abs(r.deserves-r.points)>=4?(r.deserves>r.points?"ok":"bad"):""}">${r.deserves}</b>`}</td></tr>`).join("")}</tbody></table></div>`).join("");
  const wiRows=wi.map(c=>`<tr><td><a href="#lead/${c.id}">${esc(c.name)}</a><div class="src">${esc(c.company)}</div></td><td class="n">${c.from} → ${c.to}</td><td>${esc(c.tier_from)} → <b>${esc(c.tier_to)}</b></td><td>${esc(c.effect)}</td></tr>`).join("");
  const canApply=role(AS)==="RevOps admin";
  return `<h1>ICP tuning</h1><p class="lede">Are the scoring weights right? ${rv.leads} past leads (${esc(rv.period)}) are compared with the points each value gets. A change is proposed only with at least ${rv.rules.min_leads} leads, a clear difference (z ≥ ${rv.rules.min_z}) and a shift of ${rv.rules.min_shift}+ points on that factor's own scale. Nothing changes until RevOps applies it, and every change is a new ICP version.</p>
  <div class="grid"><div><h2>Proposals, as reviewed on Friday</h2>${props}
   <div class="btns"><button class="primary" ${!canApply||!PICK.length||PICK.every(p=>applied.has(p))?"disabled":""} onclick="toast('Applied as ICP version 3 by '+user(AS)+': open leads are rescored in a background job.')">Apply selected as version 3</button><span class="note">${canApply?"Applies only the unapplied ones; the response targets set on arrival stay.":"Only RevOps applies an ICP. Switch Acting as to Raf."}</span></div>
   <p class="note">Amira tried to apply them first and was refused (audit log). The evals plant three wrong weights in seeded histories and check how often they are found and how often something else is proposed.</p></div>
  <div><h2>What-if on today's leads</h2><div class="panel"><p class="note" style="margin-top:0">With ${PICK.length?"the "+PICK.length+" selected change"+(PICK.length>1?"s":""):"nothing selected"}, against version 1:</p>
   ${wi.length?`<table><thead><tr><th>Lead</th><th>Score</th><th>Tier</th><th>Effect</th></tr></thead><tbody>${wiRows}</tbody></table>`:'<p class="note">No lead in the queue changes tier or moves 8+ points.</p>'}</div></div></div>
  <h2>Outcomes per factor</h2><div class="factor">${facs}</div>`}
function togglePick(id){PICK=PICK.includes(id)?PICK.filter(x=>x!==id):PICK.concat(id);render(true)}

function api(){
  const subs=O.subscriptions.map(s=>`<tr><td class="mono">${esc(s.url)}</td><td>${s.events.map(e=>`<code>${esc(e)}</code>`).join(" ")}</td><td class="mono">${esc(s.secret)}</td><td>${esc(user(s.created_by))}</td></tr>`).join("");
  const del=O.jobs.filter(j=>j.kind==="webhook.deliver").sort((a,b)=>b.id-a.id).slice(0,14).map(j=>`<tr><td><code>${esc(j.payload.event)}</code></td><td class="mono">${esc(j.payload.id)}</td><td class="n">${j.attempts}</td><td>${qp(j.status)}${j.last_error?`<div class="src">${esc(j.last_error)}</div>`:""}</td></tr>`).join("");
  const inb=O.webhook_events.map(e=>`<tr><td class="mono">${esc(e.event_id||"-")}</td><td>${qp(e.outcome)}</td><td class="src">${esc(e.reason||"")}</td></tr>`).join("");
  const keys=O.keys.map(k=>`<tr><td class="mono">${esc(k.prefix)}…</td><td>${esc(user(k.user_id))}</td><td>${esc(k.label)}</td><td>${k.revoked_at?qp("revoked"):qp("active")}</td></tr>`).join("");
  const first=O.deliveries.find(d=>d.op==="post");
  return `<h1>Webhooks and API</h1><p class="lede">Websites and chat send leads to <code>POST /api/leads</code> with an API key and an Idempotency-Key. Mailbox and calendar events come in signed. Your own systems subscribe to Relay's events, signed the same way, retried with backoff when they fail.</p>
  <div class="grid"><div><h2>Outgoing subscriptions</h2><table><thead><tr><th>URL</th><th>Events</th><th>Secret</th><th>By</th></tr></thead><tbody>${subs}</tbody></table>
   <h2>Recent deliveries</h2><table><thead><tr><th>Event</th><th>Id</th><th>Tries</th><th>Status</th></tr></thead><tbody>${del}</tbody></table><p class="note">The receiver answered 503 once; the delivery retried and went through. Each event id is delivered once per subscription.</p></div>
  <div><h2>Incoming mailbox events</h2><table><thead><tr><th>Event id</th><th>Outcome</th><th>Why</th></tr></thead><tbody>${inb}</tbody></table>
   <p class="note">Signed with HMAC-SHA256 over <code>timestamp.body</code>. Older than ${O.settings.webhook_tolerance_seconds} s is refused, so a captured request can't be replayed; a provider retry is recorded once.</p>
   <h2>API keys</h2><table><thead><tr><th>Key</th><th>Acts as</th><th>Label</th><th>State</th></tr></thead><tbody>${keys}</tbody></table><p class="note">Stored as hashes and shown once. Every caller is rate-limited (${O.settings.rate_per_minute}/min, 429 with Retry-After).</p></div></div>
  <h2>Try it</h2><div class="grid"><pre>curl -X POST $RELAY/api/leads \\
  -H "X-API-Key: rl_…" -H "Idempotency-Key: sub_51a" \\
  -H "Content-Type: application/json" \\
  -d '{"first_name":"Hana","last_name":"Novak",
       "email":"hana.novak@quillpay.example",
       "company":"Quillpay","title":"VP Revenue Operations",
       "country":"CZ","page":"demo","source":"webform"}'
# 202 {"status":"queued", "result":{"lead":"W-201","score":80,...}}</pre>
  <pre># verify a Relay webhook (Python)
ts = request.headers["X-Relay-Timestamp"]
expected = hmac.new(secret.encode(),
    f"{ts}.".encode() + request.body, "sha256").hexdigest()
assert hmac.compare_digest(expected,
    request.headers["X-Relay-Signature"])
# ${first?esc(first.headers["X-Relay-Event"])+" "+esc(first.headers["X-Relay-Signature"].slice(0,16))+"…":""}</pre></div>`}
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

const TOUR=[["queue","Open leads, by time left","Every qualified lead gets a response target from its score: 15 minutes when hot, 4 business hours otherwise. The ring shows what's left, orange once it's late."],
 ["editor","Fix a blocked draft","Noah's first email offers a discount and a number he never gave, so code blocked it. Edit it here: the same checks run as you type, and Approve unlocks when they pass."],
 ["escalation","Late leads reach the manager","Past the target, the sales manager gets one Slack alert with a rep who has room. Switch Acting as to Nora to reassign it."],
 ["nav-tuning","Tune the ICP from outcomes","Last quarter's meetings against the scoring weights, with a what-if on today's leads before RevOps applies anything."]];
let TI=-1;
function tour(i){TI=i;if(i===0&&!location.hash.startsWith("#desk"))location.hash="#desk";drawCoach()}
function drawCoach(){document.querySelectorAll(".coach").forEach(e=>e.remove());document.querySelectorAll(".glow").forEach(e=>e.classList.remove("glow"));
  if(TI<0||TI>=TOUR.length){lsw("relay-tour-2",1);return}const [g,title,text]=TOUR[TI];const el=document.querySelector(`[data-g="${g}"]`);if(!el){TI=-1;return}
  el.classList.add("glow");const r=el.getBoundingClientRect(),c=document.createElement("div");c.className="coach";
  c.innerHTML=`<b>${TI+1} of ${TOUR.length} · ${esc(title)}</b><p class="note">${esc(text)}</p><div class="row"><button onclick="TI=-1;drawCoach()">Skip</button><button class="primary" onclick="TI++;drawCoach()">${TI===TOUR.length-1?"Done":"Next"}</button></div>`;
  document.body.appendChild(c);const narrow=innerWidth<900;let left=narrow?16:r.right+14,top=r.top+scrollY;
  if(!narrow&&left+340>innerWidth){left=Math.max(16,r.left-344)}if(narrow||g==="queue"&&innerWidth<1180){top=r.bottom+scrollY+10;left=narrow?16:r.left}
  c.style.left=left+"px";c.style.top=Math.max(12,top)+"px";if(narrow||top>scrollY+innerHeight-200)c.scrollIntoView({block:"center",behavior:"instant"})}
function render(keep){const h=decodeURIComponent(location.hash.slice(1))||"desk";const [v,arg]=h.split("/");const y=scrollY;
  const views={desk:()=>desk(arg),leads,lead:()=>lead(arg),speed,tuning,api,routing,batch:runs,sequences,seq:()=>seq(arg),crm:reconcile,ops};
  document.getElementById("app").innerHTML=(views[v]||views.desk)();if(v==="leads")drawLeads();
  const nav=v==="lead"?"leads":v==="seq"?"sequences":v;document.querySelectorAll("#rail a[data-v]").forEach(a=>a.classList.toggle("on",a.dataset.v===nav));
  document.getElementById("cnt-open").textContent=openLeads().length||"";window.scrollTo(0,keep?y:0);if(TI>=0)drawCoach()}
const sel=document.getElementById("as");sel.innerHTML=Object.entries(O.users).filter(([k,u])=>u.role!=="Service").map(([k,u])=>`<option value="${k}" ${k===AS?"selected":""}>${esc(u.name)} · ${esc(u.role)}</option>`).join("");
sel.onchange=()=>{AS=sel.value;lsw("relay-as",AS);render(true)};
document.getElementById("clock").textContent="Fri 20 Nov · "+NOW.slice(11)+" UTC";
window.addEventListener("hashchange",()=>render());render();
if(!location.hash&&!ls("relay-tour-2",0))setTimeout(()=>tour(0),350);
</script></body></html>
"""
