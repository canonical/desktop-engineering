from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

ACTION_DIR = Path(__file__).resolve().parents[1]
CHECKER = ACTION_DIR / "check_arb_duplicate_keys.py"
ACTION = yaml.safe_load((ACTION_DIR / "action.yaml").read_text())
STEPS = {step["name"]: step for step in ACTION["runs"]["steps"]}
CLEAN_ARB = """{
  "@@locale": "en",
  "title": "Title",
  "@title": {
    "description": "Window title",
    "placeholders": {
      "name": {"type": "String"}
    }
  }
}
"""
DUPLICATE_ARB = """{
  "title": "First",
  "title": "Second"
}
"""


class CheckL10nTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name)

    def write(self, relative, content):
        target = self.repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)

    def run_checker(self):
        return subprocess.run(
            [sys.executable, str(CHECKER)],
            cwd=self.repo,
            text=True,
            capture_output=True,
        )

    def run_step(self, name, **environment):
        step = STEPS[name]
        command = [*step["shell"].replace("{0}", "").split(), "-c", step["run"]]
        return subprocess.run(
            command,
            cwd=self.repo,
            env={
                **os.environ,
                "GITHUB_ACTION_PATH": str(ACTION_DIR),
                **environment,
            },
            text=True,
            capture_output=True,
        )

    def assert_failed_duplicate(self, result, path):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f'{path}:3: duplicate key "title"', result.stdout)

    def test_checker_accepts_clean_fixture(self):
        self.write("l10n/app_en.arb", CLEAN_ARB)
        self.write("packages/widgets/l10n/app_en.arb", CLEAN_ARB)
        result = self.run_checker()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "")

    def test_checker_rejects_duplicate_in_one_file(self):
        self.write("l10n/app_en.arb", DUPLICATE_ARB)
        self.assert_failed_duplicate(self.run_checker(), "l10n/app_en.arb")

    def test_checker_rejects_duplicate_in_nested_package_file(self):
        self.write("packages/widgets/l10n/app_en.arb", DUPLICATE_ARB)
        self.assert_failed_duplicate(
            self.run_checker(),
            "packages/widgets/l10n/app_en.arb",
        )

    def test_checker_tracks_nested_keys_escapes_and_lines(self):
        self.write(
            "l10n/app_en.arb",
            r"""{
  "name": "a value with { braces } and \"quotes\":",
  "first": {"name": "one"},
  "second": [{
    "name": "two",
    "\u006eame"
      : "three"
  }],
  "name": "four"
}""",
        )
        result = self.run_checker()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            [
                'l10n/app_en.arb:6: duplicate key "name"',
                'l10n/app_en.arb:9: duplicate key "name"',
            ],
        )

    def test_checker_accepts_same_key_in_separate_objects(self):
        self.write(
            "l10n/app_en.arb", '{"name": 1, "nested": [{"name": 2}, {"name": 3}]}'
        )
        result = self.run_checker()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_checker_reports_invalid_json_before_scanning(self):
        self.write("l10n/app_en.arb", '{"name": 1,')
        result = self.run_checker()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("l10n/app_en.arb:1: invalid ARB JSON:", result.stderr)

    def test_checker_reports_file_it_cannot_read(self):
        self.write("l10n/app_en.arb", CLEAN_ARB)
        (self.repo / "l10n/app_fr.arb").write_bytes(b"\xff\xfe{\x00")
        result = self.run_checker()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("l10n/app_fr.arb: cannot read:", result.stderr)

    def test_checker_passes_without_arb_files(self):
        result = self.run_checker()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "")

    def test_checker_skips_hidden_and_generated_directories(self):
        self.write("l10n/app_en.arb", CLEAN_ARB)
        for directory in (".hidden", "build", ".dart_tool", ".fvm"):
            self.write(f"{directory}/app_en.arb", DUPLICATE_ARB)
        result = self.run_checker()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "")

    def test_action_step_accepts_clean_fixture(self):
        self.write("l10n/app_en.arb", CLEAN_ARB)
        self.write("packages/widgets/l10n/app_en.arb", CLEAN_ARB)
        result = self.run_step("Check for duplicate .arb keys")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_action_step_rejects_duplicate_fixture(self):
        self.write("l10n/app_en.arb", DUPLICATE_ARB)
        self.assert_failed_duplicate(
            self.run_step("Check for duplicate .arb keys"),
            "l10n/app_en.arb",
        )

    def test_action_step_rejects_nested_package_duplicate(self):
        self.write("packages/widgets/l10n/app_en.arb", DUPLICATE_ARB)
        self.assert_failed_duplicate(
            self.run_step("Check for duplicate .arb keys"),
            "packages/widgets/l10n/app_en.arb",
        )

    def test_duplicate_check_has_no_condition(self):
        self.assertNotIn("if", STEPS["Check for duplicate .arb keys"])

    def test_action_only_uses_files_bundled_with_the_action(self):
        self.assertTrue(CHECKER.is_file())
        self.assertEqual(
            STEPS["Check for duplicate .arb keys"]["run"],
            'python3 "$GITHUB_ACTION_PATH/check_arb_duplicate_keys.py"',
        )

    def test_stale_output_check_is_off_by_default(self):
        self.assertEqual(ACTION["inputs"]["check-stale-generated"]["default"], "false")
        condition = "inputs.check-stale-generated == 'true'"
        self.assertIn(condition, STEPS["Generate localization files"]["if"])
        self.assertIn(
            condition, STEPS["Check generated localization files are up to date"]["if"]
        )

    def test_stale_output_uses_configurable_generate_command(self):
        self.assertEqual(
            ACTION["inputs"]["generate-command"]["default"], "melos gen-l10n"
        )
        result = self.run_step(
            "Generate localization files",
            GENERATE_COMMAND="printf 'generated\\n' > generated.txt",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.repo / "generated.txt").read_text(), "generated\n")

    def test_stale_output_uses_has_diff_with_fail_on_diff(self):
        step = STEPS["Check generated localization files are up to date"]
        self.assertTrue(
            step["uses"].startswith(
                "canonical/desktop-engineering/gh-actions/common/has-diff@",
            ),
        )
        self.assertIs(step["with"]["fail-on-diff"], True)

    def test_readme_documents_weblate_pairing(self):
        readme = (ACTION_DIR / "README.md").read_text().lower()
        self.assertIn("weblate-l10n", readme)
        self.assertIn("pair", readme)

    def test_readme_documents_inputs(self):
        readme = (ACTION_DIR / "README.md").read_text()
        for name in ACTION["inputs"]:
            self.assertIn(f"`{name}`", readme)


if __name__ == "__main__":
    unittest.main()
