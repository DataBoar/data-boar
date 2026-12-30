"""The Ansible deployment keeps SSH host checks on and the POC database local."""

from __future__ import annotations

import configparser
from pathlib import Path

import pytest
import yaml
from jinja2 import Environment

ANSIBLE = Path(__file__).resolve().parents[1] / "deploy" / "ansible"
ROLE = ANSIBLE / "roles" / "poc_database"


def test_ssh_host_keys_are_checked() -> None:
    cfg = configparser.ConfigParser()
    cfg.read(ANSIBLE / "ansible.cfg", encoding="utf-8")
    assert cfg.getboolean("defaults", "host_key_checking") is True


@pytest.mark.parametrize("name", ["README.md", "README.pt_BR.md"])
def test_readme_shows_how_to_verify_the_host_key(name: str) -> None:
    text = (ANSIBLE / name).read_text(encoding="utf-8")
    assert "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub" in text
    assert "known_hosts" in text


def test_poc_database_binds_to_loopback_by_default() -> None:
    defaults = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text("utf-8"))
    assert defaults["poc_db_bind_address"] == "127.0.0.1"
    tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text("utf-8"))
    ports = [
        port
        for task in tasks
        for port in task.get("community.docker.docker_container", {}).get("ports", [])
    ]
    assert ports == [
        "{{ poc_db_bind_address }}:15432:5432",
        "{{ poc_db_bind_address }}:13306:3306",
    ]


@pytest.mark.parametrize(
    ("db_type", "docker", "port"),
    [
        ("postgres", True, 15432),
        ("mariadb", True, 13306),
        ("postgres", False, 5432),
        ("mariadb", False, 3306),
    ],
)
def test_poc_database_role_uses_the_port_it_publishes(
    db_type: str, docker: bool, port: int
) -> None:
    environment = Environment(autoescape=True)
    environment.filters["bool"] = bool
    tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text("utf-8"))
    by_name = {task["name"]: task for task in tasks}
    template = by_name["Set port based on db_type"]["ansible.builtin.set_fact"][
        "_poc_port"
    ]
    rendered = environment.from_string(template).render(
        poc_db_type=db_type, poc_db_docker_enabled=docker
    )
    assert rendered == str(port)
    if docker:
        published = [
            entry
            for task in tasks
            if f'poc_db_type == "{db_type}"' in task.get("when", [])
            for entry in task["community.docker.docker_container"]["ports"]
        ]
        assert [entry.split(":")[1] for entry in published] == [str(port)]
    wait = by_name["Wait for database to be ready"]["ansible.builtin.wait_for"]
    assert wait["port"] == "{{ _poc_port }}"
    populate = by_name["Populate POC database with synthetic data"]
    assert "--port {{ _poc_port }}" in populate["ansible.builtin.command"]
