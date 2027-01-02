begin;
set local statement_timeout = '10s';
set local lock_timeout = '2s';
set local search_path = pg_catalog, public;
lock table kokkai_frozen.progress in exclusive mode nowait;
lock table public.kokkai_question_group_rows, public.kokkai_question_topic_counts, public.kokkai_question_groups in access exclusive mode;
alter view public.kokkai_question_groups rename to kokkai_group_preview;
alter table kokkai_frozen.kokkai_question_groups set schema public;
create or replace view public.kokkai_question_group_rows
with (security_invoker = true)
as
select
  g.id,
  g.legislator_id,
  m.date,
  m.name_of_house,
  m.name_of_meeting,
  m.meeting_topic,
  g.speaker,
  g.speech_count,
  g.speech,
  g.source_issue_ids,
  g.source_speech_ids,
  g.first_speech_order,
  g.last_speech_order
from public.kokkai_question_groups g
join public.kokkai_meetings m on m.id = g.meeting_id;

create or replace view public.kokkai_question_topic_counts
with (security_invoker = true)
as
select
  g.legislator_id,
  coalesce(nullif(m.meeting_topic, ''), '調査会') as meeting_topic,
  count(*)::integer as question_count
from public.kokkai_question_groups g
join public.kokkai_meetings m on m.id = g.meeting_id
where m.date >= date '2023-01-01'
group by g.legislator_id, coalesce(nullif(m.meeting_topic, ''), '調査会');
drop view public.kokkai_group_preview;
drop function public.save_kokkai_delta(text,jsonb);
drop trigger validate_kokkai_speaker on public.kokkai_speeches;
drop trigger validate_kokkai_delete on public.kokkai_speeches;
drop trigger freeze_statement on public.kokkai_speeches;
drop trigger freeze_row on public.kokkai_speeches;
drop trigger freeze_statement on public.kokkai_meetings;
drop trigger freeze_row on public.kokkai_meetings;
drop trigger freeze_statement on public.kokkai_question_groups;
drop trigger freeze_row on public.kokkai_question_groups;
drop function kokkai_frozen.verify_range(integer,integer);
drop function kokkai_frozen.check_stage(boolean,boolean);
drop table kokkai_frozen.progress, kokkai_frozen.expected, kokkai_frozen.preview;
drop view kokkai_frozen.guards;
drop table public.kokkai_question_group_meta;
drop function public.check_kokkai_membership();
drop function kokkai_frozen.block_writes();
drop schema kokkai_frozen;
notify pgrst, 'reload schema';
commit;
