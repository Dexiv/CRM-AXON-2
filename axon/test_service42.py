"""3.2.1–3.2.5. Consultation, one-turn staff offer and withdrawal boundaries."""
from datetime import timedelta
import json
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Aftercare, Audit, CaseEvent, Offer, Operation, Submission
from .test_api import Lab, NOW, accept, command
from .test_changes34 import LESSON
from .test_guard35 import read
from .test_model_transport import answer, change, response


class ServiceLab(Lab):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ,AXON_MODEL_ORGS=str(self.org.pk),
                    AXON_AFTERCARE_ORGS=str(self.org.pk),AXON_OPENAI_API_KEY="synthetic",AXON_OPENAI_MODEL="lab"))
        self.model=self.enterContext(patch.object(openai_provider,"_post"))
        self.open("sport")
        self.first=self.send(accept(self.issue(LESSON)))["case_id"]
        self.second=self.send(command("new_case"))["case_id"]
        offer=self.send(command("quote",case_id=self.second,
                    fields=dict(kind="membership",service="yoga",participants=3)))["offer"]
        self.send(accept(offer)|{"case_id":self.second})

    def ask(self,text,*votes,**kw):
        self.model.reset_mock(side_effect=True)
        self.model.side_effect=list(votes)*2 if len(votes)==1 else list(votes)
        self.event=command("message",text=text,**kw)
        before=self.records()
        answer=self.send(self.event)
        self.assertEqual(self.records(),before)
        self.packet=json.loads(json.loads(self.model.call_args.args[0])["input"])
        self.audit=Audit.objects.get(topic="intent.read",payload__event=self.event["event_id"]).payload
        return answer

    @staticmethod
    def records():
        return [list(m.objects.order_by("pk").values()) for m in (Aftercare,Operation,Submission,Offer)]

    def offer(self,**kw):
        result=self.ask("Есть фен?",read("consult","missing:ru"),**kw)
        self.assertIn("могу подключить",result["reply"])
        self.assertTrue(self.audit["help_offered"])
        self.assertEqual(result["mode"],"auto")


@override_settings(AXON_SIMULATOR=False,AXON_FIXTURES=True)
class Service42(ServiceLab,TestCase):
    def test_truncated_output_needs_consent_before_transfer(self):
        interrupted=self.ask("Уточните стоимость",openai_provider.OutputLimit("provider_rejected"))
        self.assertEqual((interrupted["mode"],self.audit["reason"]),("auto","output_limit"))
        self.assertIn("отправить",interrupted["reply"])
        self.assertTrue(self.audit["help_offered"])
        self.assertFalse(CaseEvent.objects.filter(kind="handoff").exists())
        self.assertTrue(self.send(self.event)["duplicate"])
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.ask("Да, подключите",read("accept_help"))["mode"],"waiting")
        self.assertTrue(self.audit["help_accepted"])

    def test_truncated_verification_discards_unverified_staff_request(self):
        result=self.ask("Поможете?",read("staff"),openai_provider.OutputLimit("provider_rejected"))
        self.assertEqual((result["mode"],self.audit["reason"]),("auto","output_limit"))
        self.assertFalse(CaseEvent.objects.filter(kind="handoff").exists())
        self.assertEqual(self.ask("Не нужно",read("keep"))["mode"],"auto")
        self.assertFalse(self.packet.get("previous"))

    def test_truncated_third_read_does_not_preserve_pending_edit(self):
        self.ask("Добавьте человека",read("clarify"))
        result=self.ask("А условия первого?",read("aside","terms:1"),read("aside","missing:ru"),
                        openai_provider.OutputLimit("provider_rejected"))
        self.assertEqual((result["mode"],self.audit["reason"]),("auto","output_limit"))
        self.assertEqual(self.model.call_count,3)
        self.ask("Нет",read("keep"))
        self.assertFalse(self.packet["previous"])
        self.assertTrue(self.packet["help_offered"])

    def test_accept_once_and_replay_without_duplicate_staff_event(self):
        self.offer()
        answer=self.ask("Да, пожалуйста.",read("accept_help"))
        self.assertTrue(self.packet["help_offered"])
        self.assertTrue(self.audit["help_accepted"])
        self.assertEqual(answer["mode"],"waiting")
        self.assertIsNone(answer["proposal"])
        # One conversation-wide transfer, mirrored once on each active case.
        events=CaseEvent.objects.filter(kind="handoff")
        self.assertCountEqual([str(e.case_id) for e in events],[self.first,self.second])
        event_ids=set(events.values_list("pk",flat=True))
        duplicate=self.send(self.event)
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(set(events.values_list("pk",flat=True)),event_ids)
        self.assertIn("Есть фен?",str(self.admin.get(self.path).json()))

    def test_thanks_and_intervening_turn_expire_offer(self):
        self.offer()
        answer=self.ask("Спасибо, не надо.",read("keep"))
        self.assertEqual(answer["mode"],"auto")
        reply=self.ask("Да",read("accept_help"))
        self.assertNotIn("help_offered",self.packet)
        self.assertEqual(reply["mode"],"auto")
        self.assertFalse(self.audit["help_accepted"])

    def test_other_selection_and_expired_offers(self):
        self.offer(case_id=self.first)
        self.assertEqual(self.ask("Да",read("accept_help"),case_id=self.second)["mode"],"auto")
        self.assertNotIn("help_offered",self.packet)
        self.offer()
        self.now.return_value=NOW+timedelta(minutes=5)
        self.assertEqual(self.ask("Да",read("accept_help"))["mode"],"auto")
        self.assertNotIn("help_offered",self.packet)

    def test_expiry_while_reading(self):
        self.check_expiry("accept_help")

    def test_old_staff_label_cannot_bypass_expiry(self):
        self.check_expiry("staff")

    def check_expiry(self,label):
        self.offer()
        def delayed(*args):
            self.now.return_value=NOW+timedelta(minutes=5,seconds=1)
            return read(label)
        self.now.return_value=NOW+timedelta(minutes=4,seconds=59)
        self.model.side_effect=delayed
        answer=self.send(command("message",text="Давайте"))
        self.assertEqual(answer["mode"],"auto")
        self.assertFalse(CaseEvent.objects.filter(kind="handoff").exists())

    def test_help_is_never_shared_between_chats(self):
        self.offer()
        first_url, first_client = self.path, self.guest
        self.open("sport")
        self.send(accept(self.issue(LESSON)))
        result=self.ask("Да",read("accept_help"))
        self.assertNotIn("help_offered",self.packet)
        self.assertEqual(result["mode"],"auto")
        self.path,self.guest=first_url,first_client
        self.assertEqual(self.ask("Да",read("accept_help"))["mode"],"waiting")

    def test_new_question_prevents_late_acceptance(self):
        self.offer()
        self.ask("Сколько у меня занятий?",read("consult","terms:1"))
        answer=self.ask("Да",read("accept_help"))
        self.assertFalse(self.packet.get("help_offered",False))
        self.assertEqual(answer["mode"],"auto")

    def test_disagreement_never_transfers(self):
        self.offer()
        answer=self.ask("Да спасибо",read("accept_help"),read("keep"))
        self.assertEqual(answer["mode"],"auto")
        self.assertFalse(self.audit["help_accepted"])

    def test_brief_response_is_not_an_offer(self):
        self.ask("Коротко",read("consult","missing:ru:brief"))
        self.assertFalse(self.audit["help_offered"])
        self.assertEqual(self.ask("Да",read("accept_help"))["mode"],"auto")

    def test_withdrawal_and_verified_terms_clear_old_operand(self):
        self.ask("Добавьте человека",read("clarify"))
        self.ask("Сколько занятий в абонементе?",read("aside","terms:2"))
        result=self.ask("Разовое. Не меняйте, меня интересовали условия.",read("consult","terms:1"))
        self.assertIn("Одно занятие",result["reply"])
        self.assertIn("оставляем всё как есть",result["reply"])
        self.assertEqual(self.audit["source"]["case"],self.first)
        self.assertFalse(self.audit["resume"])
        self.assertIsNone(result["proposal"])
        self.ask("№1",read("clarify"))
        self.assertIsNone(self.packet["previous"])

    def test_hypothetical_conflict_stays_in_language_and_never_routes(self):
        text="If another friend joined us, what would we pay?"
        def estimate(value):
            return response(dict(answer("estimate",[change("participants",value,text)],"2"),voice="en"))
        result=self.ask(text,estimate("+1N"),estimate("5"))
        self.assertIn("estimate",result["reply"])
        self.assertEqual(self.audit["reason"],"estimate_quantity")
        self.assertIsNone(result["proposal"])
        self.assertFalse(self.audit["help_offered"])
        self.assertFalse(self.audit.get("resume",False))
        total="Four in total"
        quote=self.ask(total,read("estimate",2,[change("participants","4",total)]))
        self.assertEqual(self.packet["previous"],text)
        self.assertTrue(self.packet["estimate_only"])
        self.assertEqual(self.packet["selected"],2)
        self.assertIsNone(quote["proposal"])
        self.assertEqual(self.audit["source"]["kind"],"estimate")

    def test_bad_initial_estimate_cannot_turn_the_followup_into_a_change(self):
        text="А если придёт ещё один человек?"
        invalid=read("estimate",2,[change("participants","5",text)])
        first=self.ask(text,invalid)
        self.assertIsNone(first["proposal"])
        self.assertEqual(self.model.call_count,1)
        result=self.ask("Четверо",read("change",2,[change("participants","4","Четверо")]))
        self.assertIsNone(result["proposal"])
        self.assertTrue(self.packet["estimate_only"])

    def test_estimate_continuation_cannot_become_an_edit(self):
        text="А если придёт ещё один человек?"
        self.ask(text,read("estimate",2,[change("participants","+1N",text)]),
                      read("estimate",2,[change("participants","5",text)]))
        result=self.ask("Четверо",read("change",2,[change("participants","4","Четверо")]))
        self.assertIsNone(result["proposal"])
        self.assertEqual(self.audit["reason"],"estimate_quantity")
        self.assertTrue(self.packet["estimate_only"])

    def test_estimate_protection_outlives_two_short_questions_but_not_original_ttl(self):
        text="А если придёт ещё один человек?"
        self.ask(text,read("estimate",2,[change("participants","+1N",text)]),
                      read("estimate",2,[change("participants","5",text)]))
        self.now.return_value=NOW+timedelta(minutes=4)
        for question in ("Можно точнее?","Не совсем понял"):
            self.ask(question,read("clarify"))
        result=self.ask("Четверо",read("change",2,[change("participants","4","Четверо")]))
        self.assertIsNone(result["proposal"])
        self.assertEqual(self.packet["previous"],text)
        self.assertTrue(self.packet["estimate_only"])
        self.assertNotIn("estimate_origin",self.packet)
        self.now.return_value=NOW+timedelta(minutes=5)
        self.ask("Хорошо",read("keep"))
        self.assertFalse(self.packet.get("estimate_only"))
        self.assertIsNone(self.packet["previous"])
        self.assertIsNone(self.packet["selected"])

    def test_reference_recheck_never_revives_retracted_edit(self):
        self.ask("Добавьте человека",read("clarify"))
        info=read("consult","terms:1")
        result=self.ask("А условия первого? Пока без изменений.",read("aside","missing:ru"),info,info)
        self.assertIn("Одно занятие",result["reply"])
        self.assertFalse(self.audit["resume"])
        self.assertEqual(self.model.call_count,3)

    def test_two_consistent_selectors_can_resolve_one_abstention(self):
        pending="Add one to one of my requests"
        self.ask(pending,read("clarify"))
        edit=read("change",1,[change("participants","+1N",pending)])
        result=self.ask("К разовому",edit,read("clarify"),edit)
        self.assertEqual(result["proposal"]["fields"],{"participants":3})
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(result["reply"], "Число участников — 3. Пересчитать стоимость по заявке №1?")

    def test_refusal_always_closes_even_with_disagreement(self):
        pending="Add one to one of my requests"
        self.ask(pending,read("clarify"))
        edit=read("change",1,[change("participants","+1N",pending)])
        result=self.ask("Ничего не надо",edit,read("keep"))
        self.assertIsNone(result["proposal"])
        self.assertEqual(self.model.call_count,2)
        self.ask("№1",read("clarify"))
        self.assertIsNone(self.packet["previous"])

