"""3.2.1, 3.2.3, 3.2.6. Bound the effect of one recovered fact on real profiles."""
from datetime import date
from itertools import combinations
import json
from pathlib import Path
from unittest import TestCase

from architecture.memory import reducer
from axon.extensions.sales import missing
from axon.core import reasoning

ROOT = Path(__file__).resolve().parents[1]


def add(state, patch):
    event = reducer.Event(state.scope, "m"+str(state.seq+1), state.seq+1, "fields", patch)
    return reducer.apply(state,event)


class Eligibility25(TestCase):
    def test_every_eligible_single_addition_still_requires_input_before_a_quote(self):
        counts = {"last":0, "possible":0}
        for name, examples in (
                ("hotel",dict(check_in="2027-08-16", check_out="2027-08-18", adults=2, rooms=1,
                              children_ages="none", category="Twin")),
                ("sport",dict(participants=2, service="swimming",kind="membership"))):
            profile = json.loads((ROOT/f"architecture/profiles/{name}.json").read_bytes())
            guide = json.loads((ROOT/f"axon/examples/{name}.assistant.json").read_bytes())
            start = reducer.start(reducer.Scope("tenant","thread","case",name,1))
            for size in range(len(examples)+1):
                for subset in combinations(examples,size):
                    facts = {k:examples[k] for k in subset}
                    state = add(start,facts) if facts else start
                    needs = list(missing(state))
                    context = dict(fields=profile["fields"],private={"contact"},missing=needs,asked=[],facts=facts)
                    packet = reasoning.packet("Деталь",context,guide,date(2026,12,16),{})
                    allowed = reasoning.omission_fields(packet)
                    if len(needs)==1:
                        self.assertFalse(allowed)
                        counts["last"] += 1
                    self.assertTrue(allowed.keys() <= set(needs)-facts.keys())
                    for key in allowed:
                        after = add(state,{key:examples[key]})
                        self.assertTrue(missing(after))
                        self.assertTrue(reducer.missing(after))
                        self.assertIsNone(after.offer_id)
                        self.assertFalse(after.consented)
                        counts["possible"] += 1
        self.assertEqual(counts,{"last":13,"possible":36})

    def test_private_and_free_text_cannot_be_recovered_by_renaming_fields(self):
        for reverse in (False,True):
            fields = [dict(id="a",title="A",type="choice",values=["A","B"]),
                      dict(id="b",title="B",type="boolean"),
                      dict(id="c",title="C",type="text",max_length=30),
                      dict(id="d",title="D",type="boolean")]
            if reverse:
                fields.reverse()
            packet = reasoning.packet("Уточнение",dict(fields=fields,private={"d"},missing=list("abcd"),
                                       asked=[], facts={}),{},date(2026,12,16),{})
            self.assertEqual(set(reasoning.omission_fields(packet)),{"a","b"})
            self.assertNotIn("d",packet["missing"])
