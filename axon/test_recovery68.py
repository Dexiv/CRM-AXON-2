"""Failure before HTTP admission is distinct from an unknown result after a send."""
import errno
import json
import socket
import ssl
from datetime import timedelta
from unittest import TestCase as UnitCase
from unittest.mock import Mock, patch

from django.test import TestCase, override_settings

from tools import other_models
from .core import deadline, model_transport, openai_provider as api
from .core.alternatives import decide
from . import diagnostics
from .models import Audit, CaseEvent, Message, Operation
from .test_api import Lab, RETREAT, accept, command
from .test_guard35 import read
from .test_interrupted30 import http_reply
from .test_model_transport import answer, change, packet, response
from .test_other_models import claude
from .test_pilot import meter


class QuantityReview(UnitCase):
    def test_only_one_established_base_and_one_operand_permit_reread(self):
        view = dict(price_preview=True, fields=["size"], options={"original": {"size": 3}},
                    order=["original"], recent="original")
        base = "Тогда на одного меньше?"
        delta = answer("compare_ru", [change("size", "-1", "на одного меньше")], "original")
        total = answer("compare_ru", [change("size", "2", "на одного меньше")], "original")
        incompatible = answer("compare_ru", [change("size", "4", "на одного меньше")], "original")
        for cfg, text, vote, expected in (
                ({}, base, total, True), ({}, base, incompatible, False),
                ({}, base + " Или ещё 2 человека?", total, False),
                ({"outside_chat": True}, base, total, False),
                ({"last_unpriced": True}, base, total, False),
                ({"truncated": True}, base, total, False),
                ({"awaiting_quantity": True}, base, total, False),
                ({"options": {**view["options"], "v1": {"size": 4}}}, base, total, False)):
            with self.subTest(cfg=cfg, text=text, vote=vote):
                data = dict(text=text, comparison=view | cfg, asked=[],
                            fields=[dict(id="size", type="number", min=1, max=8)])
                blind = Mock(side_effect=[vote, delta])
                result = decide(data, delta, blind)
                self.assertEqual(blind.call_count, 2 if expected else 1)
                self.assertEqual(result.reason == "comparison", expected)
                self.assertFalse(result.patch)
                if expected:
                    self.assertEqual(result.comparison.values, {"size": 2})


class PreSend(UnitCase):
    def test_socket_errors_share_one_admission_and_one_charge(self):
        windows = OSError("sensitive")
        windows.winerror = 10053
        for error in (windows, ConnectionAbortedError(), OSError(errno.ENETUNREACH, "private"),
                      OSError(errno.EHOSTUNREACH, "private")):
            for vendor, adapter in (("openai", api), ("anthropic", other_models)):
                with self.subTest(vendor=vendor, error=type(error)), patch.object(adapter, "HTTPSConnection") as factory:
                    m = meter(vendor)
                    m.max_calls = 1
                    conn = factory.return_value
                    conn.connect.side_effect = [error, None]
                    reply = conn.getresponse.return_value
                    reply.status = 200
                    result = claude() if vendor == "anthropic" else response(answer()) | {"model": m.model}
                    if vendor == "openai":
                        result["usage"]["input_tokens_details"] = {"cached_tokens": 0}
                    reply.read.return_value = json.dumps(result).encode()
                    body, _ = model_transport._request(packet(), m.model)
                    m.request(body, None)
                    self.assertEqual((conn.connect.call_count, conn.request.call_count, len(m.calls)), (2, 1, 1))
                    self.assertGreater(m.spent, 0)
                    self.assertEqual(m.ledger[m.vendor], m.spent)
                    self.assertIsNone(m.stop)
                    with self.assertRaises(deadline.NotSent):
                        m.request(body, None)
                    self.assertEqual(m.stop, "call_limit")
                    conn.request.assert_called_once()

    def test_deadline_unknown_errors_and_tls_never_retried(self):
        for error, expected in ((deadline.TurnExpired(), deadline.TurnExpired),
                                (OSError(errno.EACCES, "private"), deadline.PermanentConnect),
                                (ssl.SSLError(errno.ENETUNREACH, "private"), deadline.PermanentConnect),
                                (socket.gaierror(socket.EAI_NONAME, "private"), deadline.PermanentConnect)):
            with self.subTest(error=type(error)), patch.object(api, "HTTPSConnection") as factory:
                conn = factory.return_value
                conn.connect.side_effect = error
                with self.assertRaises(expected):
                    api._post_http(b"{}", "fake")
                conn.connect.assert_called_once()
                conn.request.assert_not_called()


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class WebRecovery(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_OPENAI_MODEL="offline", AXON_OPENAI_API_KEY="test-only"))
        self.http = self.enterContext(patch.object(api, "HTTPSConnection")).return_value

    def test_old_price_cannot_be_accepted_after_unread_correction(self):
        offer = self.issue(RETREAT)
        before = self.guest.get(self.path).json()
        self.http.connect.side_effect = [ConnectionAbortedError(), ConnectionAbortedError()]
        event = command("message", text="Новый выезд 2027-02-02, пересчитайте")
        result = self.send(event)
        self.assertEqual(result["mode"], "auto")
        self.assertFalse(result["interpreting"])
        self.assertEqual(result["retry_message"], event["event_id"])
        self.assertIn("handoff", result["available_actions"])
        self.assertTrue(self.send(event)["duplicate"])
        self.send(event | {"text": "Не моё"}, 409)
        after = self.guest.get(self.path).json()
        self.assertEqual(before["fields"], after["fields"])
        self.assertEqual(after["revision"], before["revision"])
        self.assertTrue(after["review_required"])
        self.assertIsNone(after["offer"])
        self.assertEqual(self.send(accept(offer), 409)["error"], "recheck_required")
        self.assertFalse(Operation.objects.exists())
        self.assertFalse(CaseEvent.objects.filter(kind__in=("handoff", "consent")).exists())
        self.assertFalse(Audit.objects.filter(topic="model.usage").exists())
        self.assertEqual(Message.objects.filter(author="client", body=event["text"]).count(), 1)
        audit = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        self.assertEqual(audit["delivery_failure"], "before_model_send")
        self.assertNotIn(event["text"], str(audit))
        report = diagnostics.report(self.org, 50)
        self.assertEqual(report["unsent_messages"], {"connect_failed": 1})
        self.assertEqual(report["handoffs"], {})
        self.assertEqual(report["remote"]["calls"], 0)
        self.http.request.assert_not_called()
        self.http.connect.side_effect = None
        correction = response(answer(changes=[change("check_out", "2027-02-02", "2027-02-02")]))
        self.http.getresponse.side_effect = [http_reply(correction), http_reply(correction)]
        fresh = self.send(command("message", text=event["text"]))
        self.assertEqual(fresh["mode"], "auto")
        self.assertEqual(self.http.request.call_count, 2)
        self.assertEqual(self.guest.get(self.path).json()["fields"]["check_out"], "2027-02-02")
        self.assertNotEqual(fresh["offer"]["id"], offer["id"])
        self.send(accept(offer), 409)
        self.assertFalse(Operation.objects.exists())

    def test_recalculation_issues_a_different_authorization(self):
        old = self.issue(RETREAT)
        with patch.object(api, "_post", side_effect=deadline.ConnectFailed()):
            self.send(command("message", text="Сколько выходит?"))
        self.send(accept(old), 409)
        with patch.object(api, "_post", side_effect=[read("price_submit_ru"), read("price_submit_ru")]):
            reply = self.send(command("message", text="Как отправить заявку?"))
        self.assertIn("новый расчёт", reply["reply"])
        self.send(accept(old), 409)
        new = self.send(command("quote"))["offer"]
        self.assertNotEqual(new["id"], old["id"])
        self.send(accept(old), 409)
        self.assertFalse(Operation.objects.exists())
        request = accept(new)
        self.assertEqual(self.send(request)["stage"], "requested")
        self.assertTrue(self.send(request)["duplicate"])
        self.assertEqual(str(Operation.objects.get().offer_id), new["id"])

    def test_sport_capacity_does_not_loop_or_repeat_a_post(self):
        self.open("sport")
        event = command("message", text="Два участника")
        with patch.object(api, "_post", side_effect=deadline.CapacityError("do not export")) as post:
            first = self.send(event)
            self.assertEqual(first["mode"], "auto")
            self.assertNotIn("export", str(first))
            self.assertTrue(self.send(event)["duplicate"])
            second = self.send(command("message", text=event["text"]))
            self.assertEqual(second["mode"], "waiting")
            self.assertEqual(post.call_count, 2)
        self.assertEqual(CaseEvent.objects.filter(kind="handoff").count(), 1)

    def test_sport_choice_expires_but_history_and_offer_guard_survive(self):
        self.open("sport")
        old = self.issue({"participants": 3, "service": "yoga", "kind": "class", "session_id": "slot-1"})
        vote = read("compare_ru", "original", [change("participants", "4", "четыре человека")])
        with patch.object(api, "_post", side_effect=[vote, vote, deadline.ConnectFailed(),
                                                    deadline.ConnectFailed()]):
            first = self.send(command("message", text="А четыре человека?"))
            self.assertIn("2 000", first["reply"])
            self.send(command("message", text="Тогда без меня"))
            choice = command("quote", case_id=first["case_id"], choice_id=first["choice_id"])
            self.assertEqual(self.send(choice, 409)["error"], "option_changed")
            self.now.return_value += timedelta(seconds=300)
            self.assertIn("retry_message", self.send(command("message", text="Сколько нас было?")))
        self.assertEqual(self.guest.get(self.path).json()["fields"]["participants"], 3)
        self.send(accept(old), 409)
        self.assertFalse(Operation.objects.exists())

    def test_sport_continues_in_same_chat_and_explicit_handoff_still_works(self):
        self.open("sport")
        text = "Два участника"
        good = response(answer(changes=[change("participants", "2", "Два участника")]))
        with patch.object(api, "_post", side_effect=[deadline.ConnectFailed(), good, good,
                                                    deadline.ConnectFailed()]):
            self.assertEqual(self.send(command("message", text=text))["mode"], "auto")
            self.assertEqual(self.send(command("message", text=text))["mode"], "auto")
            self.assertEqual(self.guest.get(self.path).json()["fields"], {"participants": 2})
            self.assertEqual(self.send(command("message", text="Что посоветуете?"))["mode"], "auto")
            self.assertEqual(self.send(command("handoff"))["mode"], "waiting")
        self.assertFalse(Operation.objects.exists())

    def test_permanent_and_unknown_outcomes_still_go_to_staff(self):
        for failure in (ssl.SSLCertVerificationError(), socket.gaierror(socket.EAI_NONAME, "private"), PermissionError(),
                        deadline.NotSent(), TimeoutError()):
            with self.subTest(error=type(failure)):
                self.open("sport")
                if isinstance(failure, (ssl.SSLError, socket.gaierror, PermissionError)):
                    self.http.connect.side_effect = failure
                    result = self.send(command("message", text="Два участника"))
                else:
                    with patch.object(api, "_post", side_effect=failure):
                        result = self.send(command("message", text="Два участника"))
                self.assertEqual(result["mode"], "waiting")
                self.assertNotIn("retry_message", result)

    def test_interrupted_verification_never_treated_as_unsent_primary(self):
        self.open("sport")
        good = response(answer(changes=[change("participants", "2", "Два участника")]))
        with patch.object(api, "_post", side_effect=[good, deadline.ConnectFailed()]) as post:
            result = self.send(command("message", text="Два участника"))
        self.assertEqual(result["mode"], "waiting")
        self.assertNotIn("retry_message", result)
        self.assertEqual(post.call_count, 2)
        self.assertFalse(self.guest.get(self.path).json()["fields"])
