"""Database replay. Explicitly synthesize empty first proposals, never call a provider."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
from unittest.mock import patch

import challenge25
import pilot25
from pilot25 import OUT, PANEL, require
from pilot24 import pilot, measure
from report25 import omissions

PATH = OUT/"rehearse25.json"


def scripted_misses():
    observations = {"hotel_23_d": ("children_ages","none","check_in"),
                    "sport_19_pair": ("service","yoga","kind"),
                    "sport_19_revision": ("kind","membership","service")}
    cases = pilot25.plan("candidate",False)[0][8:11]
    hotel = pilot25.plan("candidate",True)[0][8]
    selected = [hotel] + [dict(c,turns=deepcopy(c["turns"][:1])) for c in cases[1:]]
    for case in selected:
        key,value,ask = observations[case["id"]]
        t = case["turns"][-1]
        t["script"] = dict(intent="update",ask="",changes=[dict(field=key,value=value,evidence=t["text"])])
        case["miss"] = dict(intent="clarify",ask=ask,changes=[])
    return selected


class MissedFirstReading(pilot.Meter):
    def request(self, body, placeholder):
        data = json.loads(json.loads(body)["input"])
        if "missing" in data and data["text"] == self.message:
            with patch.object(self, "script", self.primary):
                return super().request(body,placeholder)
        return super().request(body,placeholder)


def run():
    require(pilot.code_hash()==challenge25.FINAL,"different code")
    regular = pilot25.plan("candidate",True)[0]
    missed = scripted_misses()
    outcomes = {}
    with patch("tools.pilot_meter.remote",side_effect=AssertionError("network forbidden")) as net, \
            pilot.database() as (admin,profiles,postgres):
        require(profiles == pilot.APPROVED_PROFILES, "changed profile")
        for n in PANEL:
            rows = []
            for case in regular+missed:
                forced = "miss" in case
                cls = MissedFirstReading if forced else pilot.Meter
                meter = cls(n,None,live=False,budget=Decimal(0),max_calls=3*len(case["turns"]))
                if forced:
                    meter.message = case["turns"][-1]["text"]
                    meter.primary = case["miss"]
                row = measure(case,admin,meter)
                end = row["turns"][-1]
                key = omissions(end)
                record = dict(id=case["id"],forced=forced,passed=row["passed"],checks=end["checks"],
                              recovered=key,asked=end["asked"],mismatch=end["mismatch"],errors=end["errors"])
                require(not meter.stop and row["passed"], str(record))
                if forced:
                    require(key == case["turns"][-1]["script"]["changes"][0]["field"], str(record))
                rows.append(record)
            outcomes[n] = rows
        net.assert_not_called()
    return dict(code=pilot.code_hash(),script=pilot.file_hash(Path(__file__)),profiles=profiles,
                postgres=postgres,plan=pilot.digest(regular+missed),mode="synthetic",outcomes=outcomes)


if __name__ == "__main__":
    result = run()
    if PATH.exists():
        require(json.loads(PATH.read_bytes())==result,"changed replay")
    else:
        with PATH.open("x",encoding="utf8") as stream:
            json.dump(result,stream,indent=2)
    for n,rows in result["outcomes"].items():
        print(n,len(rows),sum(bool(r["recovered"]) for r in rows))
