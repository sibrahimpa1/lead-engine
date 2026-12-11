import re

from leadengine.pipeline import demo
from leadengine.site import build


def test_site_is_self_contained(tmp_path):
    html = build(demo(tmp_path), tmp_path / "index.html").read_text()
    assert "Synthetic data" in html
    assert not re.search(r'<script[^>]+src=|<link[^>]+href="http', html)
    for view in ("desk", "leads", "speed", "tuning", "api", "routing", "batch", "sequences", "crm", "ops"):
        assert f'href="#{view}"' in html
    assert "relay-tour-2" in html          # first-run tour, shown once
