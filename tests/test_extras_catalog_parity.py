"""Extras catalog (pipx/PyPI) parity and discoverability guards — task 5.12 (#2464).

Design: ``docs/desenho/5.12.md``. The catalog lives in ``docs/PACKAGING_EXTRAS.md``
(+ ``.pt_BR.md``) between ``extras-catalog`` markers; the install guides carry a fixed
"which extra do I need?" block between ``extras-quick`` markers.

- D5.12-1: ``test_d5_12_1_catalog_matches_pyproject_extras``
- D5.12-2: ``test_d5_12_2_parity_guard_flags_new_extra``
- D5.12-3: ``test_d5_12_3_license_column_derived_from_feature_tier_map``
- D5.12-4: ``test_d5_12_4_catalog_and_guides_use_double_quoted_commands``
- D5.12-5: ``test_d5_12_5_quick_block_in_install_guides``
- D5.12-6: ``test_d5_12_6_docker_docs_name_image_base_extras``
- D5.12-11: ``test_d5_12_11_rust_accelerator_note_without_install_command``
- D5.12-12: ``test_d5_12_12_no_extra_requirement_names_a_boar_package``
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from core.extras_manifest import IMAGE_BASE_EXTRAS
from core.licensing.tier_features import FEATURE_TIER_MAP, Tier, is_feature_available

REPO = Path(__file__).resolve().parents[1]
PYPROJECT = REPO / "pyproject.toml"
CATALOG_EN = REPO / "docs" / "PACKAGING_EXTRAS.md"
CATALOG_PT = REPO / "docs" / "PACKAGING_EXTRAS.pt_BR.md"
CATALOGS = (CATALOG_EN, CATALOG_PT)

CATALOG_BEGIN = "<!-- extras-catalog:begin -->"
CATALOG_END = "<!-- extras-catalog:end -->"
QUICK_BEGIN = "<!-- extras-quick:begin -->"
QUICK_END = "<!-- extras-quick:end -->"

LICENSE_VALUES = frozenset({"open-core", "commercial"})
QUICK_EXTRAS = frozenset(
    {"postgres", "mysql", "mssql", "shares", "compressed", "richmedia"}
)

# Guide -> catalog file its "which extra" block must link to (C2 of the design).
QUICK_BLOCK_GUIDES: tuple[tuple[Path, Path], ...] = (
    (REPO / "QUICKSTART.md", CATALOG_EN),
    (REPO / "QUICKSTART.pt_BR.md", CATALOG_PT),
    (REPO / "docs" / "QUICKSTART_WINDOWS.md", CATALOG_PT),
    (REPO / "README.md", CATALOG_EN),
    (REPO / "README.pt_BR.md", CATALOG_PT),
    (REPO / "docs" / "TECH_GUIDE.md", CATALOG_EN),
    (REPO / "docs" / "TECH_GUIDE.pt_BR.md", CATALOG_PT),
)
# Guides that only link to the catalog (no install step of their own; C2 "Ponto").
LINK_ONLY_GUIDES: tuple[tuple[Path, Path], ...] = (
    (REPO / "docs" / "USAGE.md", CATALOG_EN),
    (REPO / "docs" / "USAGE.pt_BR.md", CATALOG_PT),
    (REPO / "docs" / "TROUBLESHOOTING.md", CATALOG_EN),
    (REPO / "docs" / "TROUBLESHOOTING.pt_BR.md", CATALOG_PT),
)
C2_FILES = tuple(p for p, _ in QUICK_BLOCK_GUIDES + LINK_ONLY_GUIDES)

# Extra -> FEATURE_TIER_MAP keys of the features it enables (DEC-4). ``()`` = no key.
EXTRA_FEATURE_KEYS: dict[str, tuple[str, ...]] = {
    "postgres": ("connector_postgresql",),
    "mysql": ("connector_mysql",),
    "mariadb": ("connector_mariadb",),
    "mssql": ("connector_mssql",),
    "mssql-pymssql": ("connector_mssql",),
    "mssql-pyodbc": ("connector_mssql",),
    "oracle": ("connector_oracle",),
    "sql-community": ("connector_postgresql", "connector_mysql", "connector_mariadb"),
    "sql-all": (
        "connector_postgresql",
        "connector_mysql",
        "connector_mariadb",
        "connector_mssql",
        "connector_oracle",
    ),
    "nosql": ("connector_mongodb", "connector_redis"),
    "bigdata": ("connector_snowflake",),
    "shares": ("connector_smb", "connector_cifs", "connector_webdav"),
    "compressed": ("compressed_files",),
    "richmedia": ("ocr_images", "rich_media_metadata"),
    "dataformats": ("data_soup_formats",),
    "dl": (),
    "detection-fuzzy": (),
    "legacy-doc": (),
    "grc-dashboard": (),
    "otel": (),
}

_EXTRA_CELL = re.compile(r"^`([a-z0-9][a-z0-9-]*)`$")
_BACKTICKED = re.compile(r"`([a-z0-9][a-z0-9-]*)`")
_MD_LINK = re.compile(r"\]\(([^)\s]+)\)")


def _pyproject_extras(path: Path = PYPROJECT) -> dict[str, list[str]]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return dict(data["project"]["optional-dependencies"])


def _between(text: str, begin: str, end: str, where: str) -> str:
    assert text.count(begin) == 1, f"{where}: expected one {begin!r}"
    assert text.count(end) == 1, f"{where}: expected one {end!r}"
    start = text.index(begin) + len(begin)
    stop = text.index(end)
    assert stop > start, f"{where}: {end!r} before {begin!r}"
    return text[start:stop]


def _table_rows(block: str) -> list[list[str]]:
    """Data rows of the first Markdown table in ``block`` (header and rule dropped)."""
    rows = [
        [c.strip() for c in ln.strip().strip("|").split("|")]
        for ln in block.splitlines()
        if ln.strip().startswith("|")
    ]
    return [r for r in rows[1:] if not all(set(c) <= {"-", ":", " "} for c in r)]


def _catalog_rows(path: Path) -> list[list[str]]:
    text = path.read_text(encoding="utf-8")
    return _table_rows(_between(text, CATALOG_BEGIN, CATALOG_END, path.name))


def _row_extra(path: Path, row: list[str]) -> str:
    m = _EXTRA_CELL.match(row[0])
    assert m, f"{path.name}: first cell is not a backticked extra name: {row[0]!r}"
    return m.group(1)


def parity_problems(pyproject: Path, catalog: Path) -> list[str]:
    """Differences between the pyproject extras and the catalog table (empty = in sync)."""
    expected = set(_pyproject_extras(pyproject))
    names = [_row_extra(catalog, r) for r in _catalog_rows(catalog)]
    problems: list[str] = []
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        problems.append(f"{catalog.name}: listed more than once: {dupes}")
    missing = sorted(expected - set(names))
    if missing:
        problems.append(f"{catalog.name}: missing from the table: {missing}")
    extra = sorted(set(names) - expected)
    if extra:
        problems.append(f"{catalog.name}: not in pyproject.toml: {extra}")
    return problems


def test_d5_12_1_catalog_matches_pyproject_extras() -> None:
    """D5.12-1: catalog rows == pyproject extras, EN and pt_BR in the same order."""
    problems = [p for c in CATALOGS for p in parity_problems(PYPROJECT, c)]
    assert not problems, problems
    en = [_row_extra(CATALOG_EN, r) for r in _catalog_rows(CATALOG_EN)]
    pt = [_row_extra(CATALOG_PT, r) for r in _catalog_rows(CATALOG_PT)]
    assert en == pt, f"row order differs between EN and pt_BR: {en} vs {pt}"


def test_d5_12_2_parity_guard_flags_new_extra(tmp_path: Path) -> None:
    """D5.12-2: a pyproject with one more extra makes the guard fail (not vacuous)."""
    text = PYPROJECT.read_text(encoding="utf-8")
    marker = "[project.optional-dependencies]\n"
    assert marker in text
    fake = tmp_path / "pyproject.toml"
    fake.write_text(
        text.replace(marker, marker + 'zz-new-extra-5-12 = ["rapidfuzz>=3.9.0"]\n'),
        encoding="utf-8",
    )
    for catalog in CATALOGS:
        problems = parity_problems(fake, catalog)
        assert any("zz-new-extra-5-12" in p for p in problems), problems


def test_d5_12_3_license_column_derived_from_feature_tier_map() -> None:
    """D5.12-3: License column = commercial iff an enabled feature needs > COMMUNITY."""
    extras = set(_pyproject_extras())
    assert set(EXTRA_FEATURE_KEYS) == extras, (
        "EXTRA_FEATURE_KEYS must name every pyproject extra exactly once: "
        f"missing {sorted(extras - set(EXTRA_FEATURE_KEYS))}, "
        f"extra {sorted(set(EXTRA_FEATURE_KEYS) - extras)}"
    )
    unknown = sorted(
        {k for keys in EXTRA_FEATURE_KEYS.values() for k in keys}
        - set(FEATURE_TIER_MAP)
    )
    assert not unknown, f"keys not in FEATURE_TIER_MAP: {unknown}"

    problems: list[str] = []
    for catalog in CATALOGS:
        for row in _catalog_rows(catalog):
            extra = _row_extra(catalog, row)
            if len(row) != 4:
                problems.append(f"{catalog.name}: {extra}: expected 4 cells, got {row}")
                continue
            paid = any(
                not is_feature_available(k, Tier.COMMUNITY)
                for k in EXTRA_FEATURE_KEYS.get(extra, ())
            )
            want = "commercial" if paid else "open-core"
            if row[-1] not in LICENSE_VALUES or row[-1] != want:
                problems.append(
                    f"{catalog.name}: {extra}: License {row[-1]!r}, want {want!r}"
                )
    assert not problems, problems


def test_d5_12_4_catalog_and_guides_use_double_quoted_commands() -> None:
    """D5.12-4: copy-paste commands use double quotes (cmd.exe-safe), never single."""
    problems: list[str] = []
    for catalog in CATALOGS:
        text = catalog.read_text(encoding="utf-8")
        for needle in (
            'pipx install "data-boar[',
            'pipx inject data-boar "data-boar[',
            "--check-extras",
        ):
            if needle not in text:
                problems.append(f"{catalog.name}: missing {needle!r}")
    for path in CATALOGS + C2_FILES:
        if "'data-boar[" in path.read_text(encoding="utf-8"):
            problems.append(f"{path.relative_to(REPO)}: single-quoted 'data-boar[")
    assert not problems, problems


def _resolves_to(guide: Path, href: str, target: Path) -> bool:
    href = href.split("#", 1)[0]
    if not href or "://" in href:
        return False
    return (guide.parent / href).resolve() == target.resolve()


def test_d5_12_5_quick_block_in_install_guides() -> None:
    """D5.12-5: fixed six-extra block, once, after the install command, linking the catalog."""
    pyproject = set(_pyproject_extras())
    problems: list[str] = []
    for guide, catalog in QUICK_BLOCK_GUIDES:
        name = str(guide.relative_to(REPO))
        text = guide.read_text(encoding="utf-8")
        if text.count(QUICK_BEGIN) != 1 or text.count(QUICK_END) != 1:
            problems.append(f"{name}: expected exactly one extras-quick block")
            continue
        block = _between(text, QUICK_BEGIN, QUICK_END, name)
        extras = set()
        for row in _table_rows(block):
            m = _EXTRA_CELL.match(row[-1])
            if m:
                extras.add(m.group(1))
        if extras != QUICK_EXTRAS:
            problems.append(
                f"{name}: block extras {sorted(extras)} != {sorted(QUICK_EXTRAS)}"
            )
        if not_in_pyproject := sorted(extras - pyproject):
            problems.append(
                f"{name}: block extras not in pyproject.toml: {not_in_pyproject}"
            )
        if not any(_resolves_to(guide, h, catalog) for h in _MD_LINK.findall(block)):
            problems.append(f"{name}: block has no link resolving to {catalog.name}")
        installs = [
            i
            for i in (
                text.find("pipx install data-boar"),
                text.find("pip install data-boar"),
            )
            if i >= 0
        ]
        block_at = text.index(QUICK_BEGIN)
        if not installs or block_at < min(installs):
            problems.append(f"{name}: block is not after the first install command")
        if guide.name.startswith("QUICKSTART."):
            heading = "## Path A" if guide.name == "QUICKSTART.md" else "## Caminho A"
            if heading not in text or block_at > text.index(heading):
                problems.append(f"{name}: block is not before {heading!r}")
    for guide, catalog in LINK_ONLY_GUIDES:
        text = guide.read_text(encoding="utf-8")
        if not any(_resolves_to(guide, h, catalog) for h in _MD_LINK.findall(text)):
            problems.append(f"{guide.relative_to(REPO)}: no link to {catalog.name}")
    assert not problems, problems


def _image_row_extras(path: Path, header: str) -> set[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    idx = next(
        (i for i, ln in enumerate(lines) if ln.strip().startswith(f"| {header}")), None
    )
    assert idx is not None, f"{path.name}: table header {header!r} not found"
    first_cell = lines[idx + 2].strip().strip("|").split("|")[0]
    return set(_BACKTICKED.findall(first_cell))


def test_d5_12_6_docker_docs_name_image_base_extras() -> None:
    """D5.12-6: Docker docs and deploy/README name exactly IMAGE_BASE_EXTRAS."""
    want = set(IMAGE_BASE_EXTRAS)
    assert (
        _image_row_extras(REPO / "docs" / "DOCKER_SETUP.md", "In the image (base)")
        == want
    )
    assert (
        _image_row_extras(REPO / "docs" / "DOCKER_SETUP.pt_BR.md", "Na imagem (base)")
        == want
    )
    deploy = (REPO / "deploy" / "README.md").read_text(encoding="utf-8").splitlines()
    lines = [ln for ln in deploy if "Extras in the image" in ln]
    assert len(lines) == 1, (
        f"deploy/README.md: expected one 'Extras in the image' line: {lines}"
    )
    assert set(_BACKTICKED.findall(lines[0])) == want, lines[0]
    assert any(
        _resolves_to(
            REPO / "deploy" / "README.md", h, REPO / "docs" / "DOCKER_SETUP.md"
        )
        for ln in deploy
        for h in _MD_LINK.findall(ln)
    ), "deploy/README.md: no link to docs/DOCKER_SETUP.md"


_INSTALL_ACCELERATOR = re.compile(r"install.*boar[-_]fast[-_]filter", re.IGNORECASE)


def test_d5_12_11_rust_accelerator_note_without_install_command() -> None:
    """D5.12-11: Rust note cites Pro+, #2185, boar_fast_filter; no install command for it."""
    problems: list[str] = []
    for catalog in CATALOGS:
        text = catalog.read_text(encoding="utf-8")
        for needle in ("Pro+", "#2185", "boar_fast_filter"):
            if needle not in text:
                problems.append(f"{catalog.name}: Rust note lacks {needle!r}")
        for ln in text.splitlines():
            if _INSTALL_ACCELERATOR.search(ln):
                problems.append(
                    f"{catalog.name}: install command for the accelerator: {ln!r}"
                )
    assert not problems, problems


_RECORDS_FAILURE_EN = re.compile(
    r"records?\s+a\s+failure\s+with\s+the\s+install\s+hint", re.IGNORECASE
)
_RECORDS_FAILURE_PT = re.compile(
    r"registra\s+uma\s+falha\s+com\s+a\s+dica\s+de\s+instala[cç][aã]o", re.IGNORECASE
)


def test_rust_accelerator_note_no_false_failure_claim() -> None:
    """Review fix: Rust note must not claim the connector 'records a failure' for missing accelerator.

    Real behavior: scan continues on Python regex path, a warning is logged,
    and --prefilter-status reports rust_extension_missing. No save_failure, no install hint.
    """
    problems: list[str] = []
    for catalog in CATALOGS:
        text = catalog.read_text(encoding="utf-8")
        if catalog.name.endswith(".pt_BR.md"):
            if _RECORDS_FAILURE_PT.search(text):
                problems.append(
                    f"{catalog.name}: falsely claims connector records a failure for missing Rust accelerator"
                )
        else:
            if _RECORDS_FAILURE_EN.search(text):
                problems.append(
                    f"{catalog.name}: falsely claims connector records a failure for missing Rust accelerator"
                )
    assert not problems, problems


def test_d5_12_12_no_extra_requirement_names_a_boar_package() -> None:
    """D5.12-12: no public extra requires a ``*boar*`` package except data-boar (DEC-7)."""
    problems = [
        f"{extra}: {req}"
        for extra, reqs in _pyproject_extras().items()
        for req in reqs
        if "boar" in (n := canonicalize_name(Requirement(req).name))
        and n != "data-boar"
    ]
    assert not problems, problems


def test_empty_extras_table_uses_five_column_header() -> None:
    """Review fix: empty --check-extras table uses the 5-column header (not the old 3-col)."""
    from core.extras_manifest import format_check_extras_table

    text = format_check_extras_table([])
    lines = text.splitlines()
    # Should have the 5-column header matching the populated table
    assert lines[0].split() == ["extra", "estado", "origem", "falta", "acao"], (
        f"empty table header is {lines[0]!r}, want 5-column header"
    )
    # And the message should be on the second line, not replace the header
    assert len(lines) == 2
    assert "(no extras declared)" in lines[1]
