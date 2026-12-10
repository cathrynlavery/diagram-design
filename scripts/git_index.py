"""Read staged files from the git index for the plugin ZIP builders.

build-claude-skill-zip.py and build-openai-plugin-zip.py package files as they
are staged, not as they sit in the working tree. Each builder passes its own
`git` runner, so a failed git call still names the builder that ran it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable


def index_entries(
    git: Callable[..., bytes], root: Path, pathspecs: list[str], errors: list[str]
) -> dict[str, str]:
    """Map each staged path under *pathspecs* to its blob id in the index."""
    raw = git(root, "ls-files", "-s", "-z", "--", *pathspecs)
    entries: dict[str, str] = {}
    unmerged: set[str] = set()
    for record in raw.split(b"\0"):
        if not record:
            continue
        meta, path_bytes = record.split(b"\t", 1)
        mode, blob, stage = meta.split()
        path = path_bytes.decode("utf-8")
        if stage != b"0":
            unmerged.add(path)
            continue
        if mode == b"160000":  # submodule, not a file
            continue
        if mode == b"120000":  # a symlink's blob is its target path, not content
            errors.append(f"{path} is a symlink; commit the file itself")
            continue
        entries[path] = blob.decode("ascii")
    for path in sorted(unmerged):
        errors.append(f"{path} has an unresolved merge conflict in the index")
    # `git add -N` records a path without content; it would ship as an empty file.
    pending = git(root, "diff", "--name-only", "-z", "--diff-filter=A", "--", *pathspecs)
    for path_bytes in pending.split(b"\0"):
        if path_bytes:
            path = path_bytes.decode("utf-8")
            entries.pop(path, None)
            errors.append(f"{path} is intent-to-add with no staged content; stage it or remove it")
    return entries
