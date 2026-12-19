-- DESTRUCTIVE: run only against the intended SetuForge staging project.
-- This variant preserves Supabase schemas/roles and drops only known app objects.
drop view if exists v_available_inventory cascade;
drop view if exists v_open_component_demand cascade;
drop table if exists public.assistant_messages cascade;
drop table if exists public.assistant_conversations cascade;
drop table if exists public.assistant_usage cascade;
drop table if exists public.notifications cascade;
drop table if exists public.reservations cascade;
drop table if exists public.approvals cascade;
drop table if exists public.plan_validations cascade;
drop table if exists public.plan_allocations cascade;
drop table if exists public.plans cascade;
drop table if exists public.incidents cascade;
drop table if exists public.operational_events cascade;
drop table if exists public.historical_receipts cascade;
drop table if exists public.historical_purchase_orders cascade;
drop table if exists public.contact_endpoints cascade;
drop table if exists public.documents cascade;
drop table if exists public.supplier_messages cascade;
drop table if exists public.disruptions cascade;
drop table if exists public.tariff_policies cascade;
drop table if exists public.fx_rates cascade;
drop table if exists public.qualifications cascade;
drop table if exists public.supplier_offers cascade;
drop table if exists public.supplier_capacity cascade;
drop table if exists public.inbound_shipments cascade;
drop table if exists public.inventory cascade;
drop table if exists public.sales_order_lines cascade;
drop table if exists public.sales_orders cascade;
drop table if exists public.customers cascade;
drop table if exists public.bom cascade;
drop table if exists public.products cascade;
drop table if exists public.components cascade;
drop table if exists public.suppliers cascade;
drop table if exists public.plants cascade;
drop table if exists public.countries cascade;
drop table if exists public.metadata cascade;

CREATE EXTENSION IF NOT EXISTS pgcrypto;


CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE countries (country_code TEXT PRIMARY KEY, country_name TEXT NOT NULL);
CREATE TABLE plants (plant_id TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL, country_code TEXT NOT NULL REFERENCES countries, production_days INTEGER NOT NULL CHECK(production_days>0));
CREATE TABLE suppliers (supplier_id TEXT PRIMARY KEY, name TEXT NOT NULL, country_code TEXT NOT NULL REFERENCES countries, on_time_rate DOUBLE PRECISION NOT NULL, quality_pass_rate DOUBLE PRECISION NOT NULL, active INTEGER NOT NULL CHECK(active IN (0,1)), updated_at TEXT NOT NULL);
CREATE TABLE components (component_id TEXT PRIMARY KEY, name TEXT NOT NULL, hs_code TEXT NOT NULL, base_uom TEXT NOT NULL CHECK(base_uom='PC'));
CREATE TABLE products (product_id TEXT PRIMARY KEY, name TEXT NOT NULL, plant_id TEXT NOT NULL REFERENCES plants, unit_revenue_inr DOUBLE PRECISION NOT NULL CHECK(unit_revenue_inr>0), contribution_margin_rate DOUBLE PRECISION NOT NULL);
CREATE TABLE bom (product_id TEXT NOT NULL REFERENCES products, component_id TEXT NOT NULL REFERENCES components, pieces_per_product INTEGER NOT NULL CHECK(pieces_per_product>0), PRIMARY KEY(product_id,component_id));
CREATE TABLE customers (customer_id TEXT PRIMARY KEY, name TEXT NOT NULL, priority TEXT NOT NULL CHECK(priority IN ('CRITICAL','NORMAL','LOW')), region TEXT NOT NULL);
CREATE TABLE sales_orders (order_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers, plant_id TEXT NOT NULL REFERENCES plants, due_date TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('OPEN','CANCELLED','SHIPPED')), created_at TEXT NOT NULL);
CREATE TABLE sales_order_lines (line_id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES sales_orders, product_id TEXT NOT NULL REFERENCES products, quantity INTEGER NOT NULL CHECK(quantity>0), unit_revenue_inr DOUBLE PRECISION NOT NULL CHECK(unit_revenue_inr>0));
CREATE TABLE inventory (inventory_id TEXT PRIMARY KEY, plant_id TEXT NOT NULL REFERENCES plants, component_id TEXT NOT NULL REFERENCES components, on_hand_pieces INTEGER NOT NULL CHECK(on_hand_pieces>=0), reserved_elsewhere_pieces INTEGER NOT NULL CHECK(reserved_elsewhere_pieces>=0), quarantine_pieces INTEGER NOT NULL CHECK(quarantine_pieces>=0), as_of TEXT NOT NULL, UNIQUE(plant_id,component_id), CHECK(reserved_elsewhere_pieces+quarantine_pieces<=on_hand_pieces));
CREATE TABLE inbound_shipments (inbound_id TEXT PRIMARY KEY, supplier_id TEXT NOT NULL REFERENCES suppliers, component_id TEXT NOT NULL REFERENCES components, plant_id TEXT NOT NULL REFERENCES plants, quantity_pieces INTEGER NOT NULL CHECK(quantity_pieces>0), expected_arrival_date TEXT NOT NULL, import_date TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('CONFIRMED','PENDING','CANCELLED')), updated_at TEXT NOT NULL);
CREATE TABLE supplier_capacity (capacity_id TEXT PRIMARY KEY, supplier_id TEXT NOT NULL REFERENCES suppliers, window_start TEXT NOT NULL, window_end TEXT NOT NULL, spare_pieces INTEGER NOT NULL CHECK(spare_pieces>=0), as_of TEXT NOT NULL, UNIQUE(supplier_id,window_start,window_end));
CREATE TABLE supplier_offers (offer_id TEXT PRIMARY KEY, supplier_id TEXT NOT NULL REFERENCES suppliers, component_id TEXT NOT NULL REFERENCES components, plant_id TEXT NOT NULL REFERENCES plants, mode TEXT NOT NULL CHECK(mode IN ('REGULAR','EXPEDITE')), currency TEXT NOT NULL, price_per_quote_unit DOUBLE PRECISION NOT NULL CHECK(price_per_quote_unit>=0), quote_unit TEXT NOT NULL, pieces_per_quote_unit INTEGER CHECK(pieces_per_quote_unit>0), freight_per_piece_inr DOUBLE PRECISION NOT NULL CHECK(freight_per_piece_inr>=0), moq_pieces INTEGER NOT NULL CHECK(moq_pieces>0), order_multiple_pieces INTEGER NOT NULL CHECK(order_multiple_pieces>0), offer_cap_pieces INTEGER NOT NULL CHECK(offer_cap_pieces>=0), expected_arrival_date TEXT NOT NULL, import_date TEXT NOT NULL, valid_until TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE qualifications (qualification_id TEXT PRIMARY KEY, supplier_id TEXT NOT NULL REFERENCES suppliers, component_id TEXT NOT NULL REFERENCES components, plant_id TEXT NOT NULL REFERENCES plants, status TEXT NOT NULL CHECK(status IN ('APPROVED','PENDING','SUSPENDED')), valid_from TEXT NOT NULL, valid_until TEXT NOT NULL, source_doc_id TEXT NOT NULL);
CREATE TABLE fx_rates (rate_id TEXT PRIMARY KEY, from_currency TEXT NOT NULL, to_currency TEXT NOT NULL, rate DOUBLE PRECISION NOT NULL CHECK(rate>0), valid_on TEXT NOT NULL, source_doc_id TEXT NOT NULL);
CREATE TABLE tariff_policies (policy_id TEXT PRIMARY KEY, origin_country TEXT NOT NULL REFERENCES countries, destination_country TEXT NOT NULL REFERENCES countries, hs_code TEXT NOT NULL, rate DOUBLE PRECISION NOT NULL CHECK(rate>=0 AND rate<=1), effective_from TEXT NOT NULL, effective_until TEXT, announced_at TEXT NOT NULL, source_doc_id TEXT NOT NULL);
CREATE TABLE disruptions (event_id TEXT PRIMARY KEY, event_type TEXT NOT NULL, announced_at TEXT NOT NULL, effective_from TEXT NOT NULL, policy_id TEXT REFERENCES tariff_policies, title TEXT NOT NULL, source_doc_id TEXT NOT NULL);
CREATE TABLE supplier_messages (message_id TEXT PRIMARY KEY, supplier_id TEXT NOT NULL REFERENCES suppliers, component_id TEXT REFERENCES components, received_at TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL, source_doc_id TEXT NOT NULL);
CREATE TABLE documents (doc_id TEXT PRIMARY KEY, relative_path TEXT NOT NULL, source_type TEXT NOT NULL, source_ref TEXT NOT NULL, issued_at TEXT NOT NULL, trusted_for TEXT NOT NULL, sha256 TEXT NOT NULL);
CREATE TABLE contact_endpoints (contact_id TEXT PRIMARY KEY, owner_type TEXT NOT NULL, owner_id TEXT NOT NULL, label TEXT NOT NULL, endpoint TEXT NOT NULL, synthetic INTEGER NOT NULL CHECK(synthetic=1));
CREATE TABLE historical_purchase_orders (po_id TEXT PRIMARY KEY, supplier_id TEXT NOT NULL REFERENCES suppliers, component_id TEXT NOT NULL REFERENCES components, plant_id TEXT NOT NULL REFERENCES plants, ordered_at TEXT NOT NULL, promised_date TEXT NOT NULL, quantity_pieces INTEGER NOT NULL, unit_price_inr DOUBLE PRECISION NOT NULL, status TEXT NOT NULL);
CREATE TABLE historical_receipts (receipt_id TEXT PRIMARY KEY, po_id TEXT NOT NULL UNIQUE REFERENCES historical_purchase_orders, received_date TEXT NOT NULL, received_pieces INTEGER NOT NULL, rejected_pieces INTEGER NOT NULL);
CREATE TABLE operational_events (log_id TEXT PRIMARY KEY, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, event_time TEXT NOT NULL, event_type TEXT NOT NULL, source_doc_id TEXT NOT NULL, details_json TEXT NOT NULL);
CREATE VIEW v_open_component_demand AS
 SELECT o.plant_id,b.component_id,SUM(l.quantity*b.pieces_per_product) AS demand_pieces
 FROM sales_orders o JOIN sales_order_lines l USING(order_id) JOIN bom b USING(product_id)
 WHERE o.status='OPEN' GROUP BY o.plant_id,b.component_id;
CREATE VIEW v_available_inventory AS
 SELECT inventory_id,plant_id,component_id,on_hand_pieces-reserved_elsewhere_pieces-quarantine_pieces AS available_pieces,as_of FROM inventory;
CREATE INDEX ix_order_due ON sales_orders(plant_id,status,due_date);
CREATE INDEX ix_offer_component ON supplier_offers(component_id,plant_id);
CREATE INDEX ix_message_supplier ON supplier_messages(supplier_id,received_at);


-- Application-owned runtime tables and RPCs
-- Application-owned state. Load the supplied source schema separately.
create table if not exists incidents (
    incident_id text primary key,
    event_id text not null,
    status text not null default 'INVESTIGATED',
    snapshot_date date not null,
    created_at timestamptz not null default now()
);

create table if not exists plans (
    plan_id text primary key,
    incident_id text not null references incidents(incident_id),
    version integer not null,
    status text not null default 'PROPOSED',
    candidate_cost_inr numeric not null default 0,
    extra_cost_inr numeric not null default 0,
    created_by text not null,
    created_at timestamptz not null default now(),
    unique (incident_id, version)
);

create table if not exists plan_allocations (
    plan_id text not null references plans(plan_id),
    offer_id text not null,
    component_id text not null,
    supplier_id text not null,
    quantity_pieces integer not null check (quantity_pieces > 0),
    primary key (plan_id, offer_id, component_id)
);

create table if not exists plan_validations (
    validation_id bigserial primary key,
    plan_id text not null references plans(plan_id),
    rule_code text not null,
    passed boolean not null,
    message text not null,
    checked_at timestamptz not null default now()
);

create table if not exists approvals (
    approval_id bigserial primary key,
    plan_id text not null references plans(plan_id),
    plan_version integer not null,
    actor_id text not null,
    decision text not null,
    idempotency_key text not null unique,
    decided_at timestamptz not null default now()
);

create table if not exists notifications (
    notification_id bigserial primary key,
    plan_id text not null references plans(plan_id),
    recipient text not null,
    message text not null default '',
    status text not null default 'PENDING',
    provider_request_id text,
    idempotency_key text not null unique,
    last_error text,
    attempts integer not null default 0,
    next_attempt_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
alter table notifications add column if not exists attempts integer not null default 0;
alter table notifications add column if not exists next_attempt_at timestamptz not null default now();
alter table notifications add column if not exists message text not null default '';
create index if not exists ix_notifications_retry on notifications(status, next_attempt_at);

create table if not exists reservations (
    reservation_id bigserial primary key,
    plan_id text not null references plans(plan_id),
    offer_id text not null,
    component_id text not null,
    quantity_pieces integer not null check (quantity_pieces > 0),
    created_at timestamptz not null default now(),
    unique (plan_id, offer_id, component_id)
);

create or replace function persist_plan(
    p_incident_id text, p_event_id text, p_snapshot_date date,
    p_plan jsonb, p_validation jsonb, p_actor_id text
) returns jsonb language plpgsql security definer as $$
declare allocation jsonb; message text; plan_status text;
begin
    insert into incidents(incident_id,event_id,snapshot_date)
    values (p_incident_id,p_event_id,p_snapshot_date)
    on conflict (incident_id) do update set event_id=excluded.event_id, snapshot_date=excluded.snapshot_date;

    plan_status := case when coalesce(p_validation->>'status','')='VALID' then 'VALIDATED' else 'PROPOSED' end;
    insert into plans(plan_id,incident_id,version,status,candidate_cost_inr,created_by)
    values (p_plan->>'plan_id',p_incident_id,coalesce((p_plan->>'version')::integer,1),plan_status,
            coalesce((p_plan->>'candidate_cost_inr')::numeric,0),p_actor_id)
    on conflict (plan_id) do update set status=excluded.status,
        candidate_cost_inr=excluded.candidate_cost_inr;

    for allocation in select * from jsonb_array_elements(coalesce(p_plan->'allocations','[]'::jsonb)) loop
        insert into plan_allocations(plan_id,offer_id,component_id,supplier_id,quantity_pieces)
        values (p_plan->>'plan_id',allocation->>'offer_id',allocation->>'component_id',
                allocation->>'supplier_id',(allocation->>'quantity_pieces')::integer)
        on conflict (plan_id,offer_id,component_id) do update set quantity_pieces=excluded.quantity_pieces;
    end loop;

    for message in select value from jsonb_array_elements_text(coalesce(p_validation->'errors','[]'::jsonb)) loop
        insert into plan_validations(plan_id,rule_code,passed,message)
        values (p_plan->>'plan_id','VALIDATION',false,message);
    end loop;
    for message in select value from jsonb_array_elements_text(coalesce(p_validation->'warnings','[]'::jsonb)) loop
        insert into plan_validations(plan_id,rule_code,passed,message)
        values (p_plan->>'plan_id','VALIDATION_WARNING',true,message);
    end loop;
    return jsonb_build_object('incident_id',p_incident_id,'plan_id',p_plan->>'plan_id',
                              'version',coalesce((p_plan->>'version')::integer,1),'status',plan_status);
end; $$;

create or replace function approve_plan(
    p_plan_id text, p_plan_version integer, p_actor_id text,
    p_decision text, p_idempotency_key text
) returns jsonb language plpgsql security definer as $$
declare result jsonb;
declare existing_approval approvals%rowtype;
begin
    if p_decision not in ('APPROVE','REJECT') then raise exception 'invalid decision'; end if;
    select * into existing_approval from approvals where idempotency_key=p_idempotency_key;
    if found then
        if existing_approval.plan_id<>p_plan_id or existing_approval.plan_version<>p_plan_version
           or existing_approval.decision<>p_decision then
            raise exception 'idempotency key already belongs to another decision';
        end if;
        return jsonb_build_object('plan_id',p_plan_id,'decision',existing_approval.decision,
                                  'plan_version',existing_approval.plan_version,'replayed',true);
    end if;
    if p_decision='APPROVE' then
      if not exists (select 1 from plans where plan_id=p_plan_id and version=p_plan_version
                   and status in ('PROPOSED','VALIDATED')) then
        raise exception 'stale or already committed plan version';
      end if;
    end if;
    if p_decision='APPROVE' and exists (select 1 from plan_validations where plan_id=p_plan_id and passed=false) then
        raise exception 'plan has failed validation rules';
    end if;
    if p_decision='APPROVE' and exists (
        select 1 from plan_allocations pa
        left join supplier_offers so on so.offer_id=pa.offer_id and so.component_id=pa.component_id
        left join suppliers s on s.supplier_id=pa.supplier_id
        where pa.plan_id=p_plan_id
          and (so.offer_id is null or s.active<>1 or pa.quantity_pieces>so.offer_cap_pieces
               or so.valid_until < (select snapshot_date from incidents i join plans p on p.incident_id=i.incident_id where p.plan_id=p_plan_id)
               or not exists (select 1 from qualifications q where q.supplier_id=so.supplier_id
                              and q.component_id=so.component_id and q.plant_id=so.plant_id
                              and q.status='APPROVED' and q.valid_from<=so.expected_arrival_date
                              and (q.valid_until is null or q.valid_until>=so.expected_arrival_date)))
    ) then
        raise exception 'plan facts changed or qualification is no longer valid';
    end if;
    if p_decision='APPROVE' and exists (
        select 1 from (
            select pa.supplier_id,sum(pa.quantity_pieces) quantity,
                   max(sc.spare_pieces) capacity
            from plan_allocations pa
            left join supplier_capacity sc on sc.supplier_id=pa.supplier_id
            group by pa.supplier_id
        ) x where x.capacity is null or x.quantity>x.capacity
    ) then
        raise exception 'current supplier capacity is insufficient';
    end if;
    if p_decision='REJECT' and not exists (select 1 from plans where plan_id=p_plan_id and version=p_plan_version) then
        raise exception 'unknown plan version';
    end if;
    insert into approvals(plan_id,plan_version,actor_id,decision,idempotency_key)
    values (p_plan_id,p_plan_version,p_actor_id,p_decision,p_idempotency_key)
    on conflict (idempotency_key) do nothing;
    update plans set status=case when p_decision='APPROVE' then 'APPROVED' else 'REJECTED' end
      where plan_id=p_plan_id and version=p_plan_version and status in ('PROPOSED','VALIDATED');
    if p_decision='APPROVE' then
        insert into reservations(plan_id,offer_id,component_id,quantity_pieces)
        select plan_id,offer_id,component_id,quantity_pieces
        from plan_allocations where plan_id=p_plan_id
        on conflict (plan_id,offer_id,component_id) do nothing;
    end if;
    select jsonb_build_object('plan_id',p_plan_id,'decision',p_decision,'plan_version',p_plan_version) into result;
    return result;
end; $$;

create table if not exists assistant_usage (
    request_id uuid primary key default gen_random_uuid(),
    user_role text not null,
    question text not null,
    model_name text not null,
    input_tokens integer,
    output_tokens integer,
    latency_ms integer,
    estimated_cost_inr numeric,
    created_at timestamptz not null default now()
);

create table if not exists assistant_conversations (
    conversation_id uuid primary key default gen_random_uuid(),
    user_id uuid not null,
    title text not null default 'New conversation',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists assistant_messages (
    message_id bigserial primary key,
    conversation_id uuid not null references assistant_conversations(conversation_id) on delete cascade,
    user_id uuid not null,
    role text not null check (role in ('user', 'assistant')),
    content text not null,
    evidence jsonb not null default '[]'::jsonb,
    created_at timestamptz not null default now()
);

create index if not exists ix_assistant_conversations_user on assistant_conversations(user_id, updated_at desc);
create index if not exists ix_assistant_messages_conversation on assistant_messages(conversation_id, created_at);


-- Server-side bootstrap/ingestion privileges
grant usage on schema public to service_role;
grant select, insert, update, delete on all tables in schema public to service_role;
grant usage, select, update on all sequences in schema public to service_role;
