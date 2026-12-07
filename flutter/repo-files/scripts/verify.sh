#!/usr/bin/env bash
# Verify Command: one check-only command running format, analysis and tests.
# Usage: scripts/verify.sh [--all]. Run from anywhere inside the repo. Never writes files.
# Env: VERIFY_BASE (default origin/main) is the merge-base for the changed-file test scope.
# Repo config: scripts/verify.conf, a committed (never synced) bash file setting:
#   VERIFY_FORMAT_CMD="..."      check-only command run from the repo root; it MUST NOT write.
#                                Default: dart format --output=none --set-exit-if-changed . per package root.
#   VERIFY_GENERATE_CMDS=(...)   generate commands printed as hints.
#   VERIFY_DUPLICATE_ARB_KEYS=1  stage 3, scripts/check_arb_duplicate_keys.py. Off when absent.
#   VERIFY_RANDOM_ORDER=1        random test order, seed printed. Off when absent.
# Exit: 0 all pass, 1 a check failed, 2 environment problem.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"
VERIFY_BASE=${VERIFY_BASE:-origin/main}
VERIFY_FORMAT_CMD="" VERIFY_GENERATE_CMDS=() VERIFY_DUPLICATE_ARB_KEYS=0 VERIFY_RANDOM_ORDER=0
# shellcheck source=/dev/null
[[ -f scripts/verify.conf ]] && source scripts/verify.conf
all=0
[[ ${1:-} == --all ]] && all=1
env_fail() { echo "verify: $1. Hint: run \`fvm install\`, then \`melos bootstrap\`, from the repo root." >&2; exit 2; }
if [[ -f .fvmrc ]]; then
  DART=(fvm dart) FLUTTER=(fvm flutter)
  [[ -e .fvm/flutter_sdk ]] || env_fail "missing .fvm SDK link"
  command -v fvm >/dev/null || env_fail "missing tool: fvm"
else
  DART=(dart) FLUTTER=(flutter)
  for t in flutter dart; do command -v "$t" >/dev/null || env_fail "missing tool: $t"; done
fi
mapfile -t roots < <(find . -mindepth 1 \( -name '.*' -o -name build \) -prune -o -name pubspec.yaml -printf '%h\n' | sort)
[[ ${#roots[@]} -gt 0 ]] || env_fail "no pubspec.yaml found"
declare -A isroot ws nested
for r in "${roots[@]}"; do isroot[$r]=1; done
for r in "${roots[@]}"; do
  for o in "${roots[@]}"; do [[ $o == "$r"/* ]] && nested[$r]=1; done
  if [[ -f $r/melos.yaml ]] || grep -q '^workspace:' "$r/pubspec.yaml"; then ws[$r]=1; fi
  [[ -f $r/.dart_tool/package_config.json || -f $r/.dart_tool/pub/workspace_ref.json ]] || env_fail "$r is not bootstrapped"
done
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
rc=0 failed=() began=$SECONDS
run_in() { # stage dir cmd...: log a failing command's output with a header
  local s=$1 d=$2 o
  shift 2
  o=$(cd "$d" && "$@" 2>&1) || printf '== %s: %s ==\n%s\n' "$d" "$*" "$o" >>"$tmp/$s.log"
}
report() { # stage: print its status line, timed from the previous line
  local res=pass
  [[ -s $tmp/$1.log ]] && { res=fail; rc=1; failed+=("$1"); }
  printf '%-8s %s (%ss)\n' "$1:" "$res" $((SECONDS - began)); began=$SECONDS
}
if ((all)); then
  scope=(); for r in "${roots[@]}"; do [[ -d $r/test ]] && scope+=("$r"); done
else
  base=HEAD
  if git rev-parse -q --verify "$VERIFY_BASE^{commit}" >/dev/null; then
    base=$(git merge-base "$VERIFY_BASE" HEAD) || {
      base=HEAD; echo "verify: no merge-base with $VERIFY_BASE, using changes against HEAD"; }
  else echo "verify: $VERIFY_BASE not found, using changes against HEAD"; fi
  declare -A seen; scope=()
  while IFS= read -r -d '' f; do
    d="./$f"; d=${d%/*}
    until [[ -n ${isroot[$d]:-} || $d == . ]]; do d=${d%/*}; done
    [[ -n ${isroot[$d]:-} && -d $d/test && -z ${seen[$d]:-} ]] && { seen[$d]=1; scope+=("$d"); }
  done < <({ git diff --name-only -z "$base"; git ls-files -z --others --exclude-standard; })
fi
random=()
if ((VERIFY_RANDOM_ORDER)); then
  seed=$((RANDOM * 32768 + RANDOM)); random=("--test-randomize-ordering-seed=$seed")
  echo "verify: random test order, seed $seed"
fi
if [[ -n $VERIFY_FORMAT_CMD ]]; then run_in format . bash -c "$VERIFY_FORMAT_CMD"; else
  for r in "${roots[@]}"; do run_in format "$r" "${DART[@]}" format --output=none --set-exit-if-changed .; done
fi
report format
for r in "${roots[@]}"; do
  if [[ -n ${ws[$r]:-} || -n ${nested[$r]:-} ]]; then
    for d in lib bin test; do [[ -d $r/$d ]] && run_in analyze "$r" "${DART[@]}" analyze --fatal-infos "$d"; done
  else
    run_in analyze "$r" "${DART[@]}" analyze --fatal-infos .
  fi
done
report analyze
if ((VERIFY_DUPLICATE_ARB_KEYS)); then
  run_in arb-keys . python3 scripts/check_arb_duplicate_keys.py
  report arb-keys
else
  printf '%-8s %s (%ss)\n' "arb-keys:" "skip (set VERIFY_DUPLICATE_ARB_KEYS=1 in scripts/verify.conf)" $((SECONDS - began)); began=$SECONDS
fi
for r in "${scope[@]}"; do run_in tests "$r" "${FLUTTER[@]}" test --no-pub -r failures-only "${random[@]}"; done
if ((${#scope[@]})); then report tests
else printf '%-8s %s (%ss)\n' "tests:" "skip (no changed packages; run scripts/verify.sh --all)" $((SECONDS - began)); fi
for s in "${failed[@]}"; do echo; cat "$tmp/$s.log"; done
hints=()
for s in "${failed[@]}"; do
  case $s in
    format) hints+=("${DART[*]} format <files>") ;;
    analyze) hints+=("${DART[*]} fix --apply") ;;
  esac
done
if ((rc)); then hints+=("${VERIFY_GENERATE_CMDS[@]}"); fi
if ((${#hints[@]})); then printf '\nHints:\n'; printf '  %s\n' "${hints[@]}"; fi
echo
echo "Integration tests are not run; see CONTRIBUTING.md."
exit "$rc"
