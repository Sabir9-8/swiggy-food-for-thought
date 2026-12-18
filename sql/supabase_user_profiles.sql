-- Swiggy Food for Thought 2.0 — Supabase User Profile Store
-- Run this snippet in the Supabase SQL Editor for both local testing and deployed environments.

create table if not exists public.user_profiles (
    account_key text primary key,
    profile_json jsonb not null,
    updated_at timestamptz not null default now()
);

create index if not exists idx_user_profiles_updated_at
    on public.user_profiles (updated_at desc);

-- Lock down direct anon/client access; the FastAPI backend uses SUPABASE_SERVICE_ROLE_KEY
-- (which bypasses RLS on the server) and derives account_key via HMAC-SHA256.
alter table public.user_profiles enable row level security;
