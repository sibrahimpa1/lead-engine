"""The web page: one HTML file with its CSS and JS inlined and allowed by hash in the Content-Security-Policy.

build() writes the published demo with the state of the demo week inside; the API serves the same page
without data (page(live=...)), and it then reads /api/state."""
from __future__ import annotations

import base64
import hashlib
import itertools
import json
from pathlib import Path

WEB = Path(__file__).resolve().parent / "web"


def demo_state() -> dict:
    """The service's state after the demo week (its own clock, so every build comes out the same)."""
    from .qualify import score
    from .service import demo_run
    from . import tuning as T

    svc = demo_run()
    s = svc.state("raf")
    ids, pool = [p["id"] for p in s["icp_analysis"]["proposals"]], svc.rescorable()
    s["whatif"] = {}
    for n in range(1, len(ids) + 1):
        for pick in itertools.combinations(s["icp_analysis"]["proposals"], n):
            s["whatif"][",".join(sorted(p["id"] for p in pick))] = T.what_if(pool, T.apply(svc.icp, list(pick)), score)
    for k in ("alerts", "deliveries", "limits_note", "me", "job_counts", "event_types", "schema_version"):
        s.pop(k, None)
    for j in s["jobs"]:
        j.pop("result", None)
        j.pop("payload", None)
    for a in s["audit"]:
        a.pop("hash", None)
        a.pop("prev_hash", None)
    return s


def page(data=None, live=None) -> tuple:
    """(html, Content-Security-Policy). `data` is a state to embed; `live` the options of a page served by the API."""
    css, rules, app, views, icons = ((WEB / f).read_text(encoding="utf-8") for f in ("app.css", "rules.js", "app.js", "views.js", "icons.svg"))
    css = css.replace("__FONT__", base64.b64encode((WEB / "plus-jakarta-sans.woff2").read_bytes()).decode(), 1)
    app = app.replace("/* views.js */", views, 1)

    def sha(text):
        return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'"
    csp = (f"default-src 'none'; script-src {sha(rules)} {sha(app)}; style-src {sha(css)}; img-src data:; font-src data:; "
           f"connect-src {chr(39) + ('self' if live else 'none') + chr(39)}; base-uri 'none'; form-action 'none'")
    body = json.dumps(dict(live, live=True) if live else data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for mark, text in (("__CSP__", csp), ("__STYLE__", css), ("__ICONS__", icons), ("__RULES__", rules), ("__APP__", app), ("__DATA__", body)):   # data last: it is never searched for marks
        html = html.replace(mark, text, 1)
    return html, csp


def build(out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page(demo_state())[0], encoding="utf-8")
    return out
