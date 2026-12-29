-- 初回の構造変更用。実行だけでは議員情報は更新されない。
begin;
set local lock_timeout = '5s';
create schema if not exists member_review;
revoke all on schema member_review from public, anon, authenticated;
create table if not exists member_review.history (
    seq bigint generated always as identity primary key,
    batch text not null,
    legislator_id uuid not null references public.legislators(id),
    field text not null,
    before_value text,
    after_value text,
    before_source_url text,
    before_checked_on date,
    term_id uuid,
    source_url text not null check (source_url like 'https://%'),
    checked_on date not null,
    recorded_at timestamptz not null default now(),
    unique(batch, legislator_id, field)
);
revoke all on member_review.history from public, anon, authenticated;
alter table public.legislators
    add column if not exists confirmed_party text,
    add column if not exists party_checked_at date,
    add column if not exists caucus_name text,
    add column if not exists government_role text,
    add column if not exists diet_role text,
    add column if not exists party_role text;

-- 未確認の従来値を政党として再分類しない。旧データが混在する間は従来表示を維持。
create or replace view public.active_legislators with (security_invoker=true) as
select l.id, l.name_kanji, l.name_kana, l.house, l.photo_url,
       case when l.caucus_name is null then coalesce(l.confirmed_party,p.name) else l.confirmed_party end as party_name,
       case when l.caucus_name is null and l.confirmed_party is null then p.name_short else cp.name_short end as party_short,
       case when l.caucus_name is null and l.confirmed_party is null then p.color_hex else cp.color_hex end as party_color,
       d.name as district_name, d.type as district_type, d.block_name, t.election_year,
       t.election_type, l.birth_date, l.birth_date_precision, l.birth_date_source_url,
       l.election_count, l.election_count_note, l.election_count_source_url,
       l.career_summary, l.career_source_url, l.profile_source_url, l.profile_source_type,
       l.profile_source_checked_at, l.caucus_name, l.party_checked_at, l.government_role,
       l.diet_role, l.party_role, t.term_start, t.term_end
from public.legislators l
left join lateral (
    select * from public.legislator_terms
    where legislator_id = l.id
    order by election_year desc nulls last, created_at desc, id limit 1
) t on true
left join public.parties p on p.id = t.party_id
left join public.parties cp on cp.name = l.confirmed_party
left join public.districts d on d.id = t.district_id
where l.status = 'active';

-- 管理者が確認した差分だけを受け取る。通常のAPIからは呼び出せない。
create or replace function member_review.apply_changes(batch_id text, changes jsonb)
returns void language plpgsql security invoker set search_path = pg_catalog as $$
declare
    r record;
    person public.legislators%rowtype;
    term public.legislator_terms%rowtype;
    actual text;
    target_id uuid;
    previous_source text;
    previous_date date;
begin
    if nullif(trim(batch_id),'') is null or jsonb_typeof(changes) is distinct from 'array'
       or jsonb_array_length(changes) = 0 then raise exception 'empty batch'; end if;
    lock table public.legislators, public.legislator_terms in share row exclusive mode;
    if exists (select 1 from member_review.history where batch=batch_id) then
        raise exception 'already recorded';
    end if;
    for r in select * from jsonb_to_recordset(changes) as x(
        id uuid, house text, name_kanji text, name_kana text, field text,
        old text, proposed text, source_url text, checked_on date, approved boolean)
    loop
        if r.approved is not true or r.proposed in ('要確認','新規・表記確認','離職・表記確認','重複・表記確認')
            or r.checked_on is null or r.source_url !~ '^https://[^/[:space:]]+/' then
            raise exception 'unapproved or missing evidence';
        end if;
        select * into strict person from public.legislators where id = r.id
            and house = r.house and name_kanji = r.name_kanji and name_kana = r.name_kana;
        select h.source_url, h.checked_on into previous_source, previous_date
            from member_review.history h where h.legislator_id=r.id and h.field=r.field
            order by seq desc limit 1;
        if r.field='election_count' then
            previous_source := person.election_count_source_url;
        elsif r.field='confirmed_party' then
            previous_date := person.party_checked_at;
        end if;
        if r.checked_on > (now() at time zone 'Asia/Tokyo')::date or exists (
            select 1 from member_review.history where legislator_id=r.id
              and field=r.field and checked_on > r.checked_on
        ) then raise exception 'invalid verification date'; end if;
        if r.field in ('term','district_name') then
            select * into strict term from public.legislator_terms where legislator_id=r.id
                order by election_year desc nulls last, created_at desc, id limit 1;
            if r.field='term' then
                actual := concat_ws('/',term.election_year,term.term_start,term.term_end);
            else
                select name into strict actual from public.districts where id=term.district_id;
            end if;
        elsif r.field in ('status','confirmed_party','caucus_name','government_role',
                           'diet_role','party_role','election_count') then
            actual := to_jsonb(person)->>r.field;
        else
            raise exception 'unsupported change';
        end if;
        if actual is distinct from r.old
           or (nullif(trim(r.proposed),'') is null and r.field not in ('government_role','diet_role','party_role'))
           or (r.proposed is not null and trim(r.proposed)='') then
            raise exception 'stale or incomplete change: % %',r.name_kanji,r.field;
        end if;
        insert into member_review.history(batch,legislator_id,field,before_value,after_value,
            before_source_url,before_checked_on,term_id,source_url,checked_on)
        values(batch_id,r.id,r.field,actual,r.proposed,previous_source,previous_date,
            case when r.field in ('term','district_name') then term.id end,r.source_url,r.checked_on);
        if r.field='term' then
            if r.proposed !~ '^[0-9]{4}/[0-9]{4}-[0-9]{2}-[0-9]{2}/[0-9]{4}-[0-9]{2}-[0-9]{2}$'
                or split_part(r.proposed,'/',2)::date > split_part(r.proposed,'/',3)::date then
                raise exception 'invalid term'; end if;
            -- 初回は誤って登録された選挙の訂正だけ。次回の改選では過去の任期を上書きしない。
            if r.house <> 'shugiin' or actual <> '2024/2024-10-27/2028-10-26'
               or r.proposed <> '2026/2026-02-08/2030-02-07' then
                raise exception 'new elections require a separate term';
            end if;
            update public.legislator_terms set election_year=split_part(r.proposed,'/',1)::int,
                term_start=split_part(r.proposed,'/',2)::date, term_end=split_part(r.proposed,'/',3)::date
                where id=term.id;
        elsif r.field='district_name' then
            select id into strict target_id from public.districts where house=r.house and name=r.proposed;
            update public.legislator_terms set district_id=target_id where id=term.id;
        elsif r.field='election_count' then
            if r.proposed::int < 1 then raise exception 'invalid count'; end if;
            update public.legislators set election_count=r.proposed::int,
                election_count_source_url=r.source_url where id=r.id;
        elsif r.field='confirmed_party' then
            update public.legislators set confirmed_party=r.proposed, party_checked_at=r.checked_on where id=r.id;
        else
            execute format('update public.legislators set %I=$1 where id=$2',r.field)
                using r.proposed,r.id;
        end if;
    end loop;
end;
$$;
revoke all on function member_review.apply_changes(text,jsonb) from public, anon, authenticated;
-- 適用後に問題がある場合のみ、対象の一括更新を指定して別途承認を得る。
create or replace function member_review.undo_changes(original_batch text, undo_batch text)
returns void language plpgsql security invoker set search_path = pg_catalog as $$
declare
    h member_review.history%rowtype;
    current_value text;
    current_person public.legislators%rowtype;
    current_term public.legislator_terms%rowtype;
    old_district uuid;
begin
    lock table public.legislators, public.legislator_terms in share row exclusive mode;
    if nullif(trim(undo_batch),'') is null
        or not exists(select 1 from member_review.history where batch=original_batch)
        or exists(select 1 from member_review.history where batch=undo_batch) then
        raise exception 'invalid batch';
    end if;
    for h in select * from member_review.history where batch=original_batch order by seq desc
    loop
        if exists(select 1 from member_review.history later
                  where later.legislator_id=h.legislator_id and later.field=h.field and later.seq>h.seq) then
            raise exception 'newer changes exist';
        end if;
        select * into strict current_person from public.legislators where id=h.legislator_id;
        if h.field in ('district_name','term') then
            select * into strict current_term from public.legislator_terms
                where id=h.term_id and legislator_id=h.legislator_id;
            if h.field='term' then
                current_value := concat_ws('/',current_term.election_year,current_term.term_start,current_term.term_end);
            else
                select name into strict current_value from public.districts where id=current_term.district_id;
            end if;
        else
            current_value := to_jsonb(current_person)->>h.field;
        end if;
        if current_value is distinct from h.after_value then
            raise exception 'data changed after review';
        end if;
        if h.field='term' then
            update public.legislator_terms set election_year=split_part(h.before_value,'/',1)::int,
                term_start=split_part(h.before_value,'/',2)::date,term_end=split_part(h.before_value,'/',3)::date
                where id=h.term_id;
        elsif h.field='district_name' then
            select id into strict old_district from public.districts
                where house=current_person.house and name=h.before_value;
            update public.legislator_terms set district_id=old_district where id=h.term_id;
        elsif h.field='confirmed_party' then
            update public.legislators set confirmed_party=h.before_value,party_checked_at=h.before_checked_on
                where id=h.legislator_id;
        elsif h.field='election_count' then
            update public.legislators set election_count=h.before_value::int,election_count_source_url=h.before_source_url
                where id=h.legislator_id;
        elsif h.field in ('caucus_name','government_role','diet_role','party_role','status') then
            execute format('update public.legislators set %I=$1 where id=$2',h.field)
                using h.before_value,h.legislator_id;
        else
            raise exception 'unknown field';
        end if;
        insert into member_review.history(batch,legislator_id,field,before_value,after_value,
            before_source_url,before_checked_on,term_id,source_url,checked_on)
        values(undo_batch,h.legislator_id,h.field,h.after_value,h.before_value,h.source_url,h.checked_on,
               h.term_id,coalesce(h.before_source_url,h.source_url),(now() at time zone 'Asia/Tokyo')::date);
    end loop;
end;
$$;
revoke all on function member_review.undo_changes(text,text) from public, anon, authenticated;
commit;
