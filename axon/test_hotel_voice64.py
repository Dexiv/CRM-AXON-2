"""§3.2.1, 3.2.3–4, 3.2.6. Presentation only, synthetic stay data."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase

from .extensions.hotel_voice import preview_text, published, quote_text, stay_scope


class HotelVoice(TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / "outputs/pilot"
        profile = json.loads((root / "profile51-family.json").read_bytes())
        locale = json.loads((root / "locale-057.json").read_bytes())
        row = profile["catalog"]["family-test"]
        row["translations"] = locale["hotel"]["family-test"]
        self.active = SimpleNamespace(pk=7, digest="v7", config=profile)
        self.calculation = dict(unit="night", amount=row["nightly"], quantity=2, rooms=1,
                                check_in="2026-12-21", check_out="2026-12-23",
                                nights=2, adults=2, children_ages="6")
        item = dict(label=row["label"], terms=row["terms"], total="13400.00")
        self.offer = SimpleNamespace(total=Decimal(item["total"]), currency="KGS",
            evidence=dict(rate_id="family-test", version="7", digest="v7", source="fixture",
                          item=item, calculation=self.calculation))

    def test_estimate_is_not_a_request(self):
        original = deepcopy(self.offer)
        for language, scope, end in (("en", "one child (age 6)", "This is an estimate."),
                                     ("ky", "6 жаштагы бир бала", "Бул алдын ала эсеп."),
                                     ("ru", "один ребёнок (6 лет)", "Это предварительный расчёт.")):
            reply = quote_text(self.offer, language, active=self.active, estimate_only=True, replacement=True)
            for phrase in (scope, "21.12.2026", "23.12.2026", "6 700 KGS", "13 400 KGS"):
                self.assertIn(phrase, reply)
            self.assertTrue(reply.endswith(end))
            self.assertNotIn("?", reply)
            if language == "en":
                self.assertNotRegex(reply, "[А-Яа-я]")
        self.assertEqual(original, self.offer)

    def test_version_bound_terms_and_actions(self):
        self.assertIn("for review", quote_text(self.offer, "en", active=self.active, replacement=True))
        self.assertIn("send the request", quote_text(self.offer, "en", active=self.active))
        self.assertIn("кароого", quote_text(self.offer, "ky", active=self.active, replacement=True))
        self.assertIn("өтүнмөнү", quote_text(self.offer, "ky", active=self.active))
        for pk, digest in ((8, "v7"), (7, "other")):
            self.active.pk, self.active.digest = pk, digest
            reply = quote_text(self.offer, "en", active=self.active)
            self.assertIn(self.offer.evidence["item"]["terms"], reply)
            self.assertNotIn("Per room", reply)

    def test_package_preserves_published_conditions(self):
        self.calculation.update(unit="package", quantity=1, amount="13400.00")
        row = self.active.config["catalog"]["family-test"]
        row["package_terms"] = {"2": "Включён завтрак."}
        row["translations"]["en"].update(terms="Full package.", package_terms={"2": "Breakfast included."})
        self.offer.evidence["item"]["terms"] = "За весь пакет. Включён завтрак."
        reply = quote_text(self.offer, "en", active=self.active)
        self.assertIn("Full package. Breakfast included.", reply)
        self.assertEqual(reply.count("13 400 KGS"), 1)
        del row["translations"]["en"]["package_terms"]
        self.assertIn("Включён завтрак.", quote_text(self.offer, "en", active=self.active))

    def test_ages_remain_ordered_and_scoped(self):
        self.calculation.update(children_ages="11,6")
        for language in ("en", "ky", "ru"):
            self.assertIn("11, 6", stay_scope(self.calculation, language))
        self.calculation.update(children_ages="none")
        self.assertIn("no children", stay_scope(self.calculation, "en"))
        self.assertIn("балдар жок", stay_scope(self.calculation, "ky"))

    def test_duration_preview_distinguishes_hypothetical_stay(self):
        for language, status in (("ru", "Исходные даты сохранил."), ("ky", "Баштапкы күндөр өзгөргөн жок."),
                                 ("en", "Your original dates are unchanged.")):
            _, terms = published(self.offer.evidence, self.active, language)
            reply = preview_text(self.calculation, "13 400 KGS", terms, language)
            self.assertIn(terms, reply)
            self.assertTrue(reply.endswith(status))
            self.assertIn("13 400 KGS", reply)
            self.assertNotIn(terms, preview_text(self.calculation, "13 400 KGS", "", language))
