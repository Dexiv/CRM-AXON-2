"""3.1.1–2, 3.2.1–5. Two hotel requests in one signed Instagram conversation."""
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase, override_settings

from . import test_channel_origins as origins
from .channels.worker import deliver_one, process_one
from .models import Audit, CaseEvent, ChannelDelivery, ChannelInput, ChannelThread, Message
from .test_api import BASE, Lab, command, post
from .test_channels import ig
from .test_model_transport import answer, change, response


class ChannelCaseSetup:
    connect = origins.ChannelOrigins.connect
    emit = origins.ChannelOrigins.emit
    source = origins.ChannelOrigins.source
    receive = origins.ChannelOrigins.receive
    deliver = origins.ChannelOrigins.deliver
    packet = origins.ChannelOrigins.packet

    profile_code = "hotel"

    def setUp(self):
        super().setUp()
        import os
        from .channels import transport
        from .core import openai_provider
        self.model = self.enterContext(patch.object(openai_provider, "_post"))
        self.sender = self.enterContext(patch.object(transport, "send"))
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk),
            "AXON_OPENAI_API_KEY": "synthetic-only", "AXON_OPENAI_MODEL": "synthetic"}))
        self.external = self.guest
        self.connect(self.profile_code)
        if self.profile_code == "hotel":
            self.source("300", "Первая поездка")
            self.source("301", "Вторая поездка")

    def begin(self, deliver=True):
        self.chat = self.receive("a", "С 14 по 16 января", answer("clarify", [], "check_in"),
                                 reply_to={"story": {"id": "300"}})
        self.primary = self.chat.case
        self.path = f"{BASE}/chats/{self.chat.pk}"
        self.open_url = self.url + f"/threads/{self.chat.channel_thread.pk}/cases"
        self.open_body = dict(event_id=str(uuid4()), expected_seq=2, expected_cases=1, reason="Ещё одна поездка")
        if deliver:
            self.deliver("first")

    def split(self, deliver=True):
        self.begin(deliver)
        result = post(self.admin, self.open_url, self.open_body)
        self.assertEqual(result.status_code, 200, result.content)
        self.second = self.chat.cases.get(pk=result.json()["case_id"])
        self.assertEqual(self.second.fields, {})

    def process(self):
        self.assertTrue(process_one("lab", self.channel.pk))

    def enqueue(self, mid="b", text="С 20 по 22 февраля", story="301", reply=None, back=0):
        self.now.return_value += timedelta(seconds=5)
        event = ig(mid, text, story, reply=reply)
        event["entry"][0]["messaging"][0]["timestamp"] = int(self.now.return_value.timestamp()-back) * 1000
        self.emit(event)
        return ChannelInput.objects.get(external_id=mid)

    def route(self, item, case):
        seq = Message.objects.filter(conversation=self.chat).order_by("-seq").first().seq
        body = dict(event_id=str(uuid4()), expected_seq=seq, case_id=str(case.pk), reason="Проверка контекста")
        url = self.url + f"/inbox/{item.pk}/route"
        result = post(self.admin, url, body)
        self.assertEqual(result.status_code, 200, result.content)


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ChannelCases(ChannelCaseSetup, Lab, TestCase):
    def test_topic_review_does_not_spend_a_followup_on_the_only_case(self):
        self.begin()
        self.assertEqual(post(self.admin, self.url, {"enabled": True, "review_topics": True}).status_code, 200)
        original = self.enqueue()
        follow = self.enqueue("follow", "Это другое обращение", None)
        self.process()
        group, = self.admin.get(self.url + "/review").json()["groups"]
        self.assertEqual(group["pending_count"], 1)
        result = post(self.admin, self.url + f"/inbox/{original.pk}/route",
                      dict(event_id=str(uuid4()), reason="Разбор", case_id=str(self.primary.pk),
                           expected_queue=group["expected_queue"], expected_seq=group["expected_seq"]))
        self.assertEqual(result.status_code, 200, result.content)
        self.model.return_value = response(answer("clarify", [], "check_in"))
        self.process()
        self.model.reset_mock()
        self.process()
        self.model.assert_not_called()
        follow.refresh_from_db()
        self.assertEqual((follow.state, follow.case_id, follow.review_followup), ("review", None, True))

    def test_open_permissions_replay_and_stale_versions(self):
        self.begin()
        employee, _ = self.employee("operator")
        self.assertEqual(post(employee, self.open_url, self.open_body).status_code, 403)
        self.assertEqual(post(self.admin, self.open_url, self.open_body | {"expected_seq": 1}).status_code, 409)
        first = post(self.admin, self.open_url, self.open_body).json()
        replay = post(self.admin, self.open_url, self.open_body).json()
        self.assertTrue(replay["duplicate"])
        self.assertEqual(replay["case_id"], first["case_id"])
        for edit in ({"event_id": str(uuid4())}, {"reason": "Подмена"}):
            self.assertEqual(post(self.admin, self.open_url, self.open_body | edit).status_code, 409)
        self.assertEqual(self.chat.cases.count(), 2)

    def test_opt_in_topic_review_can_start_a_fresh_case_and_keep_both_questions(self):
        self.begin()
        employee, _ = self.employee("support")
        settings = {"enabled": True, "review_topics": True}
        self.assertEqual(post(employee, self.url, settings).status_code, 403)
        self.assertEqual(post(self.admin, self.url, settings | {"review_topics": 1}).status_code, 400)
        self.assertTrue(post(self.admin, self.url, settings).json()["review_topics"])
        item = self.enqueue()
        self.model.reset_mock()
        self.process()
        self.model.assert_not_called()
        item.refresh_from_db()
        self.assertEqual(item.state, "review")
        path = self.url + f"/inbox/{item.pk}/route"
        request = dict(self.open_body, new_case=True)
        self.assertEqual(post(self.admin, path, dict(request, expected_cases=2)).status_code, 409)
        self.assertEqual(post(self.admin, path, dict(request, case_id=str(self.primary.pk))).status_code, 400)
        with patch.object(ChannelInput, "save", side_effect=ValueError("synthetic error")):
            self.assertEqual(post(self.admin, path, request).status_code, 400)
        self.assertEqual(self.chat.cases.count(), 1)
        routed = post(self.admin, path, request).json()
        self.model.return_value = response(answer("clarify", [], "check_in"))
        self.process()
        self.assertTrue(post(self.admin, path, request).json()["duplicate"])
        self.assertEqual(self.chat.cases.count(), 2)
        self.assertEqual(self.packet()["origin"], "Вторая поездка")
        self.assertEqual(self.packet()["asked"], [])
        self.assertFalse(self.packet().get("clarification"))
        self.primary.refresh_from_db()
        second = self.chat.cases.get(pk=routed["case_id"])
        self.assertEqual(second.focus["question"]["source"]["key"], "301")
        self.assertEqual(self.primary.focus["question"]["source"]["key"], "300")
        self.assertEqual(self.primary.conversation.mode, "auto")

    def test_questions_in_reverse_order_keep_their_own_dates_and_sources(self):
        self.split()
        item = self.enqueue()
        self.process()
        self.route(item, self.second)
        self.model.return_value = response(answer("clarify", [], "check_in"))
        self.process()
        self.deliver("second")
        for mid, receipt, case, expected, title, back in [
            ("c", "second", self.second, ("2027-02-20", "2027-02-22"), "Вторая поездка", 0),
            ("d", "first", self.primary, ("2027-01-14", "2027-01-16"), "Первая поездка", 7),
        ]:
            item = self.enqueue(mid, "2027", None, receipt, back=back)
            fields = dict(zip(("check_in", "check_out"), expected))
            self.model.reset_mock()
            self.model.return_value = response(answer(changes=[change(k, v, "2027") for k, v in fields.items()]))
            self.process()
            item.refresh_from_db()
            self.assertEqual((item.case_id, item.state), (case.pk, "done"))
            self.assertEqual(self.packet()["origin"], title)
            self.assertEqual(self.packet()["asked"], ["check_in"])
            case.refresh_from_db()
            self.assertEqual(case.fields, fields)
            view = self.admin.get(self.path, {"case_id": str(case.pk)}).json()
            self.assertEqual(len(view["channel_inputs"]), 2)
            self.assertTrue(all(m["case_number"] == case.number for m in
                                Message.objects.filter(conversation=self.chat, seq__in=[
                                    row["seq"] for row in view["messages"]]).values("case_number")))
        # One pending question in each case. Neither cancels its sibling.
        self.deliver("third")
        self.deliver("fourth")
        self.assertEqual(ChannelDelivery.objects.filter(state="sent").count(), 4)

    def test_review_pauses_dispatch_then_rechecks_supersession_by_case(self):
        self.split(deliver=False)
        item = self.enqueue()
        self.process()
        self.assertFalse(deliver_one("lab", self.channel.pk))
        self.assertEqual(ChannelDelivery.objects.get().state, "queued")
        self.route(item, self.second)
        self.model.return_value = response(answer("clarify", [], "check_in"))
        self.process()
        self.deliver("first")
        self.deliver("second")

    def test_source_snapshot_survives_queued_replay_and_admin_review(self):
        self.split()
        item = self.enqueue()
        self.process()
        self.source("301", "Исправленная программа")
        self.emit(ig("b", "С 20 по 22 февраля", "301"))
        inbox = self.admin.get(self.url + "/inbox?state=review").json()["events"]
        ref = inbox[0]["refs"][0]
        self.assertNotIn("approved_summary", ref)
        self.assertTrue(ref["source_review"])
        self.route(item, self.second)
        self.model.reset_mock()
        self.process()
        self.model.assert_not_called()
        self.assertTrue(CaseEvent.objects.filter(case=self.second, kind="handoff",
                                                 payload__reason="source_changed").exists())

    def test_same_clock_edit_before_first_worker_never_reaches_the_model(self):
        self.enqueue()
        self.source("301", "Другая программа")
        self.process()
        self.model.assert_not_called()
        self.assertEqual(ChannelThread.objects.get().conversation.mode, "waiting")

    def test_review_input_id_cannot_be_spent_as_a_grant_command(self):
        self.split()
        item = self.enqueue()
        self.process()
        data = dict(action="grant", case_id=str(self.primary.pk), event_id=str(item.pk),
                    enabled=False, entitlement="retreat-2027", reason="Проверка")
        self.assertEqual(self.send(data, 409, self.admin)["error"], "event_collision")
        self.route(item, self.second)
        self.model.return_value = response(answer("clarify", [], "check_in"))
        self.process()
        self.assertEqual(Audit.objects.filter(payload__channel_input=str(item.pk)).count(), 1)

    def test_inbound_and_sent_id_collision_cannot_pick_a_case(self):
        self.split()
        item = self.enqueue("first")
        self.process()
        self.route(item, self.second)
        self.model.return_value = response(answer("clarify", [], "check_in"))
        self.process()
        item = self.enqueue("conflict", "2027", None, "first")
        self.model.reset_mock()
        self.process()
        item.refresh_from_db()
        self.assertEqual(item.state, "review")
        self.assertIsNone(item.case_id)
        self.model.assert_not_called()

    def test_human_reply_routes_to_its_own_case_without_resuming_automation(self):
        self.split()
        item = self.enqueue("late", "2027", None, "first")
        self.now.return_value += timedelta(minutes=16)
        self.process()
        self.send(command("take", case_id=str(self.primary.pk)), client=self.admin)
        self.send(command("reply", case_id=str(self.second.pk), text="Уточните пожелания"), client=self.admin)
        self.deliver("staff")
        self.model.reset_mock()
        chat = self.receive("staff-reply", "Хочу на выходные", reply_to={"mid": "staff"})
        self.assertEqual(chat.mode, "human")
        response_item = ChannelInput.objects.get(external_id="staff-reply")
        self.assertEqual(response_item.case_id, self.second.pk)
        item.refresh_from_db()
        self.assertEqual(item.case_id, self.primary.pk)
        self.model.assert_not_called()
        self.assertFalse(ChannelDelivery.objects.filter(state="queued").exists())

    def test_interrupted_interpreter_keeps_second_case_binding_and_recovers_once(self):
        from .recovery import expire_one
        from .workflow import Pending

        self.split()
        item = self.enqueue()
        self.process()
        self.route(item, self.second)
        with patch.object(Pending, "resolve", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.process()
        item.refresh_from_db()
        self.assertEqual((item.state, item.case_id), ("processing", self.second.pk))
        self.now.return_value += timedelta(seconds=61)
        self.assertTrue(expire_one("lab"))
        self.assertFalse(expire_one("lab"))
        item.refresh_from_db()
        self.assertEqual((item.state, item.case_id), ("failed", self.second.pk))
        history = Message.objects.filter(conversation=self.chat, case_number=self.second.number)
        self.assertEqual(list(history.order_by("seq").values_list("author", flat=True)), ["client", "system"])
        self.assertFalse(ChannelDelivery.objects.filter(state="queued").exists())

    def test_source_changed_in_flight_audits_both_versions_without_summary(self):
        item = self.enqueue()
        def edit(*args, **kwargs):
            self.source("301", "Новая публикация")
            return response(answer("clarify", [], "check_in"))
        self.model.side_effect = edit
        self.process()
        record = Audit.objects.get(topic="case.command", payload__channel_input=str(item.pk)).payload
        self.assertEqual(record["handoff_reason"], "source_changed")
        self.assertEqual(record["original_origin"]["digest"], item.refs[0]["version"])
        self.assertNotEqual(record["origin"]["digest"], record["original_origin"]["digest"])
        self.assertNotIn("summary", record["origin"])
        self.assertNotIn("summary", record["original_origin"])
        self.assertFalse(ChannelDelivery.objects.exists())

