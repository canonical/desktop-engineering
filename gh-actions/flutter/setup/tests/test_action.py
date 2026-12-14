import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


ACTION_PATH = Path(__file__).resolve().parents[1] / "action.yaml"
ACTION = yaml.safe_load(ACTION_PATH.read_text())
STEPS = {step["name"]: step for step in ACTION["runs"]["steps"] if "name" in step}


def pubspec_lock(version):
    return f"""packages:
  melos:
    dependency: "direct dev"
    description:
      name: melos
      sha256: fixture
      url: "https://pub.dev"
    source: hosted
    version: "{version}"
  path:
    dependency: transitive
    description:
      name: path
      sha256: fixture
      url: "https://pub.dev"
    source: hosted
    version: "1.9.0"
sdks:
  dart: ">=3.9.0 <4.0.0"
"""


class ActionTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.home = self.root / "home"
        self.home.mkdir()
        self.environment = {
            **os.environ,
            "HOME": str(self.home),
            "CACHE_ENABLED": "true",
            "FVM_VERSION": "4.3.1",
        }
        self.write(".fvmrc", '{"flutter": "3.50.3"}\n')

    def write(self, filename, content):
        target = self.repo / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)

    def run_step(self, name, environment=None):
        step = STEPS[name]
        self.assertNotIn("${{", step["run"], f"Step '{name}' needs expression interpolation")
        with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as output_handle:
            output_path = Path(output_handle.name)
        with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as path_handle:
            path_file = Path(path_handle.name)
        result = subprocess.run(
            ["bash", "--noprofile", "--norc", "-euo", "pipefail", "-c", step["run"]],
            text=True,
            capture_output=True,
            cwd=self.repo,
            env={
                **self.environment,
                "GITHUB_OUTPUT": str(output_path),
                "GITHUB_PATH": str(path_file),
                **(environment or {}),
            },
        )
        outputs = {}
        for line in output_path.read_text().splitlines():
            key, _, value = line.partition("=")
            outputs[key] = value
        output_path.unlink()
        path_entries = path_file.read_text().splitlines()
        path_file.unlink()
        return result, outputs, path_entries


class DetectionTests(ActionTestCase):
    def test_non_melos_repository_is_skipped(self):
        self.write("pubspec.yaml", "name: fixture\n")

        result, outputs, _ = self.run_step("Detect FVM and Melos")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(outputs["fvm"], "true")
        self.assertEqual(outputs["flutter-version"], "3.50.3")
        self.assertNotIn("melos", outputs)

    def test_legacy_melos_configuration(self):
        self.write("melos.yaml", "packages:\n  - packages/*\n")
        self.write("pubspec.lock", pubspec_lock("6.3.0"))

        result, outputs, _ = self.run_step("Detect FVM and Melos")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(outputs["melos"], "true")
        self.assertEqual(outputs["melos-version"], "6.3.0")
        self.assertEqual(outputs["melos-config"], "legacy")

    def test_workspace_melos_configuration(self):
        self.write("pubspec.yaml", "name: fixture\n\nmelos:\n  useRootAsPackage: true\n")
        self.write("pubspec.lock", pubspec_lock("8.8.0"))

        result, outputs, _ = self.run_step("Detect FVM and Melos")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(outputs["melos"], "true")
        self.assertEqual(outputs["melos-version"], "8.8.0")
        self.assertEqual(outputs["melos-config"], "workspace")

    def test_quoted_top_level_configuration_is_detected(self):
        for key in ('"melos"', "'melos'"):
            with self.subTest(key=key):
                self.write("pubspec.yaml", f"name: fixture\n\n{key}:\n  useRootAsPackage: true\n")
                self.write("pubspec.lock", pubspec_lock("8.8.0"))

                result, outputs, _ = self.run_step("Detect FVM and Melos")

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(outputs["melos-config"], "workspace")

    def test_locked_version_selects_configuration_during_migration(self):
        self.write("melos.yaml", "packages:\n  - packages/*\n")
        self.write("pubspec.yaml", "name: fixture\n\nmelos:\n  useRootAsPackage: true\n")
        self.write("pubspec.lock", pubspec_lock("6.3.0"))

        result, outputs, _ = self.run_step("Detect FVM and Melos")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(outputs["melos-config"], "legacy")

        self.write("pubspec.lock", pubspec_lock("8.8.0"))
        result, outputs, _ = self.run_step("Detect FVM and Melos")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(outputs["melos-config"], "workspace")

    def test_workspace_version_requires_root_pubspec_configuration(self):
        self.write("melos.yaml", "packages:\n  - packages/*\n")
        self.write("pubspec.yaml", "name: fixture\n")
        self.write("pubspec.lock", pubspec_lock("8.8.0"))

        result, _, _ = self.run_step("Detect FVM and Melos")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no top-level melos: configuration", result.stdout)

    def test_legacy_version_requires_melos_yaml(self):
        self.write("pubspec.yaml", "name: fixture\n\nmelos:\n  useRootAsPackage: true\n")
        self.write("pubspec.lock", pubspec_lock("6.3.0"))

        result, _, _ = self.run_step("Detect FVM and Melos")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no melos.yaml", result.stdout)

    def test_missing_lockfile_fails_when_melos_is_detected(self):
        self.write("melos.yaml", "packages:\n  - packages/*\n")

        result, _, _ = self.run_step("Detect FVM and Melos")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No melos entry found in pubspec.lock", result.stdout)

    def test_lockfile_without_melos_entry_fails(self):
        self.write("melos.yaml", "packages:\n  - packages/*\n")
        self.write("pubspec.lock", "packages:\n  path:\n    version: \"1.9.0\"\n")

        result, _, _ = self.run_step("Detect FVM and Melos")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No melos entry found in pubspec.lock", result.stdout)

    def test_nested_or_commented_configuration_is_not_detected(self):
        self.write(
            "pubspec.yaml",
            """name: fixture
# melos:
dev_dependencies:
  melos: ^8.0.0
  other:
    melos:
      enabled: true
""",
        )
        self.write("pubspec.lock", pubspec_lock("8.8.0"))

        result, outputs, _ = self.run_step("Detect FVM and Melos")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("melos", outputs)


class InstallationTests(ActionTestCase):
    def setUp(self):
        super().setUp()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.dart = self.bin / "dart"
        self.dart.write_text(
            """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$DART_LOG"
"""
        )
        self.dart.chmod(0o755)
        self.dart_log = self.root / "dart.log"

    def test_locked_version_is_activated_and_bootstrapped(self):
        for config in ("legacy", "workspace"):
            with self.subTest(config=config):
                self.dart_log.unlink(missing_ok=True)
                result, _, path_entries = self.run_step(
                    "Install Melos",
                    {
                        "PATH": f"{self.bin}:{os.environ['PATH']}",
                        "DART_LOG": str(self.dart_log),
                        "MELOS_VERSION": "8.8.0",
                        "MELOS_CONFIG": config,
                    },
                )

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    self.dart_log.read_text().splitlines(),
                    [
                        "pub global activate melos 8.8.0",
                        "pub global run melos bootstrap --enforce-lockfile",
                    ],
                )
                self.assertEqual(path_entries, [str(self.home / ".pub-cache" / "bin")])
                self.assertIn("Using melos 8.8.0", result.stdout)
                self.assertIn(f"{config} configuration", result.stdout)


if __name__ == "__main__":
    unittest.main()
