#!/usr/bin/env bash
# verify.sh - run every static and unit check without changing the workspace.
#
# Usage:
#   scripts/verify.sh         check packages changed since VERIFY_BASE (default: origin/main)
#   scripts/verify.sh --all   check every package
#
# Run from anywhere in the repo. Changed scope counts committed, staged, unstaged
# and untracked files. Per-repo settings live in scripts/verify.conf (committed,
# never overwritten by sync):
#   VERIFY_FORMAT_CMD="..."      Check-only format command from repo root (MUST NOT write;
#                                default: `dart format --output=none --set-exit-if-changed .` per package)
#   VERIFY_GENERATE_CMDS=(...)   Commands printed as hints when a check fails
#   VERIFY_DUPLICATE_ARB_KEYS=1  Run the duplicate .arb-key checker
#   VERIFY_RANDOM_ORDER=1        Shuffle tests and print the replay seed
#
# Exit codes: 0 = all passed, 1 = a check failed, 2 = environment problem.

set -euo pipefail

# --- Configuration ---------------------------------------------------------
REPO_ROOT=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
cd "$REPO_ROOT"

VERIFY_BASE=${VERIFY_BASE:-origin/main}
VERIFY_FORMAT_CMD=""
VERIFY_GENERATE_CMDS=()
VERIFY_DUPLICATE_ARB_KEYS=0
VERIFY_RANDOM_ORDER=0

if [[ -f scripts/verify.conf ]]; then
  # shellcheck source=/dev/null
  source scripts/verify.conf
fi

run_all=0
if [[ ${1:-} == --all ]]; then
  run_all=1
fi

# --- Environment and toolchain ---------------------------------------------
# Usage: env_fail <message>
# Report an environment problem and exit with status 2.
env_fail() {
  echo "verify: $1. Hint: run \`fvm install\`, then \`melos bootstrap\`, from the repo root." >&2
  exit 2
}

# Usage: require_tool <tool>
# Fail unless the tool is on PATH.
require_tool() {
  command -v "$1" >/dev/null || env_fail "missing tool: $1"
}

if [[ -f .fvmrc ]]; then
  DART=(fvm dart)
  FLUTTER=(fvm flutter)
  [[ -e .fvm/flutter_sdk ]] || env_fail "missing .fvm SDK link"
  require_tool fvm
else
  DART=(dart)
  FLUTTER=(flutter)
  require_tool flutter # Checked first so it is reported when both are absent.
  require_tool dart
fi

# --- Scratch directory -----------------------------------------------------
# Holds intermediate file lists and failing-command output; removed on exit.
work_dir=$(mktemp -d)
trap 'rm -rf "$work_dir"' EXIT

# --- Package discovery -----------------------------------------------------
# A package is any directory that contains a pubspec.yaml. Hidden directories
# and build/ output are pruned, so generated or vendored code is neither treated
# as a package nor walked. `-printf '%h'` prints each match's directory, and
# `sort` keeps the package order stable.
find . -mindepth 1 \( -name '.*' -o -name build \) -prune \
  -o -name pubspec.yaml -printf '%h\n' | sort >"$work_dir/package-dirs.txt"

packages=()
while IFS= read -r directory; do
  packages+=("$directory")
done <"$work_dir/package-dirs.txt"

if [[ ${#packages[@]} -eq 0 ]]; then
  env_fail "no pubspec.yaml found"
fi

# Every check needs resolved dependencies, so each package must be bootstrapped.
for package in "${packages[@]}"; do
  if [[ ! -f $package/.dart_tool/package_config.json &&
        ! -f $package/.dart_tool/pub/workspace_ref.json ]]; then
    env_fail "$package is not bootstrapped"
  fi
done

# Usage: contains <needle> <haystack...>
# Succeed when the needle equals one of the haystack entries.
contains() {
  local needle=$1 entry
  shift
  for entry in "$@"; do
    if [[ $entry == "$needle" ]]; then
      return 0
    fi
  done
  return 1
}

# Usage: is_workspace_root <package>
# Succeed when the package is a workspace root (melos or a pub `workspace:`).
is_workspace_root() {
  local package=$1
  [[ -f $package/melos.yaml ]] && return 0
  grep -q '^workspace:' "$package/pubspec.yaml"
}

# Usage: has_nested_package <directory>
# Succeed when another discovered package lives under the directory.
has_nested_package() {
  local directory=$1 other
  for other in "${packages[@]}"; do
    [[ $other == "$directory"/* ]] && return 0
  done
  return 1
}

# Usage: package_owner <file>
# Print the package directory that contains the file,
# or nothing if the file is not inside a package.
package_owner() {
  local directory
  directory=$(dirname "./$1")
  # Walk up one directory at a time until a package root is reached.
  while [[ $directory != . ]] && ! contains "$directory" "${packages[@]}"; do
    directory=$(dirname "$directory")
  done
  if contains "$directory" "${packages[@]}"; then
    printf '%s\n' "$directory"
  fi
}

# --- Stage runner ----------------------------------------------------------
failed_stages=()
exit_code=0
stage_started=$SECONDS

# Usage: run_check <stage> <directory> <command...>
# Run the command in the directory. If it fails, append its output to the
# stage's log, which is printed at the end of the run.
run_check() {
  local stage=$1
  local directory=$2
  local output
  shift 2

  # Run the command from `directory`. Nothing is logged on success.
  if output=$(cd "$directory" && "$@" 2>&1); then
    return 0
  fi

  {
    printf '== %s: %s ==\n' "$directory" "$*"
    printf '%s\n' "$output"
  } >>"$work_dir/$stage.log"
}

# Usage: run_analyze <package> <path>
# Run dart analyze on <path>, expressed relative to the package root.
run_analyze() {
  local package=$1 path=$2 target
  target=$(realpath --relative-to="$package" -- "$path")
  # A leading `-` would be read as an analyze option, not a path.
  if [[ $target == -* ]]; then
    target=./$target
  fi
  run_check analyze "$package" "${DART[@]}" analyze --fatal-infos "$target"
}

# Usage: analyze_owned_path <package> <path>
# Analyze <path> without entering nested packages. A subtree with no nested
# package is analyzed in one call; otherwise walk one level down and recurse.
analyze_owned_path() {
  local package=$1 path=$2 entry

  # Nested package roots are analyzed on their own, never from the parent.
  if [[ $path != "$package" ]] && contains "$path" "${packages[@]}"; then
    return 0
  fi

  if ! has_nested_package "$path"; then
    run_analyze "$package" "$path"
    return 0
  fi

  for entry in "$path"/*; do
    if [[ $entry == */build || -L $entry ]]; then
      continue
    fi
    if [[ -d $entry || ( -f $entry && $entry == *.dart ) ]]; then
      analyze_owned_path "$package" "$entry"
    fi
  done
}

# Usage: print_status <stage> <result>
# Print one status line and time it from the previous stage.
print_status() {
  printf '%-8s %s (%ss)\n' "$1:" "$2" $((SECONDS - stage_started))
  stage_started=$SECONDS
}

# Usage: report_stage <stage>
# Mark the stage failed when its log is non-empty, then print its status.
report_stage() {
  local stage=$1 result=pass
  if [[ -s $work_dir/$stage.log ]]; then
    result=fail
    exit_code=1
    failed_stages+=("$stage")
  fi
  print_status "$stage" "$result"
}

# --- Test scope and options ------------------------------------------------
test_scope=()
if ((run_all)); then
  for package in "${packages[@]}"; do
    if [[ -d $package/test ]]; then
      test_scope+=("$package")
    fi
  done
else
  base=HEAD
  if git rev-parse -q --verify "$VERIFY_BASE^{commit}" >/dev/null; then
    if ! base=$(git merge-base "$VERIFY_BASE" HEAD); then
      base=HEAD
      echo "verify: no merge-base with $VERIFY_BASE, using changes against HEAD"
    fi
  else
    echo "verify: $VERIFY_BASE not found, using changes against HEAD"
  fi

  # Ask git for every path touched since the base: committed changes from the
  # base to HEAD, staged changes from HEAD to the index, unstaged edits from
  # the index to the worktree, and untracked files. `--no-renames` lists both
  # sides of a cross-package move. `-z` separates names with NUL, so paths
  # containing spaces survive; `read -d ''` reads one such name at a time.
  {
    git diff --no-renames --name-only -z "$base" HEAD --
    git diff --no-renames --name-only -z --cached HEAD --
    git diff --no-renames --name-only -z --
    git ls-files -z --others --exclude-standard
  } >"$work_dir/changed-files.txt"

  while IFS= read -r -d '' file; do
    owner=$(package_owner "$file")
    [[ -n $owner ]] || continue

    # A workspace-level file (melos.yaml, the root pubspec.yaml, shared analysis
    # configuration, ...) can affect every member package, so run all of their
    # tests. A workspace root usually has no test/ directory of its own.
    if is_workspace_root "$owner"; then
      for package in "${packages[@]}"; do
        if [[ $package == "$owner"/* && -d $package/test ]] &&
          ! contains "$package" "${test_scope[@]}"; then
          test_scope+=("$package")
        fi
      done
    fi

    if [[ -d $owner/test ]] && ! contains "$owner" "${test_scope[@]}"; then
      test_scope+=("$owner")
    fi
  done <"$work_dir/changed-files.txt"
fi

random_order_args=()
if ((VERIFY_RANDOM_ORDER)); then
  seed=$((RANDOM + 1))
  random_order_args=("--test-randomize-ordering-seed=$seed")
  echo "verify: random test order, seed $seed"
fi

# --- Stage 1: format -------------------------------------------------------
if [[ -n $VERIFY_FORMAT_CMD ]]; then
  run_check format . bash -euo pipefail -c "$VERIFY_FORMAT_CMD"
else
  for package in "${packages[@]}"; do
    run_check format "$package" "${DART[@]}" format --output=none --set-exit-if-changed .
  done
fi
report_stage format

# --- Stage 2: static analysis ----------------------------------------------
for package in "${packages[@]}"; do
  if is_workspace_root "$package"; then
    for directory in lib bin test; do
      if [[ -d $package/$directory ]]; then
        analyze_owned_path "$package" "$package/$directory"
      fi
    done
  else
    analyze_owned_path "$package" "$package"
  fi
done
report_stage analyze

# --- Stage 3: duplicate .arb keys ------------------------------------------
if ((VERIFY_DUPLICATE_ARB_KEYS)); then
  run_check arb-keys . python3 scripts/check_arb_duplicate_keys.py
  report_stage arb-keys
else
  print_status arb-keys "skip (set VERIFY_DUPLICATE_ARB_KEYS=1 in scripts/verify.conf)"
fi

# --- Stage 4: tests --------------------------------------------------------
for package in "${test_scope[@]}"; do
  run_check tests "$package" "${FLUTTER[@]}" test --no-pub -r failures-only "${random_order_args[@]}"
done

if ((${#test_scope[@]})); then
  report_stage tests
else
  print_status tests "skip (no changed packages; run scripts/verify.sh --all)"
fi

# --- Failure details and hints ---------------------------------------------
for stage in "${failed_stages[@]}"; do
  echo
  cat "$work_dir/$stage.log"
done

hints=()
for stage in "${failed_stages[@]}"; do
  case $stage in
    format) hints+=("${DART[*]} format <files>") ;;
    analyze) hints+=("${DART[*]} fix --apply") ;;
  esac
done
if ((exit_code)) && ((${#VERIFY_GENERATE_CMDS[@]})); then
  hints+=("${VERIFY_GENERATE_CMDS[@]}")
fi

if ((${#hints[@]})); then
  printf '\nHints:\n'
  printf '  %s\n' "${hints[@]}"
fi

echo
echo "Integration tests are not run; see CONTRIBUTING.md."
exit "$exit_code"
