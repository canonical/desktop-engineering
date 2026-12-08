"""Black-box tests for scripts/verify.sh."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "flutter" / "repo-files" / "scripts" / "verify.sh"
HINT = "run `fvm install`, then `melos bootstrap`, from the repo root"
SCRIPTS = Path(__file__).resolve().parents[2] / "flutter" / "repo-files" / "scripts"
CHECKER = SCRIPTS / "check_arb_duplicate_keys.py"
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
STUB = r"""#!/usr/bin/env bash
tool=$(basename "$0")
{ printf '%s\t%s' "$PWD" "$tool"; printf '\t%s' "$@"; printf '\n'; } >>"${FAKE_LOG:?}"
if [[ $tool == fvm ]]; then
  exec "$@"
fi
fail() { printf '%s\n' "${FAKE_FAILURE_MARKER:-fake tool failure}"; exit "$1"; }
if [[ $tool == dart && ${1:-} == analyze ]]; then
  [[ ${FAKE_ANALYZE_EXIT:-0} == 0 ]] || fail "$FAKE_ANALYZE_EXIT"
fi
if [[ $tool == flutter && ${1:-} == test ]]; then
  [[ ${FAKE_TEST_EXIT:-0} == 0 ]] || fail "$FAKE_TEST_EXIT"
fi
exit 0
"""


class VerifyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.calls = self.root / "calls.log"
        self.calls.touch()
        for tool in ("dart", "flutter", "fvm"):
            executable = self.bin / tool
            executable.write_text(STUB)
            executable.chmod(0o755)
        self.environment = {
            **os.environ,
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "FAKE_LOG": str(self.calls),
            "HOME": str(self.root),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")

    # --- Fixtures ---------------------------------------------------------

    def git(self, *arguments):
        return subprocess.check_output(
            ["git", *arguments], cwd=self.repo, env=self.environment, stderr=subprocess.PIPE,
        ).decode().strip()

    def write(self, relative, content=""):
        target = self.repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        return target

    def package(self, relative, *, bootstrap=True):
        prefix = Path(relative)
        name = prefix.name if prefix != Path(".") else "root"
        self.write(prefix / "pubspec.yaml", f"name: {name}\n")
        self.write(prefix / "lib" / "main.dart", "void main() {}\n")
        self.write(prefix / "test" / "main_test.dart", "void main() {}\n")
        if bootstrap:
            self.write(prefix / ".dart_tool" / "package_config.json", "{}\n")

    def install_verify(self):
        destination = self.repo / "scripts" / "verify.sh"
        destination.parent.mkdir(parents=True, exist_ok=True)
        for source in (SCRIPT, CHECKER):
            target = destination.parent / source.name
            shutil.copyfile(source, target)
            target.chmod(0o755)

    def commit(self, message="fixture"):
        self.git("add", "-A")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def single_package(self, *, fvm=False):
        self.package(Path("."))
        if fvm:
            self.write(".fvmrc", '{"flutter": "3.47.6"}\n')
            self.write(".fvm/flutter_sdk", "")
        self.install_verify()
        return self.commit()

    def single_with_conf(self, conf):
        self.package(Path("."))
        self.write("scripts/verify.conf", conf)
        self.install_verify()
        return self.commit()

    def melos_packages(self, names=("alpha", "beta")):
        # A Melos root has a pubspec.yaml but no lib/, bin/ or test/ of its own.
        self.write("melos.yaml", "name: workspace\npackages:\n  - packages/**\n")
        self.write("pubspec.yaml", "name: root\n")
        self.write(".dart_tool/package_config.json", "{}\n")
        for name in names:
            self.package(Path("packages") / name)
        self.install_verify()
        return self.commit()

    def path_without(self, *hidden):
        """PATH with stubs for the named tools removed and no other copies."""
        directory = self.root / "toolchain"
        directory.mkdir(exist_ok=True)
        for stale in directory.iterdir():
            stale.unlink()
        for tool in ("dart", "flutter", "fvm"):
            if tool not in hidden:
                executable = directory / tool
                executable.write_text(STUB)
                executable.chmod(0o755)
        entries = [str(directory)]
        for entry in os.environ["PATH"].split(os.pathsep):
            if all(not (Path(entry) / tool).exists() for tool in hidden):
                entries.append(entry)
        return os.pathsep.join(entries)

    # --- Running and reading results --------------------------------------

    def run_verify(self, *arguments, **environment):
        return subprocess.run(
            ["bash", str(self.repo / "scripts" / "verify.sh"), *arguments],
            cwd=self.repo, env={**self.environment, **environment},
            text=True, capture_output=True,
        )

    def invocations(self):
        entries = []
        for line in self.calls.read_text().splitlines():
            cwd, tool, *arguments = line.split("\t")
            entries.append((Path(cwd).resolve(), tool, arguments))
        return entries

    def calls_for(self, tool, argument=None):
        return [
            (cwd, arguments) for cwd, called, arguments in self.invocations()
            if called == tool and (argument is None or arguments[:1] == [argument])
        ]

    def assert_status(self, result, stage, status):
        self.assertRegex(result.stdout, rf"(?m)^{stage}:\s+{status}")

    def assert_stages(self, result, **statuses):
        for stage, status in statuses.items():
            self.assert_status(result, stage, status)

    def assert_passes(self, result, *stages):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for stage in stages:
            self.assert_status(result, stage, "pass")

    def assert_env_failure(self, result, message):
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(message, result.stderr)
        self.assertIn(HINT, result.stderr)

    # --- Tests ------------------------------------------------------------

    def test_clean_run_passes_without_writing(self):
        self.single_package()
        before = self.git("status", "--porcelain")
        result = self.run_verify("--all")
        self.assert_passes(result, "format", "analyze", "tests")
        self.assertNotIn("Hints:", result.stdout)
        self.assertIn("Integration tests are not run; see CONTRIBUTING.md.", result.stdout)
        self.assertEqual(
            [(tool, arguments[0]) for _, tool, arguments in self.invocations()],
            [("dart", "format"), ("dart", "analyze"), ("flutter", "test")],
        )
        self.assertEqual(self.git("status", "--porcelain"), before)

    def test_fvm_routes_dart_and_flutter(self):
        self.single_package(fvm=True)
        result = self.run_verify("--all")
        self.assert_passes(result, "format", "analyze", "tests")
        fvm_calls = [arguments for _, arguments in self.calls_for("fvm")]
        self.assertIn(["dart", "analyze", "--fatal-infos", "."], fvm_calls)
        self.assertIn(["flutter", "test", "--no-pub", "-r", "failures-only"], fvm_calls)

    def test_failure_exits_one_and_prints_hints(self):
        self.single_with_conf('VERIFY_GENERATE_CMDS=("melos generate")\n')
        result = self.run_verify("--all", FAKE_ANALYZE_EXIT="1", FAKE_FAILURE_MARKER="MARKER")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assert_stages(result, format="pass", analyze="fail", tests="pass")
        self.assertIn("dart fix --apply", result.stdout)
        self.assertIn("melos generate", result.stdout)
        self.assertGreater(result.stdout.index("MARKER"), result.stdout.index("tests:"))
        self.assertLess(result.stdout.index("MARKER"), result.stdout.index("Hints:"))

    def test_test_failure_exits_one_and_reports_stages(self):
        self.single_package()
        result = self.run_verify("--all", FAKE_TEST_EXIT="1")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assert_stages(result, format="pass", analyze="pass", tests="fail")

    def test_environment_problem_exits_two_with_hint(self):
        self.package(Path("."), bootstrap=False)
        self.install_verify()
        self.commit()
        result = self.run_verify("--all")
        self.assert_env_failure(result, "is not bootstrapped")

    def test_missing_environment_pieces_exit_two_with_hint(self):
        self.install_verify()
        with self.subTest("no package"):
            result = self.run_verify("--all")
            self.assert_env_failure(result, "no pubspec.yaml found")

        self.package(Path("."))
        with self.subTest("missing tool"):
            result = self.run_verify("--all", PATH=self.path_without("flutter"))
            self.assert_env_failure(result, "missing tool: flutter")

        self.write(".fvmrc", '{"flutter": "3.47.6"}\n')
        with self.subTest("missing sdk link"):
            result = self.run_verify("--all")
            self.assert_env_failure(result, "missing .fvm SDK link")

        self.write(".fvm/flutter_sdk", "")
        with self.subTest("missing fvm"):
            result = self.run_verify("--all", PATH=self.path_without("fvm"))
            self.assert_env_failure(result, "missing tool: fvm")

    def test_base_fallbacks_compare_against_head(self):
        self.single_package()
        branch = self.git("rev-parse", "--abbrev-ref", "HEAD")
        self.write("lib/main.dart", "void main() { changed(); }\n")

        with self.subTest("unresolvable base"):
            result = self.run_verify(VERIFY_BASE="does-not-exist")
            self.assert_passes(result, "tests")
            self.assertIn(
                "verify: does-not-exist not found, using changes against HEAD", result.stdout,
            )
            self.assertEqual(len(self.calls_for("flutter", "test")), 1)

        self.commit("changed")
        self.git("checkout", "-q", "--orphan", "other")
        self.git("commit", "-qm", "orphan")
        self.git("checkout", "-q", branch)
        self.write("lib/main.dart", "void main() { again(); }\n")
        self.calls.write_text("")

        with self.subTest("no merge base"):
            result = self.run_verify(VERIFY_BASE="other")
            self.assert_passes(result, "tests")
            self.assertIn(
                "verify: no merge-base with other, using changes against HEAD", result.stdout,
            )
            self.assertEqual(len(self.calls_for("flutter", "test")), 1)

    def test_nested_package_is_analysed_per_directory(self):
        parent = Path("packages/alpha")
        child = parent / "tool" / "example"
        self.package(parent)
        self.package(child)
        self.write(parent / "tool" / "generate.dart", "void main() {}\n")
        self.write(parent / "root.dart", "void main() {}\n")
        self.install_verify()
        self.commit()
        result = self.run_verify("--all")
        self.assert_passes(result, "format", "analyze", "tests")
        self.assertCountEqual(
            self.calls_for("dart", "analyze"),
            [
                ((self.repo / parent).resolve(), ["analyze", "--fatal-infos", target])
                for target in ("lib", "test", "root.dart", "tool/generate.dart")
            ] + [((self.repo / child).resolve(), ["analyze", "--fatal-infos", "."])],
        )

    def test_random_order_prints_a_positive_replay_seed(self):
        # Force the lowest possible draw without relying on Bash's PRNG sequence.
        self.single_with_conf("VERIFY_RANDOM_ORDER=1\nunset RANDOM\nRANDOM=0\n")
        result = self.run_verify("--all")
        self.assert_passes(result, "tests")
        self.assertIn("verify: random test order, seed 1\n", result.stdout)
        _, arguments = self.calls_for("flutter", "test")[0]
        self.assertIn("--test-randomize-ordering-seed=1", arguments)

    def test_melos_fixture_analyses_each_package_not_workspace_root(self):
        self.melos_packages(("alpha", "beta"))
        result = self.run_verify("--all")
        self.assert_passes(result, "format", "analyze", "tests")
        analyzed = {cwd for cwd, _ in self.calls_for("dart", "analyze")}
        self.assertEqual(
            analyzed, {(self.repo / "packages" / name).resolve() for name in ("alpha", "beta")},
        )

    def test_workspace_level_change_runs_every_member_package_test(self):
        base = self.melos_packages(("alpha", "beta"))
        # The Melos root has no test/ directory of its own, but this change can
        # affect every member package.
        self.write("melos.yaml", "name: workspace\npackages:\n  - packages/**\n# changed\n")
        result = self.run_verify(VERIFY_BASE=base)
        self.assert_passes(result, "tests")
        self.assertEqual(
            {cwd.name for cwd, _ in self.calls_for("flutter", "test")}, {"alpha", "beta"},
        )

    def test_staged_change_reverted_in_worktree_still_scopes_package(self):
        base = self.melos_packages(("alpha", "beta"))
        self.write("packages/alpha/lib/main.dart", "void main() { changed(); }\n")
        self.git("add", "packages/alpha/lib/main.dart")
        self.write("packages/alpha/lib/main.dart", "void main() {}\n")
        result = self.run_verify(VERIFY_BASE=base)
        self.assert_passes(result, "tests")
        self.assertEqual({cwd.name for cwd, _ in self.calls_for("flutter", "test")}, {"alpha"})

    def test_staged_revert_does_not_hide_committed_change(self):
        base = self.melos_packages(("alpha", "beta"))
        path = "packages/alpha/lib/main.dart"
        self.write(path, "void main() { changed(); }\n")
        self.git("add", path)
        self.commit("change alpha")
        self.write(path, "void main() {}\n")
        self.git("add", path)
        result = self.run_verify(VERIFY_BASE=base)
        self.assert_passes(result, "tests")
        self.assertEqual({cwd.name for cwd, _ in self.calls_for("flutter", "test")}, {"alpha"})

    def test_cross_package_rename_scopes_both_packages(self):
        base = self.melos_packages(("alpha", "beta"))
        self.git("mv", "packages/alpha/lib/main.dart", "packages/beta/lib/moved.dart")
        result = self.run_verify(VERIFY_BASE=base)
        self.assert_passes(result, "tests")
        self.assertEqual(
            {cwd.name for cwd, _ in self.calls_for("flutter", "test")}, {"alpha", "beta"},
        )

    def test_configured_format_command_propagates_failures(self):
        self.single_with_conf("VERIFY_FORMAT_CMD='false; true'\n")
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assert_stages(result, format="fail", analyze="pass", tests="pass")
        self.assertIn("dart format <files>", result.stdout)

        self.write("scripts/verify.conf", "VERIFY_FORMAT_CMD='false | true'\n")
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assert_status(result, "format", "fail")

    def test_changed_scope_selects_touched_packages_then_skips_when_clean(self):
        base = self.melos_packages(("alpha", "beta", "gamma"))
        self.write("packages/alpha/lib/main.dart", "void main() { alpha(); }\n")
        self.write("packages/beta/lib/main.dart", "void main() { beta(); }\n")
        self.git("add", "packages/beta/lib/main.dart")
        self.write("packages/gamma/test/extra_test.dart", "void main() {}\n")
        result = self.run_verify(VERIFY_BASE=base)
        self.assert_passes(result, "format", "analyze", "tests")
        self.assertEqual(
            {cwd.name for cwd, _ in self.calls_for("flutter", "test")}, {"alpha", "beta", "gamma"},
        )

        self.commit("changes")
        self.calls.write_text("")
        result = self.run_verify(VERIFY_BASE="HEAD")
        self.assert_status(result, "tests", "skip")
        self.assertIn("scripts/verify.sh --all", result.stdout)
        self.assertEqual(self.calls_for("flutter", "test"), [])

    def test_random_order_is_off_by_default(self):
        self.single_package()
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("random test order", result.stdout)
        for _, arguments in self.calls_for("flutter", "test"):
            self.assertFalse(any(argument.startswith("--test-randomize-ordering-seed") for argument in arguments))

    def test_random_order_on_prints_replayable_seed(self):
        self.package(Path("."))
        self.write("scripts/verify.conf", "VERIFY_RANDOM_ORDER=1\n")
        self.install_verify()
        self.commit()
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        match = re.search(r"random test order, seed (\d+)", result.stdout)
        self.assertIsNotNone(match, result.stdout)
        seed = match.group(1)
        test_calls = self.calls_for("flutter", "test")
        self.assertEqual(len(test_calls), 1)
        self.assertIn(f"--test-randomize-ordering-seed={seed}", test_calls[0][1])

    def test_duplicate_arb_keys_stage_skips_when_config_is_off(self):
        self.package(Path("."))
        self.write("l10n/app_en.arb", DUPLICATE_ARB)
        self.install_verify()
        self.commit()
        before = self.git("status", "--porcelain")
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_status(result, "arb-keys", "skip")
        self.assertNotIn("duplicate key", result.stdout)
        self.assertEqual(self.git("status", "--porcelain"), before)

    def test_duplicate_arb_keys_stage_passes_clean_fixture(self):
        self.package(Path("."))
        self.package(Path("packages/widgets"))
        self.write("l10n/app_en.arb", CLEAN_ARB)
        self.write("packages/widgets/l10n/app_en.arb", CLEAN_ARB)
        self.write("scripts/verify.conf", "VERIFY_DUPLICATE_ARB_KEYS=1\n")
        self.install_verify()
        self.commit()
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_status(result, "arb-keys", "pass")
        self.assertNotIn("duplicate key", result.stdout)

    def test_duplicate_arb_keys_stage_fails_top_level_duplicate(self):
        self.package(Path("."))
        self.write("l10n/app_en.arb", DUPLICATE_ARB)
        self.write("scripts/verify.conf", "VERIFY_DUPLICATE_ARB_KEYS=1\n")
        self.install_verify()
        self.commit()
        before = self.git("status", "--porcelain")
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        for stage in ("format", "analyze", "tests"):
            self.assert_status(result, stage, "pass")
        self.assert_status(result, "arb-keys", "fail")
        self.assertIn('l10n/app_en.arb:3: duplicate key "title"', result.stdout)
        self.assertLess(result.stdout.index("analyze:"), result.stdout.index("arb-keys:"))
        self.assertLess(result.stdout.index("arb-keys:"), result.stdout.index("tests:"))
        self.assertEqual(self.git("status", "--porcelain"), before)

    def test_verify_does_not_run_the_generate_command(self):
        self.package(Path("."))
        self.write(
            "scripts/verify.conf",
            'VERIFY_GENERATE_CMDS=("touch generated.txt")\n',
        )
        self.install_verify()
        self.commit()
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.repo / "generated.txt").exists())

    def test_duplicate_arb_keys_stage_fails_nested_package_duplicate(self):
        self.package(Path("."))
        self.package(Path("packages/widgets"))
        self.write("packages/widgets/l10n/app_en.arb", DUPLICATE_ARB)
        self.write("scripts/verify.conf", "VERIFY_DUPLICATE_ARB_KEYS=1\n")
        self.install_verify()
        self.commit()
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assert_status(result, "arb-keys", "fail")
        self.assertIn(
            'packages/widgets/l10n/app_en.arb:3: duplicate key "title"',
            result.stdout,
        )


if __name__ == "__main__":
    unittest.main()
