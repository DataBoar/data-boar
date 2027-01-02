"""#2518: nosql via /extras pack (lean published image stays lean).

The image installs only the base SQL groups; ``pymongo``/``redis`` arrive from a
wheel pack built by a repository script for the image ABI (cp314t), mounted at
``/extras`` in Docker/podman and Kubernetes.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import stat
import sys
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "build_extras_pack.py"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_extras_pack", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_pack(root: Path, tags: list[str], modules: list[str]) -> Path:
    pack = root / "extras-pack"
    dist = pack / "fake-1.0.dist-info"
    dist.mkdir(parents=True)
    (dist / "WHEEL").write_text(
        "Wheel-Version: 1.0\n" + "".join(f"Tag: {tag}\n" for tag in tags),
        encoding="utf-8",
    )
    for module in modules:
        (pack / module).mkdir(parents=True, exist_ok=True)
    return pack


def test_script_exists_and_pins_image_abi() -> None:
    assert SCRIPT.is_file(), "scripts/build_extras_pack.py must build the /extras pack"
    body = SCRIPT.read_text(encoding="utf-8")
    for flag in (
        "--target",
        "--python-version",
        "--implementation",
        "--abi",
        "--platform",
    ):
        assert flag in body, flag
    assert "cp314t" in body
    assert "optional-dependencies" in body or "tomllib" in body


def test_extra_requirements_reads_pyproject_nosql() -> None:
    script = _load_script()
    assert script.extra_requirements(REPO / "pyproject.toml", "nosql") == [
        "pymongo>=4.0",
        "redis>=8.1.0",
        "dnspython>=2.6.1",
    ]


def test_validate_pack_accepts_cp314t_wheels(tmp_path: Path) -> None:
    script = _load_script()
    pack = _fake_pack(
        tmp_path,
        ["cp314-cp314t-manylinux_2_17_x86_64", "py3-none-any"],
        ["pymongo", "redis"],
    )
    assert script.validate_pack(pack, ["pymongo", "redis"]) == [
        "cp314-cp314t-manylinux_2_17_x86_64",
        "py3-none-any",
    ]


def test_validate_pack_rejects_gil_on_wheels(tmp_path: Path) -> None:
    script = _load_script()
    pack = _fake_pack(
        tmp_path,
        ["cp314-cp314-manylinux_2_17_x86_64"],
        ["pymongo", "redis"],
    )
    with pytest.raises(ValueError, match="cp314t"):
        script.validate_pack(pack, ["pymongo", "redis"])


def test_validate_pack_rejects_missing_nosql_modules(tmp_path: Path) -> None:
    script = _load_script()
    pack = _fake_pack(tmp_path, ["py3-none-any"], ["pymongo"])
    with pytest.raises(ValueError, match="redis"):
        script.validate_pack(pack, ["pymongo", "redis"])


@pytest.mark.skipif(os.name == "nt", reason="needs /bin/sh and POSIX file modes")
def test_build_with_umask_007_makes_pack_readable_by_uid_65532(tmp_path: Path) -> None:
    """#2518: host umask 007 must not leave 0770 dirs the image user cannot read."""
    script = _load_script()
    fake_python = tmp_path / "python"
    fake_python.write_text(
        "#!/bin/sh\n"
        "umask 007\n"
        'out=""\n'
        'while [ "$#" -gt 0 ]; do\n'
        '  if [ "$1" = "--target" ]; then out="$2"; shift 2; else shift; fi\n'
        "done\n"
        'mkdir -p "$out/pymongo" "$out/redis" "$out/dns" "$out/fake-1.0.dist-info"\n'
        'printf "Tag: cp314-cp314t-manylinux_2_17_x86_64\\n" '
        '> "$out/fake-1.0.dist-info/WHEEL"\n'
        ': > "$out/pymongo/__init__.py"\n'
        ': > "$out/redis/__init__.py"\n'
        ': > "$out/dns/__init__.py"\n'
        'printf "#!/bin/sh\\n" > "$out/tool"\n'
        'chmod 0770 "$out/tool"\n',
        encoding="utf-8",
    )
    fake_python.chmod(0o755)
    pack = tmp_path / "extras-pack"
    old_umask = os.umask(0o007)
    try:
        assert script.main(["--out", str(pack), "--python", str(fake_python)]) == 0
    finally:
        os.umask(old_umask)

    for directory in (
        pack,
        pack / "pymongo",
        pack / "redis",
        pack / "fake-1.0.dist-info",
    ):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o755, directory
    for file in (
        pack / "pymongo" / "__init__.py",
        pack / "redis" / "__init__.py",
        pack / "fake-1.0.dist-info" / "WHEEL",
        pack / "extras-pack.json",
    ):
        assert stat.S_IMODE(file.stat().st_mode) == 0o644, file
    assert stat.S_IMODE((pack / "tool").stat().st_mode) == 0o755


def test_docs_document_docker_and_kubernetes_extras_pack() -> None:
    script_name = "scripts/build_extras_pack.py"
    for name in (
        "docs/DOCKER_SETUP.md",
        "docs/DOCKER_SETUP.pt_BR.md",
        "deploy/README.md",
        "deploy/README.pt_BR.md",
    ):
        path = REPO / name
        assert path.is_file(), f"{name} must exist"
        text = path.read_text(encoding="utf-8")
        assert script_name in text, f"{name} must name the pack script"
        assert "nosql" in text, f"{name} must name the nosql extra"
        assert "pymongo" in text and "redis" in text, f"{name} must name both packages"
        assert "/extras:ro" in text, f"{name} must show the read-only mount"
        assert "Kubernetes" in text or "kubernetes" in text, (
            f"{name} must link Kubernetes"
        )
        assert "docker stack deploy" in text or "Swarm" in text.lower(), (
            f"{name} must cover the Swarm stack"
        )
        assert "65532" in text, f"{name} must state the pack is readable by UID 65532"


def test_kubernetes_extras_example_mounts_pack_at_extras() -> None:
    """D5.27-1/D5.27-2 (#2590): structural check, so the hardening cannot regress.

    A plain substring check on ``readOnly: true`` passes even if the
    ``extras-pack`` mount loses it, as long as the ``config`` mount keeps its
    own ``readOnly: true``. Parse the YAML and check each field by path.
    """
    import yaml

    path = REPO / "deploy" / "kubernetes" / "extras-nosql.example.yaml"
    assert path.is_file(), "Kubernetes extras example must exist"
    text = path.read_text(encoding="utf-8")
    assert "nosql" in text
    assert "redis" in text.lower() and "mongodb" in text.lower()

    lines = text.splitlines()
    image_line = next(i for i, line in enumerate(lines) if "image:" in line)
    assert "Pin a released tag or digest" in lines[image_line - 1]

    docs = list(yaml.safe_load_all(text))
    assert len(docs) == 1
    pod_spec = docs[0]["spec"]["template"]["spec"]

    pod_security = pod_spec["securityContext"]
    assert pod_security["runAsNonRoot"] is True
    assert pod_security["runAsUser"] == 65532
    assert pod_security["seccompProfile"]["type"] == "RuntimeDefault"

    containers = {c["name"]: c for c in pod_spec["containers"]}
    container = containers["data-boar"]
    assert container["securityContext"]["allowPrivilegeEscalation"] is False
    assert "ALL" in container["securityContext"]["capabilities"]["drop"]

    mounts = {m["name"]: m for m in container["volumeMounts"]}
    extras_mount = mounts["extras-pack"]
    assert extras_mount["mountPath"] == "/extras"
    assert extras_mount["readOnly"] is True

    volumes = {v["name"]: v for v in pod_spec["volumes"]}
    extras_volume = volumes["extras-pack"]
    assert extras_volume["hostPath"]["type"] == "Directory"

    host_path_line = next(i for i, line in enumerate(lines) if "hostPath:" in line)
    volume_line = max(
        i
        for i, line in enumerate(lines[:host_path_line])
        if line.strip() == "- name: extras-pack"
    )
    assert "use a read-only PVC on a real cluster" in lines[volume_line - 1]


def test_documented_container_commands_do_not_start_the_open_dashboard() -> None:
    """The image default listens on every interface and refuses to start without a key."""
    for name in (
        "docs/DOCKER_SETUP.md",
        "docs/DOCKER_SETUP.pt_BR.md",
        "deploy/README.md",
        "deploy/README.pt_BR.md",
    ):
        text = (REPO / name).read_text(encoding="utf-8").replace("\\\n", " ")
        runs = [
            line
            for line in text.splitlines()
            if line.startswith(("docker run", "podman run")) and "/extras:ro" in line
        ]
        assert len(runs) == 2, name
        for run in runs:
            assert run.endswith("data_boar:latest main.py --config /data/config.yaml")
            assert "--network " in run and "/data:/data" in run
        assert " kubernetes/configmap.yaml" not in text, name


def test_kubernetes_extras_example_starts_without_an_api_key() -> None:
    import yaml

    path = REPO / "deploy" / "kubernetes" / "extras-nosql.example.yaml"
    pod = yaml.safe_load(path.read_text(encoding="utf-8"))["spec"]["template"]["spec"]
    (container,) = pod["containers"]
    assert {"name": "API_HOST", "value": "127.0.0.1"} in container["env"]
    # The kubelet cannot reach the pod's loopback, so the probe runs inside it.
    assert "127.0.0.1:8088/health" in container["readinessProbe"]["exec"]["command"][-1]


def test_swarm_stack_override_mounts_pack_at_extras() -> None:
    import yaml

    path = REPO / "deploy" / "docker-compose.extras-nosql.example.yml"
    assert path.is_file(), "Swarm stack override must exist"
    text = path.read_text(encoding="utf-8")
    assert "docker stack deploy" in text
    data = yaml.safe_load(text)
    volumes = data["services"]["data-boar"]["volumes"]
    assert any(isinstance(v, str) and v.endswith(":/extras:ro") for v in volumes), (
        volumes
    )


def test_nosql_extra_lists_pymongo_runtime_dependency():
    """The pack installs with --no-deps, so dnspython must be listed (#2590)."""
    import tomllib

    data = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    nosql = data["project"]["optional-dependencies"]["nosql"]
    assert any(req.startswith("dnspython") for req in nosql), nosql


def test_locked_lines_pin_version_and_wheel_hashes() -> None:
    """#2590: every nosql package comes from uv.lock, pinned and hashed."""
    script = _load_script()
    reqs = script.extra_requirements(REPO / "pyproject.toml", "nosql")
    lines = script.locked_requirement_lines(REPO / "uv.lock", reqs)
    assert [line.split("==")[0] for line in lines] == ["pymongo", "redis", "dnspython"]
    assert all(" --hash=sha256:" in line for line in lines), lines


def test_locked_lines_fail_closed_for_unknown_package() -> None:
    script = _load_script()
    with pytest.raises(ValueError, match="not found"):
        script.locked_requirement_lines(REPO / "uv.lock", ["no-such-package>=1"])


def test_pip_command_requires_hashes(tmp_path: Path) -> None:
    script = _load_script()
    req = tmp_path / "requirements.txt"
    cmd = script.pip_command(tmp_path, [], "python", require_hashes=True, req_file=req)
    assert cmd[-3:] == ["--require-hashes", "-r", str(req)]


def test_main_passes_require_hashes_and_r_to_subprocess(
    tmp_path: Path, monkeypatch
) -> None:
    import subprocess
    import tempfile

    """#2592 item 4: main() passes --require-hashes and -r <req_file> to subprocess.
    S6: the -r file must contain '==' and '--hash=sha256:'."""
    script = _load_script()

    captured: dict = {}

    def fake_run(cmd, check=True):
        captured["cmd"] = cmd
        # S6: read the -r file before the temp directory is cleaned up
        if "-r" in cmd:
            req_idx = cmd.index("-r")
            if req_idx + 1 < len(cmd):
                req_file = Path(cmd[req_idx + 1])
                if req_file.exists():
                    captured["req_content"] = req_file.read_text()
        # Simulate successful pip install by creating the fake pack
        out = Path(cmd[cmd.index("--target") + 1])
        out.mkdir(parents=True, exist_ok=True)
        (out / "pymongo").mkdir()
        (out / "redis").mkdir()
        (out / "dns").mkdir()
        dist = out / "fake-1.0.dist-info"
        dist.mkdir()
        (dist / "WHEEL").write_text("Tag: cp314-cp314t-manylinux_2_17_x86_64\n")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr("subprocess.run", fake_run)

    # Create minimal pyproject so extra_requirements finds the nosql extra
    out = tmp_path / "extras-pack"
    with tempfile.NamedTemporaryFile(mode="w", suffix=".toml", delete=False) as f:
        f.write(
            "[project.optional-dependencies]\n"
            'nosql = ["pymongo>=4.0", "redis>=8.1.0", "dnspython>=2.6.1"]\n'
        )
        cfg = Path(f.name)
    try:
        script.main(["--extra", "nosql", "--out", str(out), "--pyproject", str(cfg)])
    finally:
        cfg.unlink(missing_ok=True)

    assert captured["cmd"], "subprocess.run was not called"
    assert "--require-hashes" in captured["cmd"]
    assert "-r" in captured["cmd"]
    req_idx = captured["cmd"].index("-r")
    assert req_idx + 1 < len(captured["cmd"])
    req_file = Path(captured["cmd"][req_idx + 1])
    assert req_file.suffix == ".txt", req_file
    # S6: read the -r file content captured by fake_run
    req_content = captured.get("req_content", "")
    assert "==" in req_content, req_content
    assert "--hash=sha256:" in req_content, req_content


def test_locked_lines_normalize_names_requests_ntlm_resolves() -> None:
    """#2592 item 3: normalized names on both sides, so 'requests_ntlm'
    (PEP 503 normalization of the lock's 'requests-ntlm') resolves.
    S11: version is read from uv.lock, not hardcoded."""
    script = _load_script()
    lines = script.locked_requirement_lines(REPO / "uv.lock", ["requests_ntlm"])
    assert len(lines) == 1, lines
    line = lines[0]
    with (REPO / "uv.lock").open("rb") as handle:
        packages = tomllib.load(handle)["package"]
        locked = next(p["version"] for p in packages if p["name"] == "requests-ntlm")
    assert line.startswith(f"requests_ntlm=={locked} "), line
    assert "--hash=sha256:" in line, line


def test_locked_lines_version_mismatch_raises(tmp_path: Path) -> None:
    """#2592 item 3: a locked version that does not satisfy the requirement
    specifier must fail closed with ValueError."""
    script = _load_script()
    lock = tmp_path / "uv.lock"
    lock.write_text(
        "version = 1\nrevision = 5\n\n"
        "[[package]]\n"
        'name = "redis"\n'
        'version = "5.0.0"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        "wheels = [\n"
        '    { url = "https://files.pythonhosted.org/packages/x/y/redis-5.0.0-py3-none-any.whl",'
        ' hash = "sha256:0f9d9a9a4b2c8e1a3f5b7d9c1e2f4a6b8c0d2e4f6a8b0c2d4e6f8a0b2c4d6e8f" },\n'
        "]\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="does not satisfy"):
        script.locked_requirement_lines(lock, ["redis>=8.1.0"])


def test_locked_lines_version_match_passes(tmp_path: Path) -> None:
    """#2592 item 3: a locked version that DOES satisfy the specifier passes."""
    script = _load_script()
    lock = tmp_path / "uv.lock"
    lock.write_text(
        "version = 1\nrevision = 5\n\n"
        "[[package]]\n"
        'name = "redis"\n'
        'version = "8.1.0"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        "wheels = [\n"
        '    { url = "https://files.pythonhosted.org/packages/x/y/redis-8.1.0-py3-none-any.whl",'
        ' hash = "sha256:0f9d9a9a4b2c8e1a3f5b7d9c1e2f4a6b8c0d2e4f6a8b0c2d4e6f8a0b2c4d6e8f" },\n'
        "]\n",
        encoding="utf-8",
    )
    lines = script.locked_requirement_lines(lock, ["redis>=8.1.0"])
    assert len(lines) == 1, lines
    assert lines[0].startswith("redis==8.1.0"), lines[0]


def test_locked_requirement_lines_works_without_packaging_module(
    tmp_path, monkeypatch
) -> None:
    """#2592 B2: without the ``packaging`` package, pip's vendored copy is used."""
    real = {
        name: importlib.import_module(f"packaging.{name}")
        for name in ("requirements", "version")
    }
    for name, module in real.items():
        monkeypatch.setitem(sys.modules, f"pip._vendor.packaging.{name}", module)
        monkeypatch.setitem(sys.modules, f"packaging.{name}", None)

    script = _load_script()
    lock = tmp_path / "uv.lock"
    lock.write_text(
        "version = 1\nrevision = 5\n\n"
        "[[package]]\n"
        'name = "redis"\n'
        'version = "8.1.0"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        "wheels = [\n"
        '    { url = "https://files.pythonhosted.org/packages/x/y/redis-8.1.0-py3-none-any.whl",'
        ' hash = "sha256:0f9d9a9a4b2c8e1a3f5b7d9c1e2f4a6b8c0d2e4f6a8b0c2d4e6f8a0b2c4d6e8f" },\n'
        "]\n",
        encoding="utf-8",
    )
    lines = script.locked_requirement_lines(lock, ["redis>=8.1.0"])
    assert len(lines) == 1, lines
    assert lines[0].startswith("redis==8.1.0"), lines[0]
    assert "--hash=sha256:" in lines[0], lines[0]
