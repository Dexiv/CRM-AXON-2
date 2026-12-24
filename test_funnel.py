import json
import unittest
from copy import deepcopy

from stand import HERE, REPO
from funnel import check_boundary, contract_fields, diagnose, public_fields, reachability

GRAPH = json.loads((HERE / "pipeline.json").read_text(encoding="utf-8-sig"))
PROFILE = json.loads((REPO / "architecture/profiles/hotel.json").read_text(encoding="utf-8"))
ORIGINAL = {"profile": PROFILE, "policy": None, "catalog": {"twin": {"price": "100"}}, "pipeline": GRAPH}


class FunnelBoundary(unittest.TestCase):
    def test_stage_and_transition_edits_are_accepted(self):
        candidate = deepcopy(ORIGINAL)
        candidate["pipeline"]["stages"][1]["title"] = "Обработка"
        candidate["pipeline"]["stages"].insert(2, {"id": "check", "title": "Проверка", "kind": "open"})
        candidate["pipeline"]["transitions"][0]["roles"] = ["admin"]
        check_boundary(ORIGINAL, candidate)

    def test_profile_change_is_refused(self):
        candidate = deepcopy(ORIGINAL)
        candidate["profile"]["title"] = "Другая отрасль"
        with self.assertRaisesRegex(ValueError, "funnel.hidden"):
            check_boundary(ORIGINAL, candidate)

    def test_catalog_change_is_accepted(self):
        candidate = deepcopy(ORIGINAL)
        candidate["catalog"]["twin"]["price"] = "1"
        check_boundary(ORIGINAL, candidate)

    def test_field_edit_is_accepted(self):
        candidate = deepcopy(ORIGINAL)
        candidate["profile"]["fields"][0]["title"] = "Дата заезда"
        candidate["profile"]["fields"].append({"id": "custom_f1", "title": "Пожелания", "type": "text",
                                               "required": [], "max_length": 200})
        check_boundary(ORIGINAL, candidate)

    def test_profile_setting_outside_fields_is_refused(self):
        candidate = deepcopy(ORIGINAL)
        candidate["profile"]["currency"] = "USD"
        with self.assertRaisesRegex(ValueError, "funnel.hidden"):
            check_boundary(ORIGINAL, candidate)

    def test_policy_change_is_refused(self):
        candidate = deepcopy(ORIGINAL)
        candidate["policy"] = {"campaigns": []}
        with self.assertRaisesRegex(ValueError, "funnel.hidden"):
            check_boundary(ORIGINAL, candidate)

    def test_added_section_is_refused(self):
        candidate = {**deepcopy(ORIGINAL), "assistant": {}}
        with self.assertRaisesRegex(ValueError, "funnel.hidden"):
            check_boundary(ORIGINAL, candidate)

    def test_missing_pipeline_is_refused(self):
        candidate = {k: v for k, v in deepcopy(ORIGINAL).items() if k != "pipeline"}
        with self.assertRaisesRegex(ValueError, "pipeline"):
            check_boundary(ORIGINAL, candidate)

    def test_non_object_config_is_refused(self):
        with self.assertRaisesRegex(ValueError, "config"):
            check_boundary(ORIGINAL, ["pipeline"])

    def test_inputs_are_not_mutated(self):
        original, candidate = deepcopy(ORIGINAL), deepcopy(ORIGINAL)
        check_boundary(original, candidate)
        self.assertEqual(original, ORIGINAL)
        self.assertEqual(candidate, ORIGINAL)


class Reachability(unittest.TestCase):
    def test_sound_graph_has_no_dead_ends(self):
        self.assertEqual(reachability(GRAPH), {"unreachable": [], "no_outcome": []})

    def test_isolated_stage_is_unreachable_and_has_no_outcome(self):
        g = deepcopy(GRAPH)
        g["stages"].append({"id": "orphan", "title": "Сирота", "kind": "open"})
        self.assertEqual(reachability(g), {"unreachable": ["orphan"], "no_outcome": ["orphan"]})

    def test_trap_stage_is_reachable_but_has_no_outcome(self):
        g = deepcopy(GRAPH)
        g["stages"].append({"id": "trap", "title": "Ловушка", "kind": "open"})
        g["transitions"].append({"from": "work", "to": "trap", "roles": ["admin"], "fields": [],
                                 "evidence": "none", "reason_required": False})
        self.assertEqual(reachability(g), {"unreachable": [], "no_outcome": ["trap"]})


def passes(code, config):
    return None


def refuses(error):
    def validate(code, config):
        raise ValueError(error)
    return validate


class Diagnose(unittest.TestCase):
    def test_valid_candidate(self):
        result = diagnose("hotel", ORIGINAL, deepcopy(ORIGINAL), passes)
        self.assertTrue(result["ok"])
        self.assertIn("category", {f["id"] for f in result["public_fields"]})

    def test_valid_candidate_reports_its_own_public_fields(self):
        candidate = deepcopy(ORIGINAL)
        index = next(i for i, f in enumerate(candidate["profile"]["fields"]) if f["id"] == "category")
        candidate["profile"]["fields"][index]["values"] = ["Twin", "Double", "Family", "Suite"]
        result = diagnose("hotel", ORIGINAL, candidate, passes)
        category = next(f for f in result["public_fields"] if f["id"] == "category")
        self.assertEqual(category["values"], ["Twin", "Double", "Family", "Suite"])

    def test_custom_fields_stay_private_by_server_rule(self):
        # core.instructions treats "custom" as a protected word, and the v1 validator
        # requires every own field to start with custom_: such fields never reach the funnel.
        candidate = deepcopy(ORIGINAL)
        candidate["profile"]["fields"].append({"id": "custom_f1", "title": "Ранний заезд", "type": "boolean",
                                               "required": []})
        result = diagnose("hotel", ORIGINAL, candidate, passes)
        self.assertNotIn("custom_f1", {f["id"] for f in result["public_fields"]})

    def test_structural_error_names_the_stages(self):
        candidate = deepcopy(ORIGINAL)
        candidate["pipeline"]["stages"].append({"id": "orphan", "title": "Сирота", "kind": "open"})
        result = diagnose("hotel", ORIGINAL, candidate, refuses("pipeline.unreachable"))
        self.assertEqual(result, {"ok": False, "error": "pipeline.unreachable", "stages": ["orphan"]})

    def test_local_error_keeps_the_path(self):
        result = diagnose("hotel", ORIGINAL, deepcopy(ORIGINAL), refuses("pipeline.transitions[3].evidence"))
        self.assertEqual(result, {"ok": False, "error": "pipeline.transitions[3].evidence", "stages": []})

    def test_hidden_change_is_reported_without_validation(self):
        candidate = deepcopy(ORIGINAL)
        candidate["policy"] = {"campaigns": []}
        called = []
        result = diagnose("hotel", ORIGINAL, candidate, lambda c, cfg: called.append(1))
        self.assertEqual(result, {"ok": False, "error": "funnel.hidden", "stages": []})
        self.assertEqual(called, [])


class PublicFields(unittest.TestCase):
    def test_lists_public_inputs_with_types_and_values(self):
        fields = {f["id"]: f for f in public_fields(PROFILE)}
        self.assertEqual(fields["category"], {"id": "category", "title": "Категория", "type": "choice",
                                              "values": ["Twin", "Double", "Family"]})
        self.assertEqual(fields["adults"]["type"], "number")
        self.assertNotIn("contact", fields)



class Contract(unittest.TestCase):
    def test_hotel_system_fields_with_their_minimum_requirements(self):
        c = contract_fields(PROFILE)
        self.assertEqual(c["check_in"], {"type": "date", "required": ["quote", "request", "search"], "optional": False})
        self.assertEqual(c["category"]["required"], [])
        self.assertEqual(c["contact"], {"type": "text", "required": ["request"], "optional": False})
        self.assertTrue(c["guest_count"]["optional"])
        self.assertNotIn("custom_f1", c)

    def test_sport_system_fields(self):
        sport = json.loads((REPO / "architecture/profiles/sport.json").read_text(encoding="utf-8"))
        self.assertEqual(set(contract_fields(sport)), {"service", "kind", "session_id", "participants", "contact"})
        self.assertEqual(contract_fields(sport)["session_id"]["required"], [])


if __name__ == "__main__":
    unittest.main()
