import json
import unittest
from copy import deepcopy

from stand import HERE, REPO
from funnel import check_boundary, diagnose, public_fields, reachability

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

    def test_catalog_change_is_refused(self):
        candidate = deepcopy(ORIGINAL)
        candidate["catalog"]["twin"]["price"] = "1"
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
        self.assertEqual(diagnose("hotel", ORIGINAL, deepcopy(ORIGINAL), passes), {"ok": True})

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
        candidate["catalog"] = {}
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


if __name__ == "__main__":
    unittest.main()
