-- Development draft. Apply only after review and explicit production approval.
create table if not exists public.preorder_fallback_claim (
    round_id timestamptz primary key,
    token uuid not null,
    expires_at timestamptz not null,
    completed boolean not null default false
);

alter table public.preorder_fallback_claim enable row level security;
revoke all on public.preorder_fallback_claim from public, anon, authenticated;
grant select, insert, update on public.preorder_fallback_claim to service_role;

create or replace function public.claim_preorder_fallback(
    p_round timestamptz, p_token uuid, p_lease_seconds integer
) returns boolean
language sql security invoker set search_path = ''
as $$
    with owned as (
        insert into public.preorder_fallback_claim as current_claim (round_id, token, expires_at)
        select p_round, p_token, clock_timestamp() + make_interval(secs => p_lease_seconds)
        where p_lease_seconds between 1 and 300
          and p_round = date_trunc('hour', p_round, 'UTC')
        on conflict (round_id) do update
            set token = excluded.token,
                expires_at = case
                    when current_claim.token = excluded.token
                        and current_claim.expires_at > clock_timestamp()
                    then current_claim.expires_at
                    else clock_timestamp() + make_interval(secs => p_lease_seconds)
                end
            where not current_claim.completed
                and (current_claim.token = excluded.token or current_claim.expires_at <= clock_timestamp())
        returning 1
    )
    select exists (select 1 from owned);
$$;

create or replace function public.complete_preorder_fallback(
    p_round timestamptz, p_token uuid
) returns boolean
language sql security invoker set search_path = ''
as $$
    with owned as (
        update public.preorder_fallback_claim
        set completed = true
        where round_id = p_round and token = p_token
          and (completed or expires_at > clock_timestamp())
        returning 1
    )
    select exists (select 1 from owned);
$$;

revoke all on function public.claim_preorder_fallback(timestamptz, uuid, integer)
    from public, anon, authenticated;
revoke all on function public.complete_preorder_fallback(timestamptz, uuid)
    from public, anon, authenticated;
grant execute on function public.claim_preorder_fallback(timestamptz, uuid, integer)
    to service_role;
grant execute on function public.complete_preorder_fallback(timestamptz, uuid)
    to service_role;
