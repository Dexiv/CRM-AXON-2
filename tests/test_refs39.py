"""These checks use neither example business, nor a provider, nor PostgreSQL."""
import json
import unittest

from axon.core import consultation, post_intent


class PortableReferenceTests(unittest.TestCase):
    def setUp(self):
        self.settings = {"guides":{
            "material":{"scope":"Material comparison", "answers":{"ru":"Лён", "en":"Linen"}},
            "private_note":{"scope":"Internal note","answers":{"ru":"Недоступно"}}}}
        self.fields = [{"id":"material","type":"text","title":"Материал"}]
        self.packet = dict(fields=self.fields, cases=[{"number":4,"facts":{"material":"silk"}}],
                           selected=None, previous=None, text="How do the fabrics compare?",
                           guides=consultation.topics(self.settings, {"material"}))

    def test_wire_has_scope_without_private_topics_or_answer_text(self):
        body = post_intent.request(self.packet,"synthetic",False).decode()
        self.assertNotIn("private_note",body)
        self.assertNotIn("Linen",body)
        self.assertNotIn("Internal note",body)
        schema = json.loads(body)["text"]["format"]["schema"]["properties"]
        self.assertIn("guide:material:en",schema["ask"]["enum"])
        self.assertNotIn("aside",schema["intent"]["enum"])

    def test_arbitrary_topic_is_resolved_by_pinned_profile(self):
        reading = post_intent.parse(dict(intent="consult",ask="guide:material:en",changes=[]),self.packet)
        self.assertFalse(reading.resume)
        self.assertEqual(reading.patch,{})
        self.assertIsNone(reading.target)
        self.assertEqual(consultation.resolve(self.settings,"material@en"),("material","en","Linen"))

    def test_reference_not_interchangeable_with_action(self):
        for intent,ref in (("cancel","total:4"), ("consult","4"), ("consult","guide:private_note:ru"),
                           ("consult","guide:material:ky"), ("consult","terms:7"), ("keep","terms:4")):
            with self.subTest(intent=intent,ref=ref), self.assertRaises(ValueError):
                post_intent.parse(dict(intent=intent,ask=ref,changes=[]),self.packet)

    def test_reference_from_previous_turn_cannot_become_new_target(self):
        packet = dict(self.packet,text="How much was #9?",previous="Change #4 please")
        self.assertNotIn("total:4",post_intent.references(packet))
        self.assertNotIn("total:9",post_intent.references(packet))

