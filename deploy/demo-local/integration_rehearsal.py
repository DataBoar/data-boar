"""Integration demo rehearsal (#2541): run each step, check it, print a table.

Linux host tool (rootless Podman). Synthetic data only, loopback only, every
file in a temporary directory, containers named ``p5demo-*`` and removed at the
end. Narrative: docs/ops/INTEGRATION_DEMO_SCRIPT.md.

    uv run --no-sync --with "psycopg2-binary>=2.9.11" \\
        python deploy/demo-local/integration_rehearsal.py [--only siem,s3] [--out DIR]

Steps: text, siem, pgvector, s3, redis, upload, sample. ``--out`` keeps the
results table (Markdown) and a text version of the sample report.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import io
import json
import os
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PGVECTOR = os.environ.get("PGVECTOR_IMAGE", "docker.io/pgvector/pgvector:pg17")
MINIO = (
    "docker.io/bitnamilegacy/minio@sha256:"
    "451fe6858cb770cc9d0e77ba811ce287420f781c7c1b806a386f6896471a349c"
)
STEPS = ("text", "siem", "pgvector", "s3", "redis", "upload", "sample")
HARDEN = ["--cap-drop", "all", "--security-opt", "no-new-privileges"]


class CheckError(Exception):
    """A step ran, but the result is not the expected one."""


def check(ok: bool, message: str) -> None:
    if not ok:
        raise CheckError(message)


def fake_cpf(seed: int) -> str:
    """Checksum-valid CPF built from a counter: nobody's data, nothing to copy."""
    digits = [int(c) for c in f"{900000000 + seed:09d}"]
    for size in (10, 11):
        rest = sum(d * w for d, w in zip(digits, range(size, 1, -1), strict=True)) % 11
        digits.append(0 if rest < 2 else 11 - rest)
    s = "".join(map(str, digits))
    return f"{s[:3]}.{s[3:6]}.{s[6:9]}-{s[9:]}"


def people_csv(start: int, rows: int = 5) -> str:
    buf = io.StringIO()
    out = csv.writer(buf)
    out.writerow(["nome", "cpf", "email"])
    for i in range(start, start + rows):
        out.writerow([f"Pessoa Ficticia {i}", fake_cpf(i), f"pessoa{i}@example.com"])
    return buf.getvalue()


def zip_bytes(start: int) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("antigos.csv", people_csv(start))
    return buf.getvalue()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def run(
    cmd: list[str],
    *,
    env: dict[str, str] | None = None,
    stdin: str | bytes | None = None,
) -> subprocess.CompletedProcess[str]:
    done = subprocess.run(
        cmd,
        input=stdin.encode() if isinstance(stdin, str) else stdin,
        capture_output=True,
        timeout=600,
        cwd=REPO,
        env={**os.environ, **(env or {})},
        check=False,
    )
    out, err = (b.decode(errors="replace") for b in (done.stdout, done.stderr))
    return subprocess.CompletedProcess(cmd, done.returncode, out, err)


def must(cmd: list[str], **kw: Any) -> str:
    r = run(cmd, **kw)
    check(r.returncode == 0, f"{' '.join(cmd[:3])}: {(r.stderr or r.stdout)[-400:]}")
    return r.stdout


def wait_until(probe: Callable[[], bool], what: str, seconds: int = 60) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if probe():
            return
        time.sleep(0.5)
    raise CheckError(f"{what} not ready after {seconds} s")


@contextlib.contextmanager
def container(name: str, args: list[str]) -> Iterator[str]:
    full = f"p5demo-{name}"
    must(["podman", "run", "-d", "--rm", "--name", full, *HARDEN, *args])
    try:
        yield full
    finally:
        run(["podman", "rm", "-f", "-t", "3", full])


class Workdir:
    """One step's private config, SQLite file and report folder."""

    def __init__(self, root: Path, name: str):
        self.dir = root / name
        self.dir.mkdir()
        self.db = self.dir / "audit.db"
        self.out = self.dir / "out"
        self.out.mkdir()

    def config(self, targets: list[dict], **extra: Any) -> Path:
        cfg: dict[str, Any] = {
            "licensing": {"mode": "open", "effective_tier": "enterprise"},
            "targets": targets,
            "file_scan": {"extensions": [".csv", ".txt", ".json"]},
            "sqlite_path": str(self.db),
            "report": {"output_dir": str(self.out)},
            "api": {"audit_logs_dir": str(self.dir / "logs")},
        }
        for key, val in extra.items():
            cfg[key] = {**cfg.get(key, {}), **val}
        path = self.dir / "config.yaml"
        path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
        return path

    def rows(self, sql: str) -> list[sqlite3.Row]:
        con = sqlite3.connect(f"file:{self.db}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            return con.execute(sql).fetchall()
        finally:
            con.close()

    def findings(self, kind: str) -> list[sqlite3.Row]:
        return self.rows(
            f"SELECT * FROM {kind}_findings WHERE session_id ="  # noqa: S608  # nosec B608
            " (SELECT session_id FROM scan_sessions ORDER BY started_at DESC LIMIT 1)"
        )

    def failures(self) -> list[str]:
        return [
            f"{r['reason']}: {r['details']}"
            for r in self.rows("SELECT reason, details FROM scan_failures")
        ]

    def coverage(self) -> dict[str, Any]:
        rows = self.rows("SELECT raw_details FROM data_source_inventory")
        for r in rows:
            found = _find_key(json.loads(r["raw_details"] or "{}"), "objects_listed")
            if found:
                return found
        return {}


def _find_key(node: Any, key: str) -> dict[str, Any]:
    if isinstance(node, dict):
        if key in node:
            return node
        for val in node.values():
            hit = _find_key(val, key)
            if hit:
                return hit
    return {}


def scan(config: Path, env: dict[str, str] | None = None) -> str:
    return must([sys.executable, "main.py", "--config", str(config)], env=env)


def images() -> dict[str, str]:
    text = (HERE / "images.env").read_text(encoding="utf-8")
    return dict(re.findall(r'^(IMG_\w+)="([^"]+)"$', text, re.M))


def boar_cmd(data: Path, network: str, env: dict[str, str]) -> list[str]:
    """``podman run`` of the published image, up to (not including) its name."""
    cmd = ["podman", "run", "--rm", "--name", "p5demo-boar", "--network", network]
    cmd += ["--user", "65532:65532", "--userns", "keep-id:uid=65532,gid=65532"]
    cmd += [*HARDEN, "-v", f"{data}:/data"]
    cmd += ["-e", "DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS=127.0.0.1"]
    for name in env:  # the value comes from the environment, never from argv
        cmd += ["-e", name]
    return cmd


def labels(rows: list[sqlite3.Row], column: str) -> tuple[set[str], set[str]]:
    """Names with a pattern hit (CPF, e-mail) and names with an ML-only hit."""
    ml = {r[column] for r in rows if r["pattern_detected"].startswith("ML_")}
    return {r[column] for r in rows} - ml, ml


# ----------------------------------------------------------------- text
def step_text(root: Path) -> tuple[str, str]:
    cpf, mail = fake_cpf(1), "pessoa1@example.com"
    text = f"Resuma: cliente CPF {cpf}, contato {mail}"
    r = run([sys.executable, "main.py", "--scan-stdin"], stdin=text)
    check(r.returncode == 0, r.stderr[-300:])
    cli = json.loads(r.stdout)
    names = {f["category"] for f in cli["findings"]}
    check({"LGPD_CPF", "EMAIL"} <= names, f"stdin: {cli}")
    check(cpf not in r.stdout and mail not in r.stdout, "stdin: value in the output")
    clean = run([sys.executable, "main.py", "--scan-stdin"], stdin="Bom dia")
    check(json.loads(clean.stdout) == {"findings": []}, "stdin: clean text")

    w = Workdir(root, "text")
    key, port = secrets.token_urlsafe(24), free_port()
    cfg = w.config(
        [],
        api={
            "port": port,
            "scan_text": True,
            "require_api_key": True,
            "api_key_from_env": "DATA_BOAR_DEMO_API_KEY",
        },
    )
    log = (w.dir / "web.log").open("w")
    proc = subprocess.Popen(
        [sys.executable, "main.py", "--config", str(cfg), "--web"]
        + ["--allow-insecure-http", "--host", "127.0.0.1", "--port", str(port)],
        cwd=REPO,
        env={**os.environ, "DATA_BOAR_DEMO_API_KEY": key},
        stdout=log,
        stderr=log,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        wait_until(lambda: _http(f"{url}/health")[0] == 200, "web")
        body = json.dumps({"text": text}).encode()
        status, answer = _http(f"{url}/scan-text", body, key)
        check(status == 200, f"scan-text: HTTP {status} {answer[:200]}")
        check(json.loads(answer) == cli, "scan-text differs from --scan-stdin")
        no_key = _http(f"{url}/scan-text", body)[0]
        check(no_key == 401, f"scan-text without key: HTTP {no_key}")
    finally:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=30)
        log.close()
    return (
        f"both answered {json.dumps(cli['findings'])}; no value returned; "
        "clean text = empty list; no API key = 401",
        "2 of 2 texts",
    )


def _http(url: str, body: bytes | None = None, key: str = "") -> tuple[int, str]:
    req = urllib.request.Request(url, data=body)  # noqa: S310
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if key:
        req.add_header("X-API-Key", key)
    try:
        # URL is always the loopback address built above.
        with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310  # nosec B310
            return r.status, r.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")
    except OSError:
        return 0, ""


# ----------------------------------------------------------------- siem
@contextlib.contextmanager
def receiver() -> Iterator[tuple[int, list[tuple[str, str]]]]:
    got: list[tuple[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            got.append((self.headers.get("Authorization", ""), raw.decode()))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"text":"Success","code":0}')

        def log_message(self, format: str, *args: Any) -> None:
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield srv.server_port, got
    finally:
        srv.shutdown()
        srv.server_close()


def step_siem(root: Path) -> tuple[str, str]:
    w = Workdir(root, "siem")
    corpus = w.dir / "corpus"
    corpus.mkdir()
    (corpus / "clientes.csv").write_text(people_csv(10), encoding="utf-8")
    token = secrets.token_urlsafe(16)
    with receiver() as (port, got):
        cfg = w.config(
            [{"name": "arquivos", "type": "filesystem", "path": str(corpus)}],
            notifications={
                "enabled": True,
                "findings_push": {
                    "enabled": True,
                    "url": f"http://127.0.0.1:{port}/services/collector/event",
                    "adapter": "splunk_hec",
                    "auth_env": "API_DEMO_PUSH_TOKEN",
                    "allow_private_networks": True,
                },
            },
        )
        env = {"API_DEMO_PUSH_TOKEN": token}
        scan(cfg, env)
        (corpus / "novos.csv").write_text(people_csv(50), encoding="utf-8")
        scan(cfg, env)
    check(len(got) == 2, f"{len(got)} events received, expected 2")
    check(all(a == f"Splunk {token}" for a, _ in got), "wrong Authorization header")
    first, second = (json.loads(raw)["event"] for _, raw in got)
    delta = [
        (e.get("new_findings_count"), len(e.get("findings", [])))
        for e in (first, second)
    ]
    check(delta == [(None, 1), (1, 1)], f"delta (new, sent) = {delta}")
    for _, raw in got:
        check("@example.com" not in raw, "e-mail value in the event")
        check(not re.search(r"\d{3}\.\d{3}\.\d{3}-\d{2}", raw), "CPF value in event")
    return (
        "2 events, token in the header; 1st scan: 1 finding, no delta; "
        "2nd scan: new_findings_count=1 and only the new file; no value sent",
        f"2 files offered, {len(w.failures())} failures",
    )


# ------------------------------------------------------------- pgvector
@contextlib.contextmanager
def pgvector() -> Iterator[tuple[int, dict[str, str]]]:
    password, port = secrets.token_urlsafe(16), free_port()
    args = ["--user", "999:999", "--userns", "keep-id:uid=999,gid=999"]
    args += ["--memory", "512m", "-p", f"127.0.0.1:{port}:5432"]
    args += ["-e", "POSTGRES_USER=demo", "-e", "POSTGRES_DB=demo"]
    args += ["-e", f"POSTGRES_PASSWORD={password}", PGVECTOR]
    with container("pgvector", args) as name:
        psql = ["podman", "exec", "-i", name, "psql", "-h", "127.0.0.1"]
        psql += ["-U", "demo", "-d", "demo", "-q", "-v", "ON_ERROR_STOP=1"]
        ready = ["podman", "exec", name, "pg_isready", "-h", "127.0.0.1"]
        wait_until(lambda: run([*ready, "-U", "demo"]).returncode == 0, "postgres")
        schema = REPO / "tests/fixtures/pgvector_synthetic/schema.sql"
        must(psql, stdin=schema.read_text(encoding="utf-8"))
        # A table with real-shaped (synthetic) values, so that the probe follows
        # a finding made by this very scan.
        rows = ",".join(
            f"('Atendimento: CPF {fake_cpf(i)}, pessoa{i}@example.com','[0.9,0.1,0.0]')"
            for i in range(100, 120)
        )
        must(
            psql,
            stdin="CREATE TABLE atendimento (id serial PRIMARY KEY, texto text NOT NULL,"
            f" embedding vector(3) NOT NULL);INSERT INTO atendimento (texto, embedding) VALUES {rows};",
        )
        yield port, {"DATA_BOAR_DEMO_PG_PASS": password}


def pg_target(port: int) -> dict[str, Any]:
    return {
        "name": "pgvector",
        "type": "database",
        "driver": "postgresql+psycopg2",
        "host": "127.0.0.1",
        "port": port,
        "user": "demo",
        "pass_from_env": "DATA_BOAR_DEMO_PG_PASS",
        "database": "demo",
        "allow_private_networks": True,
        "allowed_hosts": ["127.0.0.1"],
    }


PROBE = {"enabled": True, "embedding_url": "stub://3", "max_sample_rows": 50}


def rag_rows(w: Workdir) -> list[dict[str, Any]]:
    for r in w.rows("SELECT raw_details FROM data_source_inventory"):
        rag = _find_key(json.loads(r["raw_details"] or "{}"), "rag").get("rag")
        if rag:
            return rag["tables"]
    return []


def step_pgvector(root: Path) -> tuple[str, str]:
    w = Workdir(root, "pgvector")
    with pgvector() as (port, env):
        scan(w.config([pg_target(port)], vector_probe=PROBE), env)
    rows = w.findings("database")
    found = {
        f"{r['table_name']}.{r['column_name']} ({r['pattern_detected']})" for r in rows
    }
    check("atendimento.texto (LGPD_CPF, EMAIL)" in found, f"{sorted(found)}")
    rag = {t["table"]: t for t in rag_rows(w)}
    check(set(rag) == {"atendimento", "kb", "memory"}, f"RAG tables: {sorted(rag)}")
    row = rag["atendimento"]
    check(row.get("derived_from_pii") is True, f"probe row: {row}")
    check(isinstance(row.get("v2_score"), int | float), f"no V2 score: {row}")
    summary = "; ".join(
        f"{n}: derived_from_pii={t.get('derived_from_pii')}, "
        f"v2_score={t.get('v2_score')}, rows={t.get('v2_rows_sampled')}"
        for n, t in sorted(rag.items())
    )
    sampled = sum(int(t.get("v2_rows_sampled") or 0) for t in rag.values())
    return (
        f"3 RAG tables; column findings in {', '.join(sorted(found))}; {summary}",
        f"{len(rag)} of 3 RAG tables; {sampled} of 24 vector rows; text columns by "
        f"sample; {len(w.failures())} failures",
    )


# ------------------------------------------------------------------- s3
@contextlib.contextmanager
def minio() -> Iterator[tuple[int, dict[str, str]]]:
    user, password = "demo" + secrets.token_hex(4), secrets.token_urlsafe(18)
    port = free_port()
    args = ["--memory", "512m", "-p", f"127.0.0.1:{port}:9000"]
    args += ["-e", f"MINIO_ROOT_USER={user}", "-e", f"MINIO_ROOT_PASSWORD={password}"]
    with container("minio", [*args, MINIO]) as name:
        url = f"http://127.0.0.1:{port}/minio/health/live"
        wait_until(lambda: _http(url)[0] == 200, "minio")
        mc = ["podman", "exec", "-i", name, "mc", "--config-dir", "/tmp/mc"]  # noqa: S108  # nosec B108
        must([*mc, "alias", "set", "demo", "http://127.0.0.1:9000", user, password])
        must([*mc, "mb", "demo/auditoria"])
        objects: dict[str, str | bytes] = {
            "rh/folha.csv": people_csv(200),
            "crm/contatos.csv": people_csv(300),
            "publico/leia.txt": "Texto sem dado pessoal.\n",
            # Cut in half: must be reported as not read, never as clean.
            "backup/quebrado.zip": zip_bytes(400)[:200],
        }
        for key, body in objects.items():
            must([*mc, "pipe", f"demo/auditoria/{key}"], stdin=body)
        env = {
            "DATA_BOAR_S3_ACCESS_KEY_ID": user,
            "DATA_BOAR_S3_SECRET_ACCESS_KEY": password,
        }
        yield port, env


def s3_target(port: int, **extra: Any) -> dict[str, Any]:
    return {
        "name": "minio",
        "type": "object_storage",
        "driver": "s3_compatible",
        "bucket": "auditoria",
        "region": "us-east-1",
        "endpoint_url": f"http://127.0.0.1:{port}",
        "addressing_style": "path",
        "allow_insecure_http": True,
        "allow_private_networks": True,
        "auth": {
            "access_key_id_from_env": "DATA_BOAR_S3_ACCESS_KEY_ID",
            "secret_access_key_from_env": "DATA_BOAR_S3_SECRET_ACCESS_KEY",
        },
        **extra,
    }


ARCHIVES = {"extensions": [".csv", ".txt", ".zip"], "scan_compressed": True}


def step_s3(root: Path) -> tuple[str, str]:
    w, refused = Workdir(root, "s3"), Workdir(root, "s3-refused")
    with minio() as (port, env):
        scan(w.config([s3_target(port)], file_scan=ARCHIVES), env)
        no_flag = s3_target(port, allow_insecure_http=False)
        scan(refused.config([no_flag]), env)
    found, ml = labels(w.findings("filesystem"), "file_name")
    check(found == {"folha.csv", "contatos.csv"}, f"pattern hits: {sorted(found)}")
    cov = w.coverage()
    pair = (cov.get("objects_listed"), cov.get("objects_scanned"))
    check(pair == (4, 3), f"coverage: {cov}")
    kinds = sorted(f.split(":")[0] for f in w.failures())
    check(
        kinds == ["archive_read_error", "skipped"]
        and any("extract_failed=1" in f for f in w.failures()),
        f"broken ZIP not reported: {w.failures()}",
    )
    why = [f.split(":")[0] for f in refused.failures()]
    check(why == ["config_error"], f"http without the flag: {refused.failures()}")
    return (
        f"CPF and e-mail in {len(found)} objects; ML-only hit in {sorted(ml)}; "
        f"broken ZIP reported as archive_read_error and counted as extract_failed; "
        "http without the opt-in flag refused (config_error)",
        f"{pair[1]} of {pair[0]} objects read, 1 not read ({cov['coverage']})",
    )


# ---------------------------------------------------------------- redis
def step_redis(root: Path) -> tuple[str, str]:
    w = Workdir(root, "redis")
    pack, data = w.dir / "pack", w.dir / "data"
    python = os.environ.get("DEMO_PIP_PYTHON", "/usr/bin/python3")  # needs pip
    build = [python, "scripts/build_extras_pack.py", "--extra", "nosql"]
    must([*build, "--out", str(pack)])
    password = secrets.token_urlsafe(16)
    target = {
        "name": "redis",
        "type": "database",
        "driver": "redis",
        "host": "127.0.0.1",
        "port": 6379,
        "pass_from_env": "DATA_BOAR_DEMO_REDIS_PASS",
        "allow_private_networks": True,
        "allowed_hosts": ["127.0.0.1"],
    }
    # Two settings that the demo needs, both documented in the script: the
    # default reads only 5 keys, and a key name unknown to the ML model is
    # reported by its name, so its value is never read.
    names = "u:1001 u:1002 u:1003 u:1004 u:1005 u:1006 created_at schema_migrate_log"
    terms = [{"text": n, "label": "non_sensitive"} for n in names.split()]
    cfg = w.config(
        [target],
        file_scan={"sample_limit": 5000},
        sensitivity_detection={"ml_terms": terms},
    )
    data.mkdir()
    (data / "out").mkdir()
    text = cfg.read_text(encoding="utf-8").replace(str(w.dir), "/data")
    (data / "config.yaml").write_text(text, encoding="utf-8")
    w.db = data / "audit.db"
    args = ["--user", "999:1000", "--userns", "keep-id:uid=999,gid=1000"]
    args += ["--memory", "64m", images()["IMG_REDIS"], "redis-server"]
    args += ["--requirepass", password, "--save", "", "--appendonly", "no"]
    with container("redis", args) as name:
        cli = ["podman", "exec", "-i", "-e", f"REDISCLI_AUTH={password}", name]
        wait_until(lambda: "PONG" in run([*cli, "redis-cli", "ping"]).stdout, "redis")
        seed = REPO / "deploy/lab-smoke-stack/init/redis/01_lab_smoke_seed.sh"
        seed_cmd = [*cli, "env", "REDIS_HOST=127.0.0.1", "sh", "-s"]
        must(seed_cmd, stdin=seed.read_text(encoding="utf-8"))
        keys = must([*cli, "redis-cli", "dbsize"]).strip()
        img = images()["IMG_BOAR"]
        env = {"DATA_BOAR_DEMO_REDIS_PASS": password}
        boar = boar_cmd(data, f"container:{name}", env)
        lean = must([*boar, img, "main.py", "--check-extras"], env=env)
        boar += ["-v", f"{pack}:/extras:ro"]
        packed = must([*boar, img, "main.py", "--check-extras"], env=env)
        must([*boar, img, "main.py", "--config", "/data/config.yaml"], env=env)
    line = {k: _extra_line(t) for k, t in (("lean", lean), ("packed", packed))}
    check("/extras" not in line["lean"], f"without the pack: {line['lean']}")
    check("/extras" in line["packed"], f"with the pack: {line['packed']}")
    found, ml = labels(w.findings("database"), "column_name")
    expected = {f"u:{n}" for n in range(1001, 1007)}
    check(expected <= found, f"pattern hits: {sorted(found)}; ML: {sorted(ml)}")
    return (
        f"image {img.rsplit(':', 1)[1]}: `{line['lean']}` without the pack, "
        f"`{line['packed']}` with it; pattern hits in {sorted(found)}; "
        f"ML-only hit in {sorted(ml)}",
        f"{keys} keys, below the limit of 5000; {len(w.failures())} failures",
    )


def _extra_line(table: str) -> str:
    for line in table.splitlines():
        if "nosql" in line:
            return " ".join(line.replace("|", " ").split())
    return "nosql: not listed"


# --------------------------------------------------------------- upload
def step_upload(root: Path) -> tuple[str, str]:
    """Not built: prove that the product says so, instead of showing a mock."""
    tool = str(REPO / "deploy/demo/prospect/prospect.py")
    r = run([sys.executable, tool, "up", "demo-teste", "--upload"])
    check(r.returncode == 2 and "upload" in r.stderr + r.stdout, f"{r.returncode}")
    raise NotImplementedError("not built (#2289, #2290); the tool refuses it, exit 2")


# --------------------------------------------------------------- sample
def step_sample(root: Path) -> tuple[str, str]:
    """Files, PostgreSQL and S3 in one scan by the published image.

    A scan from a development clone is marked ``untrusted`` and its workbook
    withholds the findings, so the sample report comes from the image.
    """
    w = Workdir(root, "sample")
    corpus = w.dir / "corpus"
    corpus.mkdir()
    (corpus / "clientes.csv").write_text(people_csv(10), encoding="utf-8")
    (corpus / "aviso.txt").write_text("Texto sem dado pessoal.\n", encoding="utf-8")
    (corpus / "arquivo.zip").write_bytes(zip_bytes(500))
    files = {"name": "arquivos", "type": "filesystem", "path": "/data/corpus"}
    with pgvector() as (pg, env1), minio() as (s3, env2):
        targets = [files, pg_target(pg), s3_target(s3)]
        cfg = w.config(targets, file_scan=ARCHIVES, vector_probe=PROBE)
        text = cfg.read_text(encoding="utf-8").replace(str(w.dir), "/data")
        cfg.write_text(text, encoding="utf-8")
        env = {**env1, **env2}
        boar = boar_cmd(w.dir, "host", env)
        img = images()["IMG_BOAR"]
        must([*boar, img, "main.py", "--config", "/data/config.yaml"], env=env)
    books = list(w.out.rglob("*.xlsx"))
    check(len(books) == 1, f"{len(books)} workbooks")
    shutil.copy(books[0], root / "sample.xlsx")
    db, fs = w.findings("database"), w.findings("filesystem")
    ml = sum(r["pattern_detected"] == "ML_DETECTED" for r in [*db, *fs])
    cov = w.coverage()
    return (
        f"1 workbook; {len(db)} database and {len(fs)} file findings, {ml} ML-only",
        f"3 files, 3 tables and {cov.get('objects_listed')} objects offered; "
        f"{len(w.failures())} failure(s): "
        + "; ".join(f.split(":")[0] for f in w.failures()),
    )


def workbook_text(path: Path, root: Path) -> str:
    """Text version of the workbook (``*.xlsx`` is ignored by Git)."""
    import openpyxl

    out = []
    for ws in openpyxl.load_workbook(path, read_only=True):
        out.append(f"## {ws.title}\n")
        rows = [
            [" ".join(str("" if c is None else c).split()).replace("|", "/") for c in r]
            for r in ws.iter_rows(values_only=True)
        ]
        for i, r in enumerate(rows):
            out.append("| " + " | ".join(r) + " |")
            if i == 0:
                out.append("|" + " --- |" * len(r))
        out.append("")
    text = "\n".join(out).replace(str(root), "<tmp>")
    return text.replace(socket.gethostname(), "<host>").replace(str(REPO), "<repo>")


def main() -> int:
    ap = argparse.ArgumentParser(description="Integration demo rehearsal (#2541)")
    ap.add_argument("--only", default=",".join(STEPS), help="comma-separated steps")
    ap.add_argument("--out", type=Path, help="folder for the table and the sample")
    a = ap.parse_args()
    wanted = a.only.split(",")
    if unknown := set(wanted) - set(STEPS):
        ap.error(f"unknown step: {', '.join(sorted(unknown))}")
    table = ["| Step | Result | Observed | Seconds | Read |", "|" + " --- |" * 5]
    failed = False
    with tempfile.TemporaryDirectory(prefix="p5demo-") as tmp:
        root = Path(tmp)
        for name in wanted:
            t0 = time.monotonic()
            try:
                seen, read = globals()[f"step_{name}"](root)
                result = "OK"
            except NotImplementedError as exc:
                result, seen, read = "NOT AVAILABLE", str(exc), "-"
            except (CheckError, subprocess.TimeoutExpired, OSError) as exc:
                result, seen, read, failed = "FAILED", str(exc), "-", True
            seen = " ".join(seen.replace("|", "/").split()).replace(tmp, "<tmp>")
            took = time.monotonic() - t0
            table.append(f"| {name} | {result} | {seen} | {took:.1f} | {read} |")
            print(table[-1], flush=True)
        if a.out:
            a.out.mkdir(parents=True, exist_ok=True)
            (a.out / "results.md").write_text("\n".join(table) + "\n", "utf-8")
            if (root / "sample.xlsx").exists():
                shutil.copy(root / "sample.xlsx", a.out / "sample.xlsx")
                text = workbook_text(root / "sample.xlsx", root)
                (a.out / "sample_report.md").write_text(text, "utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
