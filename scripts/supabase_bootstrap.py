"""Prepare the supplied SetuForge snapshot for Supabase.

The script has two intentionally small modes:

* ``--emit-schema`` converts the supplied SQLite-oriented schema into a SQL file
  that can be reviewed and run in the Supabase SQL editor.
* ``--ingest`` inserts CSV rows through the Supabase service-role client after
  the schema has been created.

The source snapshot is never modified. Use a staging Supabase project first.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


TABLE_ORDER = [
    "countries", "plants", "suppliers", "components", "products", "bom",
    "customers", "sales_orders", "sales_order_lines", "inventory",
    "inbound_shipments", "supplier_capacity", "supplier_offers",
    "qualifications", "fx_rates", "tariff_policies", "disruptions",
    "supplier_messages", "documents", "contact_endpoints",
    "historical_purchase_orders", "historical_receipts", "operational_events",
    "metadata",
]


def default_pack_root() -> Path:
    """Return the self-contained repository root containing ``data/``."""

    return Path(__file__).resolve().parents[1]


def make_postgres_schema(source_schema: Path) -> str:
    """Remove SQLite-only statements and preserve the supplied constraints/views."""

    text = source_schema.read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if not line.strip().upper().startswith("PRAGMA ")]
    sql = "\n".join(lines)
    sql = sql.replace(" REAL ", " DOUBLE PRECISION ")
    sql = sql.replace(" REAL NOT NULL", " DOUBLE PRECISION NOT NULL")
    sql = sql.replace(" REAL CHECK", " DOUBLE PRECISION CHECK")
    return "CREATE EXTENSION IF NOT EXISTS pgcrypto;\n\n" + sql + "\n"


def read_rows(csv_dir: Path, table: str) -> list[dict[str, Any]]:
    """Read one supplied CSV table and coerce obvious numeric columns."""

    path = csv_dir / f"{table}.csv"
    if not path.exists():
        raise FileNotFoundError(f"missing source CSV: {path}")
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        for key, value in list(row.items()):
            if value == "":
                row[key] = None
            elif value.isdigit():
                row[key] = int(value)
            else:
                try:
                    row[key] = float(value) if "." in value else value
                except ValueError:
                    pass
    return rows


def ingest(csv_dir: Path, tables: list[str], batch_size: int) -> None:
    """Insert CSV rows into already-created Supabase tables in dependency order."""

    from supabase import create_client

    url = os.environ["SUPABASE_URL"]
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"]
    client = create_client(url, key)
    for table in tables:
        rows = read_rows(csv_dir, table)
        for start in range(0, len(rows), batch_size):
            client.table(table).insert(rows[start : start + batch_size]).execute()
        print(json.dumps({"table": table, "rows": len(rows), "status": "inserted"}))


def main() -> None:
    """Parse command-line options for schema generation and ingestion."""

    load_dotenv()

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack-root", type=Path, default=default_pack_root())
    parser.add_argument("--schema-output", type=Path, default=Path("output/supabase/000_source_schema.sql"))
    parser.add_argument("--emit-schema", action="store_true")
    parser.add_argument("--ingest", action="store_true")
    parser.add_argument("--tables", nargs="*", default=TABLE_ORDER)
    parser.add_argument("--batch-size", type=int, default=200)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not args.emit_schema and not args.ingest:
        parser.error("choose --emit-schema, --ingest or both")

    if args.emit_schema:
        args.schema_output.parent.mkdir(parents=True, exist_ok=True)
        args.schema_output.write_text(make_postgres_schema(args.pack_root / "data" / "schema.sql"), encoding="utf-8")
        print(f"wrote {args.schema_output}")

    if args.ingest:
        if args.dry_run:
            for table in args.tables:
                print(json.dumps({"table": table, "rows": len(read_rows(args.pack_root / "data" / "csv", table)), "status": "dry-run"}))
        else:
            ingest(args.pack_root / "data" / "csv", args.tables, args.batch_size)


if __name__ == "__main__":
    main()
