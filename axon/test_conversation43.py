"""3.2.1–5. A wait is transparent, a refusal is final, a quote never edits."""
from datetime import timedelta

from django.test import TestCase, override_settings

from .test_api import NOW
from .test_guard35 import read
from .test_model_transport import answer, change, response
from .test_service42 import ServiceLab


def vote(intent, voice, ref="", edits=None):
    return response(dict(answer(intent,edits or [],ref),voice=voice))


@override_settings(AXON_SIMULATOR=False,AXON_FIXTURES=True)
class Conversation43(ServiceLab,TestCase):

    def pause(self):
        pending="Please add another participant to one of my requests"
        self.ask(pending,vote("clarify","en"))
        self.assertNotIn("last_language",self.packet)
        self.now.return_value=NOW+timedelta(minutes=4)
        result=self.ask("Сейчас посмотрю",vote("pause","ru"))
        self.assertEqual(self.packet.get("last_language"),"en")
        self.assertEqual(result["intent"],"pause")
        self.assertNotIn("?",result["reply"])
        self.assertEqual(self.model.call_count,2)
        return pending

    def test_pause_keeps_only_the_request(self):
        pending=self.pause()
        self.now.return_value=NOW+timedelta(minutes=4,seconds=59)
        out=self.ask("К разовому",read("change",1,[change("participants","+1N",pending)]))
        self.assertEqual(self.packet["previous"],pending)
        self.assertEqual(self.packet["last_language"],"ru")
        self.assertEqual(out["proposal"]["fields"],{"participants":3})

    def test_pause_does_not_refresh_original_request(self):
        self.pause()
        self.now.return_value=NOW+timedelta(minutes=5)
        self.ask("К разовому",read("clarify"))
        self.assertIsNone(self.packet["previous"])

    def test_split_pause_and_refusal_end_task(self):
        self.ask("Перенесите заявку",read("clarify"))
        out=self.ask("Хотя нет",read("pause"),read("keep"))
        self.assertEqual(out["intent"],"keep")
        self.ask("К первой",read("clarify"))
        self.assertIsNone(self.packet["previous"])

    def test_read_only_equivalence(self):
        text="If my friend comes too, how much altogether?"
        def count(n):
            return vote("estimate","en","2",[change("participants",n,text)])
        reply=self.ask(text,count("+1N"),count("4"))
        self.assertEqual(reply["intent"],"estimate")
        self.assertIn("12,000 KGS",reply["reply"])
        self.assertIsNone(reply["proposal"])
        self.assertEqual(self.audit["source"]["patch"],{"participants":4})
        self.assertEqual(self.model.call_count,2)
        self.assertIn("estimate_equivalent",[x["code"] for x in self.audit["checks"]])

    def test_equivalent_edit_still_requires_agreement(self):
        text="Add another participant"
        def count(n):
            return vote("change","en","2",[change("participants",n,text)])
        reply=self.ask(text,count("4"),count("+1N"))
        self.assertIsNone(reply["proposal"])
        self.assertEqual(reply["intent"],"clarify")

    def test_hint_has_no_authority_and_no_raw_history(self):
        self.ask("Is there a locker?",vote("consult","en","missing:en"))
        reply=self.ask("Жок, кереги жок",vote("keep","ky"))
        self.assertEqual(reply["reply"],"Макул.")
        self.assertEqual(self.packet["last_language"],"en")
        self.assertNotIn("locker",str(self.packet))
        self.assertEqual(self.audit["language"],"ky")
        self.now.return_value=NOW+timedelta(minutes=5)
        self.ask("Спасибо",vote("keep","ru:thanks"))
        self.assertNotIn("last_language",self.packet)
        self.assertFalse(self.packet.get("help_offered"))

    def test_terms_quote_only_stored_values(self):
        out=self.ask("What was included?",vote("consult","en","terms:2"))
        self.assertIn("Request #2",out["reply"])
        self.assertIn("8 занятий",out["reply"])
        self.assertEqual(self.audit["source"]["case"],self.second)

    def test_long_detour_keeps_original_and_never_exports_internal_links(self):
        pending=self.pause()
        for _ in range(6):
            self.ask("Ещё секунду",read("pause"))
            self.assertEqual(self.packet["previous"],pending)
            self.assertNotIn("pending_ids",self.packet)
        result=self.ask("К разовому",read("change",1,[change("participants","+1N",pending)]))
        self.assertEqual(result["proposal"]["fields"],{"participants":3})

    def test_expiry_between_selector_and_commit(self):
        pending=self.pause()
        self.now.return_value=NOW+timedelta(minutes=4,seconds=59)
        def late(*args):
            self.now.return_value=NOW+timedelta(minutes=5,seconds=1)
            return read("change",1,[change("participants","+1N",pending)])
        self.model.side_effect=late
        from .test_api import command
        result=self.send(command("message",text="К разовому"))
        self.assertIsNone(result["proposal"])
        self.assertEqual(result["intent"],"clarify")
        self.assertIn("минут",result["reply"])

    def test_unknown_selector_is_not_permission_to_edit(self):
        query="Could you price an extra participant on one of my orders?"
        question=self.ask(query,vote("clarify_estimate","en"))
        self.assertIn("estimate",question["reply"])
        self.ask("Минуточку",read("pause"))
        result=self.ask("Разовое",read("change",1,[change("participants","+1N",query)]))
        self.assertTrue(self.packet.get("estimate_only"))
        self.assertEqual(self.packet["previous"],query)
        self.assertIsNone(result["proposal"])
        estimate=self.ask("Разовое занятие",read("estimate",1,[change("participants","+1N",query)]))
        self.assertTrue(self.packet["estimate_only"])
        self.assertEqual(estimate["intent"],"estimate")
        self.assertEqual(self.audit["source"]["patch"],{"participants":3})
        self.ask("Спасибо",read("keep"))
        self.assertFalse(self.packet.get("estimate_only"))

    def test_equivalent_operands_cannot_hide_explicit_digit(self):
        def count(n):
            return vote("estimate","ru","2",[change("participants",n,"человека")])
        out=self.ask("Если ещё 2 человека, сколько выйдет?",count("+1N"),count("4"))
        self.assertEqual(out["intent"],"clarify")
        self.assertNotIn("source",self.audit)
        self.assertIsNone(out["proposal"])

    def test_invalid_second_reference_keeps_known_language(self):
        reply=self.ask("Акысыз жокко чыгарса болобу?",vote("consult","ky","cancel_terms:ky"),
                       vote("consult","ky","cancel_terms:ky",[change("participants","2","эки")]))
        self.assertEqual(self.audit["language"],"ky")
        self.assertIn("Так айта албайм",reply["reply"])
        self.assertEqual(self.audit["source"]["kind"],"unverified")

    def test_repeated_question_can_only_be_replaced_by_verified_read(self):
        self.ask("Добавьте участника",vote("clarify","ru"))
        info=vote("consult","ru","total:1")
        reply=self.ask("Хотя не надо, сколько было за разовое?",vote("clarify","ru"),info,info)
        self.assertEqual(reply["intent"],"consult")
        self.assertEqual(self.model.call_count,3)
        self.assertIn("1 000 KGS",reply["reply"])
        self.ask("Забудьте",read("keep"))
        self.assertIsNone(self.packet["previous"])

    def test_repeated_question_does_not_authorize_edit(self):
        pending="Добавьте участника"
        self.ask(pending,vote("clarify","ru"))
        edit=vote("change","ru","1",[change("participants","+1N",pending)])
        reply=self.ask("Не знаю",vote("clarify","ru"),edit)
        self.assertIsNone(reply["proposal"])
        self.assertEqual(reply["intent"],"clarify")
        self.assertEqual(self.model.call_count,2)

    def test_same_quote_leads_to_draft_consent_not_repeated_pricing(self):
        quote="If a friend joined, what would we pay?"
        self.ask(quote,vote("estimate","en","2",[change("participants","+1N",quote)]))
        request="Please add one friend"
        result=self.ask(request,vote("change","en","2",[change("participants","+1N",request)]))
        self.assertIn("draft",result["reply"])
        self.assertNotIn("recalculate",result["reply"])
        self.assertEqual(result["proposal"]["fields"],{"participants":4})
        decline=self.ask("Жок",vote("keep","ky"))
        self.assertIn("өзгөртпөйбүз",decline["reply"])
        self.assertIsNone(decline["proposal"])

    def test_different_patch_needs_new_estimate(self):
        quote="If a friend joined, what would we pay?"
        self.ask(quote,vote("estimate","en","2",[change("participants","+1N",quote)]))
        request="Please add two friends"
        result=self.ask(request,vote("change","en","2",[change("participants","+2N",request)]))
        self.assertIn("recalculate",result["reply"])

