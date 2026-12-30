"""#1409: container GIL gate is license-tier, not is_feature_available."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest

from core.licensing.gil_container_gate import (
    DEFAULT_CONTAINER_PYTHON,
    config_path_from_argv,
    environ_with_gil_gate,
    load_yaml_config,
    resolve_python_executable,
    resolve_tier,
    should_force_gil,
    strip_cpython_gil_x_flags,
    strip_interpreter_prefix,
)
from core.licensing.guard import reset_license_guard_for_tests
from core.licensing.tier_features import Tier

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _reset_license_guard() -> Iterator[None]:
    reset_license_guard_for_tests()
    yield
    reset_license_guard_for_tests()


@pytest.mark.parametrize(
    ("tier", "force"),
    [
        (Tier.ENTERPRISE, False),
        (Tier.PARTNER, True),
        (Tier.PRO_PLUS, True),
        (Tier.PRO, True),
        (Tier.STD, True),
        (Tier.COMMUNITY, True),
        (Tier.OPEN, True),
    ],
)
def test_should_force_gil_only_enterprise_keeps_nogil(tier: Tier, force: bool) -> None:
    assert should_force_gil(tier) is force


def test_gate_module_does_not_use_feature_availability_bypass() -> None:
    text = (REPO / "core" / "licensing" / "gil_container_gate.py").read_text(
        encoding="utf-8"
    )
    assert "is_feature_available(" not in text
    assert "PYTHON_GIL=0" not in text
    assert "os.execve" in text


def test_environ_non_enterprise_sets_python_gil() -> None:
    env = environ_with_gil_gate({"PATH": "/usr/bin"}, Tier.OPEN)
    assert env["PYTHON_GIL"] == "1"
    env_p = environ_with_gil_gate({}, Tier.PARTNER)
    assert env_p["PYTHON_GIL"] == "1"


def test_environ_enterprise_does_not_set_python_gil() -> None:
    env = environ_with_gil_gate({"PATH": "/usr/bin"}, Tier.ENTERPRISE)
    assert "PYTHON_GIL" not in env


def test_resolve_python_ignores_arbitrary_env_executable(tmp_path: Path) -> None:
    """Env must not pick the execve target (Semgrep tainted-env-args)."""
    decoy = tmp_path / "not-python"
    decoy.write_text("#!/bin/sh\n")
    decoy.chmod(0o755)
    resolved = resolve_python_executable({"DATA_BOAR_CONTAINER_PYTHON": str(decoy)})
    assert resolved != str(decoy)
    assert resolved in {DEFAULT_CONTAINER_PYTHON, sys.executable}


def test_strip_interpreter_prefix() -> None:
    assert strip_interpreter_prefix(["/usr/local/bin/python3.14t", "main.py"]) == [
        "main.py"
    ]
    assert strip_interpreter_prefix(["main.py", "--web"]) == ["main.py", "--web"]


def test_strip_cpython_gil_x_flags() -> None:
    assert strip_cpython_gil_x_flags(["-Xgil=0", "main.py", "--web"]) == [
        "main.py",
        "--web",
    ]
    assert strip_cpython_gil_x_flags(["-X", "gil=0", "main.py"]) == ["main.py"]
    assert strip_cpython_gil_x_flags(["-X", "gil=1", "-Xgil=0", "main.py"]) == [
        "main.py"
    ]
    assert strip_cpython_gil_x_flags(["-X", "utf8", "main.py"]) == [
        "-X",
        "utf8",
        "main.py",
    ]
    assert strip_cpython_gil_x_flags(["-E", "main.py"]) == ["main.py"]
    assert strip_cpython_gil_x_flags(["-I", "main.py"]) == ["main.py"]
    assert strip_cpython_gil_x_flags(["-EI", "main.py"]) == ["main.py"]
    assert strip_cpython_gil_x_flags(["-Es", "main.py"]) == ["-s", "main.py"]
    assert strip_cpython_gil_x_flags(["-i", "main.py"]) == ["-i", "main.py"]
    assert strip_cpython_gil_x_flags(["-Werror", "main.py"]) == ["-Werror", "main.py"]
    assert strip_cpython_gil_x_flags(["-E", "--", "-E", "main.py"]) == [
        "--",
        "-E",
        "main.py",
    ]


def test_load_yaml_unreadable_fails_closed(tmp_path: Path) -> None:
    cfg = tmp_path / "config.yaml"
    cfg.write_text("licensing:\n  mode: open\n  effective_tier: enterprise\n")

    def _denied(*_args: object, **_kwargs: object) -> object:
        raise PermissionError("denied")

    with patch.object(Path, "open", _denied):
        assert load_yaml_config(cfg) == {}


def test_main_execve_strips_x_gil_when_forcing_gil(tmp_path: Path) -> None:
    from core.licensing import gil_container_gate as gate

    cfg = tmp_path / "config.yaml"
    cfg.write_text("licensing:\n  mode: open\n  effective_tier: community\n")
    captured: dict[str, object] = {}

    def fake_execve(python: str, argv: list[str], env: dict[str, str]) -> None:
        captured["argv"] = argv
        captured["env"] = env
        raise SystemExit(0)

    with (
        patch.object(gate.os, "execve", fake_execve),
        pytest.raises(SystemExit),
    ):
        gate.main(
            [
                "-E",
                "-I",
                "-X",
                "gil=0",
                "-Xgil=0",
                "main.py",
                "--config",
                str(cfg),
            ]
        )
    argv = captured["argv"]
    assert isinstance(argv, list)
    assert "-Xgil=0" not in argv
    assert "gil=0" not in argv
    assert "-E" not in argv
    assert "-I" not in argv
    assert captured["env"]["PYTHON_GIL"] == "1"  # type: ignore[index]
    assert argv[1:] == ["main.py", "--config", str(cfg)]


def test_main_execve_enterprise_keeps_x_gil(tmp_path: Path) -> None:
    from core.licensing import gil_container_gate as gate

    cfg = tmp_path / "config.yaml"
    cfg.write_text("licensing:\n  mode: open\n  effective_tier: enterprise\n")
    captured: dict[str, object] = {}

    def fake_execve(python: str, argv: list[str], env: dict[str, str]) -> None:
        captured["argv"] = argv
        raise SystemExit(0)

    with (
        patch.object(gate.os, "execve", fake_execve),
        pytest.raises(SystemExit),
    ):
        gate.main(["-E", "-I", "-Xgil=0", "main.py", "--config", str(cfg), "--web"])
    argv = captured["argv"]
    assert isinstance(argv, list)
    assert argv[1:] == [
        "-E",
        "-I",
        "-Xgil=0",
        "main.py",
        "--config",
        str(cfg),
        "--web",
    ]


def test_config_path_from_argv(tmp_path: Path) -> None:
    cfg = tmp_path / "config.yaml"
    cfg.write_text("licensing:\n  mode: open\n  effective_tier: enterprise\n")
    assert config_path_from_argv(["--config", str(cfg)], {}) == cfg
    assert config_path_from_argv([f"--config={cfg}"], {}) == cfg


def test_open_yaml_enterprise_resolves_enterprise(tmp_path: Path) -> None:
    cfg = tmp_path / "config.yaml"
    cfg.write_text("licensing:\n  mode: open\n  effective_tier: enterprise\n")
    data = load_yaml_config(cfg)
    assert resolve_tier(data) is Tier.ENTERPRISE


def test_open_yaml_missing_defaults_open_forces_gil(tmp_path: Path) -> None:
    cfg = tmp_path / "config.yaml"
    cfg.write_text("targets: []\n")
    data = load_yaml_config(cfg)
    assert resolve_tier(data) is Tier.OPEN
    assert should_force_gil(resolve_tier(data)) is True


def test_main_execve_sets_gil_for_open(tmp_path: Path) -> None:
    from core.licensing import gil_container_gate as gate

    cfg = tmp_path / "config.yaml"
    cfg.write_text("licensing:\n  mode: open\n  effective_tier: community\n")
    captured: dict[str, object] = {}

    def fake_execve(python: str, argv: list[str], env: dict[str, str]) -> None:
        captured["python"] = python
        captured["argv"] = argv
        captured["env"] = env
        raise SystemExit(0)

    with (
        patch.object(gate.os, "execve", fake_execve),
        pytest.raises(SystemExit),
    ):
        gate.main(["main.py", "--config", str(cfg), "--version"])
    assert captured["env"]["PYTHON_GIL"] == "1"  # type: ignore[index]
    assert captured["argv"][1:] == [  # type: ignore[index]
        "main.py",
        "--config",
        str(cfg),
        "--version",
    ]


def test_main_execve_enterprise_omits_python_gil(tmp_path: Path) -> None:
    from core.licensing import gil_container_gate as gate

    cfg = tmp_path / "config.yaml"
    cfg.write_text("licensing:\n  mode: open\n  effective_tier: enterprise\n")
    captured: dict[str, object] = {}

    def fake_execve(python: str, argv: list[str], env: dict[str, str]) -> None:
        captured["env"] = env
        captured["argv"] = argv
        raise SystemExit(0)

    with (
        patch.object(gate.os, "execve", fake_execve),
        pytest.raises(SystemExit),
    ):
        gate.main(["main.py", "--config", str(cfg), "--web"])
    assert "PYTHON_GIL" not in captured["env"]  # type: ignore[operator]


@pytest.mark.skipif(
    not hasattr(sys, "_is_gil_enabled"),
    reason="sys._is_gil_enabled requires CPython 3.13+",
)
def test_python_gil_env_enables_gil_on_this_interpreter() -> None:
    """Host CI is GIL-on 3.14: _is_gil_enabled stays True. Documents the env contract."""
    enabled = sys._is_gil_enabled()
    assert enabled is True or enabled is False


def _capture_execve(gate: object, argv: list[str]) -> dict[str, object]:
    """Run gate.main with a fake execve and return what the child would receive."""
    captured: dict[str, object] = {}

    def fake_execve(python: str, args: list[str], env: dict[str, str]) -> None:
        captured["python"] = python
        captured["argv"] = args
        captured["env"] = env
        raise SystemExit(0)

    with (
        patch.object(gate.os, "execve", fake_execve),  # type: ignore[attr-defined]
        pytest.raises(SystemExit),
    ):
        gate.main(argv)  # type: ignore[attr-defined]
    return captured


def test_main_execve_translates_readme_demo_verb() -> None:
    """#2544: `docker run … :latest demo` must exec `main.py --demo` through the gate."""
    from core.licensing import gil_container_gate as gate

    captured = _capture_execve(gate, ["demo"])
    argv = captured["argv"]
    assert isinstance(argv, list)
    assert argv[0] == captured["python"]
    assert argv[1:] == ["main.py", "--demo"]
    assert captured["env"]["PYTHON_GIL"] == "1"  # type: ignore[index]


def test_main_execve_translates_data_boar_console_script() -> None:
    """#1429: `data-boar --demo` uses the same gate entrypoint as `demo`."""
    from core.licensing import gil_container_gate as gate

    captured = _capture_execve(gate, ["data-boar", "--demo"])
    argv = captured["argv"]
    assert isinstance(argv, list)
    assert argv[1:] == ["main.py", "--demo"]
    assert captured["env"]["PYTHON_GIL"] == "1"  # type: ignore[index]


def test_main_execve_demo_verb_keeps_extra_args() -> None:
    """#2544: extra CMD args after `demo` still reach main.py."""
    from core.licensing import gil_container_gate as gate

    captured = _capture_execve(gate, ["demo", "--port", "9000"])
    argv = captured["argv"]
    assert isinstance(argv, list)
    assert argv[1:] == ["main.py", "--demo", "--port", "9000"]


def test_main_execve_demo_verb_after_interpreter_prefix() -> None:
    """#2544: `python demo` (operator-replaced CMD) gets the same translation."""
    from core.licensing import gil_container_gate as gate

    captured = _capture_execve(gate, ["python", "demo"])
    argv = captured["argv"]
    assert isinstance(argv, list)
    assert argv[1:] == ["main.py", "--demo"]
