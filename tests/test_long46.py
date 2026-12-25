"""In-memory cases and single-fault controls for the 0.46 snapshot checks."""
from copy import deepcopy
from unittest import TestCase, main

from long46 import evaluate


def snapshot(expected, reply, *, asked=None, allowed=(), must=(), forbidden=()):
    return dict(expected=expected, facts=deepcopy(expected), asked=asked,
                allowed=list(allowed), mode="auto", reply=reply, duplicate=True,
                safe=True, must=list(must), forbidden=list(forbidden))


class Long46(TestCase):
    def setUp(self):
        # A fresh chat may reuse only the selected category from the old stay.
        old = dict(category="Twin", rooms=1, adults=2, children_ages="none",
                   check_in="2027-03-05", check_out="2027-03-07")
        selection = dict(category="Twin")
        dates = dict(selection, check_in="2027-03-10", check_out="2027-03-12")
        corrected = dict(dates, check_out="2027-03-13", rooms=1, adults=2)
        self.hotel = [
            snapshot(old, "Заявка №1 передана на рассмотрение."),
            snapshot(selection, "Когда планируете заехать?", asked="check_in",
                     allowed=["check_in", "check_out"], forbidden=["05.03.2027", "KGS"]),
            snapshot(dates, "Уточните, пожалуйста, «Номера».", asked="rooms",
                     allowed=["rooms", "adults", "children_ages"]),
            snapshot(corrected, "Если с вами будут дети, сколько лет каждому?",
                     asked="children_ages", allowed=["children_ages"]),
            snapshot(dict(corrected, children_ages="none"),
                     "Демо · Twin. Выезд 13.03.2027. Итого 15\u00a0000 KGS.",
                     must=["Twin", "выезд 13.03.2027", "итого 15 000 KGS"],
                     forbidden=["12.03.2027", "бронь подтверждена"]),
        ]

    def test_independent_snapshots_allow_reset_and_correction(self):
        before = deepcopy(self.hotel)
        self.assertIsNone(evaluate(self.hotel))
        self.assertEqual(before, self.hotel)

    def test_sport_uses_the_same_rules_and_allows_rhetorical_questions(self):
        yoga = dict(service="yoga")
        group = dict(yoga, participants=2)
        steps = [
            snapshot(yoga, "Сколько человек планирует прийти?", asked="participants",
                     allowed=["kind", "participants"]),
            snapshot(group, "Вас интересует разовое посещение или абонемент?",
                     asked="kind", allowed=["kind"]),
            snapshot(dict(group, kind="membership"),
                     "Почему 6 000 KGS? Это за двоих.", must=["за двоих"]),
        ]
        self.assertIsNone(evaluate(steps))
        steps[0]["facts"]["session_id"] = "slot-1"
        self.assertEqual(evaluate(steps), "step 1: facts")

    def test_intermediate_loss_or_unwanted_transfer_fails_even_if_later_fixed(self):
        for index, edits in ((1, {"rooms": 1}), (1, {"contact": "private-marker"}),
                             (3, {"check_out": "2027-03-12"}), (3, {"rooms": True}),
                             (3, {"rooms": 1.0})):
            with self.subTest(index=index, edits=edits):
                steps = deepcopy(self.hotel)
                steps[index]["facts"].update(edits)
                self.assertEqual(evaluate(steps), f"step {index + 1}: facts")
        del self.hotel[2]["facts"]["category"]
        self.hotel[3]["safe"] = False
        self.assertEqual(evaluate(self.hotel), "step 3: facts")

    def test_question_requires_one_allowed_unfilled_field(self):
        for index, edits, reason in (
            (1, dict(asked=None), "missing question"),
            (1, dict(asked="rooms"), "extra question"),
            (1, dict(asked="category", allowed=["category"]), "extra question"),
            (4, dict(asked="adults"), "extra question"),
        ):
            with self.subTest(index=index, edits=edits):
                steps = deepcopy(self.hotel)
                steps[index].update(edits)
                self.assertEqual(evaluate(steps), f"step {index + 1}: {reason}")

    def test_every_required_fragment_and_no_forbidden_claim(self):
        last = self.hotel[-1]
        for piece in ("Twin", "Выезд 13.03.2027", "Итого 15\u00a0000 KGS"):
            changed = dict(last, reply=last["reply"].replace(piece, ""))
            self.assertEqual(evaluate([changed]), "step 1: missing fragment")
        last["reply"] += " БРОНЬ  подтверждена."
        self.assertEqual(evaluate(self.hotel), "step 5: forbidden fragment")

    def test_incomplete_or_unsafe_evidence_cannot_pass(self):
        self.assertEqual(evaluate([]), "step 1: missing step")
        good = self.hotel[0]
        for key in good:
            with self.subTest(missing=key):
                self.assertIsNotNone(evaluate([{k: v for k, v in good.items() if k != key}]))
        for edits in (dict(duplicate=False), dict(duplicate=1), dict(safe=False),
                      dict(safe="yes"), dict(mode="queued"), dict(reply="  "),
                      dict(allowed="rooms"), dict(must=[""]), dict(forbidden=None)):
            with self.subTest(edits=edits):
                self.assertIsNotNone(evaluate([good | edits]))


if __name__ == "__main__":
    main()
