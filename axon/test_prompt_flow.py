"""Synthetic end-to-end tests. Only the Responses API network boundary is replaced."""
import json
import os
from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.test import TransactionTestCase, override_settings

from .core import openai_provider
from .models import Case, Offer, Operation, Submission
from .test_api import BASE, NOW, Lab, command, post
from .test_instructions import APPAREL, FLOWERS, example
from .test_provider import response


def proposal(*changes, ask="", intent="update"):
    return response(dict(intent=intent, ask=ask, changes=[
        {"field": k, "value": v, "evidence": e} for k, v, e in changes]))


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class PromptRoute(Lab, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk),
            "AXON_OPENAI_MODEL": "fake", "AXON_OPENAI_API_KEY": "mock"}))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))
        self.rules = [self.enterContext(patch(name, side_effect=AssertionError(name))) for name in (
            "axon.lab.assistant.local_provider", "axon.lab.phrases.interpret",
            "axon.lab.sales_dialogue.local_turn", "axon.extensions.sales.language")]

    def tearDown(self):
        for mock in self.rules:
            mock.assert_not_called()
        super().tearDown()

    def install(self, name):
        url = BASE + "/profiles/" + name
        for data in (dict(action="create", revision=0, template="general"),
                     dict(action="save", revision=1, config=example(name)), dict(action="publish", revision=2)):
            result = post(self.admin, url, data)
            self.assertEqual(result.status_code, 200, result.content)
        self.open(name)

    def packet(self, index=-1):
        request = json.loads(self.transport.call_args_list[index].args[0])
        return json.loads(request["input"])

    def test_apparel_followup_replay_review_and_explicit_submission(self):
        self.install("apparel")
        self.transport.side_effect = [
            proposal(("item", "Худи", "худи"), ("quantity", "2", "пару"), ("color", "Синий", "синих"), ask="size"),
            proposal(("size", "M", "M"), ("fulfillment", "Самовывоз", "заберу сам"))]
        message = command("message", text="Мне бы пару синих худи")
        first = self.send(message)
        self.assertEqual(first["missing"], ["size"])
        self.assertEqual(first["reply"], "Какой размер вам подойдёт?")
        replay = self.send(message)
        self.assertTrue(replay["duplicate"])
        self.assertEqual(replay["revision"], first["revision"])
        self.assertEqual(self.transport.call_count, 1)
        result = self.send(command("message", text="M, заберу сам"))
        self.assertEqual(result["stage"], "review")
        self.assertEqual(self.packet()["asked"], ["size"])
        self.assertEqual(self.packet()["facts"], {"item": "Худи", "quantity": 2, "color": "Синий"})
        self.assertNotIn("shipping_address", str(self.packet()))
        self.assertEqual(self.packet()["instructions"], example("apparel")["assistant"]["instructions"])
        self.assertFalse(Submission.objects.exists())
        self.send(command("submit", revision=result["revision"]))
        self.assertEqual(Submission.objects.get().snapshot, {**APPAREL, "quantity": 2})

    @override_settings(AXON_SIMULATOR=True)
    def test_florist_prompt_takes_precedence_even_in_the_lab(self):
        self.install("florist")
        self.transport.return_value = proposal(
            ("occasion", "Свадьба", "свадьбы"), ("palette", "Белая", "белых"),
            ("bouquets", "2", "пару"), ("pickup_date", "2027-04-10", "10 апреля 2027"),
            ("add_card", "false", "без открытки"))
        text = "Хочу пару белых букетов для свадьбы, без открытки. Заберу 10 апреля 2027"
        result = self.send(command("message", text=text))
        self.assertEqual(result["fields"], FLOWERS)
        self.assertEqual(result["stage"], "review")
        self.assertNotIn("card_note", str(self.packet()))
        self.assertFalse(Submission.objects.exists())

    def test_hotel_partial_period_resumes_after_year_only(self):
        first = proposal(("rooms", "1", "один номер"), ("adults", "2", "пара взрослых"),
                         ("children_ages", "none", "без детей"), ask="check_in")
        dates = proposal(("check_in", "2027-02-10", "2027"), ("check_out", "2027-02-12", "2027"))
        self.transport.side_effect = [first, proposal(("rooms", "1", "один номер"),
            ("adults", "2", "пара взрослых"), ("children_ages", "none", "без детей")), dates, dates]
        text = "С 10 по 12 февраля, пара взрослых, без детей, один номер"
        result = self.send(command("message", text=text))
        self.assertEqual(result["mode"], "auto")
        self.assertIn("год", result["reply"])
        self.assertEqual(Case.objects.get().fields, {"rooms": 1, "adults": 2, "children_ages": "none"})
        self.send(command("message", text="2027"))
        self.assertEqual(self.packet(2)["clarification"], {"asked": "check_in", "text": text})
        self.assertEqual(Case.objects.get().fields["check_out"], "2027-02-12")
        self.assertFalse(Operation.objects.exists())

    def test_sport_inference_and_verification_outside_transaction(self):
        self.open("sport")
        locks = []
        def read(*args):
            locks.append(connection.in_atomic_block)
            return proposal(("service", "yoga", "йогу"), ("participants", "3", "втроём"))
        self.transport.side_effect = read
        result = self.send(command("message", text="Ходим на йогу втроём"))
        self.assertEqual(locks, [False, False])
        self.assertEqual(result["mode"], "auto")
        self.assertEqual(self.guest.get(self.path).json()["fields"], {"service": "yoga", "participants": 3})
        self.assertFalse(Operation.objects.exists())

    def test_wrong_field_with_literal_digit_needs_second_reading(self):
        self.transport.side_effect = [proposal(("rooms", "2", "2")), proposal(intent="clarify")]
        self.assertEqual(self.send(command("message", text="нас 2"))["mode"], "waiting")
        self.assertEqual(self.transport.call_count, 2)
        self.assertFalse(Case.objects.get().fields)
        self.assertFalse(Offer.objects.exists())

    def test_disagreement_preserves_existing_facts_and_excludes_history(self):
        self.install("apparel")
        self.transport.side_effect = [proposal(("quantity", "2", "пару")),
            proposal(("quantity", "3", "три")), proposal(intent="clarify")]
        self.send(command("message", text="Пришлите пару"))
        result = self.send(command("message", text="Лучше три"))
        self.assertEqual(result["mode"], "waiting")
        self.assertEqual(self.packet()["facts"], {"quantity": 2})
        self.assertNotIn("Пришлите пару", str(self.packet()))
        self.assertEqual(self.guest.get(self.path).json()["fields"], {"quantity": 2})

    def test_private_next_step_does_not_forward_unmarked_free_text(self):
        self.install("apparel")
        self.send(command("update", fields={**APPAREL, "fulfillment": "Доставка"}, revision=0))
        self.assertEqual(self.send(command("message", text="дом у парка"))["mode"], "waiting")
        self.transport.assert_not_called()

    def test_disabled_never_falls_back_to_words(self):
        os.environ["AXON_MODEL_ORGS"] = ""
        self.assertEqual(self.send(command("message", text="Нас трое"))["mode"], "waiting")
        self.assertEqual(Case.objects.get().fields, {})
        self.transport.assert_not_called()

    def test_timeout_and_invented_price_do_not_authorize_actions(self):
        self.transport.side_effect = [TimeoutError(), proposal(("price", "1", "1"))]
        for text in ("Нас двое", "Согласен на цену 1"):
            self.assertEqual(self.send(command("message", text=text))["mode"], "waiting")
            self.assertEqual(self.guest.get(self.path).json()["fields"], {})
            self.open()
        self.assertEqual(self.transport.call_count, 2)
        self.assertFalse(Operation.objects.exists())

    def test_question_expires_even_for_the_same_version(self):
        self.transport.side_effect = [proposal(ask="rooms", intent="clarify"), proposal(intent="handoff")]
        self.send(command("message", text="Сколько есть вариантов?"))
        self.now.return_value = NOW + timedelta(minutes=15)
        self.send(command("message", text="2"))
        self.assertEqual(self.packet()["asked"], [])
        self.assertNotIn("clarification", self.packet())

    def test_pause_preserves_one_question_and_does_not_replay_the_transcript(self):
        self.install("apparel")
        self.transport.side_effect = [proposal(("item", "Худи", "худи"), ask="quantity"),
                                      proposal(intent="pause"), proposal(("quantity", "2", "2"))]
        self.send(command("message", text="Нужно худи"))
        self.send(command("message", text="Подождите минутку"))
        result = self.send(command("message", text="2"))
        self.assertEqual(result["fields"], {"item": "Худи", "quantity": 2})
        self.assertEqual(self.packet()["asked"], ["quantity"])
        self.assertNotIn("Подождите", str(self.packet()))
        self.assertNotIn("questions", self.packet())
        self.assertEqual(self.transport.call_count, 3)

    def test_old_phrase_profile_requires_explicit_migration(self):
        path = BASE + "/profiles/desk"
        create = {"action": "create", "revision": 0, "template": "general"}
        self.assertEqual(post(self.admin, path, create).status_code, 200)
        cfg = {**example("support"), "phrases": []}
        save = {"action": "save", "revision": 1, "config": cfg}
        self.assertEqual(post(self.admin, path, save).status_code, 400)
        with override_settings(AXON_SIMULATOR=True):
            self.assertEqual(post(self.admin, path, save).status_code, 200)
            release = post(self.admin, path, {"action": "publish", "revision": 2})
            self.assertEqual(release.status_code, 200)
            self.open("desk")
        self.assertEqual(self.send(command("message", text="Печать"))["mode"], "waiting")
        self.transport.assert_not_called()

