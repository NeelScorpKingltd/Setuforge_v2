"""Reset SetuForge public data and re-ingest the supplied snapshot.

This deliberately uses only named public application tables. It never accesses
Supabase Auth users or role metadata.
"""

import json
import sys
from pathlib import Path

from supabase import create_client
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codebase"))

from setuforge_app.config import Settings
from supabase_bootstrap import TABLE_ORDER, ingest


TABLES = [
    ("workflow_trace_events", ["trace_id"]), ("workflow_runs", ["run_id"]),
    ("assistant_messages", ["message_id"]), ("assistant_conversations", ["conversation_id"]),
    ("assistant_usage", ["request_id"]), ("notifications", ["notification_id"]),
    ("reservations", ["reservation_id"]), ("approvals", ["approval_id"]),
    ("plan_validations", ["validation_id"]), ("plan_allocations", ["plan_id", "offer_id", "component_id"]),
    ("plans", ["plan_id"]), ("incidents", ["incident_id"]),
    ("operational_events", ["log_id"]), ("historical_receipts", ["receipt_id"]),
    ("historical_purchase_orders", ["po_id"]), ("contact_endpoints", ["contact_id"]),
    ("documents", ["doc_id"]), ("supplier_messages", ["message_id"]),
    ("disruptions", ["event_id"]), ("tariff_policies", ["policy_id"]),
    ("fx_rates", ["rate_id"]), ("qualifications", ["qualification_id"]),
    ("supplier_offers", ["offer_id"]), ("supplier_capacity", ["capacity_id"]),
    ("inbound_shipments", ["inbound_id"]), ("inventory", ["inventory_id"]),
    ("sales_order_lines", ["line_id"]), ("sales_orders", ["order_id"]),
    ("customers", ["customer_id"]), ("bom", ["product_id", "component_id"]),
    ("products", ["product_id"]), ("components", ["component_id"]),
    ("suppliers", ["supplier_id"]), ("plants", ["plant_id"]),
    ("countries", ["country_code"]), ("metadata", ["key"]),
]


def main() -> None:
    """Delete named public rows and restore the canonical CSV snapshot."""

    load_dotenv()
    settings = Settings()
    client = create_client(settings.supabase_url, settings.supabase_service_role_key or settings.supabase_key)
    deleted: dict[str, int | str] = {}
    for table, keys in TABLES:
        try:
            rows = client.table(table).select(",".join(keys)).execute().data or []
            count = 0
            if len(keys) == 1:
                key = keys[0]
                for start in range(0, len(rows), 100):
                    values = [row[key] for row in rows[start : start + 100]]
                    if values:
                        client.table(table).delete().in_(key, values).execute()
                        count += len(values)
            else:
                for row in rows:
                    query = client.table(table).delete()
                    for key in keys:
                        query = query.eq(key, row[key])
                    query.execute()
                    count += 1
            deleted[table] = count
        except Exception as exc:
            deleted[table] = f"skipped:{type(exc).__name__}"
    print(json.dumps({"deleted": deleted}))
    ingest(Path("data/csv"), TABLE_ORDER, 200)
    print(json.dumps({"status": "reseeded", "tables": len(TABLE_ORDER)}))


if __name__ == "__main__":
    main()
