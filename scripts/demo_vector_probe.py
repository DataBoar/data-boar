#!/usr/bin/env python3
"""Demo vector probe on the postgres posture path (#2488).

With DATABASE_URL: runs ``collect_postgres_posture`` (same hook as SQL scan) with
``stub://`` embeddings — no customer HTTP endpoint. Without URL: prints how to run.

Read-only SELECT. Output is row ids and scores only — never PII column values.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from config.loader import normalize_config  # noqa: E402
from core import rag_table_detector  # noqa: E402
from core.postgres_posture import collect_postgres_posture  # noqa: E402
from report.generator import _postgres_posture_rows  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402


def _synthetic_pii_findings(target: str, rag_tables: list[dict]) -> list[dict]:
    out: list[dict] = []
    for row in rag_tables:
        out.append(
            {
                "target_name": target,
                "schema_name": row.get("schema") or "public",
                "table_name": row["table"],
                "column_name": row["text_column"],
                "sensitivity_level": "HIGH",
                "pattern_detected": "SYNTHETIC_PROBE_FIXTURE",
            }
        )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL", ""),
        help="SQLAlchemy URL (optional)",
    )
    parser.add_argument("--target-name", default="demo-pgvector")
    args = parser.parse_args()
    fixture = _REPO / "tests/fixtures/pgvector_synthetic/schema.sql"
    if not args.database_url:
        print(
            "Set DATABASE_URL to exercise the posture + report path. "
            f"Fixture SQL: {fixture}"
        )
        return 0

    cfg = normalize_config(
        {
            "vector_probe": {
                "enabled": True,
                "embedding_url": "stub://8",
                "max_sample_rows": 50,
                "time_budget_seconds": 15,
            }
        }
    )
    vp = cfg["vector_probe"]
    engine = create_engine(args.database_url)
    with engine.connect() as conn:
        rag_tables = rag_table_detector.detect_rag_tables(conn)
    findings = _synthetic_pii_findings(args.target_name, rag_tables)
    payload = collect_postgres_posture(
        engine,
        {},
        partial_resume=False,
        vector_probe=vp,
        database_findings=findings,
        target_name=args.target_name,
    )

    print("=== postgres_posture.rag ===")
    print(json.dumps(payload["postgres_posture"]["rag"], indent=2, default=str))
    inv = [
        {
            "target_name": args.target_name,
            "raw_details": json.dumps(payload, ensure_ascii=False, default=str),
        }
    ]
    sheet_rows = _postgres_posture_rows(inv)
    print("\n=== Excel posture rows (rag_table only) ===")
    for row in sheet_rows:
        if row.get("Kind") == "rag_table":
            print(json.dumps(row, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
