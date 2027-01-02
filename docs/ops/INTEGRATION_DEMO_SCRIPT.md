# Integration demo script (partner)

**Português (Brasil):** [INTEGRATION_DEMO_SCRIPT.pt_BR.md](INTEGRATION_DEMO_SCRIPT.pt_BR.md)

What to show, in which order, what each step proves, and what **not** to promise. Synthetic data only, on one Linux machine, everything on loopback. Issue: [#2541](https://github.com/DataBoar/data-boar/issues/2541).

Longer walkthrough, including chat and ticket channels: [DEMO_ENTERPRISE_POC.md](../DEMO_ENTERPRISE_POC.md). More databases and shares: [deploy/demo-local](../../deploy/demo-local/README.md).

## Before the meeting

You need Linux, rootless Podman, `uv`, and a system `python3` with `pip` (for the `/extras` pack). Pull the images the day before.

```bash
uv run --no-sync --with "psycopg2-binary>=2.9.11" \
  python deploy/demo-local/integration_rehearsal.py --out ./demo-out
```

- It runs every step, checks the results, and removes its containers (`p5demo-*`) and temporary files.
- `--only text,siem` runs some steps. Exit code `1` means that a check failed.
- `demo-out/` gets `results.md`, `sample.xlsx` and `sample_report.md`. Do not commit the workbook.

## Order and what each step proves

| # | Step (`--only`) | Show | Proves |
| --- | --- | --- | --- |
| 1 | `text` | Text in, categories and counts out | Text can be checked before it goes to an LLM, and the answer never repeats the value |
| 2 | `siem` | Two scans, two events at the receiver | The receiver gets an authenticated event; the second has only what is new, and neither has personal data |
| 3 | `pgvector` | Three tables found, with the probe result | The product finds tables that keep text next to its vectors, and links them to the findings in that text |
| 4 | `s3` | Findings inside a bucket, plus one broken ZIP | It reads an S3-compatible server, and reports a file that it could not read |
| 5 | `redis` | `--check-extras` without and with the pack, then the scan | The published image gains a connector from a folder, without a rebuild |
| 6 | `sample` | The workbook | Files, database and bucket end in one report, with the failures in it |
| 7 | `upload` | Nothing: say that it does not exist yet | See "Do not promise" |

### Commands to type live

Text scan, command line:

```bash
echo "Contact: person1@example.com" | uv run --no-sync python main.py --scan-stdin
```

Text scan, API. The config needs `api.scan_text: true`, `api.require_api_key: true` and `api.api_key_from_env: DATA_BOAR_DEMO_API_KEY`. Use the port of your server:

```bash
curl -s http://127.0.0.1:8099/scan-text -H "X-API-Key: $DATA_BOAR_DEMO_API_KEY" \
  -H "Content-Type: application/json" -d '{"text": "Contact: person1@example.com"}'
```

Redis connector from a folder:

```bash
python3 scripts/build_extras_pack.py --extra nosql --out ./extras-pack
podman run --rm -v "$PWD/extras-pack:/extras:ro" \
  docker.io/fabioleitao/data_boar:1.8.1.post2 main.py --check-extras
```

Config examples: SIEM in [USAGE.md §5.2](../USAGE.md#52-findings-push-to-a-siem-or-webhook-pro), S3 and the vector probe also in [USAGE.md](../USAGE.md), `/extras` in [DOCKER_SETUP.md](../DOCKER_SETUP.md).

## Rehearsal of 2027-01-01

One full run on the primary Linux dev workstation, with other work on the same machine (the full test suite). Total: **2 min 7 s**. The steps `text`, `siem`, `pgvector` and `s3` ran from the `epic/post3` branch, commit `86b263631` (`1.8.1.post3`, prepared). `s3` ran again after #2731 was fixed. `redis` and `sample` ran on the published image `1.8.1.post2`.

| Step | Result | Observed | Time | Read and not read |
| --- | --- | --- | ---: | --- |
| `text` | OK | Command line and API gave the same answer: 1 `EMAIL`, 1 `LGPD_CPF`, no value. Clean text gave an empty list. Without the API key: 401 | 12.7 s | Whole text |
| `siem` | OK | 2 events with the token. First: 1 finding, no delta. Second: `new_findings_count: 1`, only the new file. No CPF or e-mail in either | 8.4 s | 2 of 2 files, 0 failures |
| `pgvector` | OK | 3 tables with text and vectors. `atendimento.texto` has CPF and e-mail; probe: `derived_from_pii` true, score 0.41 | 8.3 s | 24 of 24 vectors; text columns by sample; 0 failures |
| `s3` | OK | CPF and e-mail in 2 objects. Broken ZIP reported as `archive_read_error` and counted in `skipped` (`extract_failed=1`). `http://` without the opt-in flag refused | 11.7 s | 3 of 4 objects read, 1 not read, and the product counter agrees |
| `redis` | OK | `nosql` missing without the pack, `OK` from `/extras` with it. All 6 keys with personal data found (text, hash, list, set, sorted set, stream), plus 1 false positive | 59.0 s | 9 keys, below the limit set for the demo; 0 failures |
| `upload` | **Not available** | The tool refuses it with exit code `2` | 0.3 s | Nothing to read |
| `sample` | OK | 1 workbook with 12 findings, 6 of them `ML_DETECTED` only | 26.9 s | 3 files, 3 tables and 4 objects offered; the broken ZIP was not read |

The `redis` time includes downloading and building the pack.

Sample report, as text: [integration_demo_sample_report_2541_2027-01-01.md](evidence/integration_demo_sample_report_2541_2027-01-01.md).

**Effort saved is not measured.** These are machine times on a tiny corpus. Nobody timed the same work by hand, so there is no comparison to quote.

## Do not promise

- **Prospect upload.** It is not built ([#2289](https://github.com/DataBoar/data-boar/issues/2289), [#2290](https://github.com/DataBoar/data-boar/issues/2290)). `prospect.py up <name> --upload` refuses it.
- **Few false positives.** With the default model, text with no known word can come out as `HIGH`, `ML_DETECTED`, confidence 99 ([#2706](https://github.com/DataBoar/data-boar/issues/2706)). Point at the `LGPD_CPF` and `EMAIL` rows, and say this before the partner asks.
- **Full reading.** Database columns are read by sample. Redis reads 5 keys by default. From `1.8.1.post3` on it records `limit_reached` when it stops there; the `1.8.1.post2` image used in this demo does not ([#2732](https://github.com/DataBoar/data-boar/issues/2732)). The demo sets `file_scan.sample_limit: 5000`.
- **Redis with no tuning.** The demo also declares its key names as `non_sensitive` in `sensitivity_detection.ml_terms`. Without that, a key can be reported by its name, and its value is not read.
- **The coverage sheet of the `1.8.1.post2` image alone.** With the broken ZIP it says 4 of 4 objects, complete. `1.8.1.post3` says 3 of 4 ([#2731](https://github.com/DataBoar/data-boar/issues/2731)). Show "Scan failures" too.
- **The vector probe as proof.** The demo uses `stub://3`, a local stand-in, not a real embedding model. A high score does not prove personal data in the vectors, and a low one does not clear them.
- **A specific SIEM.** The receiver is a local stand-in for the Splunk HEC format. No real Splunk, Sentinel or Elastic was used here.
- **Every S3 vendor.** This run used MinIO over local HTTP. What was tested and what was not: [evidence of #2519](evidence/object_storage_minio_garage_2519_2027-01-01.md).
- **That the text scan blocks anything.** It answers with categories and counts; blocking or masking is up to the caller. It uses only the built-in patterns, so it does not catch a person's name in free text.
- **Speed or compliance.** The corpus is too small for a speed claim, and the report is evidence of what was read, not a legal opinion.

## If something goes wrong

| Symptom | Cause |
| --- | --- |
| The workbook says "Output withheld" | The scan ran from a development clone, which is marked `untrusted`. Use the published image |
| `config_error` on the bucket | `http://` needs both `allow_insecure_http` and `allow_private_networks` |
| `/scan-text` answers 404 | `api.scan_text` is off, which is the default |
| `nosql` is missing in `--check-extras` | The pack is not mounted at `/extras` |
