-- Online number guessing duels
create table if not exists public.number_duel_presence (
  user_id uuid primary key references public.profiles(id) on delete cascade,
  display_name text not null,
  status text not null default 'searching' check (status = 'searching'),
  updated_at timestamptz not null default now()
);
create table if not exists public.number_duel_requests (
  id uuid primary key default gen_random_uuid(),
  from_user_id uuid not null references public.profiles(id) on delete cascade,
  to_user_id uuid not null references public.profiles(id) on delete cascade,
  status text not null default 'pending' check (status in ('pending','accepted','rejected')),
  game_id uuid,
  created_at timestamptz not null default now(),
  check (from_user_id <> to_user_id)
);
create table if not exists public.number_duel_games (
  id uuid primary key default gen_random_uuid(),
  player1_id uuid not null references public.profiles(id) on delete cascade,
  player2_id uuid not null references public.profiles(id) on delete cascade,
  secret_number integer not null check (secret_number between 1 and 100),
  min_possible integer not null default 1,
  max_possible integer not null default 100,
  turn_user_id uuid not null references public.profiles(id),
  guesses jsonb not null default '[]'::jsonb,
  status text not null default 'playing' check (status in ('playing','finished')),
  winner_id uuid references public.profiles(id),
  created_at timestamptz not null default now(),
  check (player1_id <> player2_id)
);
alter table public.number_duel_requests drop constraint if exists number_duel_requests_game_id_fkey;
alter table public.number_duel_requests add constraint number_duel_requests_game_id_fkey foreign key (game_id) references public.number_duel_games(id) on delete set null;
create index if not exists number_duel_requests_to_status_idx on public.number_duel_requests(to_user_id,status,created_at desc);
create index if not exists number_duel_games_players_idx on public.number_duel_games(player1_id,player2_id,status,created_at desc);
alter table public.number_duel_presence enable row level security;
alter table public.number_duel_requests enable row level security;
alter table public.number_duel_games enable row level security;

-- Allow the backend service role to manage matchmaking and duel data.
-- RLS remains enabled; service_role bypasses RLS by design.
grant select, insert, update, delete on table public.number_duel_presence to service_role;
grant select, insert, update, delete on table public.number_duel_requests to service_role;
grant select, insert, update, delete on table public.number_duel_games to service_role;
