-- Run once in Supabase: SQL Editor, New query, paste, Run.
-- 1. Private file store. Only signed-in users can read the scanner file.
insert into storage.buckets (id, name, public) values ('app', 'app', false) on conflict (id) do update set public = false;
drop policy if exists "Signed-in users read the scanner" on storage.objects;
create policy "Signed-in users read the scanner" on storage.objects for select to authenticated using (bucket_id = 'app');

-- 2. One watchlist per user. Each user can see and change only their own.
create table if not exists public.watchlists (
  user_id uuid primary key references auth.users (id) on delete cascade,
  items jsonb not null default '{}'::jsonb check (pg_column_size(items) < 50000)
);
alter table public.watchlists enable row level security;
revoke all on public.watchlists from anon;
grant select, insert, update on public.watchlists to authenticated;
drop policy if exists "Own watchlist read" on public.watchlists;
drop policy if exists "Own watchlist add" on public.watchlists;
drop policy if exists "Own watchlist change" on public.watchlists;
create policy "Own watchlist read" on public.watchlists for select to authenticated using ((select auth.uid()) = user_id);
create policy "Own watchlist add" on public.watchlists for insert to authenticated with check ((select auth.uid()) = user_id);
create policy "Own watchlist change" on public.watchlists for update to authenticated using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);

-- 3. One saved live-price token per user. Each user can see, change and delete only their own.
create table if not exists public.live_tokens (
  user_id uuid primary key references auth.users (id) on delete cascade,
  token text not null check (length(token) between 60 and 4000)
);
alter table public.live_tokens enable row level security;
revoke all on public.live_tokens from anon;
grant select, insert, update, delete on public.live_tokens to authenticated;
drop policy if exists "Own token only" on public.live_tokens;
create policy "Own token only" on public.live_tokens for all to authenticated using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
