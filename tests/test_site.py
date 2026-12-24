import json
import re

import pytest

from leadengine.site import build, page


@pytest.fixture(scope="module")
def html(tmp_path_factory):
    return build(tmp_path_factory.mktemp("site") / "index.html").read_text(encoding="utf-8")


def test_site_is_self_contained(html):
    assert "Demo data" in html and "made up" in html
    assert not re.search(r'<script[^>]+src=|<link[^>]+href="http|@import|url\((?!#|"?data:)', html)
    for view in ("desk", "leads", "team", "crm", "scoring", "admin"):
        assert f'{view}: "' in html
    for old in ("speed", "tuning", "api", "routing", "batch", "sequences", "ops", "seq"):     # published links keep working
        assert re.search(rf'OLD = {{[^}}]*\b{old}: "', html)
    assert "relay-tour" not in html


def test_the_page_allows_only_its_own_code(html):
    csp = re.search(r'Content-Security-Policy" content="([^"]+)"', html).group(1)
    assert "unsafe" not in csp and "connect-src 'none'" in csp and csp.count("sha256-") == 3
    assert not re.search(r'\son(?:click|load|error|change)=|\sstyle="', html)


def test_the_page_says_sample_and_carries_no_secrets(html):
    state = json.loads(re.search(r'id="data">(.*?)</script>', html, re.S).group(1))
    assert state["settings"]["webhook_secret"] == "(set)" and "hash" not in state["keys"][0]
    assert "demo-secret-not-a-real-key" not in html
    assert not re.search(r"recorded (?:draft|model)|claude-", html, re.I)


def test_data_cannot_close_the_script():
    html, _ = page({"x": "</script><script>alert(1)</script><!--"})
    assert "<script>alert(1)" not in html


def test_the_service_serves_the_page_without_data():
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from leadengine.api import make_app
    from leadengine.demo import demo_week
    c = TestClient(make_app(demo_week().svc))
    r = c.get("/")
    csp = r.headers["content-security-policy"]
    assert r.status_code == 200 and "unsafe" not in csp and "connect-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert ".example" not in r.text.split('id="data">')[1].split("</script>")[0]          # names and emails need a sign-in
    assert c.get("/api/state").status_code == 401 and c.get("/api/state", headers={"X-User": "nora"}).status_code == 401
