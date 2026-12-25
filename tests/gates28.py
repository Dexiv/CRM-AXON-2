"""Offline CRM regression, real PostgreSQL and synthetic network replies only."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tools.local import cluster, manage, WIN_BIN
    with cluster(WIN_BIN if os.name == "nt" and WIN_BIN.is_dir() else None) as owner:
        manage(owner, "test", "tests.gates28", "--noinput")
    sys.exit(0)

from django.test import TestCase, override_settings
from axon.core import openai_provider
from axon.models import Case, Audit, Offer, Operation, Submission
from axon.test_api import Lab, BASE, command
from axon.test_model_transport import response, answer
from axon import test_consult26

HOTEL = json.loads(Path(__file__).with_name("hotel28.json").read_bytes())


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class Recovery28(Lab, TestCase):
    publish = test_consult26.Consultation.publish

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_OPENAI_API_KEY="mock", AXON_OPENAI_MODEL="synthetic"))
        self.net = self.enterContext(patch.object(openai_provider, "_post"))

    def drive(self, text, *proposals):
        self.net.reset_mock()
        self.net.side_effect = [response(a) if isinstance(a,dict) else a for a in proposals]
        event = command("message",text=text)
        result = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.net.call_count, len(proposals))
        self.assertLessEqual(self.net.call_count, 3)
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists() or Submission.objects.exists())
        self.audit = Audit.objects.get(topic="case.command",payload__event=event["event_id"]).payload
        self.active = Case.objects.get(conversation_id=self.path.rsplit("/",1)[1])
        return result

    def test_range_repair_recovers_both_fields_without_premature_quote(self):
        t = HOTEL[0]["turns"][0]
        first = deepcopy(t["script"])
        first["changes"][1]["evidence"] = "nonexistent"
        recovered = deepcopy(t["script"])
        recovered["changes"][1]["evidence"] = "#G:H"
        result = self.drive(t["text"], first, recovered, t["script"])
        self.assertEqual(result["mode"],"auto")
        self.assertEqual(self.active.fields,t["facts"])
        self.assertIn(self.audit["asked"],t["ask"])
        a,b = self.audit["interpretation"]["spans"]["adults"]
        self.assertEqual(t["text"][a:b],"двоих взрослых")
        self.assertNotIn("nonexistent",str(self.audit))

    def test_changed_count_during_repair_never_commits_a_partial_patch(self):
        t = HOTEL[0]["turns"][0]
        first = deepcopy(t["script"])
        first["changes"][1]["evidence"] = "nonexistent"
        recovered = deepcopy(t["script"])
        recovered["changes"][1].update(evidence="#G:H",value="3")
        self.assertEqual(self.drive(t["text"],first,recovered)["mode"],"waiting")
        self.assertEqual(self.active.fields,{})

    def test_misplaced_topic_after_an_interruption_does_not_erase_a_count(self):
        self.publish()
        one,_,three,_ = HOTEL[1]["turns"]
        self.drive(one["text"],one["script"],one["script"])
        guide = answer("consult", [], "category@ru")
        self.drive("Какие есть категории?",guide,guide)
        self.assertEqual(self.active.fields,one["facts"])
        result = self.drive(three["text"],answer("clarify", [], "category@ru"),
                            three["script"],three["script"])
        self.assertEqual(result["mode"],"auto")
        self.assertEqual(self.active.fields,three["facts"])
        self.assertNotIn(self.audit.get("asked"),three["facts"])
        self.assertEqual(self.admin.get(BASE+"/diagnostics").json()["handoff_causes"],{})

    def test_handoff_veto_during_recovery_remains_final(self):
        self.publish()
        result = self.drive("Помогите связаться с сотрудником.",answer("clarify", [], "category@ru"),
                            answer("handoff", []))
        self.assertEqual(result["mode"],"waiting")
        self.assertEqual(self.active.fields,{})
        self.assertEqual(self.audit["handoff_reason"],"model_handoff")
