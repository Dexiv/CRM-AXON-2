"""Numeric edits must be independent of a profile's vocabulary and field order."""
from unittest import TestCase

from .core import post_intent as reader


def packet(text, original=6, previous=None):
    spec = dict(id="units", type="number", min=-3, max=30)
    cases = [dict(number=7, facts={"units":original}), dict(number=42, facts={"units":10})]
    return dict(text=text, previous=previous, fields=[spec], cases=cases, selected=None)


def edit(value, excerpt, field="units"):
    return dict(intent="change",ask="7",changes=[dict(field=field,value=value,evidence=excerpt)])


class UniversalNumberEdits(TestCase):
    def test_distinguish_set_add_remove(self):
        for value, phrase, expected in (("4","4",4),("+4N","+4",10),("-4N","−4",2),("-1","-1",-1)):
            with self.subTest(value=value):
                result = reader.parse(edit(value, phrase), packet(phrase))
                self.assertEqual(result.patch, {"units":expected})

    def test_typographic_digits_and_multilingual_utterance(self):
        text = "№7, ٣ кошуңуз"
        self.assertEqual(reader.parse(edit("+3N",text),packet(text)).patch,{"units":9})

    def test_reject_more_than_one_step_from_unavailable_base(self):
        for base in (None,True,0.5,"6",31):
            with self.subTest(base=base), self.assertRaises(ValueError):
                reader.parse(edit("-2N","−2"),packet("−2",base))

    def test_noncanonical_values_are_rejected(self):
        for value in ("+0N", "00", "4.0", "2N", "+03N", "-1N ", "1e1", "+4", "+4D", "-0"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                reader.parse(edit(value,"four"),packet("four"))

    def test_unrelated_punctuation_and_inconsistent_signs(self):
        for phrase, excerpt, value in (("−4","−4","+4N"),("+4","+4","4"),("24","4","+4N"),
                                       ("4%","4","4"),("-4","4","4"),("4/5","4","4"),
                                       ("4,5","4","4"),("1–4","4","4"),("#7","7","7")):
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                reader.parse(edit(value,excerpt),packet(phrase))

    def test_single_explicit_scope_is_not_authorization(self):
        data = packet("№7", previous="Which one?")
        result = reader.parse(dict(intent="keep",ask="",changes=[]), data)
        self.assertFalse(result.patch)
        data["selected"] = 42
        with self.assertRaisesRegex(ValueError,"target"):
            reader.parse(dict(intent="cancel",ask="7",changes=[]),data)

    def test_explicit_target_exception_in_valid_set(self):
        data = packet("Keep #42, remove 2 from #7")
        self.assertEqual(reader.parse(edit("-2N","remove 2"),data).patch,{"units":4})

    def test_numeric_date_edit_must_match_magnitude(self):
        data = packet("№7, move by 2 days")
        data["fields"] = [dict(id="due",type="date")]
        data["cases"][0]["facts"]={"due":"2028-02-28"}
        with self.assertRaisesRegex(ValueError,"numeric_conflict"):
            reader.parse(edit("+3D",data["text"],"due"),data)
        self.assertEqual(reader.parse(edit("+2D",data["text"],"due"),data).patch,{"due":"2028-03-01"})
