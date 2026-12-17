# SetuForge data model: ERD and star-schema recommendation

This document is based on the supplied `schema.sql`, `DATA_GUIDE.md` and the
provided SQLite snapshot. The relational model is the source of truth for
operational decisions. The star schema described below is an optional read-only
analytics layer.

## 1. Operational entity relationship diagram

Legend:

- `PK` = primary key.
- `FK` = foreign key.
- `UK` = unique constraint.
- `||--o{` = one-to-many.
- `||--o|` = one-to-zero-or-one.

```mermaid
erDiagram
    countries ||--o{ plants : country_code
    countries ||--o{ suppliers : country_code

    plants ||--o{ products : plant_id
    plants ||--o{ sales_orders : plant_id
    plants ||--o{ inventory : plant_id
    plants ||--o{ inbound_shipments : plant_id
    plants ||--o{ supplier_offers : plant_id
    plants ||--o{ qualifications : plant_id
    plants ||--o{ historical_purchase_orders : plant_id

    customers ||--o{ sales_orders : customer_id
    sales_orders ||--o{ sales_order_lines : order_id
    products ||--o{ sales_order_lines : product_id
    products ||--o{ bom : product_id
    components ||--o{ bom : component_id

    components ||--o{ inventory : component_id
    components ||--o{ inbound_shipments : component_id
    components ||--o{ supplier_offers : component_id
    components ||--o{ qualifications : component_id
    components ||--o{ supplier_messages : component_id
    components ||--o{ historical_purchase_orders : component_id

    suppliers ||--o{ inbound_shipments : supplier_id
    suppliers ||--o{ supplier_capacity : supplier_id
    suppliers ||--o{ supplier_offers : supplier_id
    suppliers ||--o{ qualifications : supplier_id
    suppliers ||--o{ supplier_messages : supplier_id
    suppliers ||--o{ historical_purchase_orders : supplier_id

    tariff_policies ||--o{ disruptions : policy_id

    historical_purchase_orders ||--|| historical_receipts : po_id

    countries {
        TEXT country_code PK
        TEXT country_name
    }

    plants {
        TEXT plant_id PK
        TEXT name
        TEXT city
        TEXT country_code FK
        INTEGER production_days
    }

    suppliers {
        TEXT supplier_id PK
        TEXT name
        TEXT country_code FK
        REAL on_time_rate
        REAL quality_pass_rate
        INTEGER active
        TEXT updated_at
    }

    components {
        TEXT component_id PK
        TEXT name
        TEXT hs_code
        TEXT base_uom
    }

    products {
        TEXT product_id PK
        TEXT name
        TEXT plant_id FK
        REAL unit_revenue_inr
        REAL contribution_margin_rate
    }

    bom {
        TEXT product_id PK, FK
        TEXT component_id PK, FK
        INTEGER pieces_per_product
    }

    customers {
        TEXT customer_id PK
        TEXT name
        TEXT priority
        TEXT region
    }

    sales_orders {
        TEXT order_id PK
        TEXT customer_id FK
        TEXT plant_id FK
        TEXT due_date
        TEXT status
        TEXT created_at
    }

    sales_order_lines {
        TEXT line_id PK
        TEXT order_id FK
        TEXT product_id FK
        INTEGER quantity
        REAL unit_revenue_inr
    }

    inventory {
        TEXT inventory_id PK
        TEXT plant_id FK
        TEXT component_id FK
        INTEGER on_hand_pieces
        INTEGER reserved_elsewhere_pieces
        INTEGER quarantine_pieces
        TEXT as_of
    }

    inbound_shipments {
        TEXT inbound_id PK
        TEXT supplier_id FK
        TEXT component_id FK
        TEXT plant_id FK
        INTEGER quantity_pieces
        TEXT expected_arrival_date
        TEXT import_date
        TEXT status
        TEXT updated_at
    }

    supplier_capacity {
        TEXT capacity_id PK
        TEXT supplier_id FK, UK
        TEXT window_start
        TEXT window_end
        INTEGER spare_pieces
        TEXT as_of
    }

    supplier_offers {
        TEXT offer_id PK
        TEXT supplier_id FK
        TEXT component_id FK
        TEXT plant_id FK
        TEXT mode
        TEXT currency
        REAL price_per_quote_unit
        TEXT quote_unit
        INTEGER pieces_per_quote_unit
        REAL freight_per_piece_inr
        INTEGER moq_pieces
        INTEGER order_multiple_pieces
        INTEGER offer_cap_pieces
        TEXT expected_arrival_date
        TEXT import_date
        TEXT valid_until
        TEXT updated_at
    }

    qualifications {
        TEXT qualification_id PK
        TEXT supplier_id FK
        TEXT component_id FK
        TEXT plant_id FK
        TEXT status
        TEXT valid_from
        TEXT valid_until
        TEXT source_doc_id
    }

    fx_rates {
        TEXT rate_id PK
        TEXT from_currency
        TEXT to_currency
        REAL rate
        TEXT valid_on
        TEXT source_doc_id
    }

    tariff_policies {
        TEXT policy_id PK
        TEXT origin_country FK
        TEXT destination_country FK
        TEXT hs_code
        REAL rate
        TEXT effective_from
        TEXT effective_until
        TEXT announced_at
        TEXT source_doc_id
    }

    disruptions {
        TEXT event_id PK
        TEXT event_type
        TEXT announced_at
        TEXT effective_from
        TEXT policy_id FK
        TEXT title
        TEXT source_doc_id
    }

    supplier_messages {
        TEXT message_id PK
        TEXT supplier_id FK
        TEXT component_id FK
        TEXT received_at
        TEXT subject
        TEXT body
        TEXT source_doc_id
    }

    documents {
        TEXT doc_id PK
        TEXT relative_path
        TEXT source_type
        TEXT source_ref
        TEXT issued_at
        TEXT trusted_for
        TEXT sha256
    }

    contact_endpoints {
        TEXT contact_id PK
        TEXT owner_type
        TEXT owner_id
        TEXT label
        TEXT endpoint
        INTEGER synthetic
    }

    historical_purchase_orders {
        TEXT po_id PK
        TEXT supplier_id FK
        TEXT component_id FK
        TEXT plant_id FK
        TEXT ordered_at
        TEXT promised_date
        INTEGER quantity_pieces
        REAL unit_price_inr
        TEXT status
    }

    historical_receipts {
        TEXT receipt_id PK
        TEXT po_id FK, UK
        TEXT received_date
        INTEGER received_pieces
        INTEGER rejected_pieces
    }

    operational_events {
        TEXT log_id PK
        TEXT entity_type
        TEXT entity_id
        TEXT event_time
        TEXT event_type
        TEXT source_doc_id
        TEXT details_json
    }

    metadata {
        TEXT key PK
        TEXT value
    }
```

### Important logical references not enforced as SQL foreign keys

These are evidence links in the supplied model, but the current schema stores
them as text rather than database-enforced foreign keys:

- `qualifications.source_doc_id -> documents.doc_id`
- `fx_rates.source_doc_id -> documents.doc_id`
- `tariff_policies.source_doc_id -> documents.doc_id`
- `disruptions.source_doc_id -> documents.doc_id`
- `supplier_messages.source_doc_id -> documents.doc_id`
- `operational_events.source_doc_id -> documents.doc_id`

For the application schema, add foreign keys where every source is guaranteed to
be present. If ingestion order or external evidence makes that impractical,
retain the text reference but run an explicit provenance-integrity check.

`contact_endpoints.owner_id` and `operational_events.entity_id` are polymorphic
references. They cannot be represented as normal SQL foreign keys without
separate owner tables. The application should validate them in service code.

## 2. Primary-key and foreign-key catalog

| Table | Primary key | Foreign keys |
|---|---|---|
| countries | `country_code` | — |
| plants | `plant_id` | `country_code -> countries.country_code` |
| suppliers | `supplier_id` | `country_code -> countries.country_code` |
| components | `component_id` | — |
| products | `product_id` | `plant_id -> plants.plant_id` |
| bom | `(product_id, component_id)` | `product_id -> products.product_id`; `component_id -> components.component_id` |
| customers | `customer_id` | — |
| sales_orders | `order_id` | `customer_id -> customers.customer_id`; `plant_id -> plants.plant_id` |
| sales_order_lines | `line_id` | `order_id -> sales_orders.order_id`; `product_id -> products.product_id` |
| inventory | `inventory_id` | `plant_id -> plants.plant_id`; `component_id -> components.component_id`; unique `(plant_id, component_id)` |
| inbound_shipments | `inbound_id` | `supplier_id -> suppliers.supplier_id`; `component_id -> components.component_id`; `plant_id -> plants.plant_id` |
| supplier_capacity | `capacity_id` | `supplier_id -> suppliers.supplier_id`; unique `(supplier_id, window_start, window_end)` |
| supplier_offers | `offer_id` | `supplier_id -> suppliers.supplier_id`; `component_id -> components.component_id`; `plant_id -> plants.plant_id` |
| qualifications | `qualification_id` | `supplier_id -> suppliers.supplier_id`; `component_id -> components.component_id`; `plant_id -> plants.plant_id` |
| fx_rates | `rate_id` | —; `source_doc_id` is a logical evidence reference |
| tariff_policies | `policy_id` | `origin_country` and `destination_country -> countries.country_code` |
| disruptions | `event_id` | `policy_id -> tariff_policies.policy_id` |
| supplier_messages | `message_id` | `supplier_id -> suppliers.supplier_id`; nullable `component_id -> components.component_id` |
| documents | `doc_id` | — |
| contact_endpoints | `contact_id` | polymorphic `owner_id`; no SQL FK |
| historical_purchase_orders | `po_id` | `supplier_id -> suppliers.supplier_id`; `component_id -> components.component_id`; `plant_id -> plants.plant_id` |
| historical_receipts | `receipt_id` | `po_id -> historical_purchase_orders.po_id`; unique `po_id` |
| operational_events | `log_id` | polymorphic `entity_id`; no SQL FK |
| metadata | `key` | — |

## 3. Where the current views fit

The source schema already contains two useful operational views:

- `v_open_component_demand`: expands only open orders through the BOM. It is a
  demand view, not a procurement plan.
- `v_available_inventory`: calculates `on_hand - reserved_elsewhere - quarantine`.
  It is an availability view, not a reservation ledger.

The application should add its own views for affected orders, timely inbound,
validated offers and plan-cost comparison, while keeping the original source
views unchanged.

## 4. Is a star schema useful here?

Yes, but not as a replacement for the operational model.

### Keep the normalized model for operations

The ERD above is better for:

- Transactional updates.
- Approval and authorization.
- Atomic reservations.
- Plan versioning.
- Concurrency control.
- Exact source evidence.
- Revalidation immediately before commit.

Do not approve or reserve directly from a reporting star schema.

### Add a star schema for analytics and dashboards

The star schema is useful for:

- Performance dashboards.
- Cost and usage reporting.
- Historical scenario comparison.
- Supplier performance trends.
- Plan-versus-actual analysis.
- Assistant analytics and request-cost monitoring.

Recommended dimensions:

- `dim_date`
- `dim_snapshot`
- `dim_supplier`
- `dim_component`
- `dim_product`
- `dim_plant`
- `dim_customer`
- `dim_order`
- `dim_offer`
- `dim_policy`
- `dim_scenario`
- `dim_user`

Recommended facts:

- `fact_order_demand`
- `fact_inventory_snapshot`
- `fact_inbound_supply`
- `fact_supplier_capacity`
- `fact_offer_quote`
- `fact_plan_allocation`
- `fact_plan_validation`
- `fact_approval`
- `fact_notification`
- `fact_assistant_usage`
- `fact_model_usage`

### Recommended star-schema grain

The grain must be explicit. For example:

| Fact | Grain |
|---|---|
| `fact_order_demand` | One order-line/component/date snapshot |
| `fact_inventory_snapshot` | One plant/component/snapshot |
| `fact_supplier_capacity` | One supplier/planning-window snapshot |
| `fact_offer_quote` | One offer/snapshot |
| `fact_plan_allocation` | One plan-version/offer allocation |
| `fact_plan_validation` | One plan-version/rule result |
| `fact_approval` | One plan-version/approval attempt |
| `fact_notification` | One notification attempt/recipient |
| `fact_assistant_usage` | One assistant request |
| `fact_model_usage` | One model call |

Do not mix order demand, offer rows and plan allocations at one grain. That
would multiply quantities and produce incorrect totals.

## 5. Recommended hybrid architecture

```mermaid
flowchart LR
    SRC["Supplied SQLite / CSV snapshot"] --> STG["Postgres staging schema"]
    STG --> OPS["Normalized operational schema"]
    OPS --> SVC["Impact, planning, validation and workflow services"]
    SVC --> APP["Plans, approvals, reservations and audit tables"]
    OPS --> ETL["Controlled analytics ETL"]
    APP --> ETL
    ETL --> STAR["Read-only star schema / reporting views"]
    STAR --> DASH["Performance and cost dashboard"]
    OPS --> ASSIST["SQL evidence tools"]
    STAR --> ASSIST
    DOCS["Documents and supplier messages"] --> RAG["RAG/search index"]
    RAG --> ASSIST
```

Recommended rule:

> Use normalized Postgres tables for decisions and a star schema for questions,
> metrics and trend analysis.

## 6. Implementation sequence

1. Load the supplied schema and data into a staging schema.
2. Validate counts, keys, dates, units and evidence references.
3. Create normalized application tables for plans, approvals and reservations.
4. Implement deterministic calculations against normalized operational tables.
5. Add audit and usage events.
6. Build reporting views first.
7. Add star-schema tables only when dashboard queries become repetitive or slow.
8. Refresh analytics asynchronously; never block approval on dashboard ETL.
9. Compare star-schema aggregates against operational queries.
10. Keep the star schema read-only for application users.

## Final recommendation

Use a **hybrid model**:

- Normalized relational schema for operational truth and writes.
- RAG index for unstructured explanations and evidence retrieval.
- Star schema or reporting marts for performance, request and cost dashboards.

This gives SetuForge trustworthy transactional behavior without sacrificing
analytics or conversational usability.
