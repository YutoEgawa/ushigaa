-- Reviewed 2026-12-30. Original body-bearing schema only. Stop imports.
-- Run one whole file in one session. No change to speech text or source IDs.
begin;
set local lock_timeout = '2s';
set local search_path = pg_catalog, public, pg_temp;
lock table public.legislators, public.kokkai_meetings in share mode;
lock table public.kokkai_speeches, public.kokkai_question_groups in share row exclusive mode;

create temporary table review_ids on commit drop as
select issue, owner_house, issue || '_' || suffix as sid
from (values
  ('121114103X00320230405', 'sangiin', '042,044,046,048,050,052,054,056,058,060,062,064,066,068,070,072'),
  ('121114103X00720230510', 'sangiin', '067,069,071,073,075,077,079,081,083'),
  ('121114103X00920230522', 'sangiin', '084,086,088,090,092,094,096'),
  ('121114319X00320230309', 'sangiin', '005,007,010,012,014,016,018,020,022,024,026'),
  ('121114319X01020230420', 'sangiin', '036,038,040,042,044,046,048,050'),
  ('121114319X01220230427', 'sangiin', '016,018,020,022,024,026,028,030'),
  ('121114319X01620230530', 'sangiin', '039,041,045,047,049,051,053,055,057,059'),
  ('121114319X01720230601', 'sangiin', '005,007,009,011,013,015,017,019'),
  ('121114319X01820230606', 'sangiin', '043,045,047,049,051,054,056'),
  ('121114858X00320230316', 'sangiin', '024,026,028,030,032,034'),
  ('121114858X00620230531', 'sangiin', '029,031,033,035,037,039,041,043,045,047,049,051,053,055'),
  ('121115254X02220230515', 'sangiin', '004'),
  ('121115364X00320230222', 'sangiin', '005,007,009,011,013,015,017,019,021'),
  ('121214889X00320231114', 'sangiin', '029,031,033,035,037,039,041'),
  ('121214889X00720231207', 'sangiin', '060,062,064,066,068,070,072,074,076'),
  ('121314281X00120240219', 'sangiin', '024,026,028,030'),
  ('121314858X00420240517', 'sangiin', '081,083,085,087,089,091,093,095'),
  ('121314889X00220240312', 'sangiin', '122,124,126,128,130,133,135,137,139,141,143'),
  ('121314889X00620240404', 'sangiin', '215'),
  ('121314889X00820240418', 'sangiin', '054,056,058,060,062,064,066,068,070,072'),
  ('121314889X01220240509', 'sangiin', '059,061,063,065,067,069,071,073,075,077,079,273,275,277,279,281'),
  ('121314889X01520240521', 'sangiin', '115,117,119,121,123,127,129,131,133,135,137,139,141'),
  ('121314889X01620240523', 'sangiin', '173,178,181'),
  ('121314889X01820240604', 'sangiin', '208'),
  ('121314889X01920240606', 'sangiin', '015,017,019,021,023,025,027,029,031,033,035,037,039,041,043,045,047'),
  ('121314889X02020240611', 'sangiin', '030,033,035,037,039,041,043,045,047,049,051'),
  ('121314889X02120240613', 'sangiin', '020,022,024,026,028,030'),
  ('121315254X02420240605', 'sangiin', '027'),
  ('121315261X01220240319', 'sangiin', '100,102,104,106,108,110,112,114,116,118,120,122,124,126,128,130,133'),
  ('121315364X00220240214', 'sangiin', '027,029,031,033,035,037,039,041,043,045,047,049,051,053'),
  ('121315364X00520240515', 'sangiin', '019,021,023'),
  ('121315364X00620240529', 'sangiin', '045,047,049,051,053'),
  ('121514339X00120241111', 'sangiin', '002'),
  ('121614339X00120241128', 'sangiin', '002'),
  ('121614339X00320241223', 'sangiin', '018,020,022,024,026,028,030,032,034,036,038,040,042,044'),
  ('121614889X00220241217', 'sangiin', '007,009,011,013,015,017,019,021,023,025,027,029,031,033,035,037,039,041,043,046,048'),
  ('121714339X00120250124', 'sangiin', '002'),
  ('121714339X00620250523', 'sangiin', '031,033,035,037,039,041,043,045,047,051,116'),
  ('121714339X00820250602', 'sangiin', '138'),
  ('121714889X00220250313', 'sangiin', '078,080,082,084,086,088,090,092,094,096,098,100,102'),
  ('121714889X00720250410', 'sangiin', '034,036,038,040,042,044,046,048'),
  ('121714889X00820250415', 'sangiin', '011,013,015,017,019,021,023,025,027,029'),
  ('121714889X01120250424', 'sangiin', '104,106,108,110,112,114,116,118,120,122,124,126,128'),
  ('121714889X01220250508', 'sangiin', '030,032,034,036,038,040,042,044'),
  ('121714889X01420250515', 'sangiin', '295'),
  ('121714889X01520250520', 'sangiin', '058,060,062,064,066,068,070,072,074,076,078,080'),
  ('121714889X01820250529', 'sangiin', '096,098,100,102,104,106,108,110,112,114,116,118,120,122,124,126'),
  ('121714889X02220250612', 'sangiin', '164'),
  ('121714889X02320250617', 'sangiin', '043,046,048,050,052,054,056'),
  ('121715254X01620250425', 'sangiin', '005'),
  ('121715254X01920250516', 'sangiin', '051'),
  ('121715261X01220250326', 'sangiin', '113,115,117,119,121,123,125,127,129,131,133,135,137,139,141,143,145'),
  ('121715364X00220250212', 'sangiin', '026,028,030,032,035,037,039'),
  ('121715364X00320250219', 'sangiin', '074,079,081,083'),
  ('121814339X00120250801', 'sangiin', '002'),
  ('121914260X00420251202', 'shugiin', '010,089,093'),
  ('121914889X00620251216', 'sangiin', '007,009,011,013,015,017,019,021,023,025,027,029,032,034,036,038,040,042'),
  ('121915261X00520251212', 'sangiin', '094,096,098,100,102,104,106,108,110,112,114,116,118,120,122,124,126,128,130,132,134,136,138,140,142,144,146,148,150,152,154,156,158,160,162,164,166,168,170,172'),
  ('122114024X00620260303', 'sangiin', '062,064,066,068,070'),
  ('122115364X00120260311', 'sangiin', '024,026,028,030')
) as decisions(issue, owner_house, suffixes)
cross join lateral unnest(string_to_array(suffixes, ',')) as ids(suffix);
alter table review_ids add primary key (sid);

do $$
declare
  undo constant boolean := false;
  lower_id uuid;
  upper_id uuid;
  assigned integer;
  expected integer;
  affected integer;
begin
  if (select relkind from pg_class where oid = 'public.kokkai_question_groups'::regclass) <> 'r'
     or to_regnamespace('kokkai_frozen') is not null then
    raise exception 'Original schema required';
  end if;
  if exists (select from pg_constraint where confrelid = 'public.kokkai_question_groups'::regclass) then
    raise exception 'Inspect dependent rows before rebuilding groups';
  end if;
  select id into strict lower_id from public.legislators
    where house = 'shugiin' and translate(name_kanji, ' 　', '') = '鬼木誠';
  select id into strict upper_id from public.legislators
    where house = 'sangiin' and translate(name_kanji, ' 　', '') = '鬼木誠';

  create temporary table checked on commit drop as
  select s.id, s.source_speech_id, s.meeting_id, s.speaker, s.speech_order,
         s.legislator_id as original_id, r.owner_house,
         case when undo or r.owner_house = 'shugiin' then lower_id else upper_id end as destination
  from review_ids r join public.kokkai_speeches s on s.source_speech_id = r.sid
  join public.kokkai_meetings m on m.id = s.meeting_id
  where s.source_issue_id = r.issue and m.source_issue_id = r.issue
    and m.name_of_house = '参議院' and s.speaker = '鬼木誠' and s.speaker_position is null
    and s.legislator_id in (lower_id, upper_id)
    and ((r.owner_house = 'sangiin' and s.speech like '○鬼木誠君%')
      or (r.owner_house = 'shugiin' and s.speech like '○衆議院議員（鬼木誠君）%'));

  if (select count(*) from checked) <> 511
     or (select count(*) from checked where owner_house = 'sangiin') <> 508
     or (select count(distinct meeting_id) from checked where owner_house = 'sangiin') <> 59
     or (select count(distinct meeting_id) from checked where owner_house = 'shugiin') <> 1
     or exists (select from checked where owner_house = 'shugiin' and original_id <> lower_id)
     or exists (
       select from public.kokkai_speeches s
       where s.meeting_id in (select meeting_id from checked) and s.speaker = '鬼木誠'
         and not exists (select from checked c where c.id = s.id)
     ) then raise exception 'Unexpected roster or speech set'; end if;

  select count(*) into assigned from checked where original_id = upper_id;
  if assigned not in (0, 508) then raise exception 'Partial earlier correction'; end if;

  create temporary table prior_groups on commit drop as
  select g.* from public.kokkai_question_groups g
  where g.meeting_id in (select meeting_id from checked) and g.speaker = '鬼木誠';

  -- Compare exact ordered membership and text before and after, including replays.
  for pass in 1..2 loop
    if exists (
      with rebuilt as (
        select s.meeting_id, s.legislator_id, count(*) as n,
               array_agg(s.source_speech_id order by s.speech_order nulls last, s.source_speech_id) as ids,
               string_agg(s.speech, E'\n\n' order by s.speech_order nulls last, s.source_speech_id) as body,
               min(s.speech_order) as first_pos, max(s.speech_order) as last_pos,
               array_agg(distinct s.source_issue_id) as issues
        from public.kokkai_speeches s join checked c on c.id = s.id
        group by s.meeting_id, s.legislator_id
      ), actual as (
        select * from public.kokkai_question_groups
        where meeting_id in (select meeting_id from checked) and speaker = '鬼木誠'
      )
      select from rebuilt r full join actual g using (meeting_id, legislator_id)
      where (r.n,r.ids,r.body,r.first_pos,r.last_pos,r.issues)
        is distinct from (g.speech_count,g.source_speech_ids,g.speech,g.first_speech_order,
                          g.last_speech_order,g.source_issue_ids)
    ) then raise exception 'Speech and group verification failed'; end if;
    if pass = 2 or not exists (select from checked where destination <> original_id) then exit; end if;

    update public.kokkai_speeches s set legislator_id = c.destination
    from checked c where s.id = c.id and s.legislator_id <> c.destination;
    get diagnostics affected = row_count;
    if affected <> 508 then raise exception 'Speech count mismatch'; end if;

    -- Keep the original ID on the unchanged side of a split, and reuse it on undo.
    delete from public.kokkai_question_groups g using prior_groups p
    where g.id = p.id and p.meeting_id in (
      select meeting_id from checked where original_id <> destination
    );
    insert into public.kokkai_question_groups
      (id, legislator_id, meeting_id, speaker, speech_count, speech, source_issue_ids,
       source_speech_ids, first_speech_order, last_speech_order, created_at, updated_at)
    select case when p.legislator_id = s.legislator_id or not exists (
                  select from checked k where k.meeting_id = s.meeting_id and k.destination = p.legislator_id
                ) then p.id else gen_random_uuid() end,
           s.legislator_id, s.meeting_id, s.speaker, count(*)::int,
           string_agg(s.speech, E'\n\n' order by s.speech_order nulls last, s.source_speech_id),
           array_agg(distinct s.source_issue_id),
           array_agg(s.source_speech_id order by s.speech_order nulls last, s.source_speech_id),
           min(s.speech_order), max(s.speech_order), p.created_at, p.updated_at
    from public.kokkai_speeches s join checked c on c.id = s.id
    cross join lateral (
      select * from prior_groups prev where prev.meeting_id = s.meeting_id
      order by (prev.legislator_id = s.legislator_id) desc, prev.id limit 1
    ) p
    where s.meeting_id in (select meeting_id from checked where original_id <> destination)
    group by s.meeting_id, s.legislator_id, s.speaker, p.id, p.legislator_id, p.created_at, p.updated_at;
  end loop;
  expected := case when undo then 0 else 508 end;
  if (select count(*) from public.kokkai_speeches s
      join public.kokkai_meetings m on m.id = s.meeting_id
      where s.legislator_id = lower_id and m.name_of_house = '参議院') <> 511 - expected then
    raise exception 'Unexpected lower-house speech count';
  end if;
  if (select count(*) from public.kokkai_speeches s join checked c on c.id = s.id
      where s.legislator_id = c.destination) <> 511
     or (select count(*) from public.kokkai_speeches s join checked c on c.id = s.id
         where s.legislator_id = upper_id) <> expected then
    raise exception 'Unexpected final ownership';
  end if;
end $$;
commit;
