"""The page's own actions, run in node without a browser: the demo does what the service does, and nothing typed is lost."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from leadengine.demo import demo_run
from leadengine.site import demo_state

WEB = Path(__file__).resolve().parent.parent / "leadengine" / "web"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")
STUB = """
const vm = require('vm'), fs = require('fs'), {data, files, body} = JSON.parse(fs.readFileSync(0, 'utf8')), store = {};
const el = () => new Proxy({innerHTML: '', textContent: '', style: {}, dataset: {}, classList: {}}, {get: (t, k) => k in t ? t[k] : k === 'querySelector' ? () => el() : k === 'querySelectorAll' ? () => [] : () => {}, set: (t, k, v) => (t[k] = v, true)});
const seen = {'#data': Object.assign(el(), {textContent: JSON.stringify(data)})}, get = s => /^#[a-z]+$/.test(s) ? seen[s] = seen[s] || el() : null;
const ctx = {console, structuredClone, Intl, Date, Math, JSON, Promise, URL, setTimeout: () => 0, clearTimeout() {}, setInterval() {}, addEventListener() {}, scrollTo() {}, innerWidth: 1400,
  location: {hash: '#desk'}, sessionStorage: {getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = v; }, removeItem: k => delete store[k]},
  document: {querySelector: get, querySelectorAll: () => [], getElementById: () => null, addEventListener() {}, activeElement: null, hidden: false}, replies: []};
ctx.window = {history: {replaceState: (a, b, h) => { ctx.location.hash = h; }}}; ctx.seen = seen;
vm.createContext(ctx); for (const f of files) vm.runInContext(f, ctx);
Promise.resolve(vm.runInContext(`(async () => {${body}})()`, ctx)).then(r => console.log(JSON.stringify(r)), e => { console.error(e); process.exit(1); });
"""


def page(body, data):
    app = (WEB / "app.js").read_text(encoding="utf-8").replace("/* views.js */", (WEB / "views.js").read_text(encoding="utf-8"))
    given = json.dumps({"data": data, "files": [(WEB / "rules.js").read_text(encoding="utf-8"), app], "body": body})
    p = subprocess.run(["node", "-e", STUB], input=given, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


@pytest.fixture(scope="module")
def state():
    return demo_state()


def lead(svc, lid):
    r = svc.s.get("leads", lid)
    return [r["_status"], r["route"]["owner"], r.get("response_minutes")]


def test_the_demo_does_what_the_service_does(state):
    svc = demo_run()
    svc.approve("nora", "W-207")
    svc.stop_sequence("nora", "W-206", "stopped by hand")
    svc.suppress("nora", "cobaltrail.example", "partner")
    want = [lead(svc, i) for i in ("W-207", "W-206", "B-301")]
    got = page("""local.approve('W-207'); local.stop('W-206'); local.suppress('cobaltrail.example', 'partner');
      return ['W-207', 'W-206', 'B-301'].map(i => [lead(i)._status, lead(i).route.owner, lead(i).response_minutes ?? null]);""", state)
    assert got == want and want[0][2] is not None


def test_undo_brings_back_what_was_typed(state):
    got = page("""for (const id of ['W-207', 'M-106']) {
        const x = items().find(x => x.id === id), t = textOf(x), mine = {subject: t.subject, body: t.body + ' PS'};
        ui.sel = id; ui.text[id] = mine; let undo; const b = {}; $('#toast').querySelector = () => b;
        await DO.send(id); if (items().some(x => x.id === id)) return 'not sent'; await b.onclick(); if (textOf(items().find(x => x.id === id)).body !== mine.body) return id; }
      return 'kept';""", state)
    assert got == "kept"


def test_a_correction_in_the_demo_does_not_restart_a_stopped_sequence(state):
    got = page("""const r = S.replies.find(r => r.kind === 'away'), q = seqOf(r.lead); local.stop(r.lead); local.readAs(r.id, 'away', '2026-12-04'); return q._status;""", state)
    assert got == "stopped"


def test_an_id_from_a_file_can_not_add_markup(state):
    data = json.loads(json.dumps(state))
    bad = 'x"><b class=evil>'
    for l in data["leads"]:
        if l["id"] == "W-207":
            l["id"] = bad
    for q in data["sequences"]:
        if q["lead"] == "W-207":
            q["lead"] = bad
    data["desk"][bad] = data["desk"].pop("W-207")
    got = page("""ui.sel = S.leads.find(l => l.id[0] === 'x').id; return [desk(true), leads(), leadPage(ui.sel), home()].map(h => h.includes('<b class=evil>'));""", data)
    assert got == [False] * 4


def test_an_older_answer_never_replaces_a_newer_state(state):
    got = page("""const first = {...S, now: '2026-11-20T10:00'}, second = {...S, now: '2026-11-20T11:00'}, wait = []; call = () => new Promise(r => wait.push(r));
      const a = load(), b = load(); wait[1](second); await b; wait[0](first); await a; return S.now;""".replace("call = ", "globalThis.fetch = ").replace(
        "wait.push(r))", "wait.push(s => r({ok: true, status: 200, headers: new Map([['content-type', 'application/json']]), json: () => s})))"), state)
    assert got == "2026-11-20T11:00"
