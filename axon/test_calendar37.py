"""Calendar semantics independent of business-specific field names and language."""
from unittest import TestCase
from unittest.mock import patch

from .core import calendar_shift as calendar, post_intent as reader, validation_trace


FIELDS = [{"id":"finish","type":"date","boundary":"end"}, {"id":"other","type":"date"},
          {"id":"begin","type":"date","boundary":"start"}]
FACTS = {"begin":"2028-02-28","finish":"2028-03-01","other":"2027-12-31"}
TEXT = "Сдвиньте на неделю, пожалуйста"
PACKET = dict(fields=FIELDS, cases=[dict(number=3,facts=FACTS)], text=TEXT,
              selected=None, previous=None, today="2027-12-01")


def answer(*changes):
    return dict(intent="change",ask="3",
                changes=[dict(field=k,value=v,evidence=TEXT) for k,v in changes])


class CalendarArithmetic(TestCase):
    def test_week_and_day_units_are_equivalent_across_year(self):
        for delta in ("+1W","+7D"):
            self.assertEqual(calendar.move("2027-12-31", delta),"2028-01-07")
        self.assertEqual(calendar.move("2028-01-01","-1D"),"2027-12-31")

    def test_month_and_leap_boundaries(self):
        self.assertEqual(calendar.move("2028-03-01","-1D"),"2028-02-29")
        self.assertEqual(calendar.move("2027-03-01","-1D"),"2027-02-28")
        self.assertEqual(calendar.move("2027-01-31","+1D"),"2027-02-01")

    def test_arbitrary_keys_and_reversed_schema_order(self):
        result = calendar.project(calendar.PERIOD, "+1D", FIELDS, FACTS)
        self.assertEqual(result, {"begin":"2028-02-29","finish":"2028-03-02"})
        self.assertEqual(FACTS["begin"],"2028-02-28")

    def test_no_implicit_interval(self):
        for fields in (FIELDS[:2], FIELDS+[dict(FIELDS[0],id="extra")],
                       [{"id":k,"type":"date"} for k in FACTS]):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                calendar.project(calendar.PERIOD, "+1D", fields, FACTS)

    def test_impossible_arithmetic_and_noncanonical_dates(self):
        for original,delta in (("0001-01-01","-1D"),("9999-12-31","+1D"),(None,"+1D"),
                               ("2027-02-29","-1D"),("20280101","+1D"),("2028-03-01","+9999999W")):
            with self.subTest(original=original), self.assertRaises(ValueError):
                calendar.move(original,delta)

    def test_never_guess_units_or_apply_zero(self):
        for delta in ("+0D","1D","+01D","+1M","+1Y","-1H","--2D","-2.5W"," +1D","+1D\n"):
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                calendar.move(FACTS["other"],delta)

    def test_conflicting_overlapping_changes_fail_in_either_order(self):
        moves = [(calendar.PERIOD,"+1D"),("begin","+2D")]
        for changes in (moves, moves[::-1], moves[:1]*2):
            with self.assertRaises(ValueError):
                reader.parse(answer(*changes),PACKET)

    def test_equal_calendar_results_can_agree_after_normalization(self):
        readings = [answer((calendar.PERIOD,"+1W")),answer(("finish","+7D"),("begin","+7D"))]
        with patch.object(reader.model_transport,"_invoke",side_effect=readings):
            decision = reader.interpret(PACKET)
        self.assertEqual(decision.patch, {"begin":"2028-03-06","finish":"2028-03-08"})

    def test_shift_cannot_target_a_non_date_field(self):
        with self.assertRaises(ValueError):
            calendar.project("session","+1D",[dict(id="session",type="text")],{"session":"2028-01-01"})

    def test_absolute_iso_cannot_contradict_literal(self):
        text = "2028-04-01"
        data = answer(("finish","2028-04-03"))
        data["changes"][0]["evidence"] = text
        with self.assertRaisesRegex(ValueError,"date_conflict"):
            reader.parse(data,dict(PACKET,text=text))

    def test_model_cannot_repair_a_target_conflict_by_repeated_guessing(self):
        with patch.object(reader.model_transport,"_invoke",return_value=answer(("begin","+1D"))) as invoke:
            decision = reader.interpret(dict(PACKET,text="№4 " + TEXT))
        self.assertEqual(decision.intent,"clarify")
        invoke.assert_called_once()

    def test_last_unconfirmed_candidate_cannot_act(self):
        readings = [answer(),answer(),answer((calendar.PERIOD,"+1W"))]
        with patch.object(reader.model_transport,"_invoke",side_effect=readings):
            result = reader.interpret(PACKET)
        self.assertEqual(result,reader.Reading("staff","validation_exhausted"))

    def test_trace_whitelist_and_bound(self):
        with validation_trace.capture(PACKET) as checks:
            validation_trace.note("primary",TEXT)
            for _ in range(15):
                validation_trace.note("primary","date_shift",["begin"])
        self.assertEqual(reader.diagnostics(checks),[{"phase":"primary","code":"date_shift"}]*8)
