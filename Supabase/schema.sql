-- Book recommender: user data schema (v1)
-- Run once in the Supabase dashboard: SQL Editor > New query > paste > Run.
-- Every row belongs to one signed-in user, and row level security makes sure
-- people can only ever read and change their own rows.

-- Thumbs up / thumbs down (and hearted favorites) on catalog items.
create table if not exists public.ratings (
  user_id    uuid not null default auth.uid() references auth.users (id) on delete cascade,
  item_id    text not null,
  rating     text not null check (rating in ('like', 'dislike')),
  weight     real not null default 1,
  updated_at timestamptz not null default now(),
  primary key (user_id, item_id)
);

-- Books on a user's lists. Add new list names to the check as the app grows.
create table if not exists public.list_items (
  user_id  uuid not null default auth.uid() references auth.users (id) on delete cascade,
  list     text not null check (list in ('read', 'want_to_read')),
  item_id  text not null,
  added_at timestamptz not null default now(),
  primary key (user_id, list, item_id)
);

alter table public.ratings    enable row level security;
alter table public.list_items enable row level security;

create policy "Users manage their own ratings"
  on public.ratings for all to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id);

create policy "Users manage their own list items"
  on public.list_items for all to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id);

-- In-app account deletion (required by App Store guideline 5.1.1(v)).
-- Deleting the auth user also deletes their ratings and list items (on delete cascade).
create or replace function public.delete_user()
returns void
language sql
security definer
set search_path = ''
as $$
  delete from auth.users where id = auth.uid();
$$;

revoke execute on function public.delete_user() from public, anon;
grant execute on function public.delete_user() to authenticated;
