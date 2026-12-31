-- Personal records for Snake, Doodle Jump and Number Duel
create table if not exists public.user_game_stats (
  user_id uuid not null references public.profiles(id) on delete cascade,
  game_key text not null check (game_key in ('snake', 'doodle_jump', 'guess_battle')),
  best_score integer not null default 0 check (best_score >= 0),
  games_played integer not null default 0 check (games_played >= 0),
  wins integer not null default 0 check (wins >= 0),
  losses integer not null default 0 check (losses >= 0),
  updated_at timestamptz not null default now(),
  primary key (user_id, game_key)
);
alter table public.user_game_stats enable row level security;
grant select, insert, update, delete on table public.user_game_stats to service_role;
