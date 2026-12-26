import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
import os
from release_gate import synthetic_environment, synthetic_path, release_source_path, candidate_paths, test_counts


class ReleaseGateTests(unittest.TestCase):
    def test_synthetic_environment_strips_integration_and_auth_overrides(self):
        original = {"PATH": "local", "PYTHONPATH": "unsafe", "Gemini_API_KEY": "synthetic",
                    "AXON_DB": "production-name-test", "DJANGO_SETTINGS_MODULE": "unsafe",
                    "PGPASSWORD": "test", "DATABASE_URL": "test", "LAB_EXPERIMENT": "B",
                    "PART1_VERIFY_ONLY": "p5", "TEAM_PASSWORD": "test", "MODEL_TRACE": "1",
                    "TELEGRAM_BOT_TOKEN": "test", "GIT_DIR": "unrelated", "UV_OFFLINE": "0"}
        clean = synthetic_environment(original)
        self.assertEqual(clean, {"PATH": "local", "UV_OFFLINE": "1",
                                 "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(original["UV_OFFLINE"], "0")

    def test_copy_allowlist(self):
        for name in ("manage.py", "requirements.txt", "part1/Start.cmd",
                     "part1/dist/index.html", "part1/dist/assets/bundle.js",
                     "architecture/profiles/hotel.json", "axon/models.py", "tools/local.py"):
            with self.subTest(name=name):
                self.assertTrue(synthetic_path(name))
        for name in (".env", "part1/.env.stand", "part1/.ENV.foo", ".claude/work.json",
                     "part1/results/model-trace.jsonl", "part1/checks/customer.png",
                     "part1/research/prompt.json", "part1/docs/private.json", "axon/private.pem",
                     "axon/local.sqlite", "part1/deploy/channels.env.example",
                     "../outside.py", "/absolute.py", "C:/absolute.py",
                     "part1/../outside.py", "part1\\outside.py", "other/x.py"):
            with self.subTest(name=name):
                self.assertFalse(synthetic_path(name))


    def test_fingerprint_covers_deploy_and_research_only_inputs(self):
        for name in ("part1/deploy/Dockerfile", "part1/deploy/.env.example", "part1/deploy/nginx/axon.conf.template",
                     "part1/research/concierge/corpus.json", "part1/research/availability/benchmark.py",
                     "tests/test_core.py"):
            self.assertTrue(release_source_path(name), name)
            self.assertFalse(synthetic_path(name), name)
        for name in ("part1/research/concierge/results.json", "part1/research/concierge/gemini-live-smoke.json",
                     "part1/deploy/.env", "part1/dist/index.html", "part1/results/ops-report.json"):
            self.assertFalse(release_source_path(name), name)
        self.assertFalse(synthetic_path("part1/folder" + chr(92) + "host.py"))
        self.assertFalse(synthetic_path("part1//host.py"))
        self.assertFalse(synthetic_path("part1/./host.py"))


    def test_restored_no_git_project_can_be_checked_without_private_walk(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("axon/models.py", "part1/Start.cmd", "part1/.env.stand",
                         "part1/node_modules/something.js", "part1/results/private.json",
                         ".claude/private.json", "part1/deploy/docker-compose.yml"):
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("synthetic-test", encoding="utf8")
            head, names = candidate_paths(root, synthetic_environment(os.environ))
            self.assertIsNone(head)
            self.assertEqual({n for n in names if synthetic_path(n) and (root/n).is_file()},
                             {"axon/models.py", "part1/Start.cmd"})
            self.assertIn("part1/deploy/docker-compose.yml", names)
            self.assertNotIn("part1/node_modules/something.js", names)
            self.assertNotIn("part1/results/private.json", names)
            self.assertNotIn(".claude/private.json", names)


    def test_only_bounded_counts_recorded_not_sensitive_runner_output(self):
        result = test_counts("provider raw message PRIVATE MARKER\nRan 1945 tests in 471.329s\nOK\n"
                             "  Tests 294 passed (294)\nnot a count 321")
        self.assertEqual(result, {"unittest_ran": 1945, "vitest_passed": 294})
        self.assertNotIn("PRIVATE", str(result))


if __name__ == "__main__":
    unittest.main()
