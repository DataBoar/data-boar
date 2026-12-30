"""#2692 increment 2: deploy files — network_mode: host, API_HOST, sidecar."""

from __future__ import annotations

from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_PATH = REPO_ROOT / "deploy" / "docker-compose.yml"
ANSIBLE_PATH = (
    REPO_ROOT / "deploy" / "ansible" / "roles" / "data_boar" / "tasks" / "main.yml"
)
OPENTOFU_PATH = REPO_ROOT / "deploy" / "opentofu" / "main.tf"
K8S_DEPLOYMENT_PATH = REPO_ROOT / "deploy" / "kubernetes" / "deployment.yaml"


def test_compose_uses_host_network_and_api_host_env() -> None:
    """docker-compose.yml must use network_mode: host with API_HOST=127.0.0.1, no published ports."""
    data = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    service = data["services"]["data-boar"]
    # network_mode: host instead of ports
    assert service.get("network_mode") == "host", "must use network_mode: host"
    assert "ports" not in service, (
        "must not have published ports with network_mode: host"
    )
    # API_HOST must be set to 127.0.0.1
    env = service.get("environment", {})
    if isinstance(env, list):
        env_map = dict((item.split("=")[0], item.split("=")[1]) for item in env)
    else:
        env_map = env
    assert env_map.get("API_HOST") == "127.0.0.1", "API_HOST must be 127.0.0.1"
    # CONFIG_PATH should still be set
    assert env_map.get("CONFIG_PATH") == "/data/config.yaml"


def test_compose_documents_stack_deploy_limit() -> None:
    """docker stack deploy ignores network_mode; the file must say what to use instead."""
    text = COMPOSE_PATH.read_text(encoding="utf-8")
    assert "ignores network_mode" in text
    assert "external: true, name: host" in text


def test_ansible_swarm_uses_host_network_and_api_host_env() -> None:
    """Ansible Swarm tasks must use networks: [host] and env: API_HOST, not publish."""
    tasks = yaml.safe_load(ANSIBLE_PATH.read_text(encoding="utf-8"))
    (service,) = [
        t["community.docker.docker_swarm_service"]
        for t in tasks
        if "community.docker.docker_swarm_service" in t
    ]
    assert "publish" not in service, "Swarm deploy must not publish ports"
    assert service["networks"] == ["host"]
    assert service["env"]["API_HOST"] == "127.0.0.1"


def test_opentofu_uses_host_network_and_api_host_env() -> None:
    """OpenTofu must use network_mode = host with env API_HOST, not ports."""
    text = OPENTOFU_PATH.read_text(encoding="utf-8")
    # Must not have ports block
    app = text.split('resource "docker_container" "data_boar"')[1].split("\nresource ")[
        0
    ]
    assert "ports {" not in app, "OpenTofu must not publish ports with host network"
    code = [line.strip() for line in app.splitlines()]
    code = [" ".join(line.split()) for line in code if not line.startswith("#")]
    assert 'network_mode = "host"' in code, "OpenTofu network_mode should be host"
    assert 'env = ["API_HOST=127.0.0.1"]' in code, "OpenTofu must set API_HOST"


def test_k8s_deployment_has_proxy_sidecar() -> None:
    """Kubernetes deployment must use a proxy sidecar pattern per spec section 2."""
    text = K8S_DEPLOYMENT_PATH.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    containers = data["spec"]["template"]["spec"]["containers"]
    # Must have at least 2 containers (app + proxy)
    assert len(containers) >= 2, "K8s deployment must have app + proxy sidecar"
    # First container should be data-boar
    app = containers[0]
    assert app["name"] == "data-boar"
    # Proxy container
    proxy = containers[1]
    assert (
        "proxy" in proxy.get("name", "").lower()
        or "caddy" in str(proxy.get("image", "")).lower()
    ), "Second container should be a proxy (caddy)"
    # API_HOST should be 127.0.0.1 for the app
    app_env = {e["name"]: e["value"] for e in app.get("env", [])}
    assert app_env.get("API_HOST") == "127.0.0.1", "data-boar must bind to 127.0.0.1"
    # Proxy should listen on 8080 and forward to 8088
    proxy_args = proxy.get("args", [])
    assert any("8080" in str(a) for a in proxy_args), "proxy should listen on 8080"
    assert any("8088" in str(a) for a in proxy_args), "proxy should forward to 8088"
    # Proxy port should be 8080
    proxy_ports = proxy.get("ports", [])
    assert any(p.get("containerPort") == 8080 for p in proxy_ports), (
        "proxy port should be 8080"
    )


def test_k8s_service_and_probes_use_8080() -> None:
    """The kubelet cannot reach the app's loopback: probes and Service use the proxy port."""
    data = yaml.safe_load(K8S_DEPLOYMENT_PATH.read_text(encoding="utf-8"))
    containers = {c["name"]: c for c in data["spec"]["template"]["spec"]["containers"]}
    assert containers["proxy"]["readinessProbe"]["httpGet"]["port"] == 8080
    # TrustedHostMiddleware accepts only 127.0.0.1/localhost/api.host/api.trusted_hosts;
    # the kubelet's default Host header (pod IP) would get a 400 "Invalid host header".
    readiness_headers = {
        h["name"]: h["value"]
        for h in containers["proxy"]["readinessProbe"]["httpGet"].get("httpHeaders", [])
    }
    assert readiness_headers.get("Host") == "127.0.0.1", (
        "readiness must send Host: 127.0.0.1"
    )
    assert "livenessProbe" not in containers["proxy"]
    # Liveness runs inside the app container, so a hung app is the one restarted.
    command = containers["data-boar"]["livenessProbe"]["exec"]["command"]
    assert "127.0.0.1:8088/health" in command[-1]
    for name in ("service.yaml", "network-policy.example.yaml"):
        text = (REPO_ROOT / "deploy" / "kubernetes" / name).read_text(encoding="utf-8")
        assert "port: 8080" in text, name
        assert "port: 8088" not in text, name


def test_ansible_role_copies_a_compose_file_that_exists() -> None:
    playbook_dir = REPO_ROOT / "deploy" / "ansible"
    tasks = yaml.safe_load(
        (playbook_dir / "roles/data_boar/tasks/main.yml").read_text(encoding="utf-8")
    )
    src = next(
        task["ansible.builtin.copy"]["src"]
        for task in tasks
        if task["name"] == "Copy docker-compose file"
    )
    resolved = Path(src.replace("{{ playbook_dir }}", str(playbook_dir))).resolve()
    assert resolved == REPO_ROOT / "deploy" / "docker-compose.yml"
    assert resolved.is_file()
