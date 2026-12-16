"""Pure parser tests using synthetic Meta-shaped notifications."""
from copy import deepcopy
from unittest import TestCase

from axon.channels.base import Inbound, Reference
from axon.channels.instagram import parse


URL = "https://cdn.example.invalid/photo?signature=secret"


def dm(**extra):
    return {"sender": {"id": "200"}, "recipient": {"id": "100"}, "timestamp": 1800000000999,
            "message": {"mid": "mid.1", "text": "Цена?", **extra}}


def envelope(*messages, changes=None):
    return {"object": "instagram", "entry": [{"id": "100", "time": 1800000000,
                                              "messaging": list(messages), "changes": changes or []}]}


def comment(product="FEED"):
    return {"field": "comments", "value": {
        "id": "400", "text": "Цена?", "from": {"id": "200"},
        "media": {"id": "300", "media_product_type": product}}}


class Instagram(TestCase):
    def test_direct_and_millisecond_timestamp(self):
        self.assertEqual(parse(envelope(dm()), "100"),
                         [Inbound("mid.1", "200", "Цена?", 1800000000, plain_text=True)])
        msg = dm()
        del msg["timestamp"]
        self.assertEqual(parse(envelope(msg), "100")[0].timestamp, 0)

    def test_story_and_inline_reply_are_distinct(self):
        payload = envelope(dm(reply_to={"story": {"id": "300", "url": URL}}),
                           dm(mid="mid.2", reply_to={"mid": "prior"}))
        original = deepcopy(payload)
        first, second = parse(payload, "100")
        self.assertEqual(first.references, (Reference("story", "300"),))
        self.assertEqual(second.references, (Reference("message", "prior"),))
        self.assertEqual(payload, original)
        self.assertNotIn("secret", repr(first))

    def test_url_only_mention_and_share_have_no_claimed_identity(self):
        msg = dm(attachments=[{"type": "story_mention", "payload": {"url": URL}},
                              {"type": "share", "payload": {"url": URL}}])
        del msg["message"]["text"]
        item, = parse(envelope(msg), "100")
        self.assertEqual(item.references, (Reference("mention", ""), Reference("share", "")))
        self.assertEqual(item.text, "")
        self.assertNotIn("secret", repr(item))

    def test_provider_ids_and_ad_referral(self):
        msg = dm(text="Фото " + URL, attachments=[
            {"type": "share", "payload": {"ig_post_media_id": "777", "url": URL}},
            {"type": "ig_reel", "payload": {"video_id": "555", "url": URL}},
            {"type": "image", "payload": {"url": URL}},
        ], referral={"ad_id": 123, "source": "ADS", "ads_context_data": {"photo_url": URL}})
        item, = parse(envelope(msg), "100")
        self.assertEqual(item.references, (Reference("post", "777"), Reference("reel", "555"),
                                           Reference("attachment", ""), Reference("ad", "123")))
        self.assertEqual(item.text, "Фото")
        self.assertNotIn("secret", repr(item))

    def test_referral_link_and_system_events_are_not_new_messages(self):
        system = [{"referral": {"ref": "free-text", "source": "IGME-SOURCE-LINK"}},
                  {"read": {"mid": "m"}}, {"reaction": {}}, {"postback": {"mid": "m"}}]
        for flag in ("is_deleted", "is_echo", "is_unsupported", "is_self", "admin_text", "handoff_reason"):
            system.append(dm(**{flag: True}))
        self.assertEqual(parse(envelope(*system), "100"), [])
        unknown = dm(referral={"ref": "uncertain", "source": "IGME-SOURCE-LINK"})
        self.assertEqual(parse(envelope(unknown), "100")[0].references, (Reference("unknown", ""),))

    def test_require_both_account_ids_and_exclude_self(self):
        self.assertEqual(parse(envelope(dm()), "other"), [])
        self.assertEqual(parse(envelope(dm()) | {"object": "page"}, "100"), [])
        other = dm() | {"recipient": {"id": "other"}}
        own = dm() | {"sender": {"id": "100"}}
        self.assertEqual(parse(envelope(other, own), "100"), [])
        mixed = envelope(dm())
        mixed["entry"].append({"id": "other", "messaging": [dm(mid="foreign")]})
        self.assertEqual([m.event_id for m in parse(mixed, "100")], ["mid.1"])

    def test_public_comment_reel_ad_and_parent(self):
        c = comment("REELS")
        c["value"]["media"].update(ad_id="555", original_media_id="1000")
        c["value"]["parent_id"] = "600"
        item, = parse(envelope(changes=[c]), "100")
        self.assertTrue(item.public)
        self.assertEqual((item.kind, item.event_id, item.sender), ("comment", "400", "200"))
        self.assertEqual(item.references, (Reference("reel", "300"), Reference("ad", "555"),
                                           Reference("post", "1000"), Reference("comment", "600")))
        self.assertEqual(item.timestamp, 1800000000)
        self.assertEqual(parse(envelope(changes=[comment()]), "100")[0].references,
                         (Reference("post", "300"),))

    def test_self_comments_and_insights_ignored(self):
        c = comment()
        c["value"]["from"]["id"] = "100"
        self.assertEqual(parse(envelope(changes=[c, comment() | {"field": "mentions"},
                                                 comment() | {"field": "story_insights"}]), "100"), [])
        self.assertEqual(parse(envelope(changes=[comment()]), "other"), [])

    def test_malformed_identifiers_are_never_synthesized(self):
        for bad in [None, [], {}, True, "", URL, "a" * 257]:
            self.assertEqual(parse(envelope(dm(mid=bad)), "100"), [])
            self.assertEqual(parse(envelope(dm() | {"sender": bad}), "100"), [])
            self.assertEqual(parse({"object": "instagram", "entry": bad}, "100"), [])
        bad = dm(reply_to={"story": {"id": URL}})
        self.assertEqual(parse(envelope(bad), "100")[0].references, (Reference("story", ""),))
