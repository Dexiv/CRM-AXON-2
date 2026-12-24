import json
import unittest
from copy import deepcopy

from stand import HERE, REPO
from funnel import check_boundary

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


if __name__ == "__main__":
    unittest.main()
