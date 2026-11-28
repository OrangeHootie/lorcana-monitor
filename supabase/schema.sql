-- Draft only; not deployed. Current state and positive events, no raw scan history.
create table if not exists public.shop_state (
 shop_id bigint primary key, status text not null, product_url text,
 checked_at timestamptz not null, evidence jsonb not null default '{}'::jsonb
);
create table if not exists public.positive_signal (
 event_key text primary key, shop_id bigint not null, detected_at timestamptz not null,
 evidence jsonb not null
);
alter table public.shop_state enable row level security;
alter table public.positive_signal enable row level security;
revoke all on public.shop_state, public.positive_signal from anon, authenticated;
