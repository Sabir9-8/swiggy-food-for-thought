-- Swiggy Food for Thought 2.0 — Supabase User Profile Store
-- Run this snippet in the Supabase SQL Editor for both local testing and deployed environments.
-- Backend only: configure SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY (service_role JWT or sb_secret_*)
-- on FastAPI. NEVER expose service_role/secret keys in VITE_* frontend env vars, and NEVER pass
-- anon / sb_publishable_* keys as SUPABASE_SERVICE_ROLE_KEY (writes will fail with HTTP 403).

create table if not exists public.user_profiles (
    account_key text primary key,
    profile_json jsonb not null,
    updated_at timestamptz not null default now()
);

create index if not exists idx_user_profiles_updated_at
    on public.user_profiles (updated_at desc);

-- Lock down direct anon/authenticated client access while ensuring Postgres grants allow
-- the FastAPI backend's service_role / sb_secret_* key (which bypasses RLS) to read/write.
alter table public.user_profiles enable row level security;
revoke all on table public.user_profiles from anon, authenticated;
grant usage on schema public to service_role;
grant select, insert, update, delete on table public.user_profiles to service_role;
