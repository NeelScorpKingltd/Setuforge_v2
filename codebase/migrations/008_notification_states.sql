-- Notification Lifecycle States Migration (008):
-- Separates provider acceptance from delivery and recipient read/acknowledgement.
-- Canonical lifecycle:
--   PENDING -> RETRY -> ACCEPTED (provider API accepted; read unconfirmed)
--                    -> DELIVERED (delivery confirmed)
--                    -> ACKNOWLEDGED (recipient read/ack confirmed)
--                    -> FAILED (terminal failure)
--
-- Purely additive & backward-compatible: adds 3 nullable timestamp columns.

alter table public.notifications add column if not exists provider_accepted_at timestamptz;
alter table public.notifications add column if not exists delivered_at timestamptz;
alter table public.notifications add column if not exists acknowledged_at timestamptz;
