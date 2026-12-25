"""3.1.6, 3.2.1, 3.2.3, 3.3.2. Exercise long web turns through the real request builder."""
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_prompt_flow as flow
from .core import openai_provider
from .models import Audit, Case, CaseEvent, Message, Offer, Operation, Submission
from .test_api import BASE, Lab, command


def padded(length, ending, pad="🏔"):
    prefix = "Саламатсызбы! Спасибо за помощь. "
    return prefix + pad * (length - len(prefix) - len(ending) - 1) + "\n" + ending


@override_settings(LOCAL=True, AXON_SIMULATOR=False, AXON_FIXTURES=True)
class LongInput(Lab, TestCase):
    packet = flow.PromptRoute.packet

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_OPENAI_MODEL="synthetic", AXON_OPENAI_API_KEY="mock"))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))

    def fields(self):
        return self.guest.get(self.path).json()["fields"]

    def start(self, profile):
        self.open(profile)
        if profile == "hotel":
            text = "Заезд 2027-02-10, выезд 2027-02-12"
            facts = {"check_in": "2027-02-10", "check_out": "2027-02-12"}
            self.transport.return_value = flow.proposal(*((k, v, v) for k, v in facts.items()))
        else:
            text = "Нужна йога, разовое занятие"
            facts = {"service": "yoga", "kind": "class"}
            self.transport.return_value = flow.proposal(("service", "yoga", "йога"),
                                                        ("kind", "class", "разовое занятие"))
        result = self.send(command("message", text=text))
        self.assertEqual(result["mode"], "auto")
        self.assertEqual(self.fields(), facts)
        self.transport.reset_mock()
        return facts

    def test_count_at_end_is_verified_once_per_event_in_both_profiles(self):
        for profile, field, quote in (("hotel", "adults", "Приедут 2 взрослых"),
                                      ("sport", "participants", "Придут 2 участника")):
            for length in (2000, 2001, 8000):
                with self.subTest(profile=profile, length=length):
                    facts = self.start(profile)
                    text = padded(length, quote)
                    self.assertEqual(len(text), length)
                    event = command("message", text=text)
                    self.transport.return_value = flow.proposal((field, "2", quote))
                    result = self.send(event)
                    self.assertEqual(result["mode"], "auto")
                    self.assertEqual(self.fields(), {**facts, field: 2})
                    self.assertEqual(self.transport.call_count, 2)
                    for index in (0, 1):
                        packet = self.packet(index)
                        self.assertEqual(packet["text"], text)
                        self.assertEqual(packet["asked"], [field])
                        self.assertEqual(packet["facts"], facts)
                        self.assertNotIn("history", packet)
                        self.assertNotIn("clarification", packet)
                    replay = self.send(event)
                    self.assertTrue(replay["duplicate"])
                    self.assertEqual(replay["revision"], result["revision"])
                    self.assertEqual(self.transport.call_count, 2)
                    event_id = event["event_id"]
                    trace = Audit.objects.get(topic="case.command", payload__event=event_id).payload
                    self.assertNotIn("handoff_reason", trace)
                    self.assertEqual(trace["interpretation"]["spans"][field], [length - len(quote), length])
                    self.assertEqual(Message.objects.get(event_id=event_id + "/client").body, text)
                    self.assertEqual(Message.objects.get(event_id=event_id + "/assistant").body, result["reply"])
                    self.assertEqual(self.fields(), {**facts, field: 2})
        self.assertFalse(CaseEvent.objects.filter(kind="handoff").exists())
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())
        self.assertFalse(Submission.objects.exists())

    def test_over_limit_is_rejected_before_writing_or_calling_the_model(self):
        for profile in ("hotel", "sport"):
            with self.subTest(profile=profile):
                facts = self.start(profile)
                case = Case.objects.get(conversation_id=self.path.rsplit("/", 1)[1])
                text = padded(8001, "Нас двое")
                self.assertEqual(len(text), 8001)
                event = command("message", text=text)
                self.send(event, 400)
                self.transport.assert_not_called()
                after = Case.objects.get(pk=case.pk)
                self.assertEqual(after.fields, facts)
                self.assertEqual((after.revision, after.focus), (case.revision, case.focus))
                self.assertIsNone(after.conversation.pending_input)
                self.assertFalse(Message.objects.filter(event_id__startswith=event["event_id"]).exists())
                self.assertFalse(Audit.objects.filter(topic="case.command", payload__event=event["event_id"]).exists())

    def test_long_period_and_long_year_reply_share_only_the_active_clarification(self):
        period = padded(8000, "С 10 по 12 февраля, один номер")
        rooms = ("rooms", "1", "один номер")
        self.transport.side_effect = [flow.proposal(rooms, ask="check_in"), flow.proposal(rooms)]
        first = self.send(command("message", text=period))
        self.assertEqual(first["mode"], "auto")
        self.assertEqual(self.fields(), {"rooms": 1})
        self.transport.reset_mock(side_effect=True)
        year = padded(8000, "Уточняю год — 2027", pad="🌏")
        self.transport.return_value = flow.proposal(("check_in", "2027-02-10", "2027"),
                                                    ("check_out", "2027-02-12", "2027"))
        result = self.send(command("message", text=year))
        self.assertEqual(result["mode"], "auto")
        facts = {"rooms": 1, "check_in": "2027-02-10", "check_out": "2027-02-12"}
        self.assertEqual(self.fields(), facts)
        self.assertEqual(self.transport.call_count, 2)
        for index in (0, 1):
            packet = self.packet(index)
            self.assertEqual(packet["text"], year)
            self.assertEqual(packet["clarification"], {"text": period, "asked": "check_in"})
            self.assertEqual(packet["facts"], {"rooms": 1})
        self.transport.reset_mock()
        self.transport.return_value = flow.proposal(("adults", "2", "2"))
        followup = self.send(command("message", text="2"))
        self.assertEqual(followup["mode"], "auto")
        self.assertEqual(self.fields(), {**facts, "adults": 2})
        self.assertNotIn("clarification", self.packet())
        self.assertNotIn("history", self.packet())

    def test_verifier_can_repair_a_clipped_quote_without_truncating_the_message(self):
        facts = self.start("sport")
        quote = "Биз 2 киши келебиз"
        text = padded(8000, quote, pad="ө")
        full = flow.proposal(("participants", "2", quote))
        clipped = flow.proposal(("participants", "2", "2 киши"))
        self.transport.side_effect = [full, clipped, full]
        result = self.send(command("message", text=text))
        self.assertEqual(result["mode"], "auto")
        self.assertEqual(self.fields(), {**facts, "participants": 2})
        self.assertEqual(self.transport.call_count, 3)
        repair = self.packet(2)
        self.assertEqual(repair["text"], text)
        self.assertEqual(repair["quantity_clauses"][-1], quote)
        self.assertNotIn("changes", repair)

    def test_contact_at_end_blocks_both_model_reads(self):
        facts = self.start("sport")
        text = padded(8000, "Нас двое. client@example.invalid")
        result = self.send(command("message", text=text))
        self.assertEqual(result["mode"], "waiting")
        self.assertEqual(self.fields(), facts)
        self.transport.assert_not_called()
        report = self.admin.get(BASE + "/diagnostics").json()
        self.assertEqual(report["handoff_causes"], {"request_rejected": 1})
        self.assertNotIn("client@example.invalid", str(report))

    def test_failed_verification_keeps_prior_facts_and_reports_technical_cause(self):
        facts = self.start("hotel")
        quote = "Приедут 2 взрослых"
        self.transport.side_effect = [flow.proposal(("adults", "2", quote)), TimeoutError("private")]
        event = command("message", text=padded(8000, quote))
        self.assertEqual(self.send(event)["mode"], "waiting")
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.transport.call_count, 2)
        self.assertEqual(self.fields(), facts)
        report = self.admin.get(BASE + "/diagnostics").json()
        self.assertEqual(report["handoff_causes"], {"timeout": 1})
        self.assertNotIn("private", str(report))

    def test_explicit_transfer_is_not_a_provider_failure(self):
        self.start("sport")
        self.send(command("handoff"))
        self.transport.assert_not_called()
        self.assertEqual(self.admin.get(BASE + "/diagnostics").json()["handoff_causes"],
                         {"explicit_request": 1})
