"""3.2.1 and 3.3.2. Synthetic webhook references never supply client answers."""
from unittest import TestCase

from .channels import instagram, telegram, whatsapp
from .channels.base import Reference
from .test_instagram import URL, dm, envelope
from .test_messengers import message, tg, wa


UNKNOWN = Reference("unknown", "")


class TelegramReferences(TestCase):
    def parse(self, **changes):
        item, = telegram.parse(tg(text="2", **changes), "12345")
        return item

    def test_verified_chat_and_bot_preserve_parent_not_quote_as_the_answer(self):
        parent = {"message_id": 41, "chat": {"id": 501, "type": "private"},
                  "from": {"id": 12345, "is_bot": True}, "text": "Сколько гостей?"}
        item = self.parse(reply_to_message=parent, quote={"text": "гостей", "is_manual": True})
        self.assertEqual(item.text, "2")
        self.assertEqual(item.references, (Reference("message", "41", "гостей"),))

    def test_incomplete_reply_or_quote_cannot_become_an_unquoted_number(self):
        for field in ("reply_to_message", "external_reply", "quote", "reply_to_story"):
            for malformed in (False, None, [], {}, {"message_id": True}):
                with self.subTest(field=field, value=malformed):
                    item = self.parse(**{field: malformed})
                    self.assertEqual(item.references, (UNKNOWN,))
                    self.assertEqual(item.text, "2")

    def test_topics_different_connections_and_foreign_parents_do_not_resolve_locally(self):
        for parent in ({"chat": {"id": 501.0}}, {"chat": {"id": 501, "type": "group"}},
                       {"chat": {"id": 502}}, {"from": {"id": 12346, "is_bot": True}},
                       {"from": {"id": 12345, "is_bot": False}}, {"message_id": 42},
                       {"guest_query_id": "other"}, {"business_connection_id": "other"},
                       {"ephemeral_message_id": 1}, {"message_thread_id": 8}):
            with self.subTest(parent=parent):
                item = self.parse(reply_to_message={"message_id": 41, "text": "hidden", **parent})
                self.assertEqual(item.references, (UNKNOWN,))
                self.assertNotIn("hidden", repr(item))
        for data in ({"message_thread_id": 9}, {"is_topic_message": True}, {"reply_to_poll_option_id": "1"},
                     {"reply_to_checklist_task_id": 2}, {"external_reply": {"message_id": 41}}):
            with self.subTest(data=data):
                self.assertEqual(self.parse(reply_to_message={"message_id": 41}, **data).references, (UNKNOWN,))
        self.assertEqual(self.parse(message_thread_id=7).references, (UNKNOWN,))

    def test_external_target_cannot_be_confused_with_forward_origin_or_local_receipt(self):
        origin = {"type": "channel", "message_id": 41, "chat": {"id": -13}}
        self.assertEqual(self.parse(external_reply={"origin": origin}).references, (Reference("share", "-13:41"),))
        item = self.parse(external_reply={"origin": origin, "chat": {"id": -999}})
        self.assertEqual(item.references, (UNKNOWN,))
        item = self.parse(external_reply={"origin": origin, "chat": {"id": -999}, "message_id": 41})
        self.assertEqual(item.references, (Reference("share", "-999:41"),))

    def test_forwarded_content_with_a_local_reply_is_not_client_input(self):
        for meta in ({"forward_origin": {"type": "hidden_user"}}, {"forward_origin": None},
                     {"forward_date": 1797120000}, {"forward_from_chat": {"id": -13}}):
            with self.subTest(meta=meta):
                item = self.parse(reply_to_message={"message_id": 41}, **meta)
                self.assertEqual(item.text, "")
                self.assertEqual(item.references, (Reference("message", "41"), Reference("share", "", "2")))


class WhatsAppReferences(TestCase):
    def parse(self, **changes):
        item, = whatsapp.parse(wa(message(**changes)), "777")
        return item

    def test_incomplete_context_and_referral_do_not_disappear(self):
        for field in ("context", "referral"):
            for malformed in (False, None, [], {}, {"id": URL}, {"id": "wamid.TEST"},
                              {"source_type": "ad", "source_id": URL}):
                with self.subTest(field=field, value=malformed):
                    item = self.parse(**{field: malformed})
                    self.assertEqual(item.references, (UNKNOWN,))
                    self.assertEqual(item.text, "Мой запрос")
                    self.assertNotIn("secret", repr(item))

    def test_product_context_is_not_proof_of_answering_a_question(self):
        item = self.parse(context={"id": "wamid.1", "referred_product": {
            "catalog_id": "secret", "product_retailer_id": "other"}})
        self.assertEqual(item.references, (Reference("message", "wamid.1"), UNKNOWN))
        self.assertNotIn("secret", repr(item))
        self.assertEqual(self.parse(context={"referred_product": {}}).references, (UNKNOWN,))

    def test_reply_with_forwarded_content_never_supplies_text(self):
        for marker in ("forwarded", "frequently_forwarded"):
            item = self.parse(context={"id": "wamid.1", marker: True})
            self.assertEqual(item.text, "")
            self.assertEqual(item.references, (Reference("message", "wamid.1"),
                                               Reference("share", "", "Мой запрос")))


class InstagramReferences(TestCase):
    def parse(self, **changes):
        item, = instagram.parse(envelope(dm(**changes)), "100")
        return item

    def test_self_reply_or_damaged_target_is_not_a_bot_question(self):
        for reply in ({"mid": "earlier", "is_self_reply": True}, {"mid": "earlier", "is_self_reply": "false"},
                      {"mid": "mid.1"}, {"mid": URL}, {"mid": None}, {"mid": []}, None, {}):
            with self.subTest(reply=reply):
                item = self.parse(reply_to=reply)
                self.assertEqual(item.references, (UNKNOWN,))
                self.assertEqual(item.text, "Цена?")
        item = self.parse(reply_to={"mid": "earlier", "is_self_reply": False})
        self.assertEqual(item.references, (Reference("message", "earlier"),))

    def test_ig_post_and_legacy_share_collapse_only_on_same_id(self):
        def attachment(kind, key):
            return {"type": kind, "payload": {"ig_post_media_id": key, "url": URL, "title": "hidden"}}

        post = attachment("ig_post", "301")
        for pair in ([post], [post, attachment("share", "301")], [attachment("share", "301"), post]):
            item = self.parse(attachments=pair)
            self.assertEqual(item.references, (Reference("post", "301"),))
            self.assertNotIn("secret", repr(item))
            self.assertNotIn("hidden", repr(item))
        item = self.parse(attachments=[post, attachment("share", "302")])
        self.assertEqual(item.references, (Reference("post", "301"), Reference("post", "302")))

    def test_explicit_incomplete_source_is_not_dropped_even_with_valid_parent(self):
        for partial in ({"referral": None}, {"referral": {}}, {"attachments": [None]}, {"attachments": {}}):
            with self.subTest(partial=partial):
                item = self.parse(reply_to={"mid": "earlier"}, **partial)
                self.assertEqual(item.references, (Reference("message", "earlier"), UNKNOWN))
        item = self.parse(attachments=[{"type": "ig_post", "payload": {"url": URL}}])
        self.assertEqual(item.references, (Reference("post", ""),))
