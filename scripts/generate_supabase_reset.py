"""Generate a destructive public-schema reset script for Supabase review."""

from pathlib import Path

from supabase_bootstrap import default_pack_root, make_postgres_schema


def main() -> None:
    """Write source schema plus runtime migration without executing it."""

    root = default_pack_root()
    output = root / "output" / "supabase" / "reset_and_recreate.sql"
    source = make_postgres_schema(root / "data" / "schema.sql")
    runtime = (root / "codebase" / "migrations" / "001_runtime.sql").read_text(encoding="utf-8")
    source_tables = [
        "operational_events", "historical_receipts", "historical_purchase_orders",
        "contact_endpoints", "documents", "supplier_messages", "disruptions",
        "tariff_policies", "fx_rates", "qualifications", "supplier_offers",
        "supplier_capacity", "inbound_shipments", "inventory", "sales_order_lines",
        "sales_orders", "customers", "bom", "products", "components", "suppliers",
        "plants", "countries", "metadata",
    ]
    runtime_tables = [
        "assistant_messages", "assistant_conversations", "assistant_usage",
        "notifications", "reservations", "approvals", "plan_validations",
        "plan_allocations", "plans", "incidents",
    ]
    drops = "drop view if exists v_available_inventory cascade;\ndrop view if exists v_open_component_demand cascade;\n"
    drops += "\n".join(f"drop table if exists public.{table} cascade;" for table in runtime_tables + source_tables)
    sql = (
        "-- DESTRUCTIVE: run only against the intended SetuForge staging project.\n"
        "-- This variant preserves Supabase schemas/roles and drops only known app objects.\n"
        + drops + "\n\n"
        + source + "\n\n-- Application-owned runtime tables and RPCs\n"
        + runtime + "\n"
        + "\n-- Server-side bootstrap/ingestion privileges\n"
        + "grant usage on schema public to service_role;\n"
        + "grant select, insert, update, delete on all tables in schema public to service_role;\n"
        + "grant usage, select, update on all sequences in schema public to service_role;\n"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(sql, encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
