"""§§3.2.3–3.2.6. Case references affect wording only, never amounts or evidence."""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from . import continuity
from .core.voice41 import price


class PriceVoice49(SimpleTestCase):
    def test_total_and_reference_validation(self):
        for lang in ("ru", "en", "ky"):
            cost = "10,000.25 KGS" if lang == "en" else "10 000,25 KGS"
            prefix = "Demo. " if lang == "en" else "Демо. "
            marker = "#7" if lang == "en" else "№7"
            for brief in (True, False):
                with self.subTest(lang=lang, brief=brief):
                    args = ("total", lang, brief, 7, "10000.25", "KGS")
                    plain = price(*args, single=True, demo=False)
                    self.assertIn(cost, plain)
                    self.assertNotRegex(plain, r"[№#]")
                    self.assertEqual(price(*args, single=True), prefix + plain)
                    self.assertIn(marker, price(*args))
        with self.assertRaises(ValueError):
            price("total", "ru", False, 0, "10000", "KGS", single=True)

    def test_hotel_estimate_and_sport_reduction(self):
        self.assertEqual(price("estimate", "ru", False, 1, 15000, "KGS", delta=5000,
                               edits=[("Выезд", "2026-12-18")], single=True),
                         "Демо. Предварительно выходит 15 000 KGS. Это на 5 000 KGS больше, "
                         "чем в вашей заявке. В этом варианте выезд — 18.12.2026.")
        for lang, field, less, equal, more in (
            ("ru", "число участников", "меньше", "как в вашей заявке", "больше"),
            ("en", "Participants", "less", "the same", "more"),
            ("ky", "Катышуучулардын саны", "арзан", "барабар", "кымбат"),
        ):
            for brief in (True, False):
                for delta, token in ((-500, "−500" if brief else less), (0, equal),
                                     (500, "+500" if brief else more)):
                    with self.subTest(lang=lang, brief=brief, delta=delta):
                        reply = price("estimate", lang, brief, 1, 1500, "KGS", delta=delta,
                                      edits=[("Число участников", 3)], single=True)
                        self.assertNotRegex(reply, r"[№#]")
                        self.assertIn("1,500 KGS" if lang == "en" else "1 500 KGS", reply)
                        self.assertIn(token, reply)
                        self.assertIn(f"{field} — 3.", reply)

    def test_draft_pair_keeps_both_numbers(self):
        for single in (False, True):
            reply = price("compare", "ru", False, 1, 10000, "KGS", child=2,
                          revised=15000, single=single)
            self.assertIn("В заявке №1 было 10 000 KGS, а в черновике №2 выходит 15 000 KGS.", reply)


class ServiceVoice49(SimpleTestCase):
    def test_visible_number_does_not_change_observation(self):
        labels = {"ru": "Гость заселён", "en": "Checked in", "ky": "Жайгашты"}
        config = {"assistant": {"continuity": {"states": {"active": {"labels": labels}}}}}
        chat = SimpleNamespace(version_id=3, version=SimpleNamespace(config=config))
        case = SimpleNamespace(pk="private-case", number=7)
        observation = SimpleNamespace(payload={"state": "active", "revision": 2})
        for lang, label in labels.items():
            for kind in ("service", "again", "both"):
                for row in (observation, None):
                    with self.subTest(lang=lang, kind=kind, verified=bool(row)), \
                            patch.object(continuity, "current", return_value=row) as current:
                        plain, source = continuity.answer(chat, case, kind, lang, single=True)
                        numbered, original = continuity.answer(chat, case, kind, lang)
                        self.assertEqual(original, source)
                        self.assertEqual(source["case"], case.pk)
                        self.assertNotIn(case.pk, plain)
                        self.assertNotRegex(plain, r"[№#]")
                        self.assertIn("#7" if lang == "en" else "№7", numbered)
                        if kind == "again":
                            current.assert_not_called()
                        if kind != "again" and row:
                            self.assertIn(label, plain)
                            self.assertEqual(source["observation"], 2)
                        else:
                            self.assertNotIn(label, plain)
                            self.assertNotIn("observation", source)
