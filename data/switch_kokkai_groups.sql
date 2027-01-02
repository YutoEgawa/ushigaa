begin;
set local statement_timeout = '10s';
set local lock_timeout = '2s';
set local search_path = pg_catalog, public;
select kokkai_frozen.check_stage(false,true);
lock table public.kokkai_question_group_rows, public.kokkai_question_topic_counts, public.kokkai_question_groups in access exclusive mode;
alter table public.kokkai_question_groups set schema kokkai_frozen;
alter view kokkai_frozen.kokkai_group_preview set schema public;
alter view public.kokkai_group_preview rename to kokkai_question_groups;
grant select on public.kokkai_question_group_meta,public.kokkai_question_groups to anon,authenticated,service_role;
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
notify pgrst, 'reload schema';
commit;
