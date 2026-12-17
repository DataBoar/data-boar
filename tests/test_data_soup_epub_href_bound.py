"""Test that the href extraction loop in sample_epub_text is bounded (issue #2586)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from connectors.data_soup_formats import sample_epub_text


def test_epub_opf_href_loop_bounded(tmp_path: Path) -> None:
    """
    OPF with 2000+ hrefs that match no member, followed by one href that matches
    a member NOT otherwise read by the reader. The matched member's text should
    NOT be read because the loop breaks at 2000 iterations.

    The trick: put the target xhtml in META-INF/ so html_names is empty
    (it filters out META-INF), but the OPF href can still match it because
    the matching loop searches ALL names in the zip.
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        # Create an OPF with 2001 href entries
        # First 2000 hrefs point to non-existent files
        # The 2001st href points to a real xhtml file in META-INF/
        opf_content = ['<?xml version="1.0"?>']
        opf_content.append('<package xmlns="http://www.idpf.org/2007/opf">')
        opf_content.append("<manifest>")

        # 2000 hrefs that don't match any member
        for i in range(2000):
            opf_content.append(
                f'<item id="item{i}" href="OEBPS/nonexistent{i}.xhtml" media-type="application/xhtml+xml"/>'
            )

        # The 2001st href matches a real file in META-INF/
        # html_names will be EMPTY because it filters out META-INF/
        # but the OPF matching loop searches ALL names
        opf_content.append(
            '<item id="item2000" href="META-INF/secret.xhtml" media-type="application/xhtml+xml"/>'
        )

        opf_content.append("</manifest>")
        opf_content.append("<spine>")
        for i in range(2001):
            opf_content.append(f'<itemref idref="item{i}"/>')
        opf_content.append("</spine>")
        opf_content.append("</package>")

        z.writestr("OEBPS/content.opf", "\n".join(opf_content))

        # Add the real xhtml file in META-INF/ - html_names excludes META-INF
        # so this file is NOT read via the normal path
        z.writestr(
            "META-INF/secret.xhtml",
            '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml">'
            "<body><p>SECRET-CONTENT-SHOULD-NOT-BE-READ</p></body></html>",
        )

    epub_path = tmp_path / "book.epub"
    epub_path.write_bytes(buf.getvalue())

    text = sample_epub_text(epub_path, 5000)

    # Without the fix: the loop runs 2001 times, finds the 2001st href,
    # matches META-INF/secret.xhtml, adds it to to_read, and reads it
    # With the fix: the loop breaks at i >= 2000, never processes the 2001st href
    assert "SECRET-CONTENT-SHOULD-NOT-BE-READ" not in text, (
        "Bug: href loop is unbounded and read the 2001st match"
    )


def test_epub_opf_href_loop_normal_case_still_works(tmp_path: Path) -> None:
    """Sanity check: normal OPF with few hrefs still works correctly."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        opf_content = [
            '<?xml version="1.0"?>',
            '<package xmlns="http://www.idpf.org/2007/opf">',
            "<manifest>",
            '<item id="item1" href="OEBPS/chapter1.xhtml" media-type="application/xhtml+xml"/>',
            '<item id="item2" href="OEBPS/chapter2.xhtml" media-type="application/xhtml+xml"/>',
            "</manifest>",
            "<spine>",
            '<itemref idref="item1"/>',
            '<itemref idref="item2"/>',
            "</spine>",
            "</package>",
        ]
        z.writestr("OEBPS/content.opf", "\n".join(opf_content))

        z.writestr(
            "OEBPS/chapter1.xhtml",
            '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml">'
            "<body><p>CHAPTER-ONE</p></body></html>",
        )
        z.writestr(
            "OEBPS/chapter2.xhtml",
            '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml">'
            "<body><p>CHAPTER-TWO</p></body></html>",
        )

    epub_path = tmp_path / "book.epub"
    epub_path.write_bytes(buf.getvalue())

    text = sample_epub_text(epub_path, 5000)

    assert "CHAPTER-ONE" in text
    assert "CHAPTER-TWO" in text


def test_epub_opf_scan_is_capped_in_size(tmp_path: Path) -> None:
    """The href regex reads at most 2 MiB of the OPF, and says so (#2586 item 6)."""
    epub_path = tmp_path / "big.epub"
    with zipfile.ZipFile(epub_path, "w", zipfile.ZIP_STORED) as z:
        z.writestr(
            "content.opf",
            " " * (2 * 1024 * 1024) + '<item href="META-INF/late.xhtml"/>',
        )
        z.writestr("META-INF/late.xhtml", "<p>LATE-CONTENT</p>")
    seen: list[str] = []
    text = sample_epub_text(
        epub_path, 5000, on_read_barrier=lambda reason, detail: seen.append(reason)
    )
    assert "LATE-CONTENT" not in text
    assert seen == ["archive_budget_exceeded"]


def test_epub_opf_href_matches_exact_basename_only(tmp_path: Path) -> None:
    """An href "1.xhtml" must not pull a member that only ends with it."""
    src = tmp_path / "suffix.epub"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("OEBPS/content.opf", '<item href="1.xhtml"/>')
        z.writestr("META-INF/ch11.xhtml", "<p>MUST-NOT-BE-READ</p>")

    assert "MUST-NOT-BE-READ" not in sample_epub_text(src, max_chars=5000)


def test_epub_opf_same_basename_different_dirs_both_read(tmp_path: Path) -> None:
    """Two manifest hrefs with the same basename in different dirs must both resolve.

    The OPF lives in META-INF/ so its hrefs are relative to META-INF/, and the
    chapters live in META-INF/ too: html_names skips META-INF/, so only the
    OPF href loop reads them. Before the fix both hrefs collapsed to the first
    "ch1.xhtml" member and "CHAPTER-B-ONLY" was never read.
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "META-INF/content.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf">'
            "<manifest>"
            '<item id="a" href="A/ch1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="b" href="B/ch1.xhtml" media-type="application/xhtml+xml"/>'
            "</manifest>"
            "<spine>"
            '<itemref idref="a"/>'
            '<itemref idref="b"/>'
            "</spine></package>",
        )
        z.writestr(
            "META-INF/A/ch1.xhtml",
            '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml">'
            "<body><p>CHAPTER-A-ONLY</p></body></html>",
        )
        z.writestr(
            "META-INF/B/ch1.xhtml",
            '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml">'
            "<body><p>CHAPTER-B-ONLY</p></body></html>",
        )

    epub_path = tmp_path / "same-base.epub"
    epub_path.write_bytes(buf.getvalue())

    text = sample_epub_text(epub_path, 5000)

    assert "CHAPTER-A-ONLY" in text
    assert "CHAPTER-B-ONLY" in text
