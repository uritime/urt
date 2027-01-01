"""Synthetic CoTutorial output. These tests do not claim a run of the real CLI."""
from copy import deepcopy
import json
import unittest

from urt_artifact_graph import recipes


class NativeOutput(unittest.TestCase):
    def setUp(self):
        self.recipes = recipes.load_recipes()
        self.raw = self.recipes["05-cache.cotutorial.md"]
        self.output = self.native(self.raw)

    def native(self, raw):
        plan = deepcopy(recipes._plan(raw.decode()))
        for step in plan["steps"]:
            step.update(actions=[], triggers=[], bang_commands=[], status="pending")
        results = {step["id"]: dict(status="passed", probe="file_contains", path=step["probe"]["path"])
                   for step in plan["steps"]}
        return dict(tutorial=dict(plan, plan_hash="a"), run=dict(
            tutorial_id=plan["id"], plan_hash="a", overall_status="completed", step_results=results))

    def status(self, output=None, *, code=0):
        text = output if isinstance(output, str) else json.dumps(self.output if output is None else output)
        value = recipes.check_native(self.raw, returncode=code, output=text)
        return value["status"], value["reason"]

    def test_complete_output_of_each_recipe_passes(self):
        self.assertEqual(len(self.recipes), 10)
        for name, raw in self.recipes.items():
            with self.subTest(name=name):
                value = recipes.check_native(raw, returncode=0, output=json.dumps(self.native(raw)))
                self.assertEqual(value["status"], "PASS")

    def test_missing_cli_is_not_run_and_failed_process_is_fail(self):
        self.assertEqual(self.status(code=None), ("NOT_RUN", "native-cli-unavailable"))
        for code in (1, -1, False):
            self.assertEqual(self.status(code=code), ("FAIL", "native-exit"))

    def test_zero_exit_with_empty_or_ambiguous_output_is_fail(self):
        for output in ("", "{}", "[]", "null", '{"run": {}, "run": {}}', '{"tutorial": [], "run": {}}'):
            with self.subTest(output=output):
                self.assertEqual(self.status(output), ("FAIL", "native-output"))

    def test_zero_exit_with_foreign_or_incomplete_output_is_fail(self):
        def first(value):
            return next(iter(value["run"]["step_results"].values()))

        other = self.native(self.recipes["06-evidence.cotutorial.md"])
        self.assertEqual(self.status(other), ("FAIL", "native-identity"))
        for change, reason in (
                (lambda v: v["run"].update(plan_hash="b"), "native-identity"),
                (lambda v: v["tutorial"]["steps"].pop(), "native-plan"),
                (lambda v: v["tutorial"]["steps"][0].update(kind="run"), "native-plan"),
                (lambda v: v["tutorial"]["steps"][0].update(requires_grant=0), "native-plan"),
                (lambda v: v["tutorial"]["steps"][0]["actions"].append("true"), "native-plan"),
                (lambda v: v["run"].update(overall_status="failed"), "native-incomplete"),
                (lambda v: v["run"]["step_results"].popitem(), "native-incomplete"),
                (lambda v: first(v).update(status="skipped"), "native-probe"),
                (lambda v: first(v).update(path="checks/06-evidence.json"), "native-probe")):
            with self.subTest(reason=reason):
                value = deepcopy(self.output)
                change(value)
                self.assertEqual(self.status(value), ("FAIL", reason))


if __name__ == "__main__":
    unittest.main()
