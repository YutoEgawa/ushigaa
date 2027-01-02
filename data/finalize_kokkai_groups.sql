begin;
set local statement_timeout = '10s';
set local lock_timeout = '2s';
set local search_path = pg_catalog, public;
-- Only the separately approved submission may replace the literal below.
set local ushigaa.retire_kokkai = 'not-approved';
do $$ begin
  if current_setting('ushigaa.retire_kokkai',true) is distinct from 'approved'
  then raise exception 'Retirement not enabled'; end if;
end $$;
select kokkai_frozen.check_stage(true,true);
do $$ begin
  if pg_database_size(current_database()) >= 450000000 or
     pg_database_size(current_database()) -
       pg_total_relation_size('kokkai_frozen.kokkai_question_groups') + 120000000 >= 450000000
  then raise exception 'Check available storage'; end if;
end $$;
drop function kokkai_frozen.verify_range(integer,integer);
drop function kokkai_frozen.check_stage(boolean,boolean);
drop table kokkai_frozen.progress, kokkai_frozen.expected, kokkai_frozen.preview;
drop view kokkai_frozen.guards;
drop trigger freeze_statement on public.kokkai_speeches;
drop trigger freeze_row on public.kokkai_speeches;
drop trigger freeze_statement on public.kokkai_meetings;
drop trigger freeze_row on public.kokkai_meetings;
drop trigger freeze_statement on public.kokkai_question_group_meta;
drop trigger freeze_row on public.kokkai_question_group_meta;
grant insert,update on public.kokkai_question_group_meta to service_role;
grant execute on function public.save_kokkai_delta(text,jsonb) to service_role;
drop table kokkai_frozen.kokkai_question_groups;
drop function kokkai_frozen.block_writes();
drop schema kokkai_frozen;
notify pgrst, 'reload schema';
commit;
