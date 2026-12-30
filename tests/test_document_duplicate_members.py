"""EPUB and OOXML packages may repeat a member name: every entry is examined."""

from __future__ import annotations

import warnings
import zipfile
from pathlib import Path

from connectors.data_soup_formats import sample_epub_text
from connectors.filesystem_connector import _check_ooxml_archive_limits


def _zip(path: Path, members: list[tuple[str, str]]) -> Path:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # zipfile: duplicate name
        with zipfile.ZipFile(path, "w") as z:
            for name, body in members:
                z.writestr(name, body)
    return path


def test_epub_reads_each_entry_of_a_repeated_name(tmp_path: Path) -> None:
    book = _zip(
        tmp_path / "b.epub",
        [("ch1.xhtml", "<p>first</p>"), ("ch1.xhtml", "<p>second</p>")],
    )
    failures: list[tuple[str, str]] = []
    text = sample_epub_text(book, 1000, lambda r, d: failures.append((r, d)))
    assert text == "first second"
    assert not failures


def test_epub_manifest_reference_reads_each_entry_of_a_repeated_name(
    tmp_path: Path,
) -> None:
    # Only META-INF pages: the reader falls back to the manifest references.
    book = _zip(
        tmp_path / "b.epub",
        [
            ("META-INF/ch1.xhtml", "<p>first</p>"),
            ("META-INF/ch1.xhtml", "<p>second</p>"),
            ("book.opf", '<item href="META-INF/ch1.xhtml"/>'),
        ],
    )
    assert sample_epub_text(book, 1000) == "first second"


def test_ooxml_limit_counts_each_entry_of_a_repeated_name(tmp_path: Path) -> None:
    doc = _zip(
        tmp_path / "d.docx",
        [("word/document.xml", "x" * 5000), ("word/document.xml", "y")],
    )
    failures: list[tuple[str, str]] = []
    ok = _check_ooxml_archive_limits(
        doc,
        None,
        None,
        1000,
        None,
        lambda r, d: failures.append((r, d)),
    )
    assert ok is False
    assert [r for r, _ in failures] == ["archive_budget_exceeded"]
    assert "max_total_uncompressed" in failures[0][1]
