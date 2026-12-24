"""The team plan in the service: versions, publishing, trying one out, and moving someone's open work."""
from __future__ import annotations

import time
from datetime import datetime

from . import team as TM
from .platform.store import Conflict, atomic, bare
from .qualify import territory

OPEN_LEADS = ("pending_approval", "needs_edit")
ENOUGH, TYPICAL = 50, 12   # leads before the replay uses the team's own; minutes a lead takes when nobody measured it


class TeamMixin:
    @property
    def team(self):
        return self.s.setting("team_plan") or TM.base_plan(self.icp)

    def team_version(self):
        return int(self.s.setting("team_version") or 1)

    def _targets(self):
        return int(self.s.setting("sla_hot_minutes")), int(self.s.setting("sla_minutes"))

    def _given(self, days=14):
        """Leads each rep got lately, for taking turns."""
        since = time.strftime("%Y-%m-%dT%H:%M", time.gmtime(self.s.clock() - days * 86400))
        out = {}
        for r in self.s.list("leads"):
            o = (r.get("route") or {}).get("owner")
            if o and (r.get("received_at") or "") >= since and r["_status"] != "disqualified":
                out[o] = out.get(o, 0) + 1
        return out

    def arrivals(self):
        """What the replay runs on: this team's own last four weeks once there are enough of them, a sample month until then."""
        since = time.strftime("%Y-%m-%dT%H:%M", time.gmtime(self.s.clock() - 28 * 86400))
        own = []
        for r in self.s.list("leads"):
            if r.get("lead") and (r.get("received_at") or "") >= since and r["score"]["qualified"]:
                own.append([TM.minute(datetime.strptime(r["received_at"], "%Y-%m-%dT%H:%M")), territory(r["lead"]["country"], self.icp) or None, bool(r["score"]["hot"]), TYPICAL,
                            r["route"]["owner"] if r["route"]["reason"].startswith("existing account") and r["route"]["owner"] in self.team["reps"] else None])
        return (sorted(own, key=lambda a: a[0]), False) if len(own) >= ENOUGH else (TM.past_arrivals(), True)

    def _router(self):
        from . import normalize as N
        companies = {}
        for r in self.s.list("leads"):
            o = (r.get("route") or {}).get("owner")
            if o and r.get("lead") and not N.is_freemail(r["lead"]["email"]) and not r["score"]["disqualified"]:
                companies.setdefault(N.domain(r["lead"]["email"]), o)
        return TM.TeamRouter(self.team, self.icp, int(self.s.clock() // 60), self._targets(), self._open_load(), self._given(), companies)

    def _someone_else(self, rec, load=None, given=None):
        """The best rep other than the owner, by the same rules that placed the lead."""
        t, plan = int(self.s.clock() // 60), self.team
        hot = bool(rec["score"]["hot"])
        zone = TM.TZ.get(rec["lead"]["country"], "UTC")
        a = TM.assign({"terr": territory(rec["lead"]["country"], self.icp), "hot": hot, "due": TM.due(t, self._targets()[0 if hot else 1], zone),
                       "account": None, "not_rep": rec["route"]["owner"]}, plan, self._open_load() if load is None else load, self._given() if given is None else given, t)
        if not a["owner"]:
            return None
        r = plan["reps"][a["owner"]]
        return {"rep": a["owner"], "name": r["name"], "why": f"{a['reason']}, {(load or self._open_load()).get(a['owner'], 0)} of {r['capacity']} open"}

    def try_plan(self, who, plan):
        """The last four weeks again, under the current plan and under this one. Changes nothing."""
        self.roles.require(who, "read")
        TM.check_plan(plan, self.team)
        a, targets = self.arrivals()[0], self._targets()
        return {"now": TM.simulate(self.team, a, targets), "plan": TM.simulate(plan, a, targets), "options": TM.options(plan, a, targets)}

    @atomic
    def publish_plan(self, who, plan, expect_version):
        role = self._role(who)
        if not self.roles.can(who, "team.edit"):
            self._deny(who, "team.edit", "team", f"{role} cannot change the team plan")
        old, v = self.team, self.team_version()
        if expect_version != v:
            raise Conflict(f"the plan is at version {v}; you edited version {expect_version}")
        TM.check_plan(plan, old)
        if plan == old:
            raise ValueError("nothing changed")
        if self.s.get("team_versions", str(v)) is None:
            self.s.put("team_versions", str(v), {"id": str(v), "plan": old, "by": "", "at": ""})
        self.s.set_setting("team_plan", plan)
        self.s.set_setting("team_version", v + 1)
        self.s.put("team_versions", str(v + 1), {"id": str(v + 1), "plan": plan, "by": who, "at": self._now_iso()})
        self.audit.record(who, "team.published", f"team:v{v + 1}", {"changes": differences(old, plan)}, role=role)
        return {"version": v + 1, "changes": differences(old, plan)}

    def restore_plan(self, who, version, expect_version):
        row = self.s.get("team_versions", str(version))
        if row is None:
            raise KeyError(version)
        return self.publish_plan(who, row["plan"], expect_version)

    @atomic
    def cover(self, who, rep):
        """Hand a rep's unanswered leads and open replies to whoever the plan picks."""
        role = self._role(who)
        if not self.roles.can(who, "lead.reassign"):
            self._deny(who, "lead.reassign", f"rep:{rep}", f"{role} cannot reassign leads")
        if rep not in self.team["reps"]:
            raise KeyError(rep)
        load, given, moved, left = self._open_load(), self._given(), [], []
        waiting = {r["lead"] for r in self.s.list("replies", status="open") if r["owner"] == rep}
        rows = [r for r in self.s.list("leads") if (r.get("route") or {}).get("owner") == rep and (r["_status"] in OPEN_LEADS or r["id"] in waiting)]
        for row in sorted(rows, key=lambda r: ((r.get("sla") or {}).get("due", ""), r["id"])):
            to = self._someone_else(bare(row), load, given)
            if to is None:
                left.append(row["id"])
                continue
            self._reassign(who, row, to["rep"], f"covering for {self.team['reps'][rep]['name']}")
            load[to["rep"]] = load.get(to["rep"], 0) + 1
            given[to["rep"]] = given.get(to["rep"], 0) + 1
            moved.append({"lead": row["id"], "to": to["rep"]})
        self.audit.record(who, "team.covered", f"rep:{rep}", {"moved": len(moved), "left": left}, role=role)
        return {"moved": moved, "left": left}


def differences(old, new):
    out = [{"what": k, "from": old["rules"][k], "to": v} for k, v in new["rules"].items() if v != old["rules"][k]]
    for k, r in new["reps"].items():
        out += [{"rep": k, "what": f, "from": old["reps"][k][f], "to": v} for f, v in r.items() if v != old["reps"][k][f]]
    return out
