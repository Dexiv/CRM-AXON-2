"""3.2.3–3.2.6. Checked amounts and public inputs only, without a database or a model."""
from decimal import Decimal
from unittest import TestCase

from axon.core.voice41 import details, price


class Voice41Tests(TestCase):
    def test_label_resource_and_non_demo_source(self):
        self.assertEqual(details("en", [("Заезд", "2027-03-01"), ("Выезд", "2027-03-03")]),
                         " Check-in — 2027-03-01, Check-out — 2027-03-03.")
        self.assertEqual(details("ky", [("Число участников", 3)]), " Катышуучулардын саны — 3.")
        for lang in ("ru", "en", "ky"):
            demo = price("total", lang, False, 1, "4000", "KGS")
            self.assertEqual(price("total", lang, False, 1, "4000", "KGS", demo=False), demo[6:])

    def test_locale_and_brevity_keep_correct_source_and_precision(self):
        for lang, marker, original, revised, diff in (
                ("ru", "Демо. ", "12 000,035", "13 500,04", "1 500,005"),
                ("ky", "Демо. ", "12 000,035", "13 500,04", "1 500,005"),
                ("en", "Demo. ", "12,000.035", "13,500.04", "1,500.005")):
            for kind in ("total", "draft", "compare", "estimate"):
                with self.subTest(lang=lang, kind=kind):
                    args = {}
                    if kind in ("compare", "draft"):
                        args.update(child=9, revised=Decimal("13500.04"))
                    if kind == "estimate":
                        args.update(delta="-1500.005", edits=[("Выезд", "2027-03-06")])
                    normal, short = [price(kind, lang, brief, 7, "12000.0350", "USD", **args)
                                     for brief in (False, True)]
                    self.assertLess(len(short), len(normal))
                    for reply in (normal, short):
                        self.assertTrue(reply.startswith(marker))
                        difference_only = kind == "compare" and reply == short
                        self.assertEqual(original + " USD" in reply, kind != "draft" and not difference_only)
                        self.assertEqual(revised + " USD" in reply, kind in ("compare", "draft") and not difference_only)
                        self.assertEqual(diff + " USD" in reply, kind in ("compare", "estimate"))
                        if kind == "estimate":
                            self.assertIn("06.03.2027" if lang == "ru" else "2027-03-06", reply)

    def test_hotel_and_sport(self):
        self.assertEqual(price("compare", "ru", False, 1, "10000", "KGS", child=2, revised="5000"),
                         "Демо. На 5 000 KGS дешевле. В заявке №1 было 10 000 KGS, "
                         "а в черновике №2 выходит 5 000 KGS.")
        self.assertEqual(price("estimate", "ru", False, 1, 15000, "KGS", delta=6000,
                               edits=[("Число участников", 5)]),
                         "Демо. Предварительно выходит 15 000 KGS. Это на 6 000 KGS больше, "
                         "чем в заявке №1. В этом варианте число участников — 5.")

    def test_unknown_title_does_not_imply_a_field_or_echo_prose(self):
        for lang in ("en","ky"):
            reply = price("estimate", lang, False, 1, 120, "USD", delta="0.0",
                          edits=[("Нестандартное поле", 7), ("Выезд", "2027-02-30"),
                                 ("Заезд", "booked for free"), ("Число участников", True)])
            self.assertTrue(reply.endswith("Нестандартное поле — 7."))
            self.assertEqual(details(lang,[("Ширина",2),("Длина",5)])," Ширина — 2, Длина — 5.")
            for text in ("2027", "booked", "True"):
                self.assertNotIn(text, reply)

    def test_zero_and_direction(self):
        for lang, words in (("ru", ("дешевле", "прежней", "дороже")),
                            ("en", ("less", "unchanged", "more")),
                            ("ky", ("арзан", "өзгөргөн жок", "кымбат"))):
            for revised, word in enumerate(words):
                result = price("compare", lang, False, 3, 1, "KGS", child=5, revised=revised)
                self.assertIn(word, result.split(". ")[1])
            self.assertIn("−1 KGS", price("estimate", lang, True, 3, 0, "KGS", delta=-1))

    def test_reject_missing_evidence_and_unbounded_options(self):
        for kind, language, kw in (("draft", "en", {"child": 2}), ("compare", "ky", {"revised": 1}),
                                   ("estimate", "ru", {}), ("total", "unknown", {}), ("text", "ru", {})):
            with self.assertRaises(ValueError):
                price(kind, language, False, 1, "10", "KGS", **kw)
