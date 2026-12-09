#!/usr/bin/env python3
"""Fail when an ARB file contains duplicate JSON object keys.

`gen-l10n` silently keeps the last duplicate, losing the other translation.
Run from the repository root; every non-hidden, non-generated *.arb file is
checked, including files in nested packages.

Exit status: 0 when every ARB file is valid and free of duplicate keys,
1 when a duplicate or invalid ARB file is found.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

SKIPPED_DIRECTORIES = {"build", ".dart_tool", ".fvm"}

# Find complete JSON strings (including escapes), object boundaries, and lines.
JSON_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|[{}\n]')
# In valid JSON, a string followed by optional whitespace and a colon is a key.
KEY_SUFFIX = re.compile(r"[ \t\r\n]*:")


def iter_arb_files(root: Path):
    """Yield .arb files under root, skipping hidden and generated directories."""
    for directory, subdirectories, files in os.walk(root):
        subdirectories[:] = sorted(
            name
            for name in subdirectories
            if not name.startswith(".") and name not in SKIPPED_DIRECTORIES
        )
        for name in sorted(files):
            if name.endswith(".arb"):
                yield Path(directory) / name


def duplicate_locations(text: str) -> list[tuple[str, int]]:
    """Return (key, line) for each duplicate key in valid JSON text.

    The JSON parser does not expose key positions, so scan the validated text
    while keeping a separate set of keys for each nested object.
    """
    duplicates: list[tuple[str, int]] = []
    objects: list[set[str]] = []
    line = 1

    for match in JSON_TOKEN.finditer(text):
        token = match.group()
        if token == "\n":
            line += 1
        elif token == "{":
            objects.append(set())
        elif token == "}":
            objects.pop()
        elif KEY_SUFFIX.match(text, match.end()):
            # Decode escapes so, for example, "name" and "\u006eame" match.
            key = json.loads(token)
            if key in objects[-1]:
                duplicates.append((key, line))
            else:
                objects[-1].add(key)
    return duplicates


def check_file(path: Path, display_path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as error:
        print(f"{display_path}: cannot read: {error}", file=sys.stderr)
        return 1

    try:
        json.loads(text)
    except json.JSONDecodeError as error:
        print(
            f"{display_path}:{error.lineno}: invalid ARB JSON: {error.msg}",
            file=sys.stderr,
        )
        return 1

    duplicates = duplicate_locations(text)
    for key, line in duplicates:
        print(f"{display_path}:{line}: duplicate key {json.dumps(key)}")
    return int(bool(duplicates))


def main() -> int:
    root = Path.cwd()
    failed = False
    for path in iter_arb_files(root):
        if check_file(path, path.relative_to(root)):
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
