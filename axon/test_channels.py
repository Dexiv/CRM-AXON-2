"""Signed synthetic webhooks -> local queue -> shared workflow. No external traffic."""
from datetime import timedelta
import hmac
import json
import os
from unittest.mock import patch

from django.test import Client, TestCase, override_settings

from .channels import transport
from .channels.context import resolve
from .channels.worker import process_one, deliver_one
from .lab import assistant
from .models import (Channel, ChannelInput, ChannelSource, ChannelThread, ChannelDelivery,
                     Message)
from .test_api import BASE, NOW, Lab, command, post

API = BASE + "/channels"
SECRET = "synthetic-secret-only"
VERIFY = "different-test-value"


def ig(mid="m1", text="Что здесь?", story="300", sender="200", reply=None):
    message = {"mid": mid, "text": text}
    if story is not None:
        message["reply_to"] = {"story": {"id": story}}
    if reply:
        message["reply_to"] = {"mid": reply}
    return {"object": "instagram", "entry": [{"id": "100", "messaging": [{
        "sender": {"id": sender}, "recipient": {"id": "100"},
        "timestamp": int(NOW.timestamp())*1000, "message": message}]}]}


def tg(peer):
    return {"update_id": peer, "message": {"message_id": 1, "date": int(NOW.timestamp()),
            "chat": {"id": peer, "type": "private"}, "from": {"id": peer, "is_bot": False},
            "text": "Тема: Тест"}}


def wa():
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{
        "field": "messages", "value": {"metadata": {"phone_number_id": "100"},
        "messaging_product": "whatsapp", "messages": [{"from": "123456789", "type": "text",
            "id": "wamid.example", "timestamp": str(int(NOW.timestamp())), "text": {"body": "Тема: Заявка"}}]}}]}]}


@override_settings(LOCAL=True, AXON_FIXTURES=True)
class Channels(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.external = Client(enforce_csrf_checks=True)
        self.env = patch.dict(os.environ, {"AXON_MODEL_ORGS": ""})
        self.env.start()
        self.addCleanup(self.env.stop)
        for action in ({"action": "create", "revision": 0, "template": "general"},
                       {"action": "publish", "revision": 1}):
            self.assertEqual(post(self.admin, BASE + "/profiles/main", action).status_code, 200)
        self.install("instagram")

    def install(self, provider):
        result = post(self.admin, API, {"provider": provider, "account": "100", "profile": "main"})
        self.assertEqual(result.status_code, 200)
        self.hook = result.json()["callback"]
        self.channel = Channel.objects.get(pk=result.json()["id"])
        self.prefix = f"AXON_CHANNEL_{self.channel.pk.hex.upper()}_"
        os.environ[self.prefix + "SECRET"] = SECRET
        os.environ[self.prefix + "VERIFY"] = VERIFY
        self.url = API + "/" + str(self.channel.pk)
        self.assertEqual(post(self.admin, self.url, {"enabled": True}).status_code, 200)

    def emit(self, payload, status=200, secret=SECRET):
        body = json.dumps(payload, ensure_ascii=False).encode()
        headers = {"HTTP_X_HUB_SIGNATURE_256": "sha256=" + hmac.digest(secret.encode(), body, "sha256").hex()}
        if self.channel.provider == "telegram":
            headers = {"HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": secret}
        response = self.external.post(self.hook, body, content_type="application/json", **headers)
        self.assertEqual(response.status_code, status, response.content)

    def source(self, key="300", title="Экскурсия", expires=None, kind="story"):
        res = post(self.admin, self.url + "/sources", {"kind": kind, "key": key,
                   "summary": title, "expires_at": expires})
        self.assertEqual(res.status_code, 200, res.content)

    def process(self):
        self.assertTrue(process_one("lab", self.channel.id))

    def test_meta_verification_is_not_authentication_for_post(self):
        params = {"hub.mode": "subscribe", "hub.challenge": "1234", "hub.verify_token": VERIFY}
        self.assertEqual(self.external.get(self.hook, params).content, b"1234")
        self.emit(ig(), 403, VERIFY)
        self.emit(ig(), 403, "bad")
        self.assertFalse(ChannelInput.objects.exists())
        self.emit(ig())
        self.emit(ig())
        self.emit(ig(text="Замена"), 409)
        self.assertEqual(ChannelInput.objects.count(), 1)
        self.assertFalse(ChannelThread.objects.exists())

    def test_approved_story_only_reaches_interpreter_as_context(self):
        self.source()
        self.emit(ig())
        with patch.object(assistant, "local_provider", wraps=assistant.local_provider) as model:
            self.process()
        ctx = model.call_args.args[0]
        self.assertEqual(ctx["origin"], {"summary": "Экскурсия", "kind": "story"})
        self.assertEqual(ctx["text"], "Что здесь?")
        thread = ChannelThread.objects.get()
        self.assertEqual(thread.conversation.case.fields, {})
        self.assertIn("Экскурсия", ChannelDelivery.objects.get().message.body)
        self.assertFalse(process_one("lab", self.channel.id))
        self.emit(ig())
        self.assertFalse(process_one("lab", self.channel.id))
        self.assertEqual(Message.objects.filter(conversation=thread.conversation).count(), 2)
        self.assertEqual(self.admin.get(self.url + "/inbox").json()["events"][0]["state"], "done")

    def test_exact_reply_is_scoped_and_unknown_does_not_inherit(self):
        self.source()
        self.emit(ig())
        self.process()
        self.emit(ig(mid="m2", story=None, reply="m1"))
        item = ChannelInput.objects.get(external_id="m2")
        self.assertEqual(resolve(item)["summary"], "Экскурсия")
        self.emit(ig(mid="m3", story=None, reply="m1", sender="203"))
        self.assertEqual(resolve(ChannelInput.objects.get(external_id="m3"))["status"], "unknown")
        self.emit(ig(mid="m4", story="404"))
        self.assertNotIn("summary", resolve(ChannelInput.objects.get(external_id="m4")))
        self.emit(ig(mid="m5", story=None))
        self.assertTrue(resolve(ChannelInput.objects.get(external_id="m5"))["inherited"])

    def test_topic_switch_does_not_reuse_facts(self):
        self.source()
        self.source("301", "Трансфер")
        self.emit(ig(text="Тема: Озеро"))
        self.process()
        self.emit(ig("m2", "Да", "301"))
        self.process()
        chat = ChannelThread.objects.get().conversation
        self.assertEqual(chat.mode, "waiting")
        self.assertEqual(chat.case.fields, {"subject": "Озеро"})

    def test_expired_story_does_not_enter_model(self):
        self.source(expires=(NOW-timedelta(seconds=1)).isoformat())
        self.emit(ig())
        with patch.object(assistant, "local_provider", wraps=assistant.local_provider) as model:
            self.process()
        self.assertNotIn("origin", model.call_args.args[0])
        self.assertIn("не видно", ChannelDelivery.objects.get().message.body)

    def test_source_revoked_while_thinking(self):
        self.source()
        self.emit(ig(text="Тема: Печать"))
        real = assistant.local_provider
        def replace_source(ctx):
            self.source(title="Исправленная тема")
            return real(ctx)
        with patch.object(assistant, "local_provider", replace_source):
            self.process()
        chat = ChannelThread.objects.get().conversation
        self.assertEqual(chat.mode, "waiting")
        self.assertFalse(chat.case.fields)
        self.assertFalse(ChannelDelivery.objects.exists())

    def test_public_comment_never_becomes_a_dm(self):
        self.source("302", "Демонстрация", kind="reel")
        comment = {"object": "instagram", "entry": [{"id": "100", "changes": [{"field": "comments",
                   "value": {"id": "301", "from": {"id": "200"}, "text": "Где?",
                             "media": {"id": "302", "media_product_type": "REELS"}}}]}]}
        self.emit(comment)
        self.assertTrue(ChannelInput.objects.get().public)
        feed = self.admin.get(self.url + "/inbox").json()
        self.assertEqual(feed["events"][0]["refs"][0]["approved_summary"], "Демонстрация")
        self.assertFalse(process_one("lab", self.channel.id))
        self.assertFalse(ChannelDelivery.objects.exists())
        self.assertFalse(ChannelThread.objects.exists())

    def test_telegram_duplicate_ids_different_peers_and_whatsapp(self):
        self.install("telegram")
        self.emit(tg(10), 403, "wrong")
        for peer in (10, 11):
            self.emit(tg(peer))
            self.process()
        self.install("whatsapp")
        self.emit(wa())
        self.process()
        self.assertEqual(ChannelThread.objects.count(), 3)
        self.assertEqual(ChannelDelivery.objects.count(), 3)
        self.assertEqual(ChannelInput.objects.filter(state="done").count(), 3)

    def test_staff_restrictions_and_preview(self):
        other, _ = self.employee("operator")
        self.assertEqual(other.get(API).status_code, 403)
        self.assertEqual(other.get(self.url + "/inbox").status_code, 403)
        path = self.url + "/media"
        with patch("axon.channels.media.fetch_media", return_value=[{"key": "33"}]) as read:
            self.assertEqual(post(other, path, {"kind": "post"}).status_code, 403)
            self.assertFalse(read.called)
            self.assertEqual(post(self.admin, path, {"kind": "post"}).json()["media"][0]["key"], "33")
        self.assertFalse(ChannelSource.objects.exists())
        self.assertNotIn(SECRET, str(self.admin.get(API).json()))
        post(self.admin, self.url, {"enabled": False})
        self.emit(ig(), 403)

    def activate_mock(self):
        os.environ[self.prefix + "TOKEN"] = "mock-only"
        os.environ[self.prefix + "ALLOW_SEND"] = "1"

    def test_no_send_by_default_or_after_uncertain_result(self):
        self.emit(ig())
        self.process()
        with patch.object(transport, "send", side_effect=transport.Unknown) as fake:
            with self.assertRaises(ValueError):
                deliver_one("lab", self.channel.id)
            self.activate_mock()
            self.assertTrue(deliver_one("lab", self.channel.id))
            self.assertFalse(deliver_one("lab", self.channel.id))
        self.assertEqual(fake.call_count, 1)
        self.assertEqual(ChannelDelivery.objects.get().state, "unknown")

    def test_too_many_utf8_bytes_rolls_back_the_entire_employee_reply(self):
        self.emit(ig(text="Позовите менеджера"))
        self.process()
        chat = ChannelThread.objects.get().conversation
        self.path = BASE + "/chats/" + str(chat.pk)
        self.send(command("take"), client=self.admin)
        self.send(command("reply", text="Я" * 501), 400, client=self.admin)
        self.assertFalse(Message.objects.filter(author="employee").exists())
        self.assertFalse(ChannelDelivery.objects.exists())
        self.send(command("reply", text="Я" * 500), client=self.admin)
        self.assertEqual(ChannelDelivery.objects.count(), 1)

    def test_no_late_send_and_staff_reply_uses_same_thread(self):
        self.emit(ig(text="Тема: Поездка"))
        self.process()
        self.emit(ig(mid="m2", text="Позовите менеджера"))
        self.process()
        chat = ChannelThread.objects.get().conversation
        self.path = BASE + "/chats/" + str(chat.pk)
        self.send(command("take"), client=self.admin)
        self.send(command("reply", text="Здравствуйте"), client=self.admin)
        self.activate_mock()
        with patch.object(transport, "send", return_value="mid.sent") as fake:
            self.assertTrue(deliver_one("lab", self.channel.id))
            self.assertTrue(deliver_one("lab", self.channel.id))
            self.assertEqual(fake.call_count, 1)
            self.assertEqual(fake.call_args.kwargs["text"], "Здравствуйте")
        self.assertEqual(ChannelDelivery.objects.filter(state="cancelled").count(), 1)

    def test_outside_window(self):
        self.emit(ig())
        self.process()
        self.now.return_value = NOW + timedelta(days=1)
        self.activate_mock()
        with patch.object(transport, "send") as fake:
            self.assertTrue(deliver_one("lab", self.channel.id))
            self.assertFalse(fake.called)
        self.assertEqual(ChannelDelivery.objects.get().state, "cancelled")

    def test_model_can_be_opted_in_per_org(self):
        os.environ["AXON_MODEL_ORGS"] = str(self.org.pk)
        self.source()
        self.emit(ig())
        with patch("axon.core.openai_provider.provide", side_effect=assistant.local_provider) as fake:
            self.process()
        self.assertEqual(fake.call_args.args[0]["origin"]["summary"], "Экскурсия")

    def test_batch_sources_atomic_and_account_provisioning(self):
        sample = {"key": "42", "kind": "post", "summary": "Тема", "expires_at": None}
        url = self.url + "/sources"
        self.assertEqual(post(self.admin, url, {"items": [sample, sample]}).status_code, 400)
        self.assertFalse(ChannelSource.objects.exists())
        self.assertEqual(post(self.admin, url, {"items": [sample, dict(sample, key="43")]}).status_code, 200)
        self.assertEqual(ChannelSource.objects.count(), 2)
        with self.settings(LOCAL=False, AXON_FIXTURES=False):
            request = {"provider": "telegram", "account": "101", "profile": "main"}
            self.assertEqual(post(self.admin, API, request).status_code, 403)
            os.environ["AXON_ACCOUNTS_" + self.org.pk.hex.upper()] = "telegram/101"
            self.assertEqual(post(self.admin, API, request).status_code, 200)

    def test_queued_reply_stops_if_story_expires(self):
        self.source(expires=(NOW + timedelta(seconds=1)).isoformat())
        self.emit(ig())
        self.process()
        self.activate_mock()
        self.now.return_value = NOW + timedelta(seconds=2)
        with patch.object(transport, "send") as fake:
            self.assertTrue(deliver_one("lab", self.channel.id))
            self.assertFalse(fake.called)
        self.assertEqual(ChannelDelivery.objects.get().state, "cancelled")

    def test_queued_employee_reply_stops_after_revocation(self):
        self.emit(ig(text="Позовите менеджера"))
        self.process()
        chat = ChannelThread.objects.get().conversation
        self.path = BASE + "/chats/" + str(chat.pk)
        self.send(command("take"), client=self.admin)
        self.send(command("reply", text="Здравствуйте"), client=self.admin)
        self.actor.enabled = False
        self.actor.save(update_fields=["enabled"])
        self.activate_mock()
        with patch.object(transport, "send") as fake:
            self.assertTrue(deliver_one("lab", self.channel.id))
            self.assertFalse(fake.called)
        self.assertEqual(ChannelDelivery.objects.get().state, "cancelled")

    def test_optional_pricing_flow_asks_for_missing_fields_in_story_context(self):
        self.channel.profile = self.org_profile("hotel")
        self.channel.save(update_fields=["profile"])
        self.source()
        self.emit(ig(text="Сколько стоит?"))
        self.process()
        answer = ChannelDelivery.objects.get().message.body
        self.assertIn("Экскурсия", answer)
        self.assertIn("Заезд", answer)
        self.assertNotIn("KGS", answer)

    def org_profile(self, code):
        from .models import Profile
        return Profile.objects.get(tenant=self.org, code=code)

