import json
import unittest
from copy import deepcopy

from stand import HERE, REPO
from architecture.profiles import validator
from scenarios import check_set, default_set, evaluate

GRAPH = json.loads((HERE / "pipeline.json").read_text(encoding="utf-8-sig"))
PROFILE = json.loads((REPO / "architecture/profiles/hotel.json").read_text(encoding="utf-8"))
VALID = validator.valid_value


def scenario(**changes):
    base = dict(name="Сотрудник · подтверждено", role="employee", facts={"category": "Twin"}, submitted=True,
                pending=False, unresolved=False, disputed=[], expect="success", required=True)
    return {**base, **changes}


def admin_only_completion(graph):
    g = deepcopy(graph)
    for edge in g["transitions"]:
        if edge["to"] == "done" and edge["from"] in ("work", "wait"):
            edge["roles"] = ["admin"]
    return g


class DefaultSet(unittest.TestCase):
    def test_hotel_default_has_two_successes_and_three_blocks_all_required(self):
        s = default_set("hotel")
        self.assertEqual([x["expect"] for x in s], ["success", "success", "blocked", "blocked", "blocked"])
        self.assertTrue(all(x["required"] for x in s))
        self.assertEqual(len({x["name"] for x in s}), 5)
        self.assertEqual(s[0]["facts"], {"category": "Twin"})

    def test_sport_default_uses_the_service_kind(self):
        self.assertEqual(default_set("sport")[0]["facts"], {"kind": "class"})

    def test_default_set_passes_its_own_validation(self):
        self.assertEqual(len(check_set(default_set("hotel"), PROFILE, VALID)), 5)


class CheckSet(unittest.TestCase):
    def test_keeps_a_valid_set(self):
        result = check_set([scenario(), scenario(name="Без подачи", submitted=False, expect="blocked")], PROFILE, VALID)
        self.assertEqual([x["name"] for x in result], ["Сотрудник · подтверждено", "Без подачи"])
        self.assertEqual(result[1]["expect"], "blocked")

    def test_refuses_duplicate_names_ignoring_case_and_spaces(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            check_set([scenario(name="Пример два"), scenario(name="ПРИМЕР  два")], PROFILE, VALID)

    def test_refuses_a_private_fact(self):
        with self.assertRaises(ValueError):
            check_set([scenario(facts={"contact": "guest"})], PROFILE, VALID)

    def test_refuses_an_unknown_expectation_and_a_non_boolean_flag(self):
        with self.assertRaisesRegex(ValueError, "expect"):
            check_set([scenario(expect="maybe")], PROFILE, VALID)
        with self.assertRaisesRegex(ValueError, "required"):
            check_set([scenario(required="yes")], PROFILE, VALID)

    def test_refuses_an_empty_or_oversized_set_and_bad_names(self):
        for bad in ([], [scenario(name=f"Пример {i}") for i in range(65)]):
            with self.assertRaisesRegex(ValueError, "scenarios"):
                check_set(bad, PROFILE, VALID)
        for name in ("", " ", "x" * 81, " отступ"):
            with self.assertRaisesRegex(ValueError, "name"):
                check_set([scenario(name=name)], PROFILE, VALID)

    def test_refuses_unknown_keys(self):
        with self.assertRaises(ValueError):
            check_set([{**scenario(), "extra": 1}], PROFILE, VALID)


class Evaluate(unittest.TestCase):
    def test_default_set_holds_on_the_base_graph(self):
        outcome = evaluate(GRAPH, GRAPH, default_set("hotel"))
        self.assertEqual((outcome["failures"], outcome["warnings"]), ([], []))
        self.assertTrue(all(r["ok"] for r in outcome["results"]))

    def test_losing_a_required_success_is_a_failure(self):
        outcome = evaluate(GRAPH, admin_only_completion(GRAPH), default_set("hotel"))
        self.assertEqual(outcome["failures"], ["Сотрудник · подтверждено"])

    def test_a_changed_route_that_still_succeeds_is_a_warning(self):
        g = deepcopy(GRAPH)
        g["transitions"][3]["roles"] = ["admin"]  # work>done: the employee goes through waiting
        outcome = evaluate(GRAPH, g, default_set("hotel"))
        self.assertEqual(outcome["failures"], [])
        self.assertEqual(outcome["warnings"], ["Сотрудник · подтверждено"])

    def test_losing_a_non_required_success_is_a_warning_not_a_failure(self):
        s = [scenario(required=False)]
        outcome = evaluate(GRAPH, admin_only_completion(GRAPH), s)
        self.assertEqual((outcome["failures"], outcome["warnings"]), ([], ["Сотрудник · подтверждено"]))

    def test_an_expected_block_that_opens_is_a_failure(self):
        s = [scenario(name="Админ не должен завершать", role="admin", expect="blocked")]
        self.assertEqual(evaluate(GRAPH, GRAPH, s)["failures"], ["Админ не должен завершать"])

    def test_a_scenario_incompatible_with_the_draft_profile_fails_when_required(self):
        def refuse(item):
            raise ValueError("facts")
        outcome = evaluate(GRAPH, GRAPH, [scenario(), scenario(name="Второй", required=False)], compatible=refuse)
        self.assertEqual([r["status"] for r in outcome["results"]], ["incompatible", "incompatible"])
        self.assertEqual((outcome["failures"], outcome["warnings"]), (["Сотрудник · подтверждено"], ["Второй"]))


if __name__ == "__main__":
    unittest.main()
