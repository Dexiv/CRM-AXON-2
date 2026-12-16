"""Cross-industry invariants for a correction, its active branch and the CRM receipt."""
from copy import deepcopy
from itertools import combinations, product

from django.test import SimpleTestCase, TestCase, override_settings

from .core import process
from .models import Audit, Submission
from .test_api import BASE, Lab, command, post
from .test_prompt_rehearsal import answer


def config():
    return {"profile": {
        "schema_version": 2, "id": "test_flow", "title": "Консультации",
        "fields": [
            {"id": "location", "title": "Филиал", "type": "choice", "values": ["Центр", "Парк"]},
            {"id": "room", "title": "Зал", "type": "text", "max_length": 20},
            {"id": "day", "title": "Дата", "type": "date"},
            {"id": "people", "title": "Количество", "type": "number", "min": 1, "max": 6},
            {"id": "extra", "title": "Дополнение", "type": "boolean"},
            {"id": "line", "title": "Адрес", "type": "text", "max_length": 80}],
        "private": ["line"],
        "steps": [
            {"id": "main", "when": None, "fields": ["location", "room", "day", "people", "extra"]},
            {"id": "more", "when": {"field": "extra", "equals": True}, "fields": ["line"]}],
        "reset_on_change": {"room": ["location"], "day": ["room"], "line": ["location"]}},
        "assistant": {"instructions": "Уточни заявку.", "field_guidance": {}}}


OLD = dict(location="Центр", room="Большой", day="2027-02-10", people=3, extra=True, line="Синтетика")


class ResetRules(SimpleTestCase):
    def test_reject_unknown_cycles_private_sources_and_unrelated_branches(self):
        for rules in (False, None, [], {"room": "location"}, {"room": []}, {"room": [None]},
                      {"room": [[]]}, {"missing": ["room"]}, {"room": ["missing"]},
                      {"room": ["location"] * 2}, {"day": ["day"]}, {"room": ["day"], "day": ["room"]}):
            data = config()
            data["profile"]["reset_on_change"] = rules
            with self.subTest(rules=rules), self.assertRaisesRegex(ValueError, "reset_on_change"):
                process.validate("test_flow", data)
        data = config()
        profile = data["profile"]
        profile["fields"].append(dict(id="other", type="boolean", title="Уточнить"))
        profile["steps"].append(dict(id="opposite", fields=["other"], when=dict(field="extra", equals=False)))
        profile["reset_on_change"]["other"] = ["line"]
        with self.assertRaisesRegex(ValueError, "reset_on_change.sources"):
            process.validate("test_flow", data)
        profile["private"] = []
        with self.assertRaisesRegex(ValueError, "reset_on_change.branch"):
            process.validate("test_flow", data)

    def test_first_mention_and_exact_repeat_do_not_forget_volunteered_details(self):
        profile = config()["profile"]
        state = process.correct(profile, process.start(profile), {"day": OLD["day"], "people": 3})
        for patch in ({"location": "Центр"}, {"room": "Большой"}, {"location": "Центр"}):
            state = process.correct(profile, state, patch)
            self.assertEqual(state.facts["day"], OLD["day"])
        cleared = process.correct(profile, state, {"location": None})
        self.assertEqual(cleared.facts, {"people": 3})
        self.assertEqual(state.facts["location"], "Центр")

    def test_retracting_a_condition_prunes_all_descendants_without_resurrection(self):
        data = config()
        profile = data["profile"]
        profile["reset_on_change"]["extra"] = ["day"]
        process.validate("test_flow", data)
        old = process.correct(profile, process.start(profile), OLD)
        new = process.correct(profile, old, {"room": "Малый"})
        self.assertEqual(new.facts, {"location": "Центр", "room": "Малый", "people": 3})
        back = process.correct(profile, new, {"room": "Большой", "day": OLD["day"], "extra": True})
        self.assertEqual(process.next_step(profile, back)["missing"], ["line"])
        with self.assertRaisesRegex(ValueError, "inactive_field"):
            process.correct(profile, old, {"room": "Малый", "line": OLD["line"]})
        self.assertEqual(old.facts, OLD)

    def test_all_four_field_forward_graphs_against_independent_reachability(self):
        # Reference computes a fixed point over edges, independent of the one-pass reducer.
        names = list("abcd")
        pairs = list(combinations(names, 2))
        profile = dict(id="test_flow", schema_version=2, title="Тест", private=[],
                       fields=[dict(id=k, type="boolean", title="Поле " + k) for k in names],
                       steps=[dict(id="all", fields=names, when=None)])
        original = {key: True for key in names}
        for mask in product([False, True], repeat=len(pairs)):
            edges = {pair for pair, enabled in zip(pairs, mask) if enabled}
            rules = {}
            for src, dst in edges:
                rules.setdefault(dst, []).append(src)
            profile["reset_on_change"] = rules
            process.validate("test_flow", {"profile": profile})
            ready = process.correct(profile, process.start(profile), original)
            for root in names:
                affected = {root}
                for _ in names:
                    affected |= {dst for src, dst in edges if src in affected}
                for explicit in names:
                    patch = {explicit: True, root: False}
                    expected = {k: True for k in names if k not in affected} | patch
                    for items in (patch.items(), reversed(patch.items())):
                        state = process.correct(profile, ready, dict(items))
                        self.assertEqual(state.facts, expected, (edges, patch))
                        self.assertEqual(state.stage == "review", len(expected) == 4)


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class CorrectionFlow(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.url = BASE + "/profiles/test_flow"
        for data in [dict(action="create", template="general", revision=0),
                     dict(action="save", config=config(), revision=1),
                     dict(action="publish", revision=2)]:
            response = post(self.admin, self.url, data)
            self.assertEqual(response.status_code, 200, response.content)
        self.open("test_flow")

    def test_real_form_correction_replay_audit_and_version_pin(self):
        initial = self.send(command("update", fields=OLD, revision=0))
        edited = deepcopy(config())
        del edited["profile"]["reset_on_change"]
        self.assertEqual(post(self.admin, self.url, dict(action="save", revision=3, config=edited)).status_code, 200)
        self.assertEqual(post(self.admin, self.url, dict(action="publish", revision=4)).status_code, 200)
        event = command("update", fields={"location": "Парк"}, revision=initial["revision"])
        result = self.send(event)
        self.assertEqual(result["version"], 1)
        self.assertEqual(result["fields"], dict(location="Парк", people=3, extra=True))
        self.assertEqual(result["missing"], ["room", "day"])
        audit = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        self.assertEqual(audit["invalidated_fields"], ["day", "room"])
        self.assertNotIn(OLD["line"], str(audit))
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.guest.get(self.path).json()["fields"], result["fields"])
        self.send(command("submit", revision=result["revision"]), 409)
        self.send(command("submit", revision=initial["revision"]), 409)
        self.assertFalse(Submission.objects.exists())
        self.open("test_flow")
        self.send(command("update", fields=OLD, revision=0))
        new = self.send(command("update", fields={"location": "Парк"}, revision=1))
        self.assertEqual(new["stage"], "review")
        self.assertEqual(new["version"], 2)

    def test_model_path_retains_only_explicit_replacements_and_unrelated_values(self):
        data = dict(action="test_chat", revision=3,
                    messages=["Центр Большой 2027-02-10 трое без дополнения", "Теперь Парк Малый"],
                    proposals=[answer(("location", "Центр", "Центр"), ("room", "Большой", "Большой"),
                                      ("day", "2027-02-10", "2027-02-10"), ("people", 3, "трое"),
                                      ("extra", "false", "без дополнения")),
                               answer(("location", "Парк", "Парк"), ("room", "Малый", "Малый"))])
        response = post(self.admin, self.url, data)
        self.assertEqual(response.status_code, 200, response.content)
        first, second = response.json()["steps"]
        self.assertEqual(first["stage"], "review")
        self.assertEqual(second["asked"], "day")
        self.assertEqual(second["fields"], dict(location="Парк", room="Малый", people=3, extra=False))
