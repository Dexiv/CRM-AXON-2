"""§3.2.1–6. Public quote intake, through the HTTP and provider boundaries."""
import json
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Operation, Offer
from .test_api import Lab, command
from .test_guard35 import read
from .test_model_transport import change


def choices(kind="class", citation="class"):
    return [change("service", "yoga", "yoga"), change("kind", kind, citation)]


def primary(phrase, total="3", citation="class"):
    return read("update", "", choices(citation=citation) + [change("participants", total, phrase)])


def parts(number="two", unit="me", total="2"):
    return read("parts", "participants", choices() + [
        change("@unit", "1", unit), change("@group", total, number)])


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class Intake63(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                    AXON_OPENAI_API_KEY="fake", AXON_OPENAI_MODEL="offline"))
        self.api = self.enterContext(patch.object(openai_provider, "_post"))

    def exercise(self, phrase, votes, expected):
        self.open("sport")
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = votes
        text = f"Hey, can I get a price for a single yoga class for {phrase}? No membership."
        result = self.send(command("message", text=text))
        self.assertEqual(self.api.call_count, len(votes), result)
        self.assertEqual(self.guest.get(self.path).json()["fields"], expected, result)
        self.assertFalse(Operation.objects.exists())
        if not expected.get("participants"):
            self.assertFalse(Offer.objects.exists())
        for call in self.api.call_args_list[1:]:
            data = json.loads(json.loads(call.args[0])["input"])
            self.assertNotIn("changes", data)
            self.assertNotIn("literal_choice", data)
            self.assertNotIn("alternate_span", data)
        return result

    def test_included_speaker_and_group(self):
        for number in ("2", "two"):
            phrase = f"me and {number} friends"
            self.exercise(phrase, [primary(phrase), parts(number)],
                          dict(service="yoga", kind="class", participants=3))

    def test_primary_nested_literal_still_requires_separate_role_evidence(self):
        phrase = "me and two friends"
        first = primary(phrase, citation="single yoga class")
        self.exercise(phrase, [first, parts()], dict(service="yoga", kind="class", participants=3))

    def test_second_reader_with_nested_citation(self):
        phrase = "me and two friends"
        detail = choices(citation="single yoga class") + [
            change("@group", "2", "two"), change("@unit", "1", "me")]
        self.exercise(phrase, [primary(phrase), read("parts", "participants", detail)],
                      dict(service="yoga", kind="class", participants=3))

    def test_literal_choice_and_roles_must_both_survive_last_read(self):
        phrase = "me and two friends"
        first = primary(phrase, citation="single")
        for veto in (read("staff"), read("other"), parts(total="3")):
            self.exercise(phrase, [first, parts(), veto], {})
        self.exercise(phrase, [first, parts(), parts()], dict(service="yoga", kind="class", participants=3))

    def test_missing_second_choices_cannot_generate_a_sale(self):
        phrase = "me and two friends"
        result = self.exercise(phrase, [primary(phrase), read("uncertain", "participants", [])], {})
        self.assertEqual(result["mode"], "auto")

    def test_condition_or_exclusion_requires_a_confirmed_total(self):
        for phrase in ("two friends without me", "me and two friends if they can come"):
            self.exercise(phrase, [primary(phrase), read("uncertain", "participants", choices())],
                          dict(service="yoga", kind="class"))

    def test_another_number_is_never_silently_dropped(self):
        self.exercise("me and two friends or 4 people", [primary("me and two friends"), parts()],
                      dict(service="yoga", kind="class"))

    def test_wide_option_cannot_absorb_another_number(self):
        text = "A yoga class for me and two friends, or 4 for yoga tomorrow?"
        options = [change("kind", "class", "class"), change("service", "yoga", "4 for yoga tomorrow")]
        votes = [read("update", "", options + [change("participants", "3", "me and two friends")]),
                 read("parts", "participants", options + [
                     change("@unit", "1", "me"), change("@group", "2", "two")])]
        self.open("sport")
        self.api.side_effect = votes
        result = self.send(command("message", text=text))
        self.assertNotIn("participants", self.guest.get(self.path).json()["fields"])
        self.assertNotIn("KGS", result.get("reply") or "")
        self.assertFalse(Operation.objects.exists())

    def test_clipped_or_unexplained_subgroup_requires_clarification(self):
        phrase = "me and two friends"
        direct = read("direct", "participants", choices()+[change("@group", "2", "two")])
        for first, second in ((primary(phrase, "2"), direct), (primary("two friends", "2"), parts())):
            self.exercise(phrase, [first, second], dict(service="yoga", kind="class"))

    def test_partial_role_proof_cannot_authorize_unverified_choices(self):
        phrase = "me and two friends"
        only_roles = read("parts", "participants", [
            change("@unit", "1", "me"), change("@group", "2", "two")])
        self.exercise(phrase, [primary(phrase), only_roles, parts(total="3")], {})
        self.exercise(phrase, [primary(phrase), only_roles, parts()],
                      dict(service="yoga", kind="class", participants=3))

    def test_total_with_a_leading_preposition(self):
        direct = read("direct", "participants", choices()+[change("@group", "3", "three")])
        self.exercise("three people", [primary("for three people", citation="single yoga class"), direct],
                      dict(service="yoga", kind="class", participants=3))

    def test_subtotal_never_becomes_total_on_disagreement(self):
        phrase = "me and two friends"
        result = self.exercise(phrase, [primary(phrase, "2"), parts()], dict(service="yoga", kind="class"))
        self.assertEqual(result["mode"], "auto")

    def test_bad_proof_retains_only_agreed_choices(self):
        phrase = "me and two friends"
        for second in (parts("two", "two"), parts("two", "class"), parts(total="3"),
                       read("uncertain", "participants", choices()),
                       read("direct", "participants", choices()+[change("@group", "3", "two")])):
            self.exercise(phrase, [primary(phrase), second], dict(service="yoga", kind="class"))

    def test_different_choices_or_staff_request_never_write(self):
        phrase = "me and two friends"
        for second in (read("uncertain", "participants", choices("membership", "membership")),
                       read("staff"), read("other")):
            self.exercise(phrase, [primary(phrase), second], {})

    def test_nested_citation_requires_blind_confirmation(self):
        phrase = "three people"
        first, second = primary(phrase, citation="single"), primary(phrase, citation="yoga class")
        for last in (read("clarify"), primary(phrase, "2"), primary(phrase, citation="single")):
            self.exercise(phrase, [first, second, last], {})
        self.exercise(phrase, [first, second, primary(phrase)],
                      dict(service="yoga", kind="class", participants=3))
