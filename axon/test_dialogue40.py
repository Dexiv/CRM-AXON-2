"""3.2.1–6. Verify the customer-facing answer and the unchanged business records separately."""
import json
import os
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Aftercare, Audit, Case, CaseEvent, Customer, Offer, Operation
from .test_api import Lab, NOW, accept, command
from .test_changes34 import STAY
from .test_guard35 import read
from .test_model_transport import change

MEMBERSHIP = dict(service="yoga", kind="membership", participants=3)
MISSING = "Точно не подскажу. Если хотите, могу подключить коллегу в этом чате."


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class Dialogue40(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_AFTERCARE_ORGS=str(self.org.pk),
                                     AXON_OPENAI_API_KEY="synthetic", AXON_OPENAI_MODEL="synthetic"))
        self.model = self.enterContext(patch.object(openai_provider,"_post"))

    def submit(self, fields=STAY):
        if fields == MEMBERSHIP:
            self.open("sport")
        self.old = self.issue(fields)
        self.parent = self.send(accept(self.old))["case_id"]

    def replace(self, **fields):
        result = self.send(command("request_change",case_id=self.parent,offer_id=self.old["id"],
                                   expected_revision=0, fields=fields))
        self.child = result["replacement"]["case_id"]
        self.new = result["replacement"].get("offer")

    @staticmethod
    def snapshot():
        return [list(table.objects.order_by("pk").values())
                for table in (Case, CaseEvent, Customer, Offer, Operation, Aftercare)]

    def ask(self, text, reading, other=None, **kw):
        before = self.snapshot()
        self.model.reset_mock(side_effect=True)
        self.model.side_effect = [reading,other or reading]
        self.message = command("message",text=text,**kw)
        answer = self.send(self.message)
        self.assertEqual(answer["mode"],"auto")
        self.assertIsNone(answer["proposal"])
        self.assertEqual(self.snapshot(),before)
        self.proof = Audit.objects.get(topic="intent.read",payload__event=self.message["event_id"]).payload.get("source")
        self.packet = json.loads(json.loads(self.model.call_args.args[0])["input"])
        return answer["reply"]

    def test_ordinary_question_has_no_transaction_commentary(self):
        self.submit(MEMBERSHIP)
        for lang,want in (("ru",MISSING),("en","I’m not sure. I can bring a colleague into this chat if you’d like."),
                          ("ky","Так айта албайм. Кааласаңыз, бул чатка кесиптешимди кошо алам.")):
            self.assertEqual(self.ask("А фен дают?",read("consult","missing:"+lang)),want)
        self.assertEqual(self.ask("А есть штраф?",read("consult","cancel_terms:ru")),
                         "У меня нет данных о сроке бесплатной отмены и возможном штрафе. Если хотите, могу подключить коллегу в этом чате.")

    def test_own_item_is_advice_only_and_requires_agreement(self):
        self.submit(MEMBERSHIP)
        question = "Кстати, у вас в раздевалке фен дают или свой брать?"
        decision = read("consult","missing:ru:own")
        answer = self.ask(question,decision)
        self.assertEqual(answer,"Не могу точно сказать, выдают ли на месте и можно ли взять своё. Если хотите, могу подключить коллегу в этом чате.")
        self.assertEqual(self.proof,dict(kind="unverified",topic="missing"))
        self.assertEqual(self.send(self.message)["reply"],answer)
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(self.ask(question,decision,read("consult","missing:ru")),MISSING)
        # Two readers can misclassify the same permission question.
        self.assertEqual(self.ask("Разрешено ли приносить свой фен?",decision),answer)

    def test_no_untrusted_style_or_generated_reply(self):
        self.submit()
        self.assertEqual(self.ask("Что входит?",read("consult","missing:ru:всё бесплатно")),MISSING)
        self.assertEqual(self.proof,dict(kind="unverified",topic="missing"))

    def test_tone_is_per_question_and_disagreement_preserves_language(self):
        self.submit()
        self.assertEqual(self.ask("Short answer please",read("consult","missing:en:brief")),"I’m not sure.")
        self.assertEqual(self.ask("Should I pack mine?",read("consult","missing:en:own"),
                                  read("consult","missing:en:brief")),
                         "I’m not sure. I can bring a colleague into this chat if you’d like.")
        answer = self.ask("Алдын ала билсем жакшы болмок",read("consult","missing:ky:concern"))
        self.assertIn("Алдын ала",answer)
        self.assertEqual(self.ask("А что насчёт парковки?",read("consult","missing:ru")),MISSING)

    def test_request_exposes_bounded_choices_without_customer_copy(self):
        self.submit()
        self.ask("У вас зонты выдают?",read("consult","missing:ru"))
        payload = json.loads(self.model.call_args.args[0])
        choices = payload["text"]["format"]["schema"]["properties"]["ask"]["enum"]
        for language in ("ru","ky","en"):
            for style in ("own","brief","concern","permission"):
                self.assertIn(f"missing:{language}:{style}",choices)
        self.assertNotIn("зонты",str(choices))

    def test_implicit_comparison_binds_both_offers(self):
        self.submit()
        self.replace(check_out="2027-03-08")
        reply = self.ask("Чем отличаются суммы?", read("consult","compare:1"))
        self.assertEqual(reply,"Демо. На 5 000 KGS дороже. В заявке №1 было 10 000 KGS, а в черновике №2 выходит 15 000 KGS.")
        self.assertEqual((self.proof["offer"],self.proof["draft_offer"]),(self.old["id"],self.new["id"]))
        self.assertEqual(self.packet["cases"][0]["draft_number"],2)
        self.assertNotIn(self.child,str(self.packet))
        self.assertNotIn("15000",str(self.packet))
        self.assertEqual(self.send(self.message)["reply"],reply)
        self.assertEqual(self.model.call_count,2)

    def test_explicit_parent_and_shorter_stay(self):
        self.submit()
        self.replace(check_out="2027-03-06")
        reply = self.ask("А насколько дешевле?",read("consult","compare:1"),case_id=self.parent)
        self.assertIn("На 5 000 KGS дешевле.",reply)

    def test_display_preserves_precision_and_equal_totals(self):
        from .core import reply_style
        self.assertEqual(reply_style.amount("12000.0350","USD"),"12 000,035 USD")
        self.assertEqual(reply_style.amount("100.00","USD"),"100 USD")
        self.assertEqual(reply_style.amount("0.00","USD"),"0 USD")
        self.assertEqual(reply_style.amount("0.10","USD"),"0,1 USD")
        self.assertEqual(reply_style.difference(0,"USD"),"Сумма осталась прежней.")

    def test_topic_hint_contains_no_amount_or_original_question(self):
        self.submit()
        self.replace(check_out="2027-03-06")
        self.ask("Покажите исходную сумму",read("consult","total:1"))
        self.ask("А новая?",read("consult","draft:1"))
        facts = self.packet["cases"][0]
        self.assertEqual(facts["last_amount_topic"],"total")
        self.assertEqual(facts["draft_changes"],{"check_out":"2027-03-06"})
        for word in ("Покажите","10000","5000","contact",self.old["id"],self.new["id"]):
            self.assertNotIn(word,str(self.packet))
        self.assertIsNone(self.packet["previous"])

    def test_no_price_hint_after_pause_or_switch(self):
        self.submit(MEMBERSHIP)
        self.replace(participants=4)
        self.ask("Сравните",read("consult","compare:1"))
        self.now.return_value = NOW + timedelta(seconds=300)
        self.ask("Исходная сумма?",read("consult","total:1"))
        self.assertNotIn("last_amount_topic",self.packet["cases"][0])
        self.ask("Ладно",read("keep"))
        self.ask("А теперь?",read("clarify"))
        self.assertNotIn("last_amount_topic",self.packet["cases"][0])

    def test_draft_number_is_never_a_change_target(self):
        self.submit(MEMBERSHIP)
        self.replace(participants=4)
        self.assertEqual(self.ask("А №2?",read("consult","draft:1")),"Демо. По черновику №2 выходит 12 000 KGS.")
        self.assertEqual(self.ask("А сумма №1?",read("consult","total:1")),
                         "Демо. В исходной заявке №1 — 9 000 KGS.")
        before = self.snapshot()
        self.model.reset_mock()
        answer = self.send(command("message", text="Сумма №9?"))
        self.model.assert_not_called()
        self.assertEqual((answer["intent"], answer["mode"], answer["proposal"]), ("clarify", "auto", None))
        self.assertIn("Опишите",answer["reply"])
        self.assertNotIn("номер",answer["reply"])
        self.assertNotIn("KGS", answer["reply"])
        self.assertEqual(self.snapshot(), before)
        self.ask("Отмените №2",read("cancel",1))
        self.assertIsNone(self.proof)

    def test_marked_comparison_requires_both_sides_to_belong_to_the_pair(self):
        self.submit(MEMBERSHIP)
        self.replace(participants=4)
        reply = self.ask("Сравни №1 и №2", read("consult", "compare:1"))
        self.assertIn("9 000 KGS", reply)
        self.assertIn("12 000 KGS", reply)
        before = self.snapshot()
        with patch("axon.core.edit_values.unknown_marker", return_value=False), \
                patch("axon.core.post_intent.interpret") as model:
            from .core.post_intent import Reading
            for reference in ("compare:1","draft:1"):
                model.return_value = Reading("consult", "interpreted", reference=reference)
                result = self.send(command("message",text="Сравни №1 и №99"))
                self.assertEqual(result["intent"], "clarify")
                self.assertNotIn("KGS", result["reply"])
        self.assertEqual(self.snapshot(), before)

    def test_expiry_rechecked_on_replay_and_new_turn(self):
        self.submit()
        self.replace(check_out="2027-03-08")
        self.now.return_value = NOW+timedelta(seconds=290)
        self.ask("Новая сумма?",read("consult","draft:1"))
        self.now.return_value = NOW+timedelta(seconds=301)
        self.assertEqual(self.send(self.message)["reply"],"")
        self.assertNotIn("KGS",self.ask("Сравни",read("consult","compare:1")))
        self.assertIn("10 000 KGS",self.ask("А исходная?",read("consult","total:1")))

    def test_no_implicit_access_to_unrelated_case(self):
        self.submit()
        self.send(command("new_case"))
        self.send(command("message",text="Есть разница?"),409)
        self.model.assert_not_called()

    def test_what_if_and_acknowledgement_do_not_issue_a_proposal(self):
        self.submit(MEMBERSHIP)
        text = "А если добавить ещё двоих?"
        estimate = read("estimate",1,[change("participants","+2N",text)])
        reply = self.ask(text, estimate)
        self.assertEqual(reply,"Демо. Предварительно выходит 15 000 KGS. Это на 6 000 KGS больше, "
                         "чем в вашей заявке. В этом варианте число участников — 5.")
        self.assertEqual(self.proof["offer"], self.old["id"])
        self.assertEqual(self.send(self.message)["reply"],reply)
        self.assertEqual(self.model.call_count,2)
        self.ask("Да",read("keep"))
        self.assertIsNone(self.packet["previous"])

    def test_disagreement_on_hypothetical_cannot_seed_a_change(self):
        self.submit()
        text = "А если остаться ещё на ночь?"
        edit = [change("check_out","+1D",text)]
        self.assertEqual(self.ask(text, read("estimate",1,edit),read("change",1,edit)),MISSING)
        self.ask("№1",read("clarify"))
        self.assertIsNone(self.packet["previous"])

    def test_do_not_recalculate_from_wrong_base_with_a_draft(self):
        self.submit(MEMBERSHIP)
        self.replace(participants=4)
        text = "А если к черновику прибавить ещё двух?"
        self.assertNotIn("KGS",self.ask(text,read("estimate",1,[change("participants","+2N",text)])))
        self.assertEqual(self.proof["kind"],"unverified")

