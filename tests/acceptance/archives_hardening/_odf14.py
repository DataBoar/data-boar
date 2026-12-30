"""Builds a real ODF 1.4 ``encrypted-package`` (.odt) from scratch.

Mirrors the format LibreOffice 24.8+ writes (AES-256-GCM, Argon2id key derivation,
SHA-256 start key, raw-DEFLATE packed payload) using only the stdlib (``zipfile``) to
hand-write the inner ``.odt`` and ``cryptography`` for the KDF/cipher. No
``connectors.*`` module is imported; this is input construction, not a peek at the
reader under test.

Deliberately NOT ``odfpy`` here: importing it (even just to build a fixture) pollutes
the pytest session's global ``sys.path`` with ``odfpy``'s own package directory (it
inserts itself so its internal ``import config`` resolves) — that then shadows this
*product's own* top-level ``config`` package for every test collected afterwards in
the same run, breaking unrelated tests. The product itself still uses ``odfpy`` at
runtime (one-shot subprocess, no shared session), so a hand-written ``content.xml`` /
``META-INF/manifest.xml`` that ``odf.opendocument.load()`` can parse is enough.
"""

from __future__ import annotations

import base64
import hashlib
import random
import zipfile
import zlib
from io import BytesIO
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from tests.acceptance.archives_hardening._zipcrypto import (
    INVALID_DEFLATE_STREAM,
    build_zip,
)

# Fixed seed: fixture bytes must be reproducible across runs/platforms (no os.urandom).
_RNG_SEED = 20250525

_MIMETYPE = b"application/vnd.oasis.opendocument.text"

_CONTENT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
 office:version="1.3">
 <office:body>
  <office:text>
   <text:p>{marker}</text:p>
{pad_paragraph}  </office:text>
 </office:body>
</office:document-content>
"""

_MANIFEST_XML = """<?xml version="1.0" encoding="UTF-8"?>
<manifest:manifest
 xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"
 manifest:version="1.3">
 <manifest:file-entry manifest:full-path="/" manifest:version="1.3"
  manifest:media-type="application/vnd.oasis.opendocument.text"/>
 <manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>
</manifest:manifest>
"""


def _inner_package(
    marker: str,
    pad_chars: int,
    inner_invalid_deflate_member: str | None = None,
    scratch: Path | None = None,
) -> bytes:
    """A real, minimal ``.odt`` zip (mimetype + content.xml + manifest.xml).

    ``inner_invalid_deflate_member`` adds one more member declared as DEFLATE whose bytes
    are undecodable; it needs ``scratch``, the path ``build_zip`` writes the zip to.
    """
    pad_paragraph = ""
    if pad_chars:
        # High-entropy filler (base64 of seeded-random bytes) so raw DEFLATE cannot
        # shrink it away — lets a test reach a target ciphertext size deterministically.
        pad = base64.b64encode(random.Random(_RNG_SEED).randbytes(pad_chars)).decode()[
            :pad_chars
        ]
        pad_paragraph = f"   <text:p>{pad}</text:p>\n"
    content_xml = _CONTENT_XML.format(marker=marker, pad_paragraph=pad_paragraph)
    if inner_invalid_deflate_member:
        assert scratch is not None, (
            "scratch is required with inner_invalid_deflate_member"
        )
        build_zip(
            scratch,
            [
                {"name": "mimetype", "data": _MIMETYPE},
                {"name": "content.xml", "data": content_xml.encode("utf-8")},
                {
                    "name": "META-INF/manifest.xml",
                    "data": _MANIFEST_XML.encode("utf-8"),
                },
                {
                    "name": inner_invalid_deflate_member,
                    "raw": INVALID_DEFLATE_STREAM,
                    "compress_type": zlib.DEFLATED,
                    "declared_size": 64,
                },
            ],
        )
        try:
            return scratch.read_bytes()
        finally:
            scratch.unlink()
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", _MIMETYPE)
        z.writestr("content.xml", content_xml)
        z.writestr("META-INF/manifest.xml", _MANIFEST_XML)
    return buf.getvalue()


def build_odf14_encrypted_odt(
    path: Path,
    *,
    marker: str,
    password: str,
    pad_chars: int = 0,
    extra_invalid_deflate_member: str | None = None,
    inner_invalid_deflate_member: str | None = None,
) -> None:
    """Write a password-protected ODF 1.4 ``.odt`` with ``marker`` in its text body.

    ``extra_invalid_deflate_member``, when given, is the name of an extra ZIP member
    (outside the reader's ``wanted`` set of ``encrypted-package`` /
    ``META-INF/manifest.xml``) whose declared compression is DEFLATE but whose bytes
    are deliberately undecodable (A5.25-1: a genuinely corrupted sibling member next to
    a readable ``encrypted-package``).

    ``inner_invalid_deflate_member`` is the same kind of member, but inside the decrypted
    inner package (a corrupted member next to a readable ``content.xml``).
    """
    plain_package = _inner_package(
        marker,
        pad_chars,
        inner_invalid_deflate_member,
        path.with_suffix(".inner"),
    )
    compressor = zlib.compressobj(6, zlib.DEFLATED, -zlib.MAX_WBITS)
    packed = compressor.compress(plain_package) + compressor.flush()

    rng = random.Random(_RNG_SEED)
    salt = rng.randbytes(16)
    iv = rng.randbytes(12)
    start_key = hashlib.sha256(password.encode("utf-8")).digest()
    key = Argon2id(
        salt=salt, length=32, iterations=3, lanes=4, memory_cost=65536
    ).derive(start_key)
    ciphertext = AESGCM(key).encrypt(iv, packed, None)

    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<manifest:manifest xmlns:manifest="
        '"urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
        'manifest:version="1.4" '
        'xmlns:loext="urn:org:documentfoundation:names:experimental:office:xmlns:loext:1.0">\n'
        ' <manifest:file-entry manifest:full-path="encrypted-package" '
        'manifest:media-type="application/vnd.oasis.opendocument.text" '
        f'manifest:size="{len(plain_package)}">\n'
        "  <manifest:encryption-data>\n"
        "   <manifest:algorithm manifest:algorithm-name="
        '"http://www.w3.org/2009/xmlenc11#aes256-gcm" '
        f'manifest:initialisation-vector="{base64.b64encode(iv).decode()}"/>\n'
        "   <manifest:start-key-generation "
        'manifest:start-key-generation-name="http://www.w3.org/2001/04/xmlenc#sha256" '
        'manifest:key-size="32"/>\n'
        "   <manifest:key-derivation manifest:key-derivation-name="
        '"urn:org:documentfoundation:names:experimental:office:manifest:argon2id" '
        'loext:argon2-iterations="3" loext:argon2-memory="65536" '
        'loext:argon2-lanes="4" '
        f'manifest:salt="{base64.b64encode(salt).decode()}" manifest:key-size="32"/>\n'
        "  </manifest:encryption-data>\n"
        " </manifest:file-entry>\n"
        "</manifest:manifest>\n"
    ).encode("utf-8")

    members = [
        {"name": "mimetype", "data": _MIMETYPE},
        {"name": "encrypted-package", "data": ciphertext},
        {"name": "META-INF/manifest.xml", "data": manifest},
    ]
    if extra_invalid_deflate_member:
        members.append(
            {
                "name": extra_invalid_deflate_member,
                "raw": INVALID_DEFLATE_STREAM,
                "compress_type": zlib.DEFLATED,
                "declared_size": 64,
            }
        )
    build_zip(path, members)
