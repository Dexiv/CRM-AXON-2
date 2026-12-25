"""3.2.1–5. Cost objections never confer discounts, consent or a target."""
from datetime import timedelta
import json
import os
from unittest.mock import patch

from django.test import TestCase, override_settings
from .core import openai_provider, price_dialogue
from .models import Case, Offer, Operation, Aftercare, CaseEvent, Audit
from .test_api import Lab, accept, command, HOTEL
from .test_changes34 import STAY, LESSON
from .test_guard35 import read
from .test_model_transport import change, answer, response


def say(topic, lang="ru"):
    return response(dict(answer("consult",[],topic+":1"),voice=lang))


@override_settings(AXON_SIMULATOR=False,AXON_FIXTURES=True)
class Price48(Lab,TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ,AXON_MODEL_ORGS=str(self.org.pk),
            AXON_AFTERCARE_ORGS=str(self.org.pk),AXON_OPENAI_API_KEY="fake",AXON_OPENAI_MODEL="mock"))
        self.api=self.enterContext(patch.object(openai_provider,"_post"))
        self.offer=self.issue(STAY)

    def before(self):
        return (list(Case.objects.order_by("pk").values("pk","stage","fields","revision")),
                *[list(t.objects.order_by("pk").values()) for t in (Offer,Operation,Aftercare,CaseEvent)])

    def ask(self,text,*votes):
        self.api.reset_mock(side_effect=True)
        self.api.side_effect=votes if len(votes)>1 else None
        if votes:
            self.api.return_value=votes[0]
        old=self.before()
        self.event=command("message",text=text)
        result=self.send(self.event)
        calls=self.api.call_count
        repeat=self.send(self.event)
        self.assertTrue(repeat["duplicate"])
        self.assertEqual(calls,self.api.call_count)
        self.assertEqual(old,self.before())
        self.assertEqual(result["mode"],"auto")
        if "intent" in result:
            self.assertEqual(result["reply"],repeat["reply"])
        else:
            self.assertNotIn("reply",repeat)
        return result

    def submit(self):
        self.parent=self.send(accept(self.offer))["case_id"]

    def estimate(self):
        text="А если остаться на ночь дольше?"
        vote=read("estimate",1,[change("check_out","+1D","на ночь дольше")])
        out=self.ask(text,vote)
        self.assertIn("15 000",out["reply"])
        return out

    def packet(self):
        return json.loads(json.loads(self.api.call_args.args[0])["input"])

    def test_draft_no_refresh_no_acceptance(self):
        for lang,topic in (("ru","budget"),("en","discount"),("ky","consider")):
            out=self.ask("Дороговато",read("price_"+topic+"_"+lang))
            self.assertEqual(out["reply"],price_dialogue.REPLIES[topic][lang])
            self.assertEqual(self.api.call_count,2)
            self.assertTrue(self.packet()["draft_quote"])
            self.assertNotIn(self.offer["id"],str(self.packet()))
        self.assertEqual(self.guest.get(self.path).json()["offer"]["id"],self.offer["id"])
        self.assertFalse(Operation.objects.exists())
        self.submit()

    def test_inclusions_without_a_source_do_not_claim_coverage_or_request_staff(self):
        for text, language in (
                ("И ещё, у вас завтрак входит или отдельно платим?", "ru"),
                ("Do we pay extra for the equipment?", "en"),
                ("Килемче баага киреби?", "ky")):
            with self.subTest(language=language):
                if language != "ru":
                    self.open("sport")
                    self.issue(LESSON)
                out = self.ask(text, read("price_inclusion_" + language))
                self.assertEqual(out["reply"], price_dialogue.REPLIES["inclusion"][language])
                self.assertEqual(self.api.call_count, 2)

    def test_inclusion_uses_published_answer_first(self):
        from .test_knowledge import Editor, ENTRY
        entry = ENTRY | dict(key="included", questions=[], reviewed_questions=["Прокат входит?"],
                             answer="Прокат включён.", source="Утверждённый перечень услуг")
        Editor.publish_faq(self, [entry])
        inclusion, unsure = read("price_inclusion_ru"), read("clarify")
        for votes in ((inclusion, inclusion), (unsure, inclusion), (inclusion, unsure)):
            out = self.ask("Прокат входит?", *votes)
            self.assertEqual(out["reply"], entry["answer"])
        self.assertEqual(self.ask("Доставка входит?", inclusion)["reply"],
                         price_dialogue.REPLIES["inclusion"]["ru"])

    def test_inclusion_does_not_override_privacy_or_handoff(self):
        from .core.price_dialogue import read as check
        vote = dict(intent="price_inclusion_en", ask="", changes=[])
        packet = dict(draft_quote=True)
        for intent in ("handoff", "scope_review"):
            self.assertEqual(check(packet, vote, lambda _: dict(vote, intent=intent)).intent, "handoff")
        private = check(packet, vote, lambda _: dict(vote, intent="privacy_en"))
        self.assertEqual(private.privacy_language, "en")
        self.assertFalse(private.price_reply)

    def test_sport_negotiation_preserves_quote(self):
        self.open("sport")
        old=self.issue(LESSON)
        out=self.ask("Any chance of 20% off?",read("price_discount_en"))
        self.assertNotIn("20",out["reply"])
        self.assertEqual(self.guest.get(self.path).json()["offer"]["id"],old["id"])

    def test_expiry_not_extended(self):
        self.now.return_value+=timedelta(seconds=299)
        self.ask("Пока думаю",read("price_consider_ru"))
        self.now.return_value+=timedelta(seconds=1)
        self.send(accept(self.offer),409)

    def test_disagreement_cannot_authorize_edit(self):
        out=self.ask("Дорого, давайте подумаем",read("price_budget_ru"),
                     read("update","",[change("rooms","2","Дорого")]))
        self.assertEqual(out["reply"],price_dialogue.REPLIES["unclear"]["ru"])

    def test_recall_after_total_uses_only_a_hint(self):
        self.submit()
        self.estimate()
        self.ask("Сколько в заявке?",say("total"))
        out=self.ask("А в другом варианте?",say("preview"))
        self.assertEqual(self.packet()["recent_preview"],1)
        for forbidden in ("2027-03-08","15000",self.parent,self.offer["id"]):
            self.assertNotIn(forbidden,str(self.packet()))
        self.assertIn("15 000",out["reply"])
        self.assertIsNone(out["proposal"])
        self.assertTrue(Audit.objects.get(topic="intent.read",payload__event=self.event["event_id"]).payload["source"]["recalled"])

    def test_disagreement_edit_first_also_keeps_quote(self):
        for text in ("Дорого, может, 2 номера?", "Может, 2 номера"):
            out=self.ask(text,read("update","",[change("rooms","2",text)]),read("price_budget_ru"))
            self.assertEqual(out["reply"],price_dialogue.REPLIES["unclear"]["ru"])
            self.assertEqual(self.guest.get(self.path).json()["offer"]["id"],self.offer["id"])

    def test_quote_expires_during_read(self):
        self.now.return_value+=timedelta(seconds=299)
        def delayed(*args,**kwargs):
            self.now.return_value+=timedelta(milliseconds=500)
            return read("price_discount_ru")
        self.api.side_effect=delayed
        out=self.send(command("message",text="Скидки есть?"))
        self.assertEqual(out["reply"],price_dialogue.REPLIES["expired"]["ru"])
        self.send(accept(self.offer),409)

    def test_decline_and_total_clear_estimate_even_if_one_reader_misses_refusal(self):
        self.submit()
        for second in ("keep_total","total"):
            self.estimate()
            out=self.ask("Не продлеваем. Сколько в заявке?",say("keep_total"),say(second))
            self.assertIn("10 000",out["reply"])
            self.assertNotIn("15 000",out["reply"])
            self.assertNotIn("15 000",self.ask("А в том варианте?",say("preview"))["reply"])
            self.assertNotIn("recent_preview",self.packet())

    def test_sport_control_without_withdrawal(self):
        self.open("sport")
        self.send(accept(self.issue(LESSON)))
        text="Поменяйте число участников на три"
        out=self.ask(text,read("change",1,[change("participants","3",text)]))
        self.now.return_value+=timedelta(seconds=15)
        proposal=out["proposal"]
        result=self.send(command("confirm_intent",case_id=proposal["case_id"],proposal_id=proposal["id"]))
        self.assertEqual(result["aftercare"]["state"],"draft")

    def test_keep_total_rechecks_scope_under_lock(self):
        from . import followup
        self.submit()
        self.estimate()
        complete=followup.complete

        def changed_scope(*args,**kwargs):
            # Simulate losing eligibility between interpretation and the locked check.
            with patch.object(followup.edit_values,"eligible",return_value=[]):
                return complete(*args,**kwargs)

        with patch.object(followup,"complete",side_effect=changed_scope):
            result=self.ask("Оставим исходный вариант. Сколько в заявке?",say("keep_total"))
        self.assertEqual(result["intent"],"clarify")
        self.assertNotIn("KGS",result["reply"])
        self.assertIsNone(result["proposal"])

    def test_no_renewal_on_recall_or_replay(self):
        self.submit()
        self.estimate()
        self.now.return_value+=timedelta(seconds=285)
        self.ask("Напомните другой вариант",say("preview"))
        self.now.return_value+=timedelta(seconds=15)
        self.assertEqual(self.send(self.event)["reply"],"")
        self.assertNotIn("15 000",self.ask("Ещё раз",say("preview"))["reply"])
        self.assertNotIn("recent_preview",self.packet())

    def test_keep_blocks_recall_without_cancel(self):
        self.submit()
        self.estimate()
        out=self.ask("Дорого, тогда не надо",read("keep"))
        self.assertEqual(out["intent"],"keep")
        self.assertIn("без изменений",out["reply"])
        self.assertNotIn("15 000", self.ask("Какой вариант?",say("preview"))["reply"])
        self.assertNotIn("recent_preview",self.packet())
        self.assertIsNone(self.packet()["previous"])

    def test_republished_rate_invalidates_prior_preview(self):
        self.submit()
        self.estimate()
        cfg=self.admin.get(HOTEL).json()["config"]
        cfg["catalog"]["rate-a"]["nightly"]="5100.00"
        self.configure(cfg)
        out=self.ask("А по второму варианту?",say("preview"))
        self.assertNotIn("KGS",out["reply"])
        self.assertIsNone(out["proposal"])

    def test_scope_is_not_a_hint_for_another_request(self):
        self.submit()
        self.estimate()
        bad=self.ask("Скидка по заявке №987?",say("discount"))
        self.assertEqual(bad["intent"],"clarify")
        self.api.assert_not_called()
        self.ask("А по другой?",say("preview"))
        self.assertNotIn("recent_preview",self.packet())

    def test_estimate_reference_cannot_start_an_edit(self):
        self.submit()
        self.estimate()
        vote=read("change","preview:1",[change("check_out","+1D","на ночь")])
        result=self.ask("Тогда на ночь",vote)
        self.assertIsNone(result["proposal"])
        self.assertEqual(result["intent"],"clarify")

    def test_control_confirmation_without_intervening_message(self):
        self.submit()
        phrase="Продлите на ночь"
        proposal=self.ask(phrase,read("change",1,[change("check_out","+1D",phrase)]))["proposal"]
        result=self.send(command("confirm_intent",case_id=self.parent,proposal_id=proposal["id"]))
        self.assertEqual(result["aftercare"]["state"],"draft")
        self.assertEqual(Operation.objects.count(),1)

    def test_discount_never_changes_a_quantity(self):
        self.submit()
        for lang,phrase in (("ky","Жеңилдик барбы?"),("en","Ten percent off?"),("ru","Уступите?")):
            result=self.ask(phrase,say("discount",lang))
            self.assertEqual(result["reply"],price_dialogue.REPLIES["discount"][lang])
            self.assertIsNone(result["proposal"])

    def test_keep_conflict_cannot_be_resumed_as_a_command(self):
        self.submit()
        self.assertEqual(self.ask("Не надо",read("cancel",1),read("keep"))["intent"],"clarify")
        self.ask("Первая",read("clarify"))
        self.assertIsNone(self.packet()["previous"])

    def test_withdraw_before_click(self):
        self.submit()
        phrase="Продлите на ночь"
        proposal=self.ask(phrase,read("change",1,[change("check_out","+1D",phrase)]))["proposal"]
        self.ask("Не надо. Оставим как было.",read("keep"))
        self.send(command("confirm_intent",case_id=self.parent,proposal_id=proposal["id"]),409)
        self.assertEqual(Operation.objects.count(),1)
        self.assertFalse(Aftercare.objects.exists())

