"""§§3.2.1–3.2.5. A repeated extraction is not evidence for a spoken count."""
from unittest.mock import Mock

from django.test import SimpleTestCase

from .core import alternatives
from .test_model_transport import answer, change
from .test_quantity50 import packet, read


class DisplayOrder(SimpleTestCase):
    def test_positions_follow_only_a_complete_public_order(self):
        view = dict(price_preview=True, order=["original", "v9", "v4"],
                    options={"original": {}, "v4": {}, "v9": {}})
        guide = alternatives._display_guide(view)
        self.assertIn("position 2 -> ask=v9", guide)
        self.assertIn("position 3 -> ask=v4", guide)
        for override in (dict(truncated=True), dict(outside_chat=True),
                         dict(pending_options=["v9"]), dict(order=["original", "v4"]),
                         dict(order=["original", "v4", "v4"]),
                         dict(order=["original", "untrusted"], options={"original": {}, "untrusted": {}})):
            self.assertEqual(alternatives._display_guide(view | override), "")


class UnverifiedInputs(SimpleTestCase):
    def test_matching_guesses_cannot_set_an_unprompted_quantity(self):
        for text in ("На троих", "Нас трео"):
            with self.subTest(text=text):
                p = packet("sport", "participants", text)
                p["asked"] = []
                self.assertNotIn("participants", read(p, "participants", "2").patch)

    def test_matching_guesses_cannot_overwrite_a_known_quantity(self):
        p = packet("sport", "participants", "На троих", {"participants": 4})
        p.update(asked=[], missing=[])
        self.assertNotIn("participants", read(p, "participants", "2").patch)

    def test_context_is_not_proof_of_the_answer(self):
        for extra in ({"origin": "story"},
                      {"clarification": {"text": "Сколько стоит йога?", "asked": "participants"}}):
            with self.subTest(context=list(extra)):
                p = packet("sport", "participants", "На троих")
                p.update(extra)
                self.assertNotIn("participants", read(p, "participants", "2").patch)


class PreviewCountProof(SimpleTestCase):
    def preview(self, amount, proof, text="На троих"):
        p = packet("sport", "participants", text, {"participants": 4})
        p.update(asked=[], missing=["session_id"], quote_intake=True,
                 comparison=dict(price_preview=True, fields=["participants"], recent="original",
                                 order=["original"], options={"original": {"participants": 4}}))
        vote = answer("compare_ru", [change("participants", str(amount), text)], "original")
        reader = Mock(side_effect=[vote, proof])
        result = alternatives.decide(p, vote, reader)
        self.assertFalse(result.patch)
        return result, reader

    def test_matching_count_requires_independent_evidence(self):
        proof = answer("number", [change("magnitude", 3, "троих")])
        result, reader = self.preview(3, proof)
        self.assertEqual(reader.call_count, 2)
        self.assertNotIn("count_proof", reader.call_args_list[0].args[0]["comparison"])
        self.assertEqual(reader.call_args.args[0]["comparison"]["count_proof"], "participants")
        self.assertEqual(result.reason, "comparison")
        self.assertEqual(result.comparison.values, {"participants": 3})

    def test_uncertainty_or_disagreement_cannot_return_a_price(self):
        for proof in (answer("unclear", []), answer("number", [change("magnitude", 3, "троих")]),
                      answer("number", [change("magnitude", 2, "двоих")])):
            with self.subTest(proof=proof):
                result, reader = self.preview(2, proof)
                self.assertNotEqual(result.reason, "comparison")
                self.assertLessEqual(reader.call_count, 2)

    def test_unambiguous_digits_need_no_additional_call(self):
        result, reader = self.preview(3, AssertionError("unexpected extra call"), text="На 3")
        self.assertEqual(reader.call_count, 1)
        self.assertEqual(result.reason, "comparison")
        self.assertEqual(result.comparison.values, {"participants": 3})
