"""3.1.2, 3.2.1, 3.2.3, 3.2.5, 3.3.2. Boundaries of guest routing."""
from datetime import timedelta
import re
from uuid import uuid4

from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings

from .test_channel_cases import ChannelCaseSetup
from .channels.http import annotate_refs
from .channels.worker import deliver_one, process_one
from .models import Audit, Case, ChannelDelivery, ChannelInput, ChannelThread, Message
from .test_api import Lab, post
from .test_channels import ig
from .test_model_transport import answer, change, response


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ChoiceBoundaries(ChannelCaseSetup, Lab, TestCase):
    def toggle(self, **values):
        result = post(self.admin, self.url, {"enabled": True, **values})
        self.assertEqual(result.status_code, 200, result.content)

    def hold(self, **values):
        self.toggle(guest_choices=True)
        self.split()
        self.model.reset_mock()
        self.sender.reset_mock()
        self.item = self.enqueue(**{"story": None, "text": "2027", **values})
        self.process()
        self.held()

    def held(self):
        self.item.refresh_from_db()
        self.assertEqual((self.item.state, self.item.case_id), ("review", None))
        self.assertFalse(Audit.objects.filter(topic="channel.guest_routed").exists())
        self.model.assert_not_called()

    def question(self):
        self.hold()
        self.menu = self.deliver("ask")
        body = self.sender.call_args.kwargs["text"]
        # JSONB object order is unrelated to the case number. Check the actual guest-facing labels.
        options = dict(re.findall(r"№(\d+) .*? — (AX-[A-Z2-9]{6})", body))
        self.assertEqual(set(options), {"1", "2"})
        self.code = options["1"]
        self.assertEqual(self.menu.selection["codes"][self.code], str(self.primary.pk))
        self.assertEqual(self.menu.selection["codes"][options["2"]], str(self.second.pk))
        for private in ("января", "2027", "Первая поездка", str(self.item.pk), str(self.primary.pk)):
            self.assertNotIn(private, body)

    def vote(self, key="vote", **values):
        return self.enqueue(**{"mid": key, "text": self.code, "story": None, "reply": "ask", **values})

    def test_stale_freshness_limit_includes_time_in_queue(self):
        self.hold(back=600)
        self.assertFalse(ChannelDelivery.objects.filter(selection_for=self.item).exists())

    def test_source_reference_remains_a_staff_decision(self):
        self.hold(story="301")
        self.assertFalse(ChannelDelivery.objects.filter(selection_for=self.item).exists())

    def test_expired_queue_does_not_send_or_retry(self):
        self.hold()
        self.now.return_value += timedelta(minutes=10)
        self.assertTrue(deliver_one("lab", self.channel.pk))
        self.sender.assert_not_called()
        self.assertEqual(ChannelDelivery.objects.get(selection_for=self.item).state, "cancelled")
        self.assertFalse(deliver_one("lab", self.channel.pk))
        self.held()

    def test_conflicting_arrival_before_dispatch_cancels_prompt(self):
        self.hold()
        self.enqueue("another", "Ещё один вопрос", story=None)
        self.assertTrue(deliver_one("lab", self.channel.pk))
        self.sender.assert_not_called()
        self.held()

    def test_wrong_receipt_missing_reply_earlier_or_future_stamp_cannot_route(self):
        self.question()
        for name, options in (("missing", {"reply": None}), ("other", {"reply": "first"}),
                              ("earlier", {"back": 30}), ("future", {"back": -3}),
                              ("link", {"text": self.code + " https://example.org/?x=1"})):
            with self.subTest(name=name):
                self.assertEqual(self.vote(name, **options).state, "control")
                self.held()
        self.assertEqual(self.vote(text=self.code.lower()).state, "control")
        self.item.refresh_from_db()
        self.assertEqual(self.item.case_id, self.primary.pk)

    def test_free_text_on_prompt_is_visible_and_cannot_set_fields(self):
        self.question()
        help_text = "Позовите сотрудника"
        self.assertEqual(self.vote("help", text=help_text).state, "queued")
        self.held()
        events = self.admin.get(self.url + "/inbox?state=queued").json()["events"]
        self.assertEqual([e["body"] for e in events], [help_text])
        review = self.admin.get(self.url + "/review").json()["groups"][0]
        result = post(self.admin, self.url + f"/inbox/{self.item.pk}/route",
                      dict(event_id=str(uuid4()), reason="Проверено", case_id=str(self.second.pk),
                           expected_queue=review["expected_queue"], expected_seq=review["expected_seq"]))
        self.assertEqual(result.status_code, 200, result.content)
        self.model.return_value = response(answer("clarify", [], "check_in"))
        self.process()
        self.process()
        self.assertEqual(ChannelInput.objects.get(external_id="help").state, "review")
        self.assertFalse(Message.objects.filter(body=help_text).exists())

    def test_number_on_prompt_does_not_act_as_a_code(self):
        self.question()
        self.assertEqual(self.vote(text="2").state, "queued")
        self.assertFalse(process_one("lab", self.channel.pk))
        self.held()

    def test_other_sender_cannot_choose_or_lose_a_similar_product_identifier(self):
        self.question()
        self.emit(ig("other", self.code, None, sender="300", reply="ask"))
        self.emit(ig("sku", self.code, None, sender="301"))
        self.assertEqual(ChannelInput.objects.get(external_id="sku").state, "queued")
        self.held()
        self.assertFalse(ChannelInput.objects.filter(sender="300", case__isnull=False).exists())

    def test_revoking_choices_cannot_be_undone_for_old_prompt(self):
        self.question()
        def review():
            event, = self.admin.get(self.url + "/inbox?state=review").json()["events"]
            self.assertNotIn(self.code, str(event))
            return event["guest_choice"]
        status = review()
        self.assertEqual(status["delivery_id"], str(self.menu.pk))
        self.assertEqual(status["delivery_state"], "sent")
        self.assertFalse(status["revoked"])
        self.assertTrue(status["expires_at"])
        self.toggle(guest_choices=False)
        self.toggle(guest_choices=True)
        self.assertTrue(review()["revoked"])
        self.vote()
        self.held()

    def test_revoking_before_dispatch_cancels_queued_question(self):
        self.hold()
        self.toggle(guest_choices=False)
        self.toggle(guest_choices=True)
        self.assertTrue(deliver_one("lab", self.channel.pk))
        self.sender.assert_not_called()
        self.held()
        self.route(self.item, self.second)
        self.item.refresh_from_db()
        self.assertEqual((self.item.state, self.item.case_id), ("queued", self.second.pk))

    def test_restarted_channel_does_not_restore_old_prompt(self):
        self.question()
        self.toggle(enabled=False)
        self.toggle()
        self.vote()
        self.held()

    def test_changed_case_revision_is_stale(self):
        self.question()
        Case.objects.filter(pk=self.second.pk).update(revision=self.second.revision + 1)
        self.vote()
        self.held()

    def test_handoff_epoch_invalidates_selection(self):
        self.question()
        self.chat.epoch += 1
        self.chat.save(update_fields=["epoch"])
        self.vote()
        self.held()

    def test_too_many_options_never_silently_omit_a_case(self):
        self.toggle(guest_choices=True)
        self.split()
        for n in range(3, 7):
            Case.objects.create(tenant=self.org, conversation=self.chat, number=n, stage=self.primary.stage)
        self.item = self.enqueue(story=None)
        self.model.reset_mock()
        self.process()
        self.held()
        self.assertFalse(ChannelDelivery.objects.filter(selection_for=self.item).exists())

    def test_prompt_receipt_colliding_with_inbound_cannot_route(self):
        self.hold()
        self.menu = self.deliver("a")
        self.code = next(k for k, v in self.menu.selection["codes"].items() if v == str(self.primary.pk))
        self.vote(reply="a")
        self.held()

    def test_postgres_rejects_invalid_targets_rewrites_and_control_requeue(self):
        self.question()
        control = self.vote()
        rows = ChannelDelivery.objects.filter(pk=self.menu.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            rows.update(selection={"codes": {"AX-ABC234": str(self.second.pk)}})
        with self.assertRaises(IntegrityError), transaction.atomic():
            ChannelInput.objects.filter(pk=control.pk).update(state="queued")
        with self.assertRaises(IntegrityError), transaction.atomic():
            ChannelDelivery.objects.create(tenant=self.org, thread=self.item.thread, conversation=self.chat)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ChannelDelivery.objects.create(tenant=self.org, thread=self.item.thread, conversation=self.chat,
                                           selection_for=self.item, selection=self.menu.selection)
        other = ChannelThread.objects.create(tenant=self.org, sender="999", channel=self.channel,
            conversation=Case.objects.exclude(conversation=self.chat).first().conversation)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ChannelDelivery.objects.create(tenant=self.org, thread=other, conversation=other.conversation,
                                           selection_for=control, selection=self.menu.selection)

    def test_staff_preview_does_not_repeat_telegram_menu_codes(self):
        refs = [{"kind": "message", "key": "12", "excerpt": "№2 — AX-ABCD23"}]
        annotate_refs(self.channel, [{"refs": refs}])
        self.assertEqual(refs[0]["excerpt"], "")


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class SportChoices(ChannelCaseSetup, Lab, TestCase):
    profile_code = "sport"

    def test_second_training_request_is_independent_of_first(self):
        post(self.admin, self.url, {"enabled": True, "guest_choices": True})
        chat = self.receive("a", "Ходим на йогу втроём", answer(changes=[
            change("service", "yoga", "йогу"), change("participants", "3", "втроём")]))
        first = chat.case
        self.deliver("first")
        url = self.url + f"/threads/{chat.channel_thread.pk}/cases"
        result = post(self.admin, url, dict(event_id=str(uuid4()), reason="Другая группа",
                                            expected_seq=2, expected_cases=1))
        second = chat.cases.get(pk=result.json()["case_id"])
        self.model.reset_mock()
        self.enqueue("train", "Йога вдвоём", story=None)
        self.assertTrue(process_one("lab", self.channel.pk))
        menu = self.deliver("options")
        code = next(k for k, v in menu.selection["codes"].items() if v == str(second.pk))
        self.enqueue("pick", code, story=None, reply="options")
        self.model.assert_not_called()
        self.model.return_value = response(answer(changes=[
            change("service", "yoga", "Йога"), change("participants", "2", "вдвоём")]))
        self.assertTrue(process_one("lab", self.channel.pk))
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.fields, {"service": "yoga", "participants": 3})
        self.assertEqual(second.fields, {"service": "yoga", "participants": 2})
        self.assertEqual(self.packet()["text"], "Йога вдвоём")
