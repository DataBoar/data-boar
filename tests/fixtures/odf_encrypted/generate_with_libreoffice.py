"""Generate the password-protected ODF fixtures with a real LibreOffice (#2459).

Run with the system interpreter that ships python3-uno (NOT the project venv)::

    /usr/bin/python3 tests/fixtures/odf_encrypted/generate_with_libreoffice.py

It starts a private headless ``soffice`` with a throwaway profile (``mktemp``),
saves synthetic text through the UNO API with a password, and removes the
profile afterwards, also on failure. The outputs are committed so CI never
needs LibreOffice. Text is synthetic only (no real personal data).

ODF versions (``/org.openoffice.Office.Common/Save/ODF/DefaultVersion``):
* 4  -> ODF 1.2: AES-256-CBC, PBKDF2-HMAC-SHA1, SHA-256 start key.
* 2  -> ODF 1.1: Blowfish CFB, PBKDF2-HMAC-SHA1, SHA-1 start key.
* default of this LibreOffice build -> kept as is (may use an algorithm the
  scanner does not support; used for the "unsupported" test).
"""

from __future__ import annotations

import importlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# python3-uno exists only in the system interpreter, never in the project venv.
uno = importlib.import_module("uno")

HERE = Path(__file__).resolve().parent
PASSWORD = "odf-test-pass"
MARKER = (
    "SYNTHETIC ODF CANARY 2459 cpf 529.982.247-25 email fulano.sintetico@example.com"
)

# (file stem, factory, filter, odf DefaultVersion or None for the build default)
JOBS = [
    ("encrypted_aes256cbc", "swriter", "writer8", 4, ".odt"),
    ("encrypted_aes256cbc", "scalc", "calc8", 4, ".ods"),
    ("encrypted_aes256cbc", "simpress", "impress8", 4, ".odp"),
    ("encrypted_blowfish", "swriter", "writer8", 2, ".odt"),
    ("encrypted_default", "swriter", "writer8", None, ".odt"),
]


def _prop(name: str, value: object):
    p = uno.createUnoStruct("com.sun.star.beans.PropertyValue")
    p.Name = name
    p.Value = value
    return p


def _connect(pipe: str):
    local = uno.getComponentContext()
    resolver = local.ServiceManager.createInstanceWithContext(
        "com.sun.star.bridge.UnoUrlResolver", local
    )
    for _ in range(60):
        try:
            return resolver.resolve(
                f"uno:pipe,name={pipe};urp;StarOffice.ComponentContext"
            )
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("soffice did not accept the UNO connection")


def _odf_node(ctx):
    cp = ctx.ServiceManager.createInstanceWithContext(
        "com.sun.star.configuration.ConfigurationProvider", ctx
    )
    return cp.createInstanceWithArguments(
        "com.sun.star.configuration.ConfigurationUpdateAccess",
        (_prop("nodepath", "/org.openoffice.Office.Common/Save/ODF"),),
    )


def _set_odf_version(ctx, version: int) -> None:
    node = _odf_node(ctx)
    node.setPropertyValue("DefaultVersion", version)
    node.commitChanges()


def _fill(doc, factory: str) -> None:
    if factory == "swriter":
        doc.getText().setString(MARKER)
    elif factory == "scalc":
        doc.getSheets().getByIndex(0).getCellByPosition(0, 0).setString(MARKER)
    else:
        page = doc.getDrawPages().getByIndex(0)
        shape = doc.createInstance("com.sun.star.drawing.TextShape")
        page.add(shape)
        shape.setString(MARKER)


def main() -> int:
    profile = Path(tempfile.mkdtemp(prefix="lo-profile-2459-"))
    pipe = f"databoar2459_{os.getpid()}"
    proc = None
    try:
        proc = subprocess.Popen(
            [
                "soffice",
                "--headless",
                "--invisible",
                "--norestore",
                "--nologo",
                f"-env:UserInstallation={profile.as_uri()}",
                f"--accept=pipe,name={pipe};urp;",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        ctx = _connect(pipe)
        default_version = _odf_node(ctx).getPropertyValue("DefaultVersion")
        print(f"build default ODF DefaultVersion={default_version}")
        desktop = ctx.ServiceManager.createInstanceWithContext(
            "com.sun.star.frame.Desktop", ctx
        )
        for stem, factory, filt, version, ext in JOBS:
            if version is not None:
                _set_odf_version(ctx, version)
            else:
                _set_odf_version(ctx, default_version)
            doc = desktop.loadComponentFromURL(
                f"private:factory/{factory}", "_blank", 0, (_prop("Hidden", True),)
            )
            _fill(doc, factory)
            out = HERE / f"{stem}{ext}"
            doc.storeToURL(
                out.as_uri(),
                (_prop("FilterName", filt), _prop("Password", PASSWORD)),
            )
            doc.close(True)
            print(f"wrote {out.name}")
        try:
            desktop.terminate()
        except Exception:
            pass
        return 0
    finally:
        if proc is not None:
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
