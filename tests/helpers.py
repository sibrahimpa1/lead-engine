import json

from leadengine.platform.access import sign
from leadengine.platform.store import Store
from leadengine.service import Service

FRI = 1795165200.0  # 2026-11-20 09:00 UTC
FORM = {"first_name": "Hana", "last_name": "Novak", "email": "hana.novak@quillpay.example", "company": "Quillpay",
        "title": "VP Revenue Operations", "country": "CZ", "page": "demo", "message": "Routing for 3 regions.", "source": "webform"}


class Bench:
    """A service with a clock the test moves."""

    def __init__(self, at=FRI, **kw):
        self.clock = [at]
        self.s = Service(Store(":memory:", clock=lambda: self.clock[0]), **kw)

    def add(self, sub="s1", **kw):
        self.s.intake("forms", dict(FORM, **kw), sub)
        self.s.jobs.run_due()
        return self.s.s.list("leads")[-1]

    def work(self, minutes=1):
        for _ in range(minutes):
            self.s.schedule()
            self.s.dispatch()
            self.s.jobs.run_due()
            self.clock[0] += 60

    def days(self, n):
        """Business goes on: one worker tick an hour."""
        for _ in range(24 * n):
            self.s.dispatch()
            self.s.jobs.run_due()
            self.clock[0] += 3600

    def event(self, **ev):
        body, ts = json.dumps(ev).encode(), int(self.clock[0])
        return self.s.webhook(body, sign(self.s.s.setting("webhook_secret"), ts, body), ts)

    def reply(self, text, email=FORM["email"], eid="r1"):
        return self.event(id=eid, type="replied", email=email, text=text)["reply"]

    def seq(self, lid):
        return self.s.s.get("sequences", lid)

    def sent(self):
        return list(self.s.adapters["gmail"].sent)


def approved(**kw):
    """One lead whose first email has left."""
    b = Bench()
    lid = b.add(**kw)["id"]
    b.s.approve(b.seq(lid)["owner"], lid)
    b.work(3)
    assert len(b.sent()) == 1
    return b, lid
