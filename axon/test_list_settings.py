"""Publication checks for optional integer lists on public text fields."""
from django.test import SimpleTestCase

from . import studio
from .core import process
from .extensions import sales


LIMITS = {"min": 0, "max": 99, "max_items": 3}


class IntegerListSettings(SimpleTestCase):
    def setUp(self):
        self.config = process.template("general", "desk")
        self.profile = self.config["profile"]
        self.field = self.profile["fields"][0]
        self.settings = {"instructions": "Уточни значения.", "field_guidance": {}}
        self.config["assistant"] = self.settings

    def validate(self, lists):
        self.settings["integer_lists"] = lists
        studio.validate("desk", self.config)

    def reject(self, lists):
        with self.assertRaisesRegex(ValueError, r"^assistant\.integer_lists"):
            self.validate(lists)

    def test_optional_for_existing_profiles(self):
        studio.validate("desk", self.config)
        self.validate({})
        for name in ("hotel", "sport"):
            with self.subTest(name=name):
                config = sales.template(name, name)
                studio.validate(name, config)
                config["assistant"] = sales.starter_guidance(name)
                config["assistant"].pop("integer_lists", None)
                config["assistant"].pop("review_changes", None)
                studio.validate(name, config)

    def test_only_public_text_fields(self):
        for name in ("missing", "callback", "phone"):
            with self.subTest(name=name):
                self.reject({name: LIMITS})
        self.profile["private"].append("subject")
        self.reject({"subject": LIMITS})
        self.profile["private"].remove("subject")
        self.field["title"] = "Стоимость"
        self.reject({"subject": LIMITS})

    def test_exact_shape(self):
        for value in (None, False, [], "subject"):
            with self.subTest(value=value):
                self.reject(value)
                self.reject({"subject": value})
        for key in LIMITS:
            self.reject({"subject": {k: v for k, v in LIMITS.items() if k != key}})
        self.reject({"subject": {**LIMITS, "separator": ","}})

    def test_integer_bounds_and_types(self):
        for key in LIMITS:
            for value in (True, False, 1.0, "1", None):
                with self.subTest(key=key, value=value):
                    self.reject({"subject": {**LIMITS, key: value}})
        for invalid in ({"min": -1}, {"min": 100}, {"max": 10**9 + 1},
                        {"max_items": 0}, {"max_items": 33}):
            with self.subTest(invalid=invalid):
                self.reject({"subject": {**LIMITS, **invalid}})

    def test_capacity_includes_every_digit_and_comma(self):
        for high, count in ((0, 1), (99, 3), (10**9, 32)):
            with self.subTest(high=high, count=count):
                lists = {"subject": {"min": high, "max": high, "max_items": count}}
                self.field["max_length"] = len(",".join([str(high)] * count))
                self.validate(lists)
                if count > 1:
                    self.field["max_length"] -= 1
                    self.reject(lists)

    def test_alternative_codes_must_each_fit_the_field(self):
        self.field["max_length"] = 8
        self.settings["codes"] = {"subject": ["none", "no_items"]}
        self.validate({"subject": LIMITS})
        self.settings["codes"]["subject"].append("undefined")
        self.reject({"subject": LIMITS})
