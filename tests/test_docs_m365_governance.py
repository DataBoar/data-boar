"""Documentation guards for Microsoft 365 governance (#2266, T8.3).

Design: docs/desenho/T8.3.md — DT8.3-1 through DT8.3-5.
The prohibited-term list is shared with T8.4 (import this module).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

# DT8.3-1 / T8.4 — case-insensitive substring ban (not regex word boundaries).
M365_DOC_PROHIBITED_TERMS: tuple[str, ...] = (
    "undetectable",
    "stealth",
    "hidden",
    "covert",
    "indetectável",
    "oculto",
    "furtivo",
    "sem que o usuário saiba",
    "without the user knowing",
    "guarantees compliance",
    "garante conformidade",
)

_GOVERNANCE_EN = REPO_ROOT / "docs" / "ops" / "M365_GRAPH_GOVERNANCE.md"
_GOVERNANCE_PT = REPO_ROOT / "docs" / "ops" / "M365_GRAPH_GOVERNANCE.pt_BR.md"

_APP_ONLY_RUNBOOK_EN = REPO_ROOT / "docs" / "ops" / "M365_GRAPH_APP_ONLY_RUNBOOK.md"
_APP_ONLY_RUNBOOK_PT = (
    REPO_ROOT / "docs" / "ops" / "M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md"
)

_M365_STRICT_IDENTIFIER_REL: tuple[str, ...] = (
    "docs/ops/M365_GRAPH_GOVERNANCE.md",
    "docs/ops/M365_GRAPH_GOVERNANCE.pt_BR.md",
    "docs/ops/M365_GRAPH_APP_ONLY_RUNBOOK.md",
    "docs/ops/M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md",
    "docs/ops/M365_GRAPH_CUSTOMER_PILOT.md",
    "docs/ops/M365_GRAPH_CUSTOMER_PILOT.pt_BR.md",
    "docs/pitch/PITCH_CISO.md",
    "docs/pitch/PITCH_CISO.pt_BR.md",
    "docs/pitch/PITCH_DPO.md",
    "docs/pitch/PITCH_DPO.pt_BR.md",
    "docs/pitch/INDEX.md",
    "docs/pitch/INDEX.pt_BR.md",
    "docs/AUDIENCE_GUIDE.md",
    "docs/AUDIENCE_GUIDE.pt_BR.md",
)

_M365_LINK_SURFACE_REL: tuple[str, ...] = (
    "docs/TECH_GUIDE.md",
    "docs/TECH_GUIDE.pt_BR.md",
    "docs/USAGE.md",
    "docs/USAGE.pt_BR.md",
)

_PITCH_M365_HEADINGS: tuple[tuple[Path, str], ...] = (
    (REPO_ROOT / "docs" / "pitch" / "PITCH_CISO.md", "Microsoft 365"),
    (REPO_ROOT / "docs" / "pitch" / "PITCH_CISO.pt_BR.md", "Microsoft 365"),
    (REPO_ROOT / "docs" / "pitch" / "PITCH_DPO.md", "Microsoft 365"),
    (REPO_ROOT / "docs" / "pitch" / "PITCH_DPO.pt_BR.md", "Microsoft 365"),
)

_GUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_EMAIL_RE = re.compile(r"(?<!<)[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}(?!>)")
_ONMICROSOFT_RE = re.compile(r"(?<!<)[\w.-]*\.onmicrosoft\.com(?![\w.])", re.I)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_OFFICIAL_LINK_RE = re.compile(
    r"https://[^\s|]*(?:planalto\.gov\.br|eur-lex\.europa\.eu)[^\s|)]*"
)
_PLACEHOLDER_EMAIL_DOMAIN = "example.com"


def _allowed_placeholder_email(email: str) -> bool:
    """True when the address is @example.com or a subdomain thereof (not substring match)."""
    local, sep, domain = email.lower().rpartition("@")
    if not sep or not local:
        return False
    if domain == _PLACEHOLDER_EMAIL_DOMAIN:
        return True
    suffix = f".{_PLACEHOLDER_EMAIL_DOMAIN}"
    return domain.endswith(suffix) and len(domain) > len(suffix)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _heading_counts(text: str) -> dict[int, int]:
    counts = {1: 0, 2: 0, 3: 0}
    for line in text.splitlines():
        if line.startswith("### "):
            counts[3] += 1
        elif line.startswith("## "):
            counts[2] += 1
        elif line.startswith("# "):
            counts[1] += 1
    return counts


def _extract_pitch_m365_section(text: str, marker: str) -> str:
    start = None
    for line in text.splitlines():
        if line.startswith("## ") and marker in line:
            start = text.find(line)
            break
    if start is None:
        return ""
    rest = text[start + 1 :]
    nxt = rest.find("\n## ")
    if nxt == -1:
        return text[start:]
    return text[start : start + 1 + nxt]


def _section_five_table_rows(text: str) -> list[list[str]]:
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.strip().startswith("## 5."):
            start = i
            break
    if start is None:
        return []
    rows: list[list[str]] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        if not line.strip().startswith("|"):
            continue
        if "---" in line:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4:
            continue
        first = cells[0].lower()
        if first in ("provision", "dispositivo") or first.startswith("---"):
            continue
        rows.append(cells)
    return rows


def _prohibited_hits(text: str) -> list[str]:
    lowered = text.lower()
    return [term for term in M365_DOC_PROHIBITED_TERMS if term.lower() in lowered]


def _collect_relative_links(text: str) -> list[str]:
    pattern = re.compile(r"\[([^\]]*)\]\(([^)#]+)\)")
    out: list[str] = []
    for _label, path in pattern.findall(text):
        path = path.strip()
        if path.startswith(("http", "mailto:", "#")) or "://" in path:
            continue
        out.append(path)
    return out


def _resolve_md_link(link: str, base_file: Path) -> Path | None:
    file_part = link.split("#")[0].strip()
    if not file_part:
        return None
    base = base_file.parent
    candidate = (base / file_part).resolve()
    if candidate.is_file():
        return candidate
    # repo-root relative from docs/
    alt = (REPO_ROOT / file_part).resolve()
    if alt.is_file():
        return alt
    alt2 = (REPO_ROOT / "docs" / file_part).resolve()
    if alt2.is_file():
        return alt2
    return None


# --- DT8.3-1 ---


def test_DT8_3_1_governance_docs_avoid_prohibited_terms() -> None:
    for path in (_GOVERNANCE_EN, _GOVERNANCE_PT):
        assert path.is_file(), f"missing {path.relative_to(REPO_ROOT)}"
        hits = _prohibited_hits(_read(path))
        assert not hits, f"{path.name}: prohibited terms {hits}"


def test_DT8_3_1_app_only_runbooks_avoid_prohibited_terms() -> None:
    for path in (_APP_ONLY_RUNBOOK_EN, _APP_ONLY_RUNBOOK_PT):
        assert path.is_file(), f"missing {path.relative_to(REPO_ROOT)}"
        hits = _prohibited_hits(_read(path))
        assert not hits, f"{path.name}: prohibited terms {hits}"


def test_DT8_3_1_pitch_m365_sections_avoid_prohibited_terms() -> None:
    for path, marker in _PITCH_M365_HEADINGS:
        assert path.is_file(), f"missing {path.relative_to(REPO_ROOT)}"
        section = _extract_pitch_m365_section(_read(path), marker)
        assert section, f"{path.name}: no Microsoft 365 section"
        hits = _prohibited_hits(section)
        assert not hits, f"{path.name}: prohibited terms {hits}"


# --- DT8.3-2 ---


def test_DT8_3_2_governance_en_pt_br_heading_parity_and_cross_links() -> None:
    assert _GOVERNANCE_EN.is_file() and _GOVERNANCE_PT.is_file()
    en = _read(_GOVERNANCE_EN)
    pt = _read(_GOVERNANCE_PT)
    assert _heading_counts(en) == _heading_counts(pt), "heading level counts differ"
    head_en = en.splitlines()[:8]
    head_pt = pt.splitlines()[:8]
    assert any("M365_GRAPH_GOVERNANCE.pt_BR.md" in line for line in head_en)
    assert any("M365_GRAPH_GOVERNANCE.md" in line for line in head_pt)


# --- DT8.3-3 ---


@pytest.mark.parametrize(
    "rel",
    ("docs/ops/M365_GRAPH_GOVERNANCE.md", "docs/ops/M365_GRAPH_GOVERNANCE.pt_BR.md"),
)
def test_DT8_3_3_legal_basis_table_verification_column(rel: str) -> None:
    path = REPO_ROOT / rel
    assert path.is_file(), rel
    rows = _section_five_table_rows(_read(path))
    assert rows, "section 5 table has no data rows"
    for cells in rows:
        verified = cells[-1]
        if _DATE_RE.match(verified):
            row_text = " | ".join(cells)
            assert _OFFICIAL_LINK_RE.search(row_text), (
                f"dated row missing planalto/eur-lex https link: {verified!r}"
            )
        else:
            assert verified.startswith("[H]"), (
                f"verification cell must be YYYY-MM-DD or [H]: {verified!r}"
            )


# --- DT8.3-4 ---


def _assert_no_real_identifiers(rel: str, text: str) -> None:
    assert not _GUID_RE.search(text), f"{rel}: GUID-like token"
    for match in _EMAIL_RE.finditer(text):
        snippet = text[max(0, match.start() - 20) : match.end() + 20]
        assert (
            _allowed_placeholder_email(match.group(0))
            or "placeholder" in snippet.lower()
        ), f"{rel}: non-placeholder email {match.group(0)!r}"
    for match in _ONMICROSOFT_RE.finditer(text):
        assert False, f"{rel}: tenant hostname outside placeholder {match.group(0)!r}"


def test_DT8_3_4_rejects_example_com_substring_spoof_email() -> None:
    """CodeQL py/incomplete-url-substring-sanitization: evil-example.com is not example.com."""
    spoof = "team@evil-example.com"
    with pytest.raises(AssertionError, match="non-placeholder email"):
        _assert_no_real_identifiers("synthetic", f"Contact {spoof} for info.")
    assert _allowed_placeholder_email("user@example.com")
    assert _allowed_placeholder_email("user@mail.example.com")
    assert not _allowed_placeholder_email("user@evil-example.com")


@pytest.mark.parametrize("rel", _M365_STRICT_IDENTIFIER_REL)
def test_DT8_3_4_output_files_avoid_real_identifiers(rel: str) -> None:
    path = REPO_ROOT / rel
    assert path.is_file(), rel
    _assert_no_real_identifiers(rel, _read(path))


@pytest.mark.parametrize("rel", _M365_LINK_SURFACE_REL)
def test_DT8_3_4_link_surfaces_avoid_real_identifiers(rel: str) -> None:
    path = REPO_ROOT / rel
    assert path.is_file(), rel
    needles = ("M365_GRAPH_GOVERNANCE", "microsoft 365 via graph")
    scoped = "\n".join(
        line
        for line in _read(path).splitlines()
        if any(n.lower() in line.lower() for n in needles)
    )
    assert scoped.strip(), f"{rel}: expected M365 governance link lines"
    _assert_no_real_identifiers(rel, scoped)


# --- DT8.3-5 ---

_GOVERNANCE_LINK_SOURCES: tuple[tuple[Path, str], ...] = (
    (REPO_ROOT / "docs" / "TECH_GUIDE.md", "M365_GRAPH_GOVERNANCE"),
    (REPO_ROOT / "docs" / "TECH_GUIDE.pt_BR.md", "M365_GRAPH_GOVERNANCE"),
    (REPO_ROOT / "docs" / "USAGE.md", "M365_GRAPH_GOVERNANCE"),
    (REPO_ROOT / "docs" / "USAGE.pt_BR.md", "M365_GRAPH_GOVERNANCE"),
    (
        REPO_ROOT / "docs" / "ops" / "M365_GRAPH_CUSTOMER_PILOT.md",
        "M365_GRAPH_GOVERNANCE",
    ),
    (
        REPO_ROOT / "docs" / "ops" / "M365_GRAPH_CUSTOMER_PILOT.pt_BR.md",
        "M365_GRAPH_GOVERNANCE",
    ),
    (REPO_ROOT / "docs" / "pitch" / "INDEX.md", "M365_GRAPH_GOVERNANCE"),
    (REPO_ROOT / "docs" / "pitch" / "INDEX.pt_BR.md", "M365_GRAPH_GOVERNANCE"),
    (REPO_ROOT / "docs" / "AUDIENCE_GUIDE.md", "M365_GRAPH_GOVERNANCE"),
    (REPO_ROOT / "docs" / "AUDIENCE_GUIDE.pt_BR.md", "M365_GRAPH_GOVERNANCE"),
)


def test_DT8_3_5_new_governance_relative_links_resolve() -> None:
    broken: list[str] = []
    for base_file, needle in _GOVERNANCE_LINK_SOURCES:
        assert base_file.is_file(), base_file.relative_to(REPO_ROOT)
        text = _read(base_file)
        if needle not in text:
            broken.append(f"{base_file.name}: no link to governance doc")
            continue
        for link in _collect_relative_links(text):
            if "M365_GRAPH_GOVERNANCE" not in link:
                continue
            if _resolve_md_link(link, base_file) is None:
                broken.append(f"{base_file.name}: broken link {link!r}")
    assert not broken, broken


# --- T8.4 doc guards (design T8.4, documentation section) ---


def test_DT8_4_governance_mentions_app_only_implemented_not_validated() -> None:
    for path in (_GOVERNANCE_EN, _GOVERNANCE_PT):
        text = _read(path)
        lowered = text.lower()
        assert "app-only" in lowered or "app-only" in text
        assert "not validated" in lowered or "não validado" in lowered
        assert "7.4" in text
        assert "Modo app-only" in text or "App-only mode (customer" in text


def test_DT8_4_app_only_runbook_links_governance() -> None:
    for path in (_APP_ONLY_RUNBOOK_EN, _APP_ONLY_RUNBOOK_PT):
        text = _read(path)
        assert "M365_GRAPH_GOVERNANCE" in text
        assert "implemented" in text.lower() or "implementado" in text.lower()
        hits = _prohibited_hits(text)
        assert not hits, f"{path.name}: prohibited terms {hits}"
