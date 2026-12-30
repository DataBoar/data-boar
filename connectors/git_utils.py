"""Git-related utilities for credential containment (issue #2482).

The git ancestor guard must only count REAL repositories.
"""

from __future__ import annotations

import os
from pathlib import Path


def _is_real_git_repo(git_path: Path) -> bool:
    """Check if a .git path represents a REAL git repository.

    A real git repo is identified by:
    - .git being a directory containing a HEAD file, OR
    - .git being a file whose content starts with `gitdir:`

    Returns False for empty .git directories or non-git files.
    """
    if not git_path.exists():
        return False

    if git_path.is_dir():
        # .git is a directory - check for HEAD file
        head_file = git_path / "HEAD"
        return head_file.is_file()
    else:
        # .git is a file - check if it starts with gitdir:
        try:
            content = git_path.read_text(encoding="utf-8")
            return content.startswith("gitdir:")
        except (OSError, UnicodeDecodeError):
            return False


def git_ancestor_problem(path: Path) -> str | None:
    """Check if the path is inside a real git repository.

    Returns an error message if the path is inside a git repo, None otherwise.

    The check only counts .git as a repo if it's REAL (has HEAD or gitdir).
    """
    parent = path.parent

    for ancestor in (parent, *parent.parents):
        git_path = ancestor / ".git"
        if os.path.lexists(git_path) and _is_real_git_repo(Path(git_path)):
            return "it is inside a git repository"

    return None
