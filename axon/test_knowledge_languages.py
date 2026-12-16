"""3.2.1, 3.2.3–6. Editorial opt-in to exact multilingual FAQ questions."""
import os
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings

from . import knowledge, test_prompt_flow as flow
from .core import openai_provider
from .models import Audit, Case
from .test_api import Lab, command, post
from .test_knowledge import ENTRY, URL, Editor


KY = ENTRY | {"key": "entry_ky", "questions": [], "reviewed_questions": ["Кире бериш кайда?"],
              "answer": "Кире бериш бак тарапта."}
EN = ENTRY | {"key": "entry_en", "questions": [], "reviewed_questions": ["Which entrance should we use?"],
              "answer": "Please use the garden entrance."}
MIXED = ENTRY | {"key": "entry_mix", "questions": [], "reviewed_questions": ["Вход кайда?"]}


class ReviewedQuestions(SimpleTestCase):
    def test_exact_approved_variants_and_expiry(self):
        entries = [ENTRY, KY, EN, MIXED]
        knowledge.validate(entries)
        for query, expected in (("ГДЕ вход!", ENTRY), ("КИРЕ  бериш кайда？", KY),
                                ("Which entrance should we use?", EN), ("Вход кайда?", MIXED),
                                ("Кире бериш кайда", None), ("Кире бериш кайда??", None),
                                ("Кире бериш кайда? А цена?", None), ("Вход кайда? Manager", None),
                                ("А вход кайда?", None), ("Вход кайда\u200b?", None)):
            with self.subTest(query=query):
                self.assertEqual(knowledge.match(entries, query, ENTRY["valid_from"]), expected)
                self.assertIsNone(knowledge.match(entries, query, "2026-12-15"))

    def test_no_implicit_opt_in_or_colliding_questions(self):
        with self.assertRaises(ValueError):
            knowledge.validate([ENTRY | {"questions": KY["reviewed_questions"]}])
        for value in (None, [], "Вход кайда?", ["Где вход?"], ["Вход кайда?", "ВХОД  кайда?"],
                      [f"Вход кайда {chr(97 + n)}?" for n in range(21)]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                knowledge.validate([ENTRY, MIXED | {"reviewed_questions": value}])
        chat = SimpleNamespace(version=SimpleNamespace(config={"profile": {
            "fields": [{"values": ["ВХОД КАЙДА"]}]}}))
        self.assertIsNone(knowledge.lookup(chat, "Вход кайда?"))

    def test_publication_and_read_recheck_boundaries(self):
        for question in ("Вход кайда", "Вход кайда? Ещё вопрос?", "Вход 2 кайда?", "Где менеджер?",
                         "An agent please?", "Мой телефон?", "Мой адрес?", "Your email?",
                         "Is payment required?", "А цена?", "А баасы?", "Any availability?"):
            row = KY | {"reviewed_questions": [question]}
            with self.subTest(question=question):
                with self.assertRaises(ValueError):
                    knowledge.validate([row])
                self.assertIsNone(knowledge.match([row], question, ENTRY["valid_from"]))
        for answer in ("Оплата картой", "Price on request", "Call 12345678", "Телефон клиента",
                       "Токен доступа", "example.invalid", "Private address", "Подтверждено"):
            row = KY | {"answer": answer}
            with self.subTest(answer=answer):
                with self.assertRaises(ValueError):
                    knowledge.validate([row])
                self.assertIsNone(knowledge.match([row], KY["reviewed_questions"][0], ENTRY["valid_from"]))

    def test_question_boundary_survives_mixed_turn(self):
        with patch("axon.knowledge.lookup") as lookup:
            knowledge.mixed_answer(None, "Худи. Вход кайда?", {"item": [0, 4]})
            lookup.assert_called_once_with(None, "Вход кайда?")
        for text, end in (("Худи？ Вход кайда?", 4), ("Худи. Вход кайда??", 4),
                          ("Худи. Вход кайда? Ещё вопрос?", 4), ("Manager. Вход кайда?", 7)):
            with self.subTest(text=text), patch("axon.knowledge.lookup") as lookup:
                self.assertIsNone(knowledge.mixed_answer(None, text, {"item": [0, end]}))
                lookup.assert_not_called()


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ReviewedWeb(Editor, Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk),
            "AXON_OPENAI_MODEL": "synthetic", "AXON_OPENAI_API_KEY": "synthetic-only"}))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))

    def test_admin_preview_publish_restore_and_clarification(self):
        question = KY["reviewed_questions"][0]
        worker, _ = self.employee("agent")
        self.assertEqual(post(worker, URL, {"action": "publish", "revision": 0,
                                            "entries": [KY]}).status_code, 403)
        preview = post(self.admin, URL, {"action": "preview", "entries": [KY],
                                         "questions": [question, "Кире бериш?"]}).json()
        self.assertEqual(preview["results"], [{"key": KY["key"], "answer": KY["answer"]}, None])
        self.assertEqual(self.publish_faq([KY])["digest"], preview["digest"])
        self.publish_faq([], revision=1)
        restored = post(self.admin, URL, {"action": "rollback", "revision": 2, "number": 1})
        self.assertEqual(restored.json()["revision"], 3)
        self.transport.return_value = flow.proposal(intent="clarify")
        result = self.ask(question)
        self.assertEqual(result["reply"], KY["answer"])
        self.assertEqual(result["knowledge"], {"key": KY["key"], "number": 3})
        self.assertNotIn(KY["source"], str(result))

    def test_model_handoff_always_precedes_an_approved_answer(self):
        self.publish_faq([MIXED])
        self.transport.return_value = flow.proposal(intent="handoff")
        result = self.ask("Вход кайда?")
        self.assertEqual(result["mode"], "waiting")
        self.assertNotIn("knowledge", result)

    def test_unapplied_facts_are_visible_to_the_assigned_employee(self):
        owner, _ = self.employee("assigned")
        other, _ = self.employee("unassigned")
        self.transport.return_value = flow.proposal(intent="handoff")
        text = "Выезд 2027-03-24. Менеджер менен сүйлөшсөм болобу?"
        self.assertEqual(self.ask(text)["mode"], "waiting")
        self.assertEqual(owner.get(self.path).status_code, 404)
        self.send(command("take"), client=owner)
        record = owner.get(self.path).json()
        self.assertNotIn("check_out", record["fields"])
        self.assertEqual([m["body"] for m in record["messages"] if m["author"] == "client"], [text])
        self.assertEqual(other.get(self.path).status_code, 404)

    def test_model_update_and_reviewed_question_keep_evidence(self):
        self.publish_faq([EN])
        self.transport.return_value = flow.proposal(("adults", "2", "2 adults"))
        result = self.ask("2 adults. Which entrance should we use?")
        self.assertEqual(Case.objects.get().fields, {"adults": 2})
        self.assertTrue(result["reply"].startswith(EN["answer"] + "\n"))
        self.assertTrue(Audit.objects.get(topic="case.command").payload["mixed_knowledge"])
