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
import sys
from pathlib import Path

SKIPPED_DIRECTORIES = {"build", ".dart_tool", ".fvm"}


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


def skip_whitespace(text: str, index: int, line: int) -> tuple[int, int]:
    while index < len(text) and text[index] in " \t\r\n":
        if text[index] == "\n":
            line += 1
        index += 1
    return index, line


def duplicate_locations(text: str) -> list[tuple[str, int]]:
    """Return (key, line) for each duplicate key in valid JSON text.

    The parsed document knows which keys are duplicated, but json does not
    expose their positions. This scan only tracks object boundaries and key
    strings, so it can pair each duplicate with its line.
    """
    duplicates: list[tuple[str, int]] = []
    objects: list[set[str]] = []
    index = 0
    line = 1
    while index < len(text):
        character = text[index]
        if character == "\n":
            line += 1
            index += 1
        elif character == "{":
            objects.append(set())
            index += 1
        elif character == "}":
            if objects:
                objects.pop()
            index += 1
        elif character == '"':
            start = index
            start_line = line
            index += 1
            while index < len(text):
                if text[index] == "\\":
                    index += 2
                elif text[index] == "\n":
                    line += 1
                    index += 1
                elif text[index] == '"':
                    index += 1
                    break
                else:
                    index += 1
            literal = text[start:index]
            next_index, next_line = skip_whitespace(text, index, line)
            if next_index < len(text) and text[next_index] == ":" and objects:
                key = json.loads(literal)
                if key in objects[-1]:
                    duplicates.append((key, start_line))
                else:
                    objects[-1].add(key)
            index, line = next_index, next_line
        else:
            index += 1
    return duplicates


def check_file(path: Path, display_path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as error:
        print(f"{display_path}: cannot read: {error}", file=sys.stderr)
        return 1

    duplicate_keys: set[str] = set()

    def record_duplicates(pairs):
        seen: set[str] = set()
        for key, _ in pairs:
            if key in seen:
                duplicate_keys.add(key)
            seen.add(key)
        return dict(pairs)

    try:
        json.loads(text, object_pairs_hook=record_duplicates)
    except json.JSONDecodeError as error:
        print(
            f"{display_path}:{error.lineno}: invalid ARB JSON: {error.msg}",
            file=sys.stderr,
        )
        return 1

    if not duplicate_keys:
        return 0

    found = False
    for key, line in duplicate_locations(text):
        if key in duplicate_keys:
            print(f"{display_path}:{line}: duplicate key {json.dumps(key)}")
            found = True
    if not found:
        # A valid JSON document always yields a location above; keep a
        # line-less fallback so an unexpected mismatch still fails the check.
        for key in sorted(duplicate_keys):
            print(f"{display_path}: duplicate key {json.dumps(key)}")
    return 1


def main() -> int:
    root = Path.cwd()
    failed = False
    for path in iter_arb_files(root):
        if check_file(path, path.relative_to(root)):
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
