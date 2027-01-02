-- Stage 1. Keep the public read path intact until all buckets pass.
begin;
set local statement_timeout = '45s';
set local lock_timeout = '2s';
set local search_path = pg_catalog, public;
lock table public.kokkai_meetings, public.kokkai_speeches in share mode;
lock table public.kokkai_question_groups in share mode;
do $$
begin
  if pg_database_size(current_database()) >= 400000000
     or (select count(*) from public.kokkai_question_groups) not between 1 and 25000
     or (select sum(pg_column_size(source_speech_ids)::bigint +
                    pg_column_size(source_issue_ids) + octet_length(speaker) + 256)
         from public.kokkai_question_groups) > 20000000 then
    raise exception 'Recheck storage and row counts before proceeding';
  end if;
end $$;

create schema kokkai_frozen;
revoke all on schema kokkai_frozen from public, anon, authenticated, service_role;
create table public.kokkai_question_group_meta (
  id uuid primary key default gen_random_uuid(),
  legislator_id uuid not null references public.legislators on delete cascade,
  meeting_id uuid not null references public.kokkai_meetings on delete cascade,
  speaker text not null,
  speech_count integer not null check (speech_count > 0),
  source_issue_ids text[] not null,
  source_speech_ids text[] not null check (cardinality(source_speech_ids) = speech_count),
  first_speech_order integer,
  last_speech_order integer,
  created_at timestamptz default now(),
  updated_at timestamptz default now(),
  unique (legislator_id, meeting_id, speaker)
);
create index kokkai_meta_meeting_idx on public.kokkai_question_group_meta(meeting_id);
alter table public.kokkai_question_group_meta enable row level security;
create policy kokkai_meta_read on public.kokkai_question_group_meta for select using (true);
revoke all on public.kokkai_question_group_meta from public, anon, authenticated, service_role;

insert into public.kokkai_question_group_meta
select id, legislator_id, meeting_id, speaker, speech_count, source_issue_ids,
       source_speech_ids, first_speech_order, last_speech_order, created_at, updated_at
from public.kokkai_question_groups;
analyze public.kokkai_question_group_meta;

create view kokkai_frozen.kokkai_group_preview with (security_invoker = true) as
select g.id, g.legislator_id, g.meeting_id, g.speaker, g.speech_count,
       (select string_agg(s.speech, E'\n\n' order by ids.pos)
        from unnest(g.source_speech_ids) with ordinality as ids(sid, pos)
        join public.kokkai_speeches s on s.source_speech_id = ids.sid
        where s.meeting_id = g.meeting_id and s.legislator_id = g.legislator_id
          and s.speaker = g.speaker and s.speaker_position is null
        having count(*) = g.speech_count and count(distinct ids.sid) = g.speech_count
       ) as speech,
       g.source_issue_ids, g.source_speech_ids, g.first_speech_order,
       g.last_speech_order, g.created_at, g.updated_at
from public.kokkai_question_group_meta g;
revoke all on kokkai_frozen.kokkai_group_preview from public, anon, authenticated, service_role;

-- Never leave a group pointing to a speech reassigned by a partial batch.
create function public.check_kokkai_membership() returns trigger
language plpgsql security invoker set search_path = pg_catalog as $$
begin
  if tg_table_name = 'kokkai_speeches' then
    if exists (
      select from public.kokkai_question_group_meta g
      where g.legislator_id = old.legislator_id and g.meeting_id = old.meeting_id
        and old.source_speech_id = any(g.source_speech_ids)
    ) then raise exception 'Review speech reassignment: %', old.source_speech_id; end if;
    if tg_op = 'DELETE' then return old; end if;
  elsif new.speech_count <> (
    select count(distinct s.source_speech_id) from public.kokkai_speeches s
    where s.legislator_id = new.legislator_id and s.meeting_id = new.meeting_id
      and s.speaker = new.speaker and s.speaker_position is null
      and s.source_speech_id = any(new.source_speech_ids)
  ) then raise exception 'Invalid question membership'; end if;
  return new;
end $$;
revoke all on function public.check_kokkai_membership() from public, anon, authenticated;
create trigger validate_kokkai_group after insert or update on public.kokkai_question_group_meta
for each row execute function public.check_kokkai_membership();
create trigger validate_kokkai_speaker before update on public.kokkai_speeches
for each row when (
  (old.legislator_id, old.meeting_id, old.speaker, old.speaker_position, old.source_speech_id)
  is distinct from
  (new.legislator_id, new.meeting_id, new.speaker, new.speaker_position, new.source_speech_id)
) execute function public.check_kokkai_membership();

-- Check after FK cascades have removed groups belonging to deleted parents.
create constraint trigger validate_kokkai_delete after delete on public.kokkai_speeches
deferrable initially deferred for each row execute function public.check_kokkai_membership();
create function kokkai_frozen.block_writes() returns trigger language plpgsql
set search_path = pg_catalog as $$
begin
  raise exception 'Kokkai verification in progress';
end $$;
-- No import is permitted until the old table is retired.
create function public.save_kokkai_delta(target text, batch jsonb)
returns integer language plpgsql security invoker set search_path = pg_catalog as $$
declare
  changed integer;
  payload jsonb;
  issue text;
  mid uuid;
  items jsonb;
begin
  if to_regnamespace('kokkai_frozen') is not null then
    raise exception 'Kokkai imports frozen';
  end if;
  -- One RPC commits the meeting, its eligible speeches and their groups together.
  if target = 'meeting_bundle' then
    payload := batch->0;
    issue := payload->'meeting'->>'source_issue_id';
    if jsonb_array_length(batch) is distinct from 1 or coalesce(issue, '') = ''
       or coalesce(jsonb_array_length(payload->'speeches'),0) = 0
       or coalesce(jsonb_array_length(payload->'groups'),0) = 0
       or exists (select from jsonb_array_elements(payload->'speeches') s
                  where s->>'source_issue_id' is distinct from issue)
       or exists (select from jsonb_array_elements(payload->'groups') g
                  where g->'source_issue_ids' is distinct from jsonb_build_array(issue))
       or (select array_agg(s->>'source_speech_id' order by s->>'source_speech_id')
           from jsonb_array_elements(payload->'speeches') s) is distinct from
          (select array_agg(sid order by sid) from jsonb_array_elements(payload->'groups') g
           cross join lateral jsonb_array_elements_text(g->'source_speech_ids') ids(sid))
    then raise exception 'Incomplete meeting bundle'; end if;
    changed := public.save_kokkai_delta('kokkai_meetings', jsonb_build_array(payload->'meeting'));
    select id into strict mid from public.kokkai_meetings where source_issue_id = issue;
    select jsonb_agg(s || jsonb_build_object('meeting_id',mid)) into items
      from jsonb_array_elements(payload->'speeches') s;
    changed := changed + public.save_kokkai_delta('kokkai_speeches', items);
    select jsonb_agg(g || jsonb_build_object('meeting_id',mid)) into items
      from jsonb_array_elements(payload->'groups') g;
    changed := changed + public.save_kokkai_delta('kokkai_question_group_meta', items);
    return least(1, changed);
  elsif target = 'kokkai_meetings' then
    insert into public.kokkai_meetings as old (
      source_issue_id, name_of_house, name_of_meeting, meeting_topic, date
    )
    select source_issue_id, name_of_house, name_of_meeting, meeting_topic, date
    from jsonb_populate_recordset(null::public.kokkai_meetings, batch)
    on conflict (source_issue_id) do update set
      name_of_house = excluded.name_of_house,
      name_of_meeting = excluded.name_of_meeting,
      meeting_topic = excluded.meeting_topic,
      date = excluded.date,
      updated_at = now()
    where (old.name_of_house, old.name_of_meeting, old.meeting_topic, old.date)
      is distinct from (excluded.name_of_house, excluded.name_of_meeting, excluded.meeting_topic, excluded.date);
  elsif target = 'kokkai_speeches' then
    insert into public.kokkai_speeches as old (
      source_speech_id, legislator_id, meeting_id, source_issue_id, speech_order, speaker, speaker_position, speech
    )
    select source_speech_id, legislator_id, meeting_id, source_issue_id, speech_order, speaker, speaker_position, speech
    from jsonb_populate_recordset(null::public.kokkai_speeches, batch)
    on conflict (source_speech_id) do update set
      legislator_id = excluded.legislator_id,
      meeting_id = excluded.meeting_id,
      source_issue_id = excluded.source_issue_id,
      speech_order = excluded.speech_order,
      speaker = excluded.speaker,
      speaker_position = excluded.speaker_position,
      speech = excluded.speech,
      updated_at = now()
    where (old.legislator_id, old.meeting_id, old.source_issue_id, old.speech_order, old.speaker, old.speaker_position, old.speech)
      is distinct from (excluded.legislator_id, excluded.meeting_id, excluded.source_issue_id, excluded.speech_order, excluded.speaker, excluded.speaker_position, excluded.speech);
  elsif target = 'kokkai_question_group_meta' then
    insert into public.kokkai_question_group_meta as old (
      legislator_id, meeting_id, speaker, speech_count, source_issue_ids, source_speech_ids, first_speech_order, last_speech_order
    )
    select legislator_id, meeting_id, speaker, speech_count, source_issue_ids, source_speech_ids, first_speech_order, last_speech_order
    from jsonb_populate_recordset(null::public.kokkai_question_group_meta, batch)
    on conflict (legislator_id, meeting_id, speaker) do update set
      speech_count = excluded.speech_count,
      source_issue_ids = excluded.source_issue_ids,
      source_speech_ids = excluded.source_speech_ids,
      first_speech_order = excluded.first_speech_order,
      last_speech_order = excluded.last_speech_order,
      updated_at = now()
    where (old.speech_count, old.source_issue_ids, old.source_speech_ids, old.first_speech_order, old.last_speech_order)
      is distinct from (excluded.speech_count, excluded.source_issue_ids, excluded.source_speech_ids, excluded.first_speech_order, excluded.last_speech_order);
  else
    raise exception 'Invalid target';
  end if;
  get diagnostics changed = row_count;
  return changed;
end $$;
revoke all on function public.save_kokkai_delta(text,jsonb) from public, anon, authenticated;
revoke execute on function public.save_kokkai_delta(text,jsonb) from service_role;

-- Statement triggers cover TRUNCATE. Row triggers also intercept cascading FK deletes.
do $$
declare rel regclass;
begin
  foreach rel in array array['public.kokkai_question_groups'::regclass,
    'public.kokkai_question_group_meta'::regclass, 'public.kokkai_speeches'::regclass,
    'public.kokkai_meetings'::regclass] loop
    execute format('create trigger freeze_statement before insert or update or delete or truncate
      on %s for each statement execute function kokkai_frozen.block_writes()', rel);
    execute format('create trigger freeze_row before insert or update or delete
      on %s for each row execute function kokkai_frozen.block_writes()', rel);
    execute format('alter table %s enable always trigger freeze_statement', rel);
    execute format('alter table %s enable always trigger freeze_row', rel);
  end loop;
end $$;

create table kokkai_frozen.progress (
  bucket integer primary key check (bucket between 0 and 255),
  verified integer not null check (verified >= 0),
  checked_at timestamptz not null default clock_timestamp()
);
create view kokkai_frozen.guards as
select t.tgrelid as relation_id, pg_relation_filenode(t.tgrelid) as file_id,
       t.oid as trigger_id, t.xmin::text as trigger_version, t.tgenabled as enabled,
       t.tgname as trigger_name, p.oid as function_id, p.xmin::text as function_version
from pg_catalog.pg_trigger t join pg_catalog.pg_proc p on p.oid=t.tgfoid
where t.tgfoid='kokkai_frozen.block_writes()'::regprocedure
  and t.tgname in ('freeze_statement','freeze_row');
create table kokkai_frozen.expected as select * from kokkai_frozen.guards;
set local search_path = pg_catalog;
create table kokkai_frozen.preview as
select 'kokkai_frozen.kokkai_group_preview'::regclass::oid as view_id,
       pg_get_viewdef('kokkai_frozen.kokkai_group_preview'::regclass) as definition;

create function kokkai_frozen.check_stage(switched boolean, complete boolean)
returns void language plpgsql security invoker set search_path = pg_catalog as $$
declare
  original regclass;
  preview_rel regclass;
  total bigint;
begin
  lock table kokkai_frozen.progress in exclusive mode nowait;
  if switched then
    original := 'kokkai_frozen.kokkai_question_groups'::regclass;
    preview_rel := 'public.kokkai_question_groups'::regclass;
  else
    original := 'public.kokkai_question_groups'::regclass;
    preview_rel := 'kokkai_frozen.kokkai_group_preview'::regclass;
  end if;
  -- Protect catalog checks against concurrent DDL until commit.
  lock table public.kokkai_meetings, public.kokkai_speeches, public.kokkai_question_group_meta in share mode;
  execute format('lock table %s in share mode', original);
  execute format('lock table %s in access share mode', preview_rel);
  if not exists (select from kokkai_frozen.preview
                 where view_id=preview_rel and definition=pg_get_viewdef(preview_rel))
     or (select count(*) from kokkai_frozen.expected where enabled='A'
         and relation_id in (original,'public.kokkai_meetings'::regclass,
          'public.kokkai_speeches'::regclass,'public.kokkai_question_group_meta'::regclass)) <> 8
     or exists (select from kokkai_frozen.expected e full join kokkai_frozen.guards g
                on e.trigger_id=g.trigger_id where row(e.*) is distinct from row(g.*))
  then raise exception 'Verification invalidated: inspect freeze and view'; end if;

  if complete then
    if (select count(*) from kokkai_frozen.progress) <> 256 then
      raise exception 'Incomplete verification';
    end if;
    execute format('select count(*) from %s',original) into total;
    if total < 1 or total <> (select sum(verified) from kokkai_frozen.progress)
       or total <> (select count(*) from public.kokkai_question_group_meta)
    then raise exception 'Verification count mismatch'; end if;
  end if;
end $$;

-- One invocation per transaction. Four buckets per request at most.
create function kokkai_frozen.verify_range(first_bucket integer, bucket_count integer)
returns integer language plpgsql security invoker set search_path = pg_catalog as $$
declare
  part integer;
  lo uuid;
  hi uuid;
  n integer;
  bad integer;
  total integer := 0;
begin
  perform kokkai_frozen.check_stage(false,false);
  if first_bucket is null or bucket_count is null or first_bucket not between 0 and 255
     or bucket_count not between 1 and 4 or first_bucket > 256 - bucket_count
  then raise exception 'Invalid verification range'; end if;
  if exists (select from kokkai_frozen.progress
             where bucket between first_bucket and first_bucket+bucket_count-1)
  then raise exception 'Already verified'; end if;
  for part in first_bucket..first_bucket+bucket_count-1 loop
    lo := (lpad(to_hex(part),2,'0') || repeat('0',30))::uuid;
    hi := case when part=255 then 'ffffffff-ffff-ffff-ffff-ffffffffffff'::uuid
               else (lpad(to_hex(part),2,'0') || repeat('f',30))::uuid end;
    select count(*), count(*) filter(where row(a.*) is distinct from row(b.*))
      into n,bad
      from (select * from public.kokkai_question_groups where id between lo and hi) a
      full join (select * from kokkai_frozen.kokkai_group_preview where id between lo and hi) b
        on a.id=b.id;
    if bad <> 0 then raise exception 'Mismatch in bucket %',part; end if;
    insert into kokkai_frozen.progress(bucket,verified) values(part,n);
    total := total+n;
  end loop;
  return total;
end $$;
revoke all on all functions in schema kokkai_frozen from public,anon,authenticated,service_role;
revoke all on all tables in schema kokkai_frozen from public,anon,authenticated,service_role;
select kokkai_frozen.check_stage(false,false);
do $$ begin
  if pg_database_size(current_database()) >= 450000000 then
    raise exception 'Insufficient free space';
  end if;
end $$;
commit;
