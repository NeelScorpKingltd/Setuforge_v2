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
    status text not null default 'PENDING',
    provider_request_id text,
    idempotency_key text not null unique,
    last_error text,
    updated_at timestamptz not null default now()
);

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
