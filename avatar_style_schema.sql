-- Run this once in Supabase SQL Editor to store the full avatar design.
ALTER TABLE public.player_avatars
ADD COLUMN IF NOT EXISTS avatar_style jsonb NOT NULL DEFAULT '{}'::jsonb;

NOTIFY pgrst, 'reload schema';
