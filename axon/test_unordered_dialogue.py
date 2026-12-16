"""3.1.2, 3.2.1–3. Supplied facts may arrive in any order. No network."""
from copy import deepcopy
from datetime import date, timedelta
from itertools import permutations
import os
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings

from . import test_prompt_flow as flow
from .core import openai_provider, process, reasoning
from .core.questions import choose
from .models import Case, Operation, Submission
from .test_api import BASE, Lab
from .test_instructions import APPAREL, example
from .test_knowledge import Editor, ENTRY
from .test_reasoning import change, update


class OrderInvariance(SimpleTestCase):
    def test_every_permutation_with_unfamiliar_field_ids(self):
        profile = deepcopy(example("apparel")["profile"])
        aliases = {field["id"]: f"option_{i}" for i, field in enumerate(profile["fields"])}
        for field in profile["fields"]:
            field["id"] = aliases[field["id"]]
        profile["private"] = [aliases[k] for k in profile["private"]]
        for step in profile["steps"]:
            step["fields"] = [aliases[k] for k in step["fields"]]
            if step["when"]:
                step["when"]["field"] = aliases[step["when"]["field"]]
        expected = {aliases[k]: v for k, v in APPAREL.items()}
        count = 0
        for order in permutations(expected):
            state, asked = process.start(profile), []
            facts = {}
            with self.subTest(order=order):
                for key in order:
                    value = expected[key]
                    context = {"fields": profile["fields"], "facts": state.facts,
                               "missing": process.next_step(profile, state)["missing"],
                               "private": profile["private"], "asked": asked}
                    text = f"Количество {value}" if type(value) is int else value
                    packet = reasoning.packet(text, context, {}, date(2026, 12, 15), {})
                    self.assertEqual(packet["facts"], facts)
                    self.assertNotIn(aliases["shipping_address"], str(packet))
                    proposal = reasoning.checked(packet, update(change(key, str(value), text)), 1)
                    state = process.advance(profile, state, "fields", proposal.patch)
                    facts[key] = value
                    self.assertEqual(state.facts, facts)
                    missing = process.next_step(profile, state)["missing"]
                    nominated = choose(missing, (), suggested=key)
                    self.assertTrue(set(facts).isdisjoint(missing))
                    self.assertNotIn(nominated, facts)
                    self.assertEqual(bool(nominated), facts != expected)
                    asked = [nominated] if nominated else []
                self.assertEqual(state.stage, "review")
                self.assertEqual(state.facts, expected)
                count += 1
        self.assertEqual(count, 120)


@override_settings(LOCAL=True, AXON_SIMULATOR=False, AXON_FIXTURES=True)
class UnexpectedTurns(Editor, Lab, TestCase):
    install = flow.PromptRoute.install
    packet = flow.PromptRoute.packet

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk),
            "AXON_OPENAI_MODEL": "synthetic", "AXON_OPENAI_API_KEY": "synthetic-only"}))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))
        self.install("apparel")
        self.publish_faq(url=BASE + "/profiles/apparel/knowledge")

    def say(self, text, *changes, intent="update"):
        self.transport.reset_mock()
        self.transport.return_value = flow.proposal(*changes, intent=intent)
        result = self.ask(text)
        self.assertEqual(result["mode"], "auto")
        return result

    def test_every_order_of_three_topics_with_an_interruption_and_a_correction(self):
        topics = [
            ("Заберу сам", (("fulfillment", "Самовывоз", "Заберу сам"),)),
            ("Худи, цвет синий", (("item", "Худи", "Худи"), ("color", "Синий", "синий"))),
            ("Размер L, нужно 2 штуки", (("size", "L", "L"), ("quantity", "2", "2 штуки"))),
        ]
        for order in permutations(topics):
            with self.subTest(order=[t[0] for t in order]):
                self.open("apparel")
                expected = {}
                for i, (text, changes) in enumerate(order):
                    result = self.say(text, *changes)
                    self.assertEqual(self.packet(0)["facts"], expected)
                    self.assertNotIn("shipping_address", str(self.packet(0)))
                    expected.update({key: int(raw) if key == "quantity" else raw for key, raw, _ in changes})
                    self.assertEqual(result["fields"], expected)
                    self.assertTrue(set(expected).isdisjoint(result["missing"]))
                    if i == 0:
                        diversion = self.say("Где вход?", intent="clarify")
                        self.assertEqual(diversion["reply"], ENTRY["answer"])
                        self.say("Минутку, уточню", intent="pause")
                self.assertEqual(result["stage"], "review")
                corrected = self.say("Ой, размер всё же M", ("size", "M", "M"))
                self.assertEqual(corrected["fields"], {**APPAREL, "quantity": 2})
                self.assertEqual(corrected["missing"], [])
                self.assertEqual(self.transport.call_count, 2)
        self.assertFalse(Submission.objects.exists())
        self.assertFalse(Operation.objects.exists())

    def test_long_pause_does_not_bind_a_naked_number_to_an_old_question(self):
        self.transport.return_value = flow.proposal(("item", "Худи", "Худи"), ask="quantity")
        first = self.ask("Худи")
        self.assertEqual(first["reply"], example("apparel")["assistant"]["questions"]["quantity"])
        self.now.return_value += timedelta(hours=3)
        self.transport.reset_mock()
        self.transport.return_value = flow.proposal(("quantity", "2", "2"))
        result = self.ask("2")
        self.assertEqual(self.packet(0)["asked"], [])
        self.assertEqual(result["mode"], "waiting")
        self.assertEqual(self.guest.get(self.path).json()["fields"], {"item": "Худи"})
        self.assertFalse(Submission.objects.exists())

    def test_long_pause_keeps_explicit_facts(self):
        self.say("Худи размера M", ("item", "Худи", "Худи"), ("size", "M", "M"))
        self.now.return_value += timedelta(hours=3)
        self.say("Цвет синий", ("color", "Синий", "синий"))
        self.assertEqual(self.packet(0)["asked"], [])
        self.assertEqual(self.packet(0)["facts"], {"item": "Худи", "size": "M"})
        self.assertNotIn("clarification", self.packet(0))
        case = Case.objects.get(conversation_id=self.path.rsplit("/", 1)[1])
        self.assertEqual(case.fields, {"item": "Худи", "size": "M", "color": "Синий"})
