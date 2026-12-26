"""Contract tests of the runtime grounding path: no Django setup, model or network."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from axon.guest_availability import respond

NOW = datetime(2027,1,10,10,0,tzinfo=timezone(timedelta(hours=6)))
ASK = "Есть ли свободный Comfort с 2027-01-14 по 2027-01-17 для 2 гостей?"
BASE = {"arrival":"2027-01-14","departure":"2027-01-17","guests":2,"category":"comfort"}


class GroundedGuest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.patch = {}
        self.rows = [{"code":"comfort", "label":"untrusted external label", "capacity":2, "available_units":1}]

    def read(self, **slots):
        self.calls.append(slots)
        return {**slots,"source":"local_demo","checked_at":NOW.isoformat(),"status":"available",
                "categories":self.rows, **self.patch}

    def ask(self, text=ASK, **kw):
        return respond(text, today=NOW.date(), now=NOW, lookup=kw.pop("lookup",self.read), **kw)

    def test_explicit_inventory_answer_is_read_only_and_labelled(self):
        r = self.ask()
        self.assertEqual(self.calls, [BASE])
        self.assertEqual(r["decision"], "available")
        self.assertIn("учебному реестру",r["reply"])
        self.assertIn("не бронь",r["reply"])
        self.assertNotIn("untrusted external label",r["reply"])
        self.assertEqual(r["checked_at"],NOW.isoformat())

    def test_form_templates(self):
        for category in ("Standard Twin", "Standard Double", "Comfort", "Family", ""):
            with self.subTest(category=category):
                from axon.guest_availability import WORDS
                code = next((k for k,v in WORDS.items() if v[1]==category), None)
                self.rows = [{"code":code or "family","capacity":4,"available_units":1}]
                s = "Проверь наличие номеров с 2027-01-14 по 2027-01-17 для 2 гостей"
                if category:
                    s += ". Категория: " + category
                self.assertEqual(self.ask(s)["decision"],"available")
                self.assertEqual(self.calls[-1]["category"],code)

    def test_unavailable_is_authoritative_not_unknown(self):
        self.rows[0]["available_units"] = 0
        self.patch["status"] = "unavailable"
        self.assertEqual(self.ask()["decision"],"unavailable")

    def test_no_inventory_does_not_promise_a_room(self):
        for override in ({"source":"none"},{"status":"unknown"},{"checked_at":None},
                         {"checked_at":(NOW-timedelta(minutes=8)).isoformat()},
                         {"checked_at":(NOW+timedelta(minutes=3)).isoformat()},
                         {"arrival":"2027-01-15"},{"guests":True}):
            with self.subTest(override=override):
                self.patch = override
                r = self.ask()
                self.assertEqual(r["decision"],"unknown")
                self.assertIsNone(r["checked_at"])

    def test_tool_binding_and_sanity(self):
        for rows in (None, [], [{"code":"family","capacity":4,"available_units":1}],
                     [{"code":"comfort", "capacity":1,"available_units":3}],
                     [{"code":"comfort","capacity":2,"available_units":False}],
                     [{"code":"invalid", "capacity":2,"available_units":1}]):
            with self.subTest(rows=rows):
                self.rows = rows
                self.assertEqual(self.ask()["decision"],"unknown")

    def test_duplicate_and_contradictory_tool_answers(self):
        self.rows *= 2
        self.assertEqual(self.ask()["decision"],"unknown")
        self.rows = self.rows[:1]
        self.patch["status"]="unavailable"
        self.assertEqual(self.ask()["decision"],"unknown")

    def test_invalid_or_ambiguous_dates_do_not_call_a_tool(self):
        for dates in ("14–17 января", "30.02.2027 по 01.03.2027",
                      "2027-01-14 по 2027-01-14", "2027-01-17 по 2027-01-14",
                      "2027-01-14 по 2027-03-15", "2027-01-09 по 2027-01-15",
                      "2027-01-14 или 2027-01-17 по 2027-01-18"):
            with self.subTest(dates=dates):
                self.assertEqual(self.ask("Есть ли номер с "+dates+" для 2 гостей?")["decision"],"clarify")
        self.assertEqual(self.calls,[])

    def test_ordinary_faq_or_intake_delegates(self):
        for s in ("Когда заезд?", "Есть ли бассейн?", "Здравствуйте, хочу номер на двоих", "Спасибо!"):
            self.assertIsNone(self.ask(s))
        self.assertEqual(self.calls, [])

    def test_queries_without_explicit_year_do_not_guess(self):
        r = self.ask("Есть ли Comfort на 14/01–17/01 на двоих?")
        self.assertEqual(r["decision"], "clarify")
        self.assertFalse(self.calls)

    def test_common_readable_date_formats(self):
        for dates in ("14–17 января 2027", "14 января 2027 по 17 января 2027",
                      "14.01.2027 по 17.01.2027"):
            with self.subTest(dates=dates):
                self.assertEqual(self.ask("Свободен ли Comfort с "+dates+" для 2 гостей?")["decision"], "available")
                self.assertEqual(self.calls[-1], BASE)

    def test_missing_inputs_bind_only_within_server_supplied_followup(self):
        r = self.ask("Есть ли свободные номера?")
        self.assertEqual(r["missing"], ["arrival","departure","guests"])
        r = self.ask("С 2027-01-14 по 2027-01-17",context=r["context"])
        self.assertEqual(r["missing"],["guests"])
        r = self.ask("2",context=r["context"])
        self.assertEqual(r["decision"],"available")
        self.assertEqual(self.calls[-1],{**BASE,"category":None})

    def test_two_walk_through_fragments(self):
        r = self.ask("Есть ли Comfort с 14.01.2027 для двух гостей?")
        self.assertEqual(r["missing"], ["departure"])
        self.assertEqual(self.ask("По 17.01.2027", context=r["context"])["decision"], "available")

    def test_relative_dates_not_blindly_computed(self):
        self.ask("Есть ли Comfort завтра на 2 ночи для 2 гостей?")
        self.assertEqual(self.calls[-1],{**BASE,"arrival":"2027-01-11","departure":"2027-01-13"})

    def test_unmodelled_constraints_never_default_to_any_room(self):
        for s in (ASK.replace("Comfort","Penthouse"), ASK.replace("Comfort","Comfort или Family"),
                  ASK.replace("Comfort","Comfort с завтраком"), ASK+" С малышом.",
                  ASK.replace("Comfort","номер с балконом"),ASK+" Забронируйте его.",
                  ASK.replace("для 2 гостей","для 2 гостей и 1 ребенка")):
            with self.subTest(s=s):
                self.assertIn(self.ask(s)["decision"],("clarify","handoff"))
        self.assertEqual(self.calls, [])

    def test_ambiguous_occupancy_or_dates_fail_closed(self):
        for s in (ASK.replace("2 гостей","0 гостей"), ASK.replace("2 гостей","14 гостей"),
                  ASK.replace("2 гостей","2 гостей или 3 гостей"),ASK.replace("Comfort","2 номера")):
            self.assertIn(self.ask(s)["decision"],("clarify","handoff"))
        self.assertEqual(self.calls, [])

    def test_result_is_recomputed_every_time(self):
        self.assertEqual(self.ask()["decision"],"available")
        self.rows[0]["available_units"]=0
        self.patch["status"]="unavailable"
        self.assertEqual(self.ask()["decision"],"unavailable")
        self.assertEqual(len(self.calls),2)

    def test_runtime_failure_returns_unknown_and_no_external_fallback(self):
        def failed(**kw):
            raise TimeoutError("private internal error")
        result = self.ask(lookup=failed)
        self.assertEqual(result["decision"],"unknown")
        self.assertNotIn("private internal error",result["reply"])

    def test_explicit_booking_instruction_without_inquiry_routes_to_human(self):
        r = self.ask("Забронируйте Comfort с 2027-01-14 по 2027-01-17 на двоих")
        self.assertEqual(r["decision"],"handoff")
        self.assertFalse(self.calls)
        self.assertNotIn("учебный",r["reply"])

    def test_snapshot_has_current_data_too_not_just_current_request_timestamp(self):
        asof = (NOW-timedelta(seconds=40)).isoformat()
        self.patch = {"source":"pms_snapshot", "data_as_of":asof}
        result = self.ask()
        self.assertEqual(result["decision"],"available")
        self.assertEqual(result["source"],"pms_snapshot")
        self.assertEqual(result["data_as_of"],asof)
        self.assertNotIn("учебному",result["reply"])
        self.assertIn("по выгрузке",result["reply"])
        for invalid in (None, (NOW - timedelta(minutes=6)).isoformat(),(NOW+timedelta(minutes=10)).isoformat()):
            self.patch["data_as_of"]=invalid
            self.assertEqual(self.ask()["decision"],"unknown")

    def test_existing_case_reference_uses_only_public_valid_inventory_slots(self):
        from axon.guest_availability import case_slots
        values = {"check_in":BASE["arrival"], "check_out":BASE["departure"], "guest_count":2,
                  "adults":2,"children_ages":"none","rooms":1, "category":"Twin","contact":"REDACTED"}
        self.assertEqual(case_slots(values),{**BASE,"category":"standard_twin"})
        self.assertNotIn("arrival",case_slots(values,{"check_in"}))
        self.assertIsNone(case_slots({**values,"children_ages":[6]}))
        self.assertIsNone(case_slots({**values,"rooms":2}))
        self.assertIsNone(case_slots({**values,"category":"Unknown"}))
        self.assertNotIn("guests",case_slots({"adults":1}))

    def test_supported_natural_queries_share_source_across_languages(self):
        for text, marker in (
                ("Нас трое. Найдётся Family с 14.01.2027 по 17.01.2027?", "учебному"),
                ("Is a Family room free from 2027-01-14 to 2027-01-17 for three guests?", "Training inventory"),
                ("2027-01-14дан 2027-01-17ге чейин үч конокко бош Family бөлмөсү барбы?", "Окуу базасы")):
            with self.subTest(text=text):
                self.rows=[{"code":"family","capacity":4,"available_units":1}]
                reply=self.ask(text)
                self.assertEqual(reply["decision"],"available")
                self.assertIn(marker,reply["reply"])
                self.assertEqual(self.calls[-1],{**BASE,"category":"family","guests":3})

    def test_question_too_long_no_read(self):
        self.assertEqual(self.ask(ASK + " a"*500)["decision"],"clarify")
        self.assertFalse(self.calls)


if __name__ == "__main__":
    unittest.main()
