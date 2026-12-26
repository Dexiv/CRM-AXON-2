"""Sanitized handoff projection: no live inventory or model needed."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest import TestCase,main
import json,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from handoff_context import stay,snapshot,draft_fields,party_fields

NOW=datetime(2027,1,10,8,tzinfo=timezone.utc)
Q={"arrival":"2027-01-11","departure":"2027-01-15","guests":4,"category":"standard_double"}
S=NOW.isoformat()
PROFILE=json.loads((Path(__file__).resolve().parents[1]/"architecture/profiles/hotel.json").read_text(encoding="utf-8"))

def note():
    return {"decision":"unavailable","source":"local_demo","checked_at":S,
            "requested_stay":Q.copy(),"adults_only":True,"rate_preference":"standard",
            "details":{**Q,"source":"local_demo","checked_at":S,"data_as_of":S,"package_policy":"mandatory",
                       "package_source":"local_demo","package_reason":"exclusive_fixture",
                       "categories":[{"code":"standard_double","capacity":2,"available_units":0}],
                       "adults_only":True,"quotes":[{"raw_secret":"private provider value"}],
                       "raw_prompt":"test secret not projected"}}

class Handoff(TestCase):
    def test_exact_snapshot_no_private_payload(self):
        n=note()
        result=snapshot(n,at=NOW,now=NOW)
        self.assertEqual(result["state"],"fresh_snapshot")
        self.assertEqual(result["need"],"capacity")
        self.assertEqual(result["package_policy"],"mandatory")
        self.assertEqual(result["requested"],Q)
        self.assertNotIn("secret",json.dumps(result))
        self.assertNotIn("quotes",result)
    def test_stale_and_superseded(self):
        self.assertEqual(snapshot(note(),at=NOW,now=NOW+timedelta(minutes=6))["state"],"stale")
        self.assertEqual(snapshot(note(),at=NOW,now=NOW,superseded=True)["state"],"superseded")
    def test_conflicting_source_scope_or_counts_are_unknown(self):
        for change in ({"guests":2},{"category":"family"},{"source":"pms_snapshot"},
                       {"categories":[{"code":"standard_double","capacity":2,"available_units":1}]}):
            n=note();n["details"].update(change)
            r=snapshot(n,at=NOW,now=NOW)
            self.assertEqual(r["decision"],"unknown")
            self.assertEqual(r["categories"],[])
            self.assertEqual(r["source"],"none")
    def test_partial_and_typed_draft_without_inventing_children(self):
        self.assertEqual(draft_fields(PROFILE,Q,False,complete=False),{})
        fields=draft_fields(PROFILE,Q,False,complete=True)
        self.assertNotIn("adults",fields)
        self.assertNotIn("children_ages",fields)
        self.assertEqual(fields.get("guest_count"),4)
        adult=draft_fields(PROFILE,Q,True,complete=True)
        self.assertEqual(adult.get("adults"),4)
        self.assertEqual(adult.get("children_ages"),"none")
    def test_invalid_and_private_values_filtered(self):
        result=party_fields(PROFILE,{"contact":"private@example.invalid","children_ages":"my secret","adults":4,
                                      "check_in":"2027-02-30","category":"Double","rooms":1})
        self.assertNotIn("contact",result)
        self.assertNotIn("children_ages",result)
        self.assertNotIn("check_in",result)
        self.assertEqual(result["adults"],4)
    def test_requested_fields_never_include_other_fields(self):
        r=stay({**Q,"other_case":"bad","room_number":"901","contact":"private"})
        self.assertEqual(r,Q)
        self.assertEqual(stay({"guests":True,"category":"fake","arrival":"tomorrow"}),{})
    def test_unknown_policy_without_source_does_not_imply_mandatory(self):
        n=note();n["details"]["package_source"]="none"
        self.assertEqual(snapshot(n,at=NOW,now=NOW)["package_policy"],"unknown")

if __name__=="__main__":main()
