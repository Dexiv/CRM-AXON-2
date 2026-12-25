"""3.2.1–6. Exercise published consultation guides at the HTTP and CRM boundary."""
from datetime import timedelta
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_defer20 as previous
from .core import openai_provider
from .models import Audit, Message, Offer, Operation, Submission
from .test_api import BASE, Lab, command, post
from .test_instructions import example
from .test_prompt_flow import proposal


CATEGORY = "Категории Twin, Double и Family."
SERVICE = "Направления клуба — йога и плавание."
KIND = "Форматы посещения — разовое и по абонементу."
ITEM = "В каталоге футболки, худи и свитшоты."


def guide(scope, answer):
    return {"scope": scope, "answers": {"ru": answer}}


@override_settings(LOCAL=True, AXON_SIMULATOR=False, AXON_FIXTURES=True)
class Consultation(Lab, TestCase):
    case = previous.DeferredQuestions.case
    packet = previous.DeferredQuestions.packet
    last_assistant = previous.DeferredQuestions.last_assistant

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_OPENAI_MODEL="synthetic", AXON_OPENAI_API_KEY="mock"))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))

    def publish(self, name="hotel"):
        url = BASE + "/profiles/" + name
        if name == "apparel":
            created = post(self.admin, url, dict(action="create", revision=0, template="general"))
            self.assertEqual(created.status_code, 200, created.content)
            config = example(name)
            revision = 1
            guides = {"item": guide("Виды одежды", ITEM)}
        else:
            config = self.admin.get(url).json()["config"]
            revision = 2
            guides = ({"category": guide("Сравнение категорий", CATEGORY)} if name == "hotel" else
                      {"service": guide("Направления клуба", SERVICE), "kind": guide("Форматы посещения", KIND)})
        config["assistant"]["guides"] = guides
        for data in (dict(action="save", revision=revision, config=config),
                     dict(action="publish", revision=revision + 1)):
            result = post(self.admin, url, data)
            self.assertEqual(result.status_code, 200, result.content)
        self.open(name)

    def consult(self, text, field, body, *changes):
        self.transport.reset_mock()
        reading = proposal(*changes, intent="consult", ask=field)
        self.transport.side_effect = [reading, reading]
        event = command("message", text=text)
        result = self.send(event)
        self.assertEqual(result["mode"], "auto")
        self.assertEqual(result["reply"], body)
        self.assertEqual(self.last_assistant().body, body)
        self.assertNotIn("offer", result)
        self.assertEqual(self.transport.call_count, 2)
        for index in (0, 1):
            topic = self.packet(index)["guides"][field.split("@")[0]]
            self.assertEqual(topic["languages"], ["ru"])
            self.assertNotIn("answers", topic)
        self.assertNotIn("changes", self.packet())
        trace = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        self.assertEqual(trace["consultation"]["field"], field.split("@")[0])
        self.assertNotIn("asked", trace)
        self.assertNotIn("deferred_question", trace)
        self.assertNotIn("handoff_reason", trace)
        after = self.case()
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.transport.call_count, 2)
        self.assertEqual(self.case().revision, after.revision)
        self.assertEqual(self.case().focus, after.focus)
        self.assertEqual(Message.objects.filter(conversation=after.conversation,
                         event_id=event["event_id"] + "/assistant").count(), 1)
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())
        self.assertFalse(Submission.objects.exists())
        self.transport.side_effect = None

    def ask_adults(self):
        self.transport.return_value = proposal(("check_in", "2027-02-14", "2027-02-14"),
                                               ("check_out", "2027-02-16", "2027-02-16"))
        self.send(command("message", text="2027-02-14 / 2027-02-16"))
        current = self.case()
        self.assertEqual(current.focus["question"]["key"], "adults")
        return current

    def test_consultation_preserves_delivered_question_without_renewing_it(self):
        self.publish()
        before = self.ask_adults()
        self.now.return_value += timedelta(seconds=899)
        self.consult("Не Twin. Какие ещё варианты?", "category", CATEGORY)
        self.assertEqual(self.case().revision, before.revision)
        self.assertEqual(self.case().fields, before.fields)
        self.assertEqual(self.case().focus["question"], before.focus["question"])
        self.transport.return_value = proposal(("adults", "2", "2"))
        self.send(command("message", text="2"))
        self.assertEqual(self.packet()["asked"], ["adults"])
        self.assertEqual(self.case().fields, {**before.fields, "adults": 2})

    def test_guidance_is_not_a_reply_target_and_old_question_expires(self):
        self.publish()
        before = self.ask_adults()
        asked_seq = self.last_assistant().seq
        self.now.return_value += timedelta(seconds=700)
        self.consult("Чем отличаются категории?", "category", CATEGORY)
        self.transport.reset_mock()
        self.send(command("message", text="2", reply_to_seq=self.last_assistant().seq), 409)
        self.now.return_value += timedelta(seconds=200)
        self.send(command("message", text="2", reply_to_seq=asked_seq), 409)
        self.transport.assert_not_called()
        self.assertEqual(self.case().fields, before.fields)

    def test_resume_after_six_guides_and_a_short_reply(self):
        self.publish()
        before = self.ask_adults()
        question = self.last_assistant()
        for text in ("Какие категории есть?", "А что кроме Twin?", "Повторите список.",
                     "Double же есть?", "Семейные варианты тоже есть?", "А как они называются?"):
            self.now.return_value += timedelta(seconds=145)
            self.consult(text, "category", CATEGORY)
            self.assertEqual(self.case().focus["question"], before.focus["question"])
        self.transport.return_value = proposal(("adults", "2", "2"))
        self.transport.reset_mock()
        event = command("message", text="2")
        result = self.send(event)
        self.assertEqual(result["mode"], "auto")
        self.assertEqual(self.packet()["asked"], ["adults"])
        self.assertEqual(self.packet()["facts"], before.fields)
        self.assertEqual(self.case().fields, {**before.fields, "adults": 2})
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.transport.call_count, 1)  # A bare scalar answers the focused field.
        self.assertEqual(Message.objects.filter(conversation=question.conversation,
                         author="assistant", body=question.body).count(), 1)
        self.assertFalse(Offer.objects.exists())

    def test_sport_alternating_topics_do_not_replace_the_original_selection(self):
        self.publish("sport")
        self.transport.return_value = proposal(("participants", "3", "3 участника"))
        self.send(command("message", text="3 участника"))
        before = self.case()
        self.assertEqual(before.fields, {"participants": 3})
        for _ in range(3):
            self.now.return_value += timedelta(seconds=100)
            self.consult("Какие есть занятия?", "service", SERVICE)
            self.consult("Как можно посещать?", "kind", KIND)
            self.assertEqual(self.case().focus["question"], before.focus["question"])
        self.transport.return_value = proposal(("service", "yoga", "йога"))
        result = self.send(command("message", text="йога"))
        self.assertEqual(result["mode"], "auto")
        self.assertEqual(self.packet()["facts"], before.fields)
        self.assertEqual(self.case().fields, {**before.fields, "service": "yoga"})
        self.assertFalse(Offer.objects.exists())

    def test_first_explicit_selection_remembers_unanswered_question(self):
        self.publish()
        self.transport.return_value = proposal(("rooms","2","Два номера"))
        self.send(command("message", text="Два номера"))
        prior = self.case().focus["question"]
        self.assertEqual(prior["key"],"check_in")
        self.consult("Сравните Twin и Double", "category", CATEGORY)
        self.assertEqual(self.case().focus["required_choice"],"category")
        self.transport.return_value = proposal(("category","Twin","Twin"))
        result = self.send(command("message",text="Twin"))
        after = self.case()
        self.assertEqual(result["mode"],"auto")
        self.assertEqual(after.fields,{"rooms":2,"category":"Twin"})
        self.assertNotIn("required_choice",after.focus)
        self.assertIn(after.focus["question"]["key"],("adults","children_ages"))
        self.assertIn(["check_in",prior["at"]],after.focus["question"]["recent"])
        self.assertFalse(Offer.objects.exists())

    def test_unasked_category_does_not_become_a_choice(self):
        self.publish()
        self.consult("Сравните Twin и Double", "category@ru", CATEGORY)
        self.assertNotIn("question", self.case().focus)
        self.assertEqual(self.case().fields, {})

    def test_two_different_consultations_are_not_repeated_ambiguity(self):
        self.publish("sport")
        self.consult("Как выбрать между йогой и плаванием?", "service", SERVICE)
        self.consult("А какие форматы посещения?", "kind", KIND)
        self.assertEqual(self.case().fields, {})
        self.assertNotIn("question", self.case().focus)

    def test_mixed_turn_keeps_only_the_verified_independent_fact(self):
        self.publish("sport")
        self.consult("Нас трое. Как выбрать между йогой и плаванием?", "service", SERVICE,
                     ("participants", "3", "Нас трое"))
        self.assertEqual(self.case().fields, {"participants": 3})
        self.transport.return_value = proposal(("service", "yoga", "йога"))
        self.send(command("message", text="йога"))
        self.assertEqual(self.packet()["facts"], {"participants": 3})
        self.assertEqual(self.case().fields, {"participants": 3, "service": "yoga"})

    def test_general_intake_uses_its_own_published_guide(self):
        self.publish("apparel")
        self.consult("Какая одежда в каталоге?", "item", ITEM)
        self.assertEqual(self.case().fields, {})
        self.transport.return_value = proposal(("item", "Худи", "Худи"))
        self.assertEqual(self.send(command("message", text="Худи"))["mode"], "auto")
        self.assertEqual(self.case().fields, {"item": "Худи"})

    def test_staff_request_has_priority_over_guide(self):
        self.publish()
        self.transport.return_value = proposal(intent="handoff")
        event = command("message", text="Сравните категории и позовите сотрудника.")
        self.assertEqual(self.send(event)["mode"], "waiting")
        trace = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        self.assertEqual(trace["handoff_reason"], "model_handoff")
        self.assertNotIn("consultation", trace)
        self.assertEqual(self.transport.call_count, 1)
        self.assertFalse(Message.objects.filter(author="assistant", body=CATEGORY).exists())

    def test_named_alternative_is_not_an_independent_choice(self):
        self.publish("sport")
        self.transport.return_value = proposal(("service", "yoga", "yoga"), intent="consult", ask="service")
        result = self.send(command("message", text="Сравните yoga и swimming."))
        self.assertEqual(result["mode"], "waiting")
        self.assertEqual(self.case().fields, {})
        self.assertNotEqual(result.get("reply"), SERVICE)

    def reject_mixed_fact(self, text, change):
        self.publish("sport")
        reading = proposal(change, intent="consult", ask="kind@ru")
        # Both readers would make the same mistake. Early rejection is also safe.
        self.transport.side_effect = [reading, reading]
        event = command("message", text=text)
        result = self.send(event)
        self.assertIn(self.transport.call_count, (1, 2))
        self.assertEqual(result["mode"], "waiting")
        self.assertEqual(self.case().fields, {})
        trace = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        self.assertEqual(trace["handoff_reason"], "verification_failed")
        self.assertNotIn("consultation", trace)
        self.assertFalse(Message.objects.filter(author="assistant", body=KIND).exists())
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())

    def test_format_question_cannot_select_a_compared_service(self):
        self.reject_mixed_fact("Какой формат брать для yoga или swimming?",
                               ("service", "yoga", "yoga"))

    def test_complete_comparison_is_still_not_a_choice(self):
        self.reject_mixed_fact("yoga или swimming. Какой формат посещения лучше?",
                               ("service", "yoga", "yoga или swimming"))

    def test_condition_in_a_question_is_not_a_confirmed_count(self):
        self.reject_mixed_fact("Какой формат лучше, если нас будет 3?",
                               ("participants", "3", "нас будет 3"))

    def test_clipped_negation_cannot_confirm_a_count(self):
        self.reject_mixed_fact("Нас не 3. Чем отличаются форматы?",
                               ("participants", "3", "3"))

    def test_comparing_named_services_preserves_an_independent_count(self):
        self.publish("sport")
        self.consult("Нас 3. Как выбрать между yoga и swimming?", "service@ru", SERVICE,
                     ("participants", "3", "Нас 3"))
        self.assertEqual(self.case().fields, {"participants": 3})

    def test_conflicting_topics_do_not_publish_either_answer(self):
        self.publish("sport")
        self.transport.side_effect = [proposal(intent="consult", ask="service"),
                                      proposal(intent="consult", ask="kind")]
        result = self.send(command("message", text="Какие варианты подходят?"))
        self.assertEqual(self.transport.call_count, 2)
        self.assertEqual(result["mode"], "waiting")
        self.assertEqual(self.case().fields, {})
        self.assertFalse(Message.objects.filter(author="assistant", body__in=[SERVICE, KIND]).exists())

    def test_disagreement_cannot_commit_the_mixed_change(self):
        self.publish("sport")
        self.transport.side_effect = [
            proposal(("participants", "3", "Нас трое"), intent="consult", ask="service"),
            proposal(intent="handoff")]
        result = self.send(command("message", text="Нас трое. По выбору занятия нужен сотрудник."))
        self.assertEqual(result["mode"], "waiting")
        self.assertEqual(self.case().fields, {})
        self.assertNotEqual(result.get("reply"), SERVICE)
        self.assertFalse(Operation.objects.exists())

    def test_consultation_cannot_replace_or_confirm_an_offer(self):
        self.publish()
        offer = self.issue()
        before = self.case().fields
        self.transport.return_value = proposal(intent="consult", ask="category")
        result = self.send(command("message", text="Сравните категории."))
        self.assertEqual(self.case().fields, before)
        self.assertEqual(str(Offer.objects.get().pk), str(offer["id"]))
        self.assertNotIn("offer", result)
        self.assertFalse(Operation.objects.exists())
        self.assertFalse(Submission.objects.exists())
