# Check l10n

Fails a CI job when an `.arb` file repeats a key, and optionally when generated
localization files are out of date.

## What the action checks

The duplicate-key check always runs. `flutter gen-l10n` accepts a repeated key
and keeps only its last value, so the other translation is lost without any
warning. The action checks every `.arb` file in the repository, including files
in nested packages. It skips hidden directories and the `build`, `.dart_tool`
and `.fvm` directories.

The duplicate-key step fails the job when:

- a key appears more than once in the same JSON object, at any depth;
- an `.arb` file is not valid JSON; or
- an `.arb` file cannot be read as UTF-8.

Each duplicate is reported as `path/to/file.arb:LINE: duplicate key "key"`.
The same key in two separate objects, such as in two items of a list, is not a
duplicate.

These are the only checks the action makes on the contents of `.arb` files.
It does not detect missing translations, empty values, or placeholders and
metadata that do not match. A repository that passes this check can still have
broken localization. A repository with no `.arb` file passes without being
checked.

## Usage

```yaml
jobs:
  check-l10n:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: canonical/desktop-engineering/gh-actions/flutter/check-l10n@main
```

Replace `@main` with a commit SHA to pin the action version.

The action checks the directory it runs in, so run it after checking out the
repository. It needs `python3`, which the hosted `ubuntu` runners provide.

### Inputs

| Input | Default | Description |
| --- | --- | --- |
| `check-stale-generated` | `'false'` | Set to `'true'` to fail when the generate command changes the repository. |
| `generate-command` | `melos gen-l10n` | Command that regenerates the localization files. |

## Stale generated files

With `check-stale-generated: 'true'`, the action runs `generate-command`.
The job fails if that command fails, or if it changes the repository. The
change is detected with `gh-actions/common/has-diff` and `fail-on-diff: true`.
The diff covers the whole working tree, so changes that earlier steps made to
tracked files also fail the job. Run the action before any step that edits them.
Set up Flutter and Melos before the action, for example with
`gh-actions/flutter/setup`. Leave this option off when the generated files are
listed in `.gitignore`: the diff cannot see files that Git ignores.

### Weblate

A repository that uses Weblate and turns on `check-stale-generated` must pair
it with `gh-actions/flutter/weblate-l10n`. That action regenerates and commits
the localization files on Weblate pull requests. Without it, the stale check
fails on each Weblate pull request whose translations change the generated
files, because Weblate commits translated `.arb` files without the files
generated from them.

## Testing the action

Pull requests that change this directory or its test workflow run the tests.
To run them locally, install Python 3 and Bash, then run:

```bash
python3 -m venv /tmp/check-l10n-tests
/tmp/check-l10n-tests/bin/python -m pip install PyYAML==6.0.2
PYTHONDONTWRITEBYTECODE=1 /tmp/check-l10n-tests/bin/python -m unittest discover \
  -s gh-actions/flutter/check-l10n/tests -p 'test_*.py' -v
```
