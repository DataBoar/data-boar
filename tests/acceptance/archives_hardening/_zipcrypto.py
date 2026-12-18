"""Minimal, from-scratch ZIP builder with traditional PKWARE (ZipCrypto) encryption.

Self-contained (stdlib only: ``struct`` + ``zlib``). Not derived from, and not reused
by, any product module: it exists only to build test-fixture bytes, the same way an
operator's own tooling (7-Zip, WinRAR, Python's own ``zipfile`` for reading) would.
Round-trip verified against the stdlib ``zipfile`` reader (``zipfile.ZipFile.read(name,
pwd=...)``) while this file was written; see the 5.29 acceptance test for a smoke check.
"""

from __future__ import annotations

import random
import struct
import zlib
from pathlib import Path

# Fixed seed: fixture bytes must be reproducible across runs/platforms (no os.urandom).
_RNG_SEED = 20250529


def _gen_crc_table() -> list[int]:
    table = []
    for n in range(256):
        c = n
        for _ in range(8):
            c = (c >> 1) ^ 0xEDB88320 if c & 1 else c >> 1
        table.append(c)
    return table


_CRC_TABLE = _gen_crc_table()


def _crc_update(byte: int, crc: int) -> int:
    return (crc >> 8) ^ _CRC_TABLE[(crc ^ byte) & 0xFF]


class _ZipCryptoKeys:
    __slots__ = ("k0", "k1", "k2")

    def __init__(self, password: bytes) -> None:
        self.k0, self.k1, self.k2 = 0x12345678, 0x23456789, 0x34567890
        for b in password:
            self.update(b)

    def update(self, plain_byte: int) -> None:
        self.k0 = _crc_update(plain_byte, self.k0)
        self.k1 = (self.k1 + (self.k0 & 0xFF)) & 0xFFFFFFFF
        self.k1 = (self.k1 * 134775813 + 1) & 0xFFFFFFFF
        self.k2 = _crc_update((self.k1 >> 24) & 0xFF, self.k2)

    def stream_byte(self) -> int:
        k = self.k2 | 2
        return ((k * (k ^ 1)) >> 8) & 0xFF


def zipcrypto_encrypt(data: bytes, password: bytes, crc: int) -> bytes:
    """Traditional PKWARE encryption: 12-byte header + the data, same keystream."""
    keys = _ZipCryptoKeys(password)
    header = bytearray(random.Random(_RNG_SEED).randbytes(12))
    header[11] = (crc >> 24) & 0xFF  # check byte: high byte of the CRC-32
    out = bytearray(12 + len(data))
    for i, b in enumerate(header):
        out[i] = keys.stream_byte() ^ b
        keys.update(b)
    for i, b in enumerate(data):
        out[12 + i] = keys.stream_byte() ^ b
        keys.update(b)
    return bytes(out)


# A deliberately invalid raw-DEFLATE stream: BFINAL=1, BTYPE=0b11 (reserved — no such
# block type exists). ``zlib.decompressobj(-15).decompress(...)`` always raises
# ``zlib.error: ... invalid block type`` on it, regardless of zlib build or platform
# (unlike flipping a byte inside a real compressor's output, which is not guaranteed to
# land on a bit that actually breaks decoding).
INVALID_DEFLATE_STREAM = bytes([0x07, 0x00, 0x00, 0x00])


def build_zip(path: Path, members: list[dict]) -> None:
    """Write a flat (no Zip64) ZIP.

    Each member is a dict with ``name`` and either:

    * ``data`` + ``password`` (bytes): plaintext, ZipCrypto-encrypted (``ZIP_STORED``);
    * ``data`` (bytes) alone: written as-is as the on-disk member bytes, uncompressed
      (``ZIP_STORED``, ``declared_size`` defaults to ``len(data)``);
    * ``raw`` (bytes) + ``compress_type``: ``raw`` is written verbatim as the on-disk
      *compressed* bytes (e.g. ``INVALID_DEFLATE_STREAM``), tagged with that
      compression method; ``declared_size`` (default ``len(raw)``) is only the
      *declared* uncompressed size header field — nothing here decompresses ``raw`` to
      check it, which is the point when ``raw`` is deliberately undecodable.
    """
    buf = bytearray()
    central: list[tuple[bytes, int, int, int, int, int, int]] = []
    for m in members:
        name = m["name"].encode("utf-8")
        password = m.get("password")
        if "raw" in m:
            content = m["raw"]
            usize = m.get("declared_size", len(content))
            crc = 0
            flag = 0x00
            method = m.get("compress_type", 0)
        else:
            plain = m["data"]
            if password:
                crc = zlib.crc32(plain) & 0xFFFFFFFF
                content = zipcrypto_encrypt(plain, password, crc)
                usize = len(plain)
                flag = 0x01
            else:
                content = plain
                crc = zlib.crc32(plain) & 0xFFFFFFFF
                usize = m.get("declared_size", len(plain))
                flag = 0x00
            method = 0
        offset = len(buf)
        local = struct.pack(
            "<4sHHHHHIIIHH",
            b"PK\x03\x04",
            20,
            flag,
            method,
            0,
            0,
            crc,
            len(content),
            usize,
            len(name),
            0,
        )
        buf += local + name + content
        central.append((name, crc, len(content), usize, flag, method, offset))
    cd_start = len(buf)
    for name, crc, csize, usize, flag, method, offset in central:
        rec = struct.pack(
            "<4sHHHHHHIIIHHHHHII",
            b"PK\x01\x02",
            20,
            20,
            flag,
            method,
            0,
            0,
            crc,
            csize,
            usize,
            len(name),
            0,
            0,
            0,
            0,
            0,
            offset,
        )
        buf += rec + name
    cd_size = len(buf) - cd_start
    eocd = struct.pack(
        "<4sHHHHIIH",
        b"PK\x05\x06",
        0,
        0,
        len(central),
        len(central),
        cd_size,
        cd_start,
        0,
    )
    buf += eocd
    path.write_bytes(bytes(buf))
