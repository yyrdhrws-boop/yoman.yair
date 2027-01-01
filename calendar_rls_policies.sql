-- Safe browser access for the calendar tables.
-- Run this in Supabase SQL Editor. RLS ensures users can access only rows
-- whose user_id equals their authenticated Supabase user ID (auth.uid()).

grant select, insert, update, delete on table
  public.user_schedule_events,
  public.user_recurring_events
to authenticated;

grant usage, select on all sequences in schema public to authenticated;

drop policy if exists "Users can read own schedule events" on public.user_schedule_events;
create policy "Users can read own schedule events"
on public.user_schedule_events for select to authenticated
using (user_id = auth.uid());

drop policy if exists "Users can add own schedule events" on public.user_schedule_events;
create policy "Users can add own schedule events"
on public.user_schedule_events for insert to authenticated
with check (user_id = auth.uid());

drop policy if exists "Users can update own schedule events" on public.user_schedule_events;
create policy "Users can update own schedule events"
on public.user_schedule_events for update to authenticated
using (user_id = auth.uid())
with check (user_id = auth.uid());

drop policy if exists "Users can delete own schedule events" on public.user_schedule_events;
create policy "Users can delete own schedule events"
on public.user_schedule_events for delete to authenticated
using (user_id = auth.uid());

drop policy if exists "Users can read own recurring events" on public.user_recurring_events;
create policy "Users can read own recurring events"
on public.user_recurring_events for select to authenticated
using (user_id = auth.uid());

drop policy if exists "Users can add own recurring events" on public.user_recurring_events;
create policy "Users can add own recurring events"
on public.user_recurring_events for insert to authenticated
with check (user_id = auth.uid());

drop policy if exists "Users can update own recurring events" on public.user_recurring_events;
create policy "Users can update own recurring events"
on public.user_recurring_events for update to authenticated
using (user_id = auth.uid())
with check (user_id = auth.uid());

drop policy if exists "Users can delete own recurring events" on public.user_recurring_events;
create policy "Users can delete own recurring events"
on public.user_recurring_events for delete to authenticated
using (user_id = auth.uid());
