-- Application-owned state. Load the supplied source schema separately.
create table if not exists incidents (
    incident_id text primary key,
    event_id text not null,
    status text not null default 'INVESTIGATED',
    snapshot_date date not null,
    created_at timestamptz not null default now()
);

-- Redacted workflow observability; never store prompts, tokens or credentials.
create table if not exists workflow_runs (
    run_id uuid primary key,
    operation text not null,
    incident_id text,
    actor_id text,
    status text not null default 'RUNNING',
    route text,
    started_at timestamptz not null default now(),
    completed_at timestamptz,
    error_code text
);

create table if not exists workflow_trace_events (
    trace_id bigserial primary key,
    run_id uuid not null references workflow_runs(run_id) on delete cascade,
    step_name text not null,
    status text not null,
    summary jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);
create index if not exists ix_workflow_trace_run on workflow_trace_events(run_id, created_at);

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

-- Admin-managed business controls. This is separate from authentication roles.
create table if not exists business_settings (
    setting_key text primary key,
    numeric_value numeric not null check (numeric_value > 0),
    updated_by text not null,
    updated_at timestamptz not null default now()
);

create table if not exists business_setting_audit (
    audit_id bigserial primary key,
    setting_key text not null,
    old_numeric_value numeric,
    new_numeric_value numeric not null,
    changed_by text not null,
    changed_at timestamptz not null default now()
);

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

grant usage on schema public to service_role;
grant select, insert, update, delete on all tables in schema public to service_role;
grant usage, select, update on all sequences in schema public to service_role;
-- Explicit grants keep newly-added runtime tables usable by the server adapter
-- even when the migration is applied to a project with older default grants.
grant select, insert, update, delete on table public.business_settings to service_role;
grant select, insert on table public.business_setting_audit to service_role;
grant usage, select on sequence public.business_setting_audit_audit_id_seq to service_role;
