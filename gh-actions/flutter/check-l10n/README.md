# Check l10n

Fails CI when any `.arb` file contains duplicate JSON object keys, or
optionally when generated localization files are stale. Duplicate-key
validation is always on: `gen-l10n` silently keeps the last duplicate, so the
other translation is lost.

The checker scans every `.arb` file in the repository, including nested
packages, and skips hidden directories, `build/`, `.dart_tool/` and `.fvm/`.
It reports the file, key and line for each duplicate. The same checker backs
stage 3 of `scripts/verify.sh`; consumers enable that stage with
`VERIFY_DUPLICATE_ARB_KEYS=1` in `scripts/verify.conf`.

## Usage

```yaml
- uses: actions/checkout@v7
- uses: canonical/desktop-engineering/gh-actions/flutter/check-l10n@main
  with:
    check-stale-generated: 'true' # optional, default 'false'
    generate-command: 'melos gen-l10n' # optional
```

## Stale generated files

Setting `check-stale-generated: 'true'` runs the generate command and then
`gh-actions/common/has-diff` with `fail-on-diff: true`.

Leave the step off in repositories that gitignore generated localization Dart
or `.desktop` files: `has-diff` cannot see files Git ignores. Repositories
that use Weblate must pair this step with the shared
`gh-actions/flutter/weblate-l10n` action, which regenerates and commits
localization files on Weblate pull requests. Otherwise the generated-diff
check fails on every Weblate pull request before that action can update it.
