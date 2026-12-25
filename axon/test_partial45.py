"""3.1.1–2, 3.3.2. A case assignment does not grant access to shared follow-up."""
from uuid import uuid4

from django.test import TestCase, override_settings

from . import followup
from .models import Case, Outbox, RequestReading
from .test_api import Lab, accept, command


@override_settings(AXON_FIXTURES=True)
class PartialFollowupTests(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.owner, self.assignee = self.employee("owner")
        self.first = self.send(accept(self.issue()))["case_id"]
        self.second = self.send(command("new_case"))["case_id"]
        self.third = self.send(command("new_case"))["case_id"]
        self.send(command("handoff", case_id=self.first))
        self.send(command("take", case_id=self.first), client=self.owner)
        chat = Case.objects.get(pk=self.first).conversation
        # Even an answer attached to the visible case can compare two requests.
        for text, target in (("shared", None), ("comparison", self.first),
                             ("other", self.third), ("unfinished", None)):
            reading = RequestReading.objects.create(
                tenant=self.org, conversation=chat, event_id=uuid4(), body=text, scope=followup.scope(chat))
            if text != "unfinished":
                Outbox.objects.create(tenant=self.org, conversation=chat, epoch=chat.epoch,
                                      topic=followup.DONE, event_key=f"reading/{reading.pk}",
                                      payload={"case": target, "reply": "private-reply", "proposal": None})

    def read(self, client, **params):
        response = client.get(self.path, params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_partial_access_hides_shared_history_on_both_routes(self):
        # Simulate inconsistent assignments, including an unassigned sibling.
        for assignee in (self.actor, None):
            Case.objects.filter(pk=self.third).update(assignee=assignee)
            index = self.read(self.owner)
            self.assertEqual([c["case_id"] for c in index["cases"]], [self.first, self.second])
            detail = self.read(self.owner, case_id=self.first)
            self.assertTrue(detail["messages"])
            for result in (index, detail):
                self.assertNotIn("followup", result)
                self.assertNotIn("proposal", result)
                self.assertNotIn("private-reply", str(result))
            self.assertEqual(self.owner.get(self.path, {"case_id": self.third}).status_code, 404)
            self.assertEqual(len(self.read(self.admin)["followup"]), 4)

    def test_implicit_first_case_respects_partial_access(self):
        Case.objects.filter(pk__in=[self.second, self.third]).update(assignee=self.actor)
        result = self.read(self.owner)
        self.assertEqual(result["case_id"], self.first)
        self.assertNotIn("followup", result)
        self.assertNotIn("proposal", result)

    def test_full_access_preserves_history_and_case_selection(self):
        for client in (self.owner, self.admin, self.guest):
            index = self.read(client)
            self.assertEqual([r["text"] for r in index["followup"]],
                             ["shared", "comparison", "other", "unfinished"])
            detail = self.read(client, case_id=self.first)
            self.assertEqual([r["text"] for r in detail["followup"]],
                             ["shared", "comparison", "unfinished"])
            self.assertEqual(detail["followup"][-1]["status"], "unprocessed")
