"""Offline webhook contract tests. Identifiers and messages are synthetic."""
from unittest import TestCase

from .channels import telegram, whatsapp
from .channels.base import Inbound, Reference


def tg(**changes):
    return {"update_id": 11, "message": {
        "message_id": 42, "date": 1797120000, "chat": {"id": 501, "type": "private"},
        "from": {"id": 501, "is_bot": False}, **changes}}


def wa(*rows, account="777", field="messages", **changes):
    return {"object": "whatsapp_business_account", "entry": [{"changes": [
        {"field": field, "value": {"messaging_product": "whatsapp",
                                   "metadata": {"phone_number_id": account},
                                   "messages": list(rows), **changes}}]}]}


def message(**changes):
    return {"from_user_id": "US.123456", "type": "text", "text": {"body": "Мой запрос"},
            "id": "wamid.TEST", "timestamp": "1797120000", **changes}


class TelegramTests(TestCase):
    def test_own_quote_cannot_confirm_a_service_prompt(self):
        payload = tg(text="AX-ABC234", reply_to_message={"message_id": 9, "from": {"id": 501}})
        self.assertFalse(telegram.parse(payload, "12345")[0].plain_text)

    def test_private_reply_and_quote_not_part_of_own_text(self):
        payload = tg(text="А второй?", reply_to_message={"message_id": 9, "text": "Старое"},
                     quote={"text": "Фрагмент"})
        expected = Inbound("42", "501", "А второй?", 1797120000,
                           references=(Reference("message", "9", "Фрагмент"),), plain_text=True)
        self.assertEqual(telegram.parse(payload, "12345"), [expected])
        self.assertEqual(telegram.parse(payload, "12345"), [expected])
        del payload["message"]["quote"]
        self.assertEqual(telegram.parse(payload, "12345")[0].references[0].excerpt, "Старое")

    def test_external_reply_and_story_keep_original_chat_scope(self):
        payload = tg(text="Об этом", external_reply={"chat": {"id": -123}, "message_id": 42},
                     quote={"text": "Тема: другое"})
        event, = telegram.parse(payload, "12345")
        self.assertEqual(event.references, (Reference("share", "-123:42", "Тема: другое"),))
        story, = telegram.parse(tg(text="Да", reply_to_story={"chat": {"id": 75}, "id": 9}), "12345")
        self.assertEqual(story.references, (Reference("story", "75:9"),))
        foreign = {"chat": {"id": 502}, "message_id": 9, "text": "Чужое"}
        event, = telegram.parse(tg(text="Об этом", reply_to_message=foreign), "12345")
        self.assertEqual(event.references, (Reference("unknown", ""),))

    def test_caption_and_empty_attachments_do_not_expose_files(self):
        msg = tg(photo=[{"file_id": "access"}], caption="Моё фото")
        photo, = telegram.parse(msg, "12345")
        self.assertEqual(photo.text, "Моё фото")
        self.assertNotIn("access", repr(photo))
        msg = tg(voice={"file_id": "private"})
        del msg["message"]["date"]
        voice, = telegram.parse(msg, "12345")
        self.assertEqual((voice.text, voice.timestamp), ("", 0))
        self.assertEqual(voice.references, (Reference("attachment", "42", "voice"),))

    def test_forward_is_not_a_new_command(self):
        origin = {"type": "channel", "chat": {"id": -8}, "message_id": 99}
        event, = telegram.parse(tg(text="X" * 1100, forward_origin=origin), "12345")
        self.assertEqual((event.text, event.references), ("", (Reference("share", "-8:99", "X" * 1000),)))
        event, = telegram.parse(tg(text="Текст", forward_origin={"type": "hidden_user"}), "12345")
        self.assertEqual(event.references, (Reference("share", "", "Текст"),))

    def test_bot_echo_group_and_unrelated_updates_are_ignored(self):
        for changes in ({"chat": {"id": 501, "type": "group"}}, {"message_id": 0},
                        {"from": {"id": 501, "is_bot": True}}, {"from": None}, {"date": True},
                        {"business_connection_id": "other"}, {"sender_chat": {"id": -13}}):
            self.assertEqual(telegram.parse(tg(text="Запрос", **changes), "12345"), [])
        self.assertEqual(telegram.parse(tg(text="Запрос"), "501"), [])
        for payload in ({"edited_message": tg()["message"]}, tg(pinned_message={"message_id": 12}),
                        {"channel_post": tg()["message"]}, {"message": []}, {}):
            self.assertEqual(telegram.parse(payload, "12345"), [])


class WhatsAppTests(TestCase):
    def test_bsuid_preferred_and_phone_fallback_per_message(self):
        first = message(**{"from": "123456789"})
        second = message(id="wamid.2", **{"from": "987654321"})
        del second["from_user_id"], second["timestamp"]
        payload = wa(first, second, contacts=[{"user_id": "US.UNRELATED"}])
        self.assertEqual(whatsapp.parse(payload, "777"), [
            Inbound("wamid.TEST", "US.123456", "Мой запрос", 1797120000, plain_text=True),
            Inbound("wamid.2", "987654321", "Мой запрос", 0, plain_text=True)])

    def test_button_title_is_not_a_typed_selection(self):
        button = message(type="button", button={"text": "AX-ABC234", "payload": "other"})
        self.assertFalse(whatsapp.parse(wa(button), "777")[0].plain_text)

    def test_exact_account_filter_for_batched_entries_and_changes(self):
        payload = wa(message(id="other"), account="888")
        payload["entry"][0]["changes"].extend(wa(message())["entry"][0]["changes"])
        payload["entry"].extend(wa(message(id="third"))["entry"])
        self.assertEqual([row.event_id for row in whatsapp.parse(payload, "777")], ["wamid.TEST", "third"])
        self.assertEqual(whatsapp.parse(payload, "999"), [])

    def test_reply_and_ad_are_not_authoritative_guest_text(self):
        for kind in ("post", "ad"):
            payload = wa(message(context={"id": "wamid.PARENT", "from": "other"},
                                 referral={"source_id": "91", "source_type": kind, "headline": "Реклама",
                                           "source_url": "https://example.invalid/ad"}))
            event, = whatsapp.parse(payload, "777")
            self.assertEqual(event.text, "Мой запрос")
            self.assertEqual(event.references, (Reference("message", "wamid.PARENT"),
                                                Reference(kind, "91", "Реклама")))

    def test_media_and_forwarded_text(self):
        payload = wa(message(type="image", image={"caption": "Подпись", "id": "101", "url": "secret"}),
                     message(id="b", type="audio", audio={"id": "102"}),
                     message(id="c", context={"frequently_forwarded": True}))
        image, audio, forwarded = whatsapp.parse(payload, "777")
        self.assertEqual((image.text, image.references), ("Подпись", (Reference("attachment", "101", "image"),)))
        self.assertNotIn("secret", repr(image))
        self.assertEqual((audio.text, audio.references[0].key), ("", "102"))
        self.assertEqual((forwarded.text, forwarded.references), ("", (Reference("share", "", "Мой запрос"),)))

    def test_visible_button_and_list_choice_only(self):
        payload = wa(message(type="button", button={"text": "Один", "payload": "secret"}),
                     message(id="b", type="interactive", interactive={
                         "type": "list_reply", "list_reply": {"id": "secret", "title": "Два"}}))
        self.assertEqual([row.text for row in whatsapp.parse(payload, "777")], ["Один", "Два"])

    def test_status_echo_system_reaction_and_malformed_events_ignored(self):
        for payload in (wa(statuses=[{"id": "1", "status": "sent"}]),
                        wa(message(), field="smb_message_echoes", message_echoes=[message()]),
                        wa(message(is_echo=True)), wa(message(type="system")), wa(message(type="reaction")),
                        wa(message(group_id="G")), wa(message(timestamp=True)), wa(message(id="")),
                        wa(None, message(text={}), message(from_user_id=[])), wa(message(), metadata=None),
                        {"object": "whatsapp_business_account", "entry": [None, {"changes": False}]}, {}):
            self.assertEqual(whatsapp.parse(payload, "777"), [])
