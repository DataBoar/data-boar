#!/usr/bin/env python3
"""Build an ABI-compatible ``/extras`` wheel pack for the lean published image (#2518).

Usage (repo root):
  python3 scripts/build_extras_pack.py --extra nosql --out ./extras-pack

The published image is free-threaded CPython 3.14 (ABI ``cp314t``). It installs
only the base SQL groups; other extras arrive as a wheel pack mounted at
``/extras`` (``PYTHONPATH=/extras:/app``). This script reads the extra's
requirements from ``pyproject.toml`` (source of truth), resolves wheels for the
image ABI, and refuses a pack that would trip ``verify_extras_abi`` at startup.
"""

from __future__ import annotations

import argparse
import json
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

IMAGE_PYTHON_VERSION = "3.14"
IMAGE_ABI = "cp314t"
IMAGE_PLATFORMS = ("manylinux_2_17_x86_64", "manylinux2014_x86_64", "any")
UNIVERSAL_TAGS = frozenset({"py2-none-any", "py3-none-any", "py2.py3-none-any"})


def extra_requirements(pyproject: Path, extra: str) -> list[str]:
    """Requirements declared in ``[project.optional-dependencies]`` for ``extra``."""
    with pyproject.open("rb") as handle:
        data = tomllib.load(handle)
    extras = data.get("project", {}).get("optional-dependencies") or {}
    if extra not in extras:
        raise ValueError(f"unknown extra {extra!r}: {sorted(extras)}")
    return list(extras[extra])


def wheel_tags(pack: Path) -> list[str]:
    """Every ``Tag:`` line from the pack's ``*.dist-info/WHEEL`` files."""
    tags: list[str] = []
    for wheel_meta in sorted(pack.rglob("*.dist-info/WHEEL")):
        for line in wheel_meta.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines():
            if line.startswith("Tag:"):
                tags.append(line.split(":", 1)[1].strip())
    return tags


def validate_pack(pack: Path, modules: list[str]) -> list[str]:
    """Fail closed unless the pack supplies ``modules`` and matches ``cp314t``."""
    missing = [m for m in modules if not (pack / m.split(".")[0]).exists()]
    if missing:
        raise ValueError(f"extras pack missing modules {missing!r} under {pack}")
    tags = wheel_tags(pack)
    if not tags:
        raise ValueError(f"no WHEEL metadata under {pack}")
    native = [t for t in tags if t not in UNIVERSAL_TAGS]
    bad = [t for t in native if IMAGE_ABI not in t]
    if bad:
        raise ValueError(
            f"pack has wheels outside image ABI {IMAGE_ABI}: {sorted(set(bad))!r}"
        )
    if not any(IMAGE_ABI in t for t in tags):
        raise ValueError(
            f"pack has no {IMAGE_ABI} wheel: the image ABI guard would reject it"
        )
    return sorted(set(tags))


def normalize_pack_permissions(pack: Path) -> None:
    """Make the pack readable by the image nonroot UID 65532 (#2518).

    A host with umask 007 leaves ``pip --target`` directories at 0770, which
    the image user cannot traverse. Directories become 0755; files 0644,
    keeping executable files (and native extensions) executable at 0755.
    """
    for path in sorted(pack.rglob("*")):
        if path.is_symlink():
            continue
        if path.is_dir():
            path.chmod(0o755)
        elif path.is_file():
            mode = stat.S_IMODE(path.stat().st_mode)
            path.chmod(0o755 if mode & 0o111 else 0o644)
    pack.chmod(0o755)


def pip_command(out: Path, requirements: list[str], python: str) -> list[str]:
    """Pip invocation that resolves wheels for the image interpreter, not the host.

    pip runs with --no-deps: every runtime dependency must be listed in the extra.
    """
    cmd = [
        python,
        "-m",
        "pip",
        "install",
        "--target",
        str(out),
        "--only-binary=:all:",
        "--no-deps",
        "--python-version",
        IMAGE_PYTHON_VERSION,
        "--implementation",
        "cp",
        "--abi",
        IMAGE_ABI,
    ]
    for platform in IMAGE_PLATFORMS:
        cmd += ["--platform", platform]
    return cmd + requirements


def _modules(requirements: list[str]) -> list[str]:
    from core.extras_manifest import modules_for_extra

    return modules_for_extra(requirements)


def pack_inventory(
    extra: str, requirements: list[str], tags: list[str]
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "extra": extra,
        "image_python_version": IMAGE_PYTHON_VERSION,
        "image_abi": IMAGE_ABI,
        "requirements": requirements,
        "modules": _modules(requirements),
        "wheel_tags": tags,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extra", default="nosql")
    parser.add_argument(
        "--out", type=Path, required=True, help="pack directory to create"
    )
    parser.add_argument("--pyproject", type=Path, default=ROOT / "pyproject.toml")
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="interpreter with pip installed (default: the one running this script)",
    )
    args = parser.parse_args(argv)

    requirements = extra_requirements(args.pyproject, args.extra)
    modules = _modules(requirements)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)

    subprocess.run(pip_command(out, requirements, args.python), check=True)
    tags = validate_pack(out, modules)
    inventory = pack_inventory(args.extra, requirements, tags)
    (out / "extras-pack.json").write_text(
        json.dumps(inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    normalize_pack_permissions(out)
    print(f"extras pack ready: {out} (image ABI {IMAGE_ABI}; tags {tags})")
    print(
        f"Docker:  docker run --rm -v {out}:/extras:ro fabioleitao/data_boar:latest ..."
    )
    print(
        f"podman:  podman run --rm -v {out}:/extras:ro fabioleitao/data_boar:latest ..."
    )
    print("Kubernetes: deploy/kubernetes/extras-nosql.example.yaml")
    print("Swarm: deploy/docker-compose.extras-nosql.example.yml")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
