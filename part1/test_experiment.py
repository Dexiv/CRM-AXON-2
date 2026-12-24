import json
import unittest
from copy import deepcopy

from stand import HERE, REPO
from axon import supply
from experiment import TASKS, reference, score

GRAPH = json.loads((HERE / "pipeline.json").read_text(encoding="utf-8-sig"))


def base(code):
    profile = json.loads((REPO / f"architecture/profiles/{code}.json").read_text(encoding="utf-8"))
    policy = json.loads((REPO / "axon/campaigns/sample.json").read_text(encoding="utf-8")) if code == "hotel" else None
    return {"profile": profile, "policy": policy, "catalog": supply.fixtures(code), "pipeline": deepcopy(GRAPH)}


def failed(result):
    return [c["id"] for c in result["checks"] if not c["ok"]]


class Tasks(unittest.TestCase):
    def test_both_tasks_have_ten_checks_of_the_same_structure(self):
        shape = {t: [c["kind"] for c in TASKS[t]["checks"]] for t in TASKS}
        self.assertEqual(set(TASKS), {"A", "B"})
        self.assertEqual(len(shape["A"]), 10)
        self.assertEqual(shape["A"], shape["B"])

    def test_reference_solutions_pass_every_check(self):
        for task in TASKS:
            with self.subTest(task=task):
                result = score(task, reference(task, base(TASKS[task]["code"])))
                self.assertEqual(failed(result), [])
                self.assertEqual(result["share"], 1.0)

    def test_untouched_configuration_passes_only_the_checks_it_already_meets(self):
        self.assertEqual(score("A", base("hotel"))["passed"], 2)
        self.assertEqual(score("B", base("sport"))["passed"], 2)

    def test_reference_solutions_are_accepted_by_the_server_validators(self):
        from architecture.profiles import validator
        from axon.core import pipeline
        for task in TASKS:
            with self.subTest(task=task):
                c = reference(task, base(TASKS[task]["code"]))
                validator.validate(c["profile"])
                pipeline.validate(c["profile"], c["pipeline"])
                supply.validate(c["profile"], c["policy"], c["catalog"])

    def test_reference_does_not_mutate_its_input(self):
        original = base("hotel")
        frozen = json.dumps(original, sort_keys=True)
        reference("A", original)
        self.assertEqual(json.dumps(original, sort_keys=True), frozen)


class SingleOmissions(unittest.TestCase):
    """Each check must notice its own part of the task being left undone."""

    def solved(self):
        return reference("A", base("hotel"))

    def test_price_not_changed(self):
        c = self.solved()
        c["catalog"]["rate-a"]["nightly"] = "5000.00"
        self.assertEqual(failed(score("A", c)), ["C1"])

    def test_waiting_still_completes(self):
        c = self.solved()
        ids = {s["title"]: s["id"] for s in c["pipeline"]["stages"]}
        c["pipeline"]["transitions"].append({"from": ids["Ожидание"], "to": ids["Обработаны"], "roles": ["employee", "admin"],
                                             "fields": [], "evidence": "submitted", "reason_required": False})
        # Family may now finish from waiting, bypassing the payment check, for both roles.
        self.assertEqual(failed(score("A", c)), ["R2", "R3"])

    def test_condition_missing_sends_everyone_the_short_way(self):
        c = self.solved()
        for e in c["pipeline"]["transitions"]:
            e.pop("when", None)
        self.assertEqual(failed(score("A", c)), ["R2", "R3"])

    def test_checking_stage_open_to_employees(self):
        c = self.solved()
        ids = {s["title"]: s["id"] for s in c["pipeline"]["stages"]}
        for e in c["pipeline"]["transitions"]:
            if e["from"] == ids["Проверка оплаты"] and e["to"] == ids["Обработаны"]:
                e["roles"] = ["employee", "admin"]
        self.assertEqual(failed(score("A", c)), ["R2"])

    def test_malformed_configuration_scores_zero_without_crashing(self):
        self.assertEqual(score("A", {"profile": {}, "catalog": {}})["passed"], 0)


if __name__ == "__main__":
    unittest.main()
