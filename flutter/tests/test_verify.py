from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "flutter" / "repo-files" / "scripts"
SCRIPT = SCRIPTS / "verify.sh"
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
if [[ $tool == dart ]]; then
  case ${1:-} in
    format) [[ ${FAKE_FORMAT_EXIT:-0} == 0 ]] || fail "$FAKE_FORMAT_EXIT" ;;
    analyze) [[ ${FAKE_ANALYZE_EXIT:-0} == 0 ]] || fail "$FAKE_ANALYZE_EXIT" ;;
  esac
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

    def git(self, *arguments):
        return subprocess.check_output(
            ["git", *arguments], cwd=self.repo, env=self.environment, stderr=subprocess.PIPE,
        ).decode().strip()

    def write(self, relative, content=""):
        target = self.repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        return target

    def package(self, relative, *, library=True, tests=True, bootstrap=True):
        prefix = Path(relative)
        name = prefix.name if prefix != Path(".") else "root"
        self.write(prefix / "pubspec.yaml", f"name: {name}\n")
        if library:
            self.write(prefix / "lib" / "main.dart", "void main() {}\n")
        if tests:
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

    def single_package(self, *, fvm=False):
        self.package(Path("."))
        if fvm:
            self.write(".fvmrc", '{"flutter": "3.47.6"}\n')
            self.write(".fvm/flutter_sdk", "")
        self.install_verify()
        return self.commit()

    def melos_packages(self, names=("alpha", "beta"), *, root_library=False, root_tests=False, fvm=False):
        self.write("melos.yaml", "name: workspace\npackages:\n  - packages/**\n")
        self.package(Path("."), library=root_library, tests=root_tests)
        for name in names:
            self.package(Path("packages") / name)
        if fvm:
            self.write(".fvmrc", '{"flutter": "3.47.6"}\n')
            self.write(".fvm/flutter_sdk", "")
        self.install_verify()
        return self.commit()

    def assert_stage_failure(self, variable, statuses):
        self.single_package()
        before = self.git("status", "--porcelain")
        result = self.run_verify("--all", **{variable: "1"})
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        for stage, status in statuses.items():
            self.assert_status(result, stage, status)
        self.assertEqual(self.git("status", "--porcelain"), before)

    def test_clean_single_package_exits_zero_and_does_not_mutate(self):
        self.single_package()
        before = self.git("status", "--porcelain")
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for stage in ("format", "analyze", "tests"):
            self.assert_status(result, stage, "pass")
        self.assertNotIn("Hints:", result.stdout)
        self.assertIn("Integration tests are not run; see CONTRIBUTING.md.", result.stdout)
        self.assertEqual(
            [(tool, arguments[0]) for _, tool, arguments in self.invocations()],
            [("dart", "format"), ("dart", "analyze"), ("flutter", "test")],
        )
        self.assertEqual(self.git("status", "--porcelain"), before)

    def test_clean_single_package_with_fvm_uses_fvm(self):
        self.single_package(fvm=True)
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        fvm_calls = [arguments for _, arguments in self.calls_for("fvm")]
        self.assertIn(["dart", "format", "--output=none", "--set-exit-if-changed", "."], fvm_calls)
        self.assertIn(["dart", "analyze", "--fatal-infos", "."], fvm_calls)
        self.assertIn(["flutter", "test", "--no-pub", "-r", "failures-only"], fvm_calls)

    def test_clean_melos_fixture_with_fvm_uses_fvm(self):
        self.melos_packages(fvm=True)
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        fvm_calls = [arguments for _, arguments in self.calls_for("fvm")]
        self.assertIn(["flutter", "test", "--no-pub", "-r", "failures-only"], fvm_calls)
        self.assertEqual(
            {cwd.name for cwd, _ in self.calls_for("flutter", "test")}, {"alpha", "beta"},
        )

    def test_format_failure_exits_one_and_reports_every_stage(self):
        self.assert_stage_failure(
            "FAKE_FORMAT_EXIT", {"format": "fail", "analyze": "pass", "tests": "pass"},
        )

    def test_analysis_failure_exits_one_and_reports_every_stage(self):
        self.assert_stage_failure(
            "FAKE_ANALYZE_EXIT", {"format": "pass", "analyze": "fail", "tests": "pass"},
        )

    def test_test_failure_exits_one_and_reports_every_stage(self):
        self.assert_stage_failure(
            "FAKE_TEST_EXIT", {"format": "pass", "analyze": "pass", "tests": "fail"},
        )

    def test_failing_tool_output_sits_between_status_lines_and_hints(self):
        self.package(Path("."))
        self.write("scripts/verify.conf", 'VERIFY_GENERATE_CMDS=("melos generate")\n')
        self.install_verify()
        self.commit()
        marker = "KNOWN-FAILING-TOOL-OUTPUT"
        result = self.run_verify("--all", FAKE_ANALYZE_EXIT="1", FAKE_FAILURE_MARKER=marker)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(marker, result.stdout)
        self.assertGreater(result.stdout.index(marker), result.stdout.index("tests:"))
        self.assertLess(result.stdout.index(marker), result.stdout.index("Hints:"))

    def test_clean_run_with_generate_commands_prints_no_hints(self):
        self.package(Path("."))
        self.write("scripts/verify.conf", 'VERIFY_GENERATE_CMDS=("melos generate")\n')
        self.install_verify()
        self.commit()
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Hints:", result.stdout)
        self.assertNotIn("melos generate", result.stdout)

    def test_failing_stages_print_fixed_hints(self):
        self.package(Path("."))
        self.write("scripts/verify.conf", 'VERIFY_GENERATE_CMDS=("melos generate")\n')
        self.install_verify()
        self.commit()
        result = self.run_verify("--all", FAKE_ANALYZE_EXIT="1")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("dart fix --apply", result.stdout)
        self.assertIn("melos generate", result.stdout)
        result = self.run_verify("--all", FAKE_FORMAT_EXIT="1")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("dart format <files>", result.stdout)

    def test_configured_format_command_is_used_and_never_writes(self):
        self.package(Path("."))
        self.write("lib/bad.dart", "void main(){ }\n")
        self.write("scripts/verify.conf", "VERIFY_FORMAT_CMD='! grep -q \"main(){ }\" lib/bad.dart'\n")
        self.install_verify()
        self.commit()
        before = self.git("status", "--porcelain")
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assert_status(result, "format", "fail")
        self.assert_status(result, "analyze", "pass")
        self.assert_status(result, "tests", "pass")
        self.assertEqual(self.calls_for("dart", "format"), [])
        self.assertEqual(self.git("status", "--porcelain"), before)

    def test_missing_fvm_sdk_link_exits_two_with_hint(self):
        self.package(Path("."))
        self.write(".fvmrc", '{"flutter": "3.47.6"}\n')
        self.install_verify()
        self.commit()
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("missing .fvm SDK link", result.stderr)
        self.assertIn("run `fvm install`, then `melos bootstrap`, from the repo root", result.stderr)
        self.assertEqual(self.invocations(), [])

    def test_missing_bootstrap_exits_two_with_hint(self):
        self.package(Path("."), bootstrap=False)
        self.install_verify()
        self.commit()
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("is not bootstrapped", result.stderr)
        self.assertIn("run `fvm install`, then `melos bootstrap`, from the repo root", result.stderr)

    def test_missing_tool_exits_two_with_hint(self):
        self.single_package()
        isolated = self.root / "isolated"
        isolated.mkdir()
        for tool in ("bash", "cat", "dirname", "find", "git", "grep", "mktemp", "rm", "sort"):
            (isolated / tool).symlink_to(shutil.which(tool))
        result = self.run_verify("--all", PATH=str(isolated))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("missing tool: flutter", result.stderr)
        self.assertIn("run `fvm install`, then `melos bootstrap`, from the repo root", result.stderr)

    def test_melos_fixture_analyses_each_package_not_root(self):
        self.melos_packages()
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        analyzed = dict(self.calls_for("dart", "analyze"))
        self.assertEqual(set(analyzed), {(self.repo / "packages" / name).resolve() for name in ("alpha", "beta")})
        formatted = {cwd for cwd, _ in self.calls_for("dart", "format")}
        self.assertEqual(
            formatted,
            {self.repo.resolve(), *((self.repo / "packages" / name).resolve() for name in ("alpha", "beta"))},
        )
        for arguments in analyzed.values():
            self.assertIn("--fatal-infos", arguments)
            self.assertEqual(arguments[-1], ".")

    def test_workspace_root_analyses_only_its_own_directories(self):
        self.melos_packages(("alpha",), root_library=True, root_tests=True)
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        root = self.repo.resolve()
        analyzed = [arguments for cwd, arguments in self.calls_for("dart", "analyze") if cwd == root]
        self.assertCountEqual(
            analyzed,
            [["analyze", "--fatal-infos", "lib"], ["analyze", "--fatal-infos", "test"]],
        )
        self.assertNotIn(["analyze", "--fatal-infos", "."], analyzed)
        self.assertEqual(
            dict(self.calls_for("dart", "analyze"))[(self.repo / "packages" / "alpha").resolve()],
            ["analyze", "--fatal-infos", "."],
        )

    def test_package_containing_nested_package_is_not_analysed_with_dot(self):
        self.package(Path("packages/alpha"))
        self.package(Path("packages/alpha/example"))
        self.install_verify()
        self.commit()
        result = self.run_verify("--all")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        parent = (self.repo / "packages" / "alpha").resolve()
        example = (self.repo / "packages" / "alpha" / "example").resolve()
        parent_calls = [arguments for cwd, arguments in self.calls_for("dart", "analyze") if cwd == parent]
        self.assertCountEqual(
            parent_calls,
            [["analyze", "--fatal-infos", "lib"], ["analyze", "--fatal-infos", "test"]],
        )
        self.assertNotIn(["analyze", "--fatal-infos", "."], parent_calls)
        self.assertEqual(
            [arguments for cwd, arguments in self.calls_for("dart", "analyze") if cwd == example],
            [["analyze", "--fatal-infos", "."]],
        )

    def test_default_scope_tests_packages_with_staged_unstaged_and_untracked_changes(self):
        base = self.melos_packages(("alpha", "beta", "gamma"))
        self.write("packages/alpha/lib/main.dart", "void main() { alpha(); }\n")
        self.write("packages/beta/lib/main.dart", "void main() { beta(); }\n")
        self.git("add", "packages/beta/lib/main.dart")
        self.write("packages/gamma/test/extra_test.dart", "void main() {}\n")
        result = self.run_verify(VERIFY_BASE=base)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            {cwd.name for cwd, _ in self.calls_for("flutter", "test")}, {"alpha", "beta", "gamma"},
        )
        self.assertEqual(
            {cwd.name for cwd, _ in self.calls_for("dart", "analyze")}, {"alpha", "beta", "gamma"},
        )
        self.calls.write_text("")
        result = self.run_verify("--all", VERIFY_BASE=base)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            {cwd.name for cwd, _ in self.calls_for("flutter", "test")}, {"alpha", "beta", "gamma"},
        )

    def test_nothing_changed_skips_tests_and_prints_all_command(self):
        base = self.single_package()
        result = self.run_verify(VERIFY_BASE=base)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_status(result, "tests", "skip")
        self.assertIn("scripts/verify.sh --all", result.stdout)
        self.assertEqual(self.calls_for("flutter", "test"), [])

    def test_unresolvable_base_uses_head_and_does_not_exit_two(self):
        self.single_package()
        self.write("lib/main.dart", "void main() { changed(); }\n")
        result = self.run_verify(VERIFY_BASE="origin/missing")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("origin/missing not found, using changes against HEAD", result.stdout)
        self.assertEqual(len(self.calls_for("flutter", "test")), 1)

    def test_base_without_merge_base_uses_head_and_runs_stages(self):
        self.single_package()
        branch = self.git("rev-parse", "--abbrev-ref", "HEAD")
        self.git("checkout", "-q", "--orphan", "orphan")
        self.git("commit", "-qm", "orphan")
        self.git("checkout", "-q", branch)
        self.write("lib/main.dart", "void main() { changed(); }\n")
        result = self.run_verify(VERIFY_BASE="orphan")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("no merge-base with orphan, using changes against HEAD", result.stdout)
        for stage in ("format", "analyze", "tests"):
            self.assert_status(result, stage, "pass")
        self.assertEqual(len(self.calls_for("flutter", "test")), 1)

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
