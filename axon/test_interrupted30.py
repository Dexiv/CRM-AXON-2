"""3.2.1, 3.2.3–5, 6.3.2. Interrupted provider reads after a committed client turn."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPResponse
from io import BytesIO
import json
from threading import Event
from unittest.mock import Mock, patch

from django.db import connections
from django.test import Client, SimpleTestCase, TransactionTestCase, override_settings

from tools import other_models
from .core import model_transport, openai_provider
from .models import Audit, Case, CaseEvent, Message, Offer, Operation, Outbox
from .test_api import Lab, RETREAT, accept, command, post
from .test_model_transport import answer, change, packet, response
from .test_other_models import CLAUDE, GEMINI, QWEN, claude, google, qwen


def http_reply(data, *, short_by=0):
    """A real bounded HTTPResponse.read(size) can return valid JSON before premature EOF."""
    body = json.dumps(data, ensure_ascii=False).encode()
    header = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % (len(body) + short_by)
    sock = Mock()
    sock.makefile.return_value = BytesIO(header + body)
    reply = HTTPResponse(sock)
    reply.begin()
    return reply


class AdapterLengths(SimpleTestCase):
    @patch.dict("os.environ", AXON_PILOT_QWEN_WORKSPACE="ws-test")
    def test_only_complete_http_bodies_supply_usage_and_facts(self):
        for vendor, model, fixture in (("anthropic", CLAUDE, claude()), ("gemini", GEMINI, google()),
                                       ("qwen", QWEN, qwen())):
            with self.subTest(vendor=vendor), patch.object(other_models, "HTTPSConnection") as factory:
                conn = factory.return_value
                conn.getresponse.side_effect = [http_reply(fixture, short_by=3), http_reply(fixture)]
                payload = json.loads(model_transport._request(packet(), model)[0])
                with self.assertRaises(other_models.ProviderError) as failure:
                    other_models.call(vendor, model, "test-key", payload)
                self.assertIsNone(failure.exception.usage["input_tokens"])
                conn.request.assert_called_once()
                result, usage = other_models.call(vendor, model, "test-key", payload)
                self.assertEqual((result, usage["resolved_model"], conn.request.call_count), (answer(), model, 2))


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class InterruptedTurn(Lab, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", AXON_MODEL_ORGS=str(self.org.pk),
            AXON_OPENAI_MODEL="synthetic", AXON_OPENAI_API_KEY="test-key"))
        self.http = self.enterContext(patch.object(openai_provider, "HTTPSConnection")).return_value
        self.offer = self.issue(RETREAT)
        self.before = self.admin.get(self.path).json()
        self.event = command("message", text="Новый выезд 2027-02-02, пересчитайте")
        self.correction = response(answer(changes=[change("check_out", "2027-02-02", "2027-02-02")]))

    def interrupted(self, phase, code):
        replies = [http_reply(self.correction)] if phase == "verification" else []
        if code == "output_limit":
            # A fully parseable change inside an explicitly incomplete envelope is not a fact.
            replies.append(http_reply(self.correction | dict(status="incomplete",
                incomplete_details={"reason": "max_output_tokens"})))
        else:
            replies.append(http_reply(self.correction, short_by=3))
        self.http.getresponse.side_effect = replies
        result = self.send(self.event)
        self.check_transfer(result, phase, code)

    def check_transfer(self, result, phase, code):
        count = 2 if phase == "verification" else 1
        reason = "verification_failed" if phase == "verification" else "provider_error"
        self.assertEqual((result["mode"], result["interpreting"]), ("waiting", False))
        self.assertTrue(self.send(self.event)["duplicate"])
        self.send(self.event | {"text": "Совсем другая дата"}, 409)
        self.send(accept(self.offer), 409)
        self.assertEqual(self.http.request.call_count, count)
        case = Case.objects.get()
        self.assertIsNone(case.conversation.pending_input)
        self.assertIsNone(case.conversation.pending_since)
        self.assertEqual(case.fields, self.before["fields"])
        self.assertEqual(Offer.objects.count(), 1)
        self.assertFalse(Operation.objects.exists())
        self.assertFalse(CaseEvent.objects.filter(kind="consent").exists())
        self.assertEqual(CaseEvent.objects.get(kind="handoff").payload, {"reason": reason})
        self.assertEqual(Outbox.objects.filter(topic="case.changed", payload__event=self.event["event_id"]).count(), 1)
        self.assertFalse(Outbox.objects.filter(topic="assistant.send", state="queued").exists())
        transfer = Audit.objects.get(topic="case.command", payload__event=self.event["event_id"]).payload
        self.assertEqual(transfer["handoff_reason"], reason)
        usage = Audit.objects.get(topic="model.usage").payload
        self.assertEqual((usage["outcome"], len(usage["calls"])), (reason, count))
        self.assertEqual(usage["checks"], [dict(phase=phase, code=code, fields=[])])
        self.assertEqual(transfer["interpretation"]["usage"]["checks"], usage["checks"])
        if code == "transport_failed":
            self.assertIsNone(usage["calls"][-1]["input_tokens"])
        for private in (self.event["text"], "test-key", "private-detail"):
            self.assertNotIn(private, str([transfer, usage]))

        employee, _ = self.employee("operator")
        self.send(command("take"), client=employee)
        detail = employee.get(self.path).json()
        self.assertEqual((detail["mode"], detail["reason"]), ("human", reason))
        history = detail["messages"]
        self.assertEqual(history[:-3], self.before["messages"])
        self.assertEqual([m["author"] for m in history[-3:]], ["client", "system", "system"])
        self.assertEqual(history[-3]["body"], self.event["text"])
        self.assertIn("очереди", history[-2]["body"])
        self.assertEqual(result["queue_notice"], history[-2]["body"])
        if code == "output_limit":
            self.assertIn("Не удалось проверить", result["queue_notice"])
        self.assertTrue(self.send(self.event)["duplicate"])
        self.send(command("message", text="Уточните, пожалуйста"))
        self.send(command("reply", text="Проверяю даты"), client=employee)
        self.assertEqual(Message.objects.order_by("seq").last().author, "employee")
        self.assertEqual(self.http.request.call_count, count)
        self.assertEqual(CaseEvent.objects.filter(kind="handoff").count(), 1)
        self.assertEqual(Case.objects.get().fields, self.before["fields"])
        self.assertFalse(Operation.objects.exists())

    def test_short_primary_response_and_recovery_in_independent_sport_chat(self):
        self.interrupted("primary", "transport_failed")
        self.open("sport")
        good = response(answer(changes=[change("participants", "2", "Два участника")]))
        self.http.getresponse.side_effect = [http_reply(good), http_reply(good)]
        self.assertEqual(self.send(command("message", text="Два участника"))["mode"], "auto")
        self.assertEqual(self.http.request.call_count, 3)
        self.assertEqual(self.guest.get(self.path).json()["fields"], {"participants": 2})
        fresh = self.issue({"service": "yoga", "kind": "class", "session_id": "slot-1"})
        self.assertFalse(Operation.objects.exists())
        request = accept(fresh)
        self.assertEqual(self.send(request)["stage"], "requested")
        self.assertTrue(self.send(request)["duplicate"])
        self.assertEqual(str(Operation.objects.get().offer_id), fresh["id"])
        self.assertEqual(CaseEvent.objects.filter(kind="consent").count(), 1)

    def test_short_verification_does_not_authorize_correctly_parsed_primary(self):
        self.interrupted("verification", "transport_failed")

    def test_output_limit_on_primary(self):
        self.interrupted("primary", "output_limit")

    def test_output_limit_on_verification(self):
        self.interrupted("verification", "output_limit")

    def test_handoff_during_failed_connection_prevents_late_retry_prompt(self):
        started, release = Event(), Event()

        def fail_before_send():
            started.set()
            release.wait(10)
            raise OSError("unclassified pre-send failure")

        def submit():
            try:
                return post(Client(**self.guest.defaults), self.path, self.event)
            finally:
                connections.close_all()

        self.http.connect.side_effect = fail_before_send
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(submit)
            try:
                self.assertTrue(started.wait(5))
                self.send(accept(self.offer), 409)
                self.assertEqual(self.send(command("handoff"))["mode"], "waiting")
            finally:
                release.set()
            result = task.result(timeout=10)
        self.assertIn(result.status_code, (200, 409))
        self.assertNotIn("retry_message", result.json())
        self.http.request.assert_not_called()
        detail = self.guest.get(self.path).json()
        self.assertEqual(detail["mode"], "waiting")
        self.assertEqual(detail["messages"][-1]["author"], "system")
        self.assertFalse(detail["interpreting"])
        self.assertFalse(Operation.objects.exists())
        self.assertEqual(CaseEvent.objects.filter(kind="handoff").count(), 1)

    def test_duplicate_during_read_cannot_launch_another_post(self):
        reading, release = Event(), Event()

        def interrupted_read(*args):
            reading.set()
            release.wait(10)
            raise ConnectionResetError("private-detail")

        def submit():
            try:
                return post(Client(**self.guest.defaults), self.path, self.event)
            finally:
                connections.close_all()

        reply = self.http.getresponse.return_value
        reply.status = 200
        reply.read.side_effect = interrupted_read
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(submit)
            try:
                self.assertTrue(reading.wait(5))
                pending = self.admin.get(self.path).json()
                self.assertTrue(pending["interpreting"])
                self.assertEqual(pending["messages"][-1]["body"], self.event["text"])
                self.assertEqual(self.send(self.event, 409)["error"], "interpretation_pending")
                self.send(accept(self.offer), 409)
                self.assertFalse(Operation.objects.exists())
                self.http.request.assert_called_once()
            finally:
                release.set()
            reply = job.result(timeout=10)
        self.assertEqual(reply.status_code, 200)
        self.check_transfer(reply.json(), "primary", "transport_failed")
