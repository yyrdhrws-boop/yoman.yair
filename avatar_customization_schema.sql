-- Adds saved clothing and face settings for the avatar creator.
alter table public.player_avatars
add column if not exists avatar_style jsonb not null default '{}'::jsonb;
