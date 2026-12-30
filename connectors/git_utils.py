"""Git-related utilities for credential containment (issue #2482).

The git ancestor guard must only count REAL repositories.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path


def _is_real_git_repo(git_path: Path) -> bool:
    """Check if a .git path represents a REAL git repository.

    A real git repo is identified by:
    - .git being a directory containing a HEAD file, OR
    - .git being a file whose content starts with `gitdir:`

    Returns False for empty .git directories or non-git files. One that cannot be
    read counts as real: the guard refuses the key when in doubt.
    """
    try:
        # os.stat, not Path.is_file(): newer Pythons hide a PermissionError there.
        if stat.S_ISDIR(os.stat(git_path).st_mode):
            return stat.S_ISREG(os.stat(git_path / "HEAD").st_mode)
        return git_path.read_text(encoding="utf-8").startswith("gitdir:")
    except (FileNotFoundError, UnicodeDecodeError):
        return False
    except OSError:
        return True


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
