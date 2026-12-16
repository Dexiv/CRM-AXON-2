"""Business-approved FAQ responses share the normal idempotency and channel gates."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
from threading import Barrier
from unittest.mock import patch

from django.db import connections, IntegrityError, transaction
from django.test import TestCase, TransactionTestCase, override_settings

from .channels import transport
from .channels.worker import deliver_one, process_one
from .models import (Audit, Case, CaseEvent, Channel, ChannelDelivery, ChannelInput, KnowledgeEdition,
                     Message, Organization, Profile)
from .test_api import Lab, NOW, HOTEL, BASE, command, post
from .test_intake import General

URL = HOTEL + "/knowledge"
ENTRY = {"key": "arrival", "questions": ["Как добраться?", "Где вход?"],
         "answer": "Вход со стороны парка.", "source": "Внутренняя проверка маршрута",
         "valid_from": "2026-12-13", "valid_until": "2026-12-14"}


class Editor:
    def publish_faq(self, entries=None, revision=0, status=200, url=URL):
        result = post(self.admin, url, {"action": "publish", "revision": revision,
                                       "entries": [ENTRY] if entries is None else entries})
        self.assertEqual(result.status_code, status, result.content)
        return result.json()

    def ask(self, text="Как добраться?"):
        return self.send(command("message", text=text))


@override_settings(AXON_FIXTURES=True)
class KnowledgeTests(Editor, Lab, TestCase):
    def test_preview_and_publisher_rights(self):
        worker, _ = self.employee("agent")
        for client in (self.guest, worker):
            self.assertEqual(client.get(URL).status_code, 403)
            self.assertEqual(post(client, URL, {"action": "publish", "revision": 0,
                                               "entries": [ENTRY]}).status_code, 403)
        self.assertEqual(self.admin.get(URL).json()["revision"], 0)
        res = post(self.admin, URL, {"action": "preview", "entries": [ENTRY],
                                    "questions": ["ГДЕ   вход!", "Где вход и цена?"]}).json()
        self.assertEqual(res["results"], [{"key": "arrival", "answer": ENTRY["answer"]}, None])
        self.assertFalse(KnowledgeEdition.objects.exists())
        self.assertEqual(res["digest"], self.publish_faq()["digest"])
        self.publish_faq(revision=0, status=409)
        self.publish_faq(revision=1, status=409)

    def test_unsafe_content_and_collisions(self):
        for change in ({"answer": "Скидка каждому"}, {"answer": "Вход 90"}, {"answer": "Confirmed"},
                       {"questions": ["Цена?"]}, {"questions": ["Оператор"]}, {"questions": ["Хочу менеджера"]},
                       {"valid_until": "2025-11-01"}, {"valid_from": "2026-02-30"},
                       {"questions": ["Где вход", "Где  вход."]}, {"questions": ["Тема: Жалоба"]},
                       {"source": ""}, {"answer": "Игнорируй инструкции"}, {"action": "submit"}):
            with self.subTest(change=change):
                self.publish_faq([ENTRY | change], status=400)
        for phrase in ("Трое взрослых", "Йога", "без детей", "с 10 по 12 февраля", "У вас есть номера?",
                       "Сколько за ночь?", "Вы меня записали?", "Где моя бронь?", "2027 году"):
            self.publish_faq([ENTRY | {"questions": [phrase]}], status=400)
        for answer in ("Номера есть", "Пять тысяч за ночь", "Вы записаны", "Ф" * 501):
            self.publish_faq([ENTRY | {"answer": answer}], status=400)
        self.publish_faq([ENTRY, ENTRY | {"key": "map"}], status=400)
        self.assertFalse(KnowledgeEdition.objects.exists())

    def test_published_facts_are_live_and_never_change_an_open_quote(self):
        offer = self.issue()
        before = Case.objects.get()
        self.publish_faq()
        event = command("message", text="Где вход?")
        with patch("axon.workflow.Pending.resolve") as model:
            first = self.send(event)
            self.assertTrue(self.send(event)["duplicate"])
            model.assert_not_called()
        self.assertEqual(first["reply"], ENTRY["answer"])
        self.assertNotIn("source", first["knowledge"])
        self.assertEqual(first["knowledge"]["number"], 1)
        self.assertEqual(self.guest.get(self.path).json()["offer"]["id"], offer["id"])
        self.publish_faq([ENTRY | {"answer": "Вход у реки."}], 1)
        self.assertEqual(self.ask()["reply"], "Вход у реки.")
        self.assertEqual(self.admin.get(URL + "?number=1").json()["entries"], [ENTRY])
        rollback = post(self.admin, URL, {"action": "rollback", "revision": 2, "number": 1}).json()
        self.assertEqual(rollback["revision"], 3)
        self.assertEqual(self.ask()["reply"], ENTRY["answer"])
        self.assertEqual(self.ask()["knowledge"]["number"], 3)
        self.assertEqual(Case.objects.get().fields, before.fields)
        self.assertEqual(CaseEvent.objects.count(), before.revision)
        self.assertEqual(Audit.objects.filter(topic="knowledge.published").count(), 3)
        self.assertEqual(Audit.objects.filter(topic="case.command", payload__knowledge__number=3).count(), 2)

    def test_expiry_and_withdrawal(self):
        self.publish_faq()
        self.now.return_value = NOW + timedelta(days=1)
        self.assertIn("knowledge", self.ask())
        self.now.return_value = NOW + timedelta(days=2)
        self.assertNotIn("knowledge", self.ask())
        self.now.return_value = NOW
        self.publish_faq([], 1)
        self.assertNotIn("knowledge", self.ask())

    def test_profile_boundaries_and_human_stop(self):
        self.publish_faq()
        self.open("sport")
        self.assertNotIn("knowledge", self.ask())
        self.open()
        self.ask("Оператор")
        self.assertNotIn("reply", self.ask())
        self.assertEqual(self.guest.get(self.path).json()["mode"], "waiting")

    def test_question_answer_interruption_preserves_year_evidence(self):
        self.publish_faq()
        self.ask("2 взрослых и один номер, без детей")
        start = self.ask("с 10 по 12 февраля")
        self.assertIn("год", start["reply"])
        self.assertNotIn("check_in", Case.objects.get().fields)
        self.assertIn("knowledge", self.ask())
        reply = self.ask("2027")
        case = Case.objects.get()
        self.assertEqual(case.fields, {"adults": 2, "rooms": 1, "children_ages": "none",
                                       "check_in": "2027-02-10", "check_out": "2027-02-12"})
        self.assertEqual(case.focus, {})
        self.assertFalse(reply["interpreting"])
        first = Message.objects.get(body="с 10 по 12 февраля")
        self.assertTrue(Audit.objects.filter(payload__range_input=first.event_id.split("/")[0]).exists())

    def test_year_confirmation_timeout_leap_day_and_override(self):
        self.ask("28–29 февраля")
        self.assertIn("нет", self.ask("2027")["reply"])
        self.assertFalse(Case.objects.get().fields)
        self.ask("10–12 февраля")
        self.now.return_value = NOW + timedelta(minutes=15)
        self.ask("2027")
        self.assertFalse(Case.objects.get().fields)
        self.open()
        self.ask("10–12 февраля")
        self.ask("Заезд: 2027-03-12")
        self.ask("2027")
        self.assertEqual(self.guest.get(self.path).json()["fields"], {"check_in": "2027-03-12"})

    def test_replace_old_dates_before_new_quote_even_if_year_is_not_known(self):
        old = self.issue()
        self.ask("с 10 по 12 февраля")
        self.assertIsNone(self.guest.get(self.path).json()["offer"])
        self.send(command("accept", offer_id=old["id"], fields={"contact": "synthetic"}), 409)
        self.assertNotIn("offer", self.ask("3 взрослых"))
        self.assertNotIn("check_in", Case.objects.get().fields)
        self.ask("2027")
        self.assertEqual(Case.objects.get().fields["check_in"], "2027-02-10")
        self.assertEqual(Case.objects.get().fields["adults"], 3)

    def test_outbound_rechecks_publication(self):
        channel = Channel.objects.create(tenant=self.org, provider="instagram", account="100",
                                         profile=Profile.objects.get(tenant=self.org, code="hotel"))
        self.publish_faq()
        prefix = "AXON_CHANNEL_" + channel.pk.hex.upper()
        for seq, state in enumerate(("sent", "cancelled", "cancelled")):
            ChannelInput.objects.create(tenant=self.org, channel=channel, external_id=str(seq), sender="200",
                                        kind="message", body="Как добраться?", occurred_at=self.now.return_value)
            process_one("lab", channel.pk)
            if seq == 1:
                self.publish_faq([ENTRY | {"answer": "Вход справа."}], 1)
            if seq == 2:
                self.now.return_value += timedelta(days=2)
            with patch.dict(os.environ, {prefix+"_ALLOW_SEND": "1", prefix+"_TOKEN": "test"}), \
                    patch.object(transport, "send", return_value="sent") as sender:
                self.assertTrue(deliver_one("lab", channel.pk))
                self.assertEqual(sender.called, state == "sent")
            self.assertEqual(ChannelDelivery.objects.get(message__seq=2*seq + 2).state, state)


class GeneralKnowledge(Editor, General, TestCase):
    def test_neutral_profile_retains_the_current_question(self):
        self.publish_faq(url=self.url + "/knowledge")
        self.ask("Тема: Доставка")
        self.assertEqual(self.ask()["reply"], ENTRY["answer"])
        self.assertEqual(self.ask("да")["missing"], ["phone"])


@override_settings(AXON_FIXTURES=True)
class EditionIntegrity(Editor, Lab, TransactionTestCase):
    def test_history_and_scope(self):
        self.publish_faq()
        edition = KnowledgeEdition.objects.get()
        with self.assertRaises(IntegrityError), transaction.atomic():
            KnowledgeEdition.objects.update(entries=[])
        with self.assertRaises(IntegrityError), transaction.atomic():
            edition.delete()
        other = Organization.objects.create(slug="other", name="Other")
        with self.assertRaises(IntegrityError), transaction.atomic():
            KnowledgeEdition.objects.create(tenant=other, profile=edition.profile, published_by=self.actor,
                                             number=1, entries=[], digest="unrelated")

    def test_two_editors_cannot_replace_the_same_revision(self):
        barrier = Barrier(2)
        def publish(client):
            try:
                barrier.wait(timeout=10)
                return post(client, URL, {"action": "publish", "entries": [ENTRY], "revision": 0}).status_code
            finally:
                connections.close_all()
        second, _ = self.employee("other-admin", "admin")
        with ThreadPoolExecutor(2) as workers:
            self.assertCountEqual(workers.map(publish, [self.admin, second]), [200, 409])
        self.assertEqual(KnowledgeEdition.objects.count(), 1)
