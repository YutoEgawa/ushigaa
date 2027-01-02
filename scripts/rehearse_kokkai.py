"""Destructive rehearsal on a dedicated, disposable PostgreSQL 17 copy only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.models import KokkaiQuestionListResponse  # noqa: E402

GUARD = """
do $$ begin
  if current_setting('is_superuser') <> 'off'
     or current_database() <> 'ushigaa_kokkai_rehearsal' or inet_server_addr() is not null
     or current_setting('server_version_num')::integer / 10000 <> 17 then
    raise exception 'Requires isolated PostgreSQL 17';
  end if;
end $$;
"""
FIELDS = ("id,legislator_id,date,name_of_house,name_of_meeting,meeting_topic,"
          "speaker,speech_count,speech,source_issue_ids,source_speech_ids")
ORDER = "legislator_id,date desc,name_of_meeting,id"
GROUPS = "public.kokkai_question_group_rows"
RANK = "select * from public.kokkai_question_topic_counts order by legislator_id,meeting_topic"


def execute(sql, *, public=False, expected_error=None):
    command = GUARD + ("set role anon;\n" if public else "") + sql
    result = subprocess.run(
        ["psql", "-XqAtw", "-v", "ON_ERROR_STOP=1", "-v", "VERBOSITY=verbose", "-h", SOCKET,
         "-d", "ushigaa_kokkai_rehearsal"],
        input=command.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env={"PATH": os.environ["PATH"], "PGCLIENTENCODING": "UTF8", "PGPASSFILE": "/dev/null"},
    )
    if expected_error is not None:
        if not result.returncode or expected_error not in result.stderr:
            raise ValueError("Expected rejection did not occur")
        return b""
    if result.returncode:
        # Do not print connection details, failing data rows or SQL literals.
        raise RuntimeError("Local rehearsal failed. Inspect the current stage in the isolated DB.")
    return result.stdout


def migration(name):
    print(name, flush=True)
    sql = (ROOT / "data" / f"{name}.sql").read_text()
    if name == "finalize_kokkai_groups":
        sql = sql.replace("'not-approved'", "'approved'")
    execute(sql)


def bucket_sql(first, count):
    if not 0 <= first < 256 or not 1 <= count <= min(4, 256-first):
        raise ValueError("Invalid bucket range")
    template = (ROOT / "data/verify_kokkai_groups.sql").read_text()
    if template.count("verify_range(0,1)") != 1:
        raise ValueError("Unexpected verification template")
    return template.replace("verify_range(0,1)", f"verify_range({first},{count})")


def verify_and_switch(groups):
    for first in range(0, 256, 4):
        execute(bucket_sql(first, 4))
    if execute("select count(*),sum(verified) from kokkai_frozen.progress;").strip() != f"256|{groups}".encode():
        raise ValueError("Incomplete progress")
    migration("switch_kokkai_groups")


def check_staged_guards():
    # Each rejected operation runs in a new local session. No automatic retries.
    def reject(sql, reason):
        execute(sql, expected_error=reason)

    def script(name):
        return (ROOT / "data" / f"{name}_kokkai_groups.sql").read_text()

    migration("prepare_kokkai_groups")
    reject(script("switch"), b"Incomplete verification")
    for role in ("anon", "authenticated", "service_role"):
        if execute(f"select has_table_privilege('{role}','public.kokkai_question_group_meta','select') "
                   f"or has_schema_privilege('{role}','kokkai_frozen','usage');").strip() != b"f":
            raise ValueError("Private preview exposed")
    reject("begin; delete from public.legislators where id=(select legislator_id "
           "from public.kokkai_question_groups limit 1); rollback;", b"Kokkai verification in progress")
    reject(bucket_sql(0, 1).replace("commit;", "set local statement_timeout='20ms'; select pg_sleep(0.2); commit;"),
           b"57014")
    if execute("select count(*) from kokkai_frozen.progress;").strip() != b"0":
        raise ValueError("Timed-out verification persisted")
    execute(bucket_sql(0, 1))
    reject(bucket_sql(0, 1), b"Already verified")
    execute("alter table public.kokkai_speeches disable trigger freeze_statement;"
            "alter table public.kokkai_speeches enable always trigger freeze_statement;")
    reject(bucket_sql(1, 1), b"Verification invalidated")
    migration("cancel_kokkai_groups")

    # A mismatch in the second bucket must also roll back the first bucket's record.
    target = execute("select id from public.kokkai_question_groups where "
                     "get_byte(uuid_send(id),0)>0 order by id limit 1;").strip()
    from uuid import UUID
    key = UUID(target.decode())
    execute(f"update public.kokkai_question_groups set speech=speech||'!' where id='{key}';")
    migration("prepare_kokkai_groups")
    reject(bucket_sql(key.bytes[0]-1, 2), b"Mismatch in bucket")
    if execute("select count(*) from kokkai_frozen.progress;").strip() != b"0":
        raise ValueError("Partial proof")
    migration("cancel_kokkai_groups")
    execute(f"update public.kokkai_question_groups set speech=left(speech,-1) where id='{key}';")


def digest(data):
    return hashlib.sha256(data).digest()


def snapshot():
    raw = execute(f"select row_to_json(q) from (select {FIELDS} from {GROUPS} order by {ORDER}) q",
                  public=True)
    by_member = {}
    for line in raw.split(b"\n"):
        if line:
            row = json.loads(line)
            if row["date"] < "2023-01-01":
                continue
            by_member.setdefault(row["legislator_id"], []).append(row)
    pages = {}
    for member, rows in by_member.items():
        for offset in range(0, len(rows), 50):
            page = KokkaiQuestionListResponse(
                items=rows[offset:offset+50], count=len(rows), from_date="2023-01-01"
            )
            pages[member, offset] = digest(page.model_dump_json().encode())
    print("members", len(by_member), "pages", len(pages), "groups", sum(map(len, by_member.values())))
    return digest(raw), pages, digest(execute(RANK, public=True))


def benchmark():
    results = {}
    for label, order in [("high", "sum(speech_count) desc,legislator_id"),
                         ("typical", "abs(count(*) - avg(count(*)) over ()),legislator_id")]:
        member = f"""select legislator_id from {GROUPS} where date >= '2023-01-01'
                     group by legislator_id order by {order} limit 1"""
        base = (f"select {FIELDS} from {GROUPS} where legislator_id=({member}) "
                f"and date >= '2023-01-01'")
        cases = {"list": f"{base} order by {ORDER} limit 50",
                 "last": f"{base} order by {ORDER} limit 50 offset "
                         f"(select greatest(0,(count(*)-1)/50*50) from ({base}) items)",
                 "count": f"select count(*) from ({base}) items",
                 "detail": f"{base} order by {ORDER} limit 1",
                 "search": f"{base} and speech like '%予算%' order by {ORDER}"}
        if label == "high":
            cases["ranking"] = RANK
        for name, query in cases.items():
            # Include serialization, exclude psql startup. No raw rows in results.
            sql = f"""do $$ declare started timestamptz; begin
              for i in 1..6 loop
                started := clock_timestamp();
                perform sum(octet_length(row_to_json(q)::text)) from ({query}) q;
                insert into timings values (i, extract(epoch from clock_timestamp()-started));
              end loop;
            end $$;"""
            timings = execute("create temp table timings(i int, seconds numeric);"
                              "grant insert,select on timings to anon; set role anon;" + sql +
                              "select seconds from timings where i>1 order by i;")
            results[label, name] = statistics.median(map(float, timings.splitlines()))
    return results


def check_meeting_transaction():
    """Exercise the same meeting bundle as the importer, inside a rolled-back test."""
    execute("""begin; set local role service_role;
    do $$
    declare
      original jsonb;
      invalid jsonb;
      m_id uuid;
      s_id text;
      old_name text;
      old_body text;
    begin
      select jsonb_build_object('meeting', to_jsonb(m), 'groups', jsonb_build_array(to_jsonb(g)),
               'speeches', jsonb_build_array(to_jsonb(s))), m.id, s.source_speech_id,
             m.name_of_meeting, s.speech
        into strict original, m_id, s_id, old_name, old_body
        from public.kokkai_question_group_meta g
        join public.kokkai_meetings m on m.id=g.meeting_id
        join public.kokkai_speeches s on s.source_speech_id=g.source_speech_ids[1]
        where g.speech_count=1 limit 1;
      if public.save_kokkai_delta('meeting_bundle',jsonb_build_array(original)) <> 0 then
        raise exception 'Unchanged bundle rewritten';
      end if;
      invalid := jsonb_set(original,'{meeting,name_of_meeting}',to_jsonb(old_name || 'test'));
      invalid := jsonb_set(invalid,'{speeches,0,speech}',to_jsonb(old_body || 'test'));
      invalid := jsonb_set(invalid,'{groups,0,speech_count}','2');
      begin
        perform public.save_kokkai_delta('meeting_bundle',jsonb_build_array(invalid));
        raise exception 'Malformed group accepted';
      exception when check_violation then null;
      end;
      if (select name_of_meeting from public.kokkai_meetings where id=m_id) is distinct from old_name
        or (select speech from public.kokkai_speeches where source_speech_id=s_id) is distinct from old_body
      then raise exception 'Partially saved meeting'; end if;
    end $$; rollback;""")


def main():
    global SOCKET
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--groups", type=int, required=True)
    parser.add_argument("--speeches", type=int, required=True)
    parser.add_argument("--disposable-copy", action="store_true", required=True)
    args = parser.parse_args()
    directory = args.socket.resolve(strict=True)
    if "," in str(directory) or not directory.is_dir() or directory.is_relative_to(ROOT) or directory.stat().st_mode & 0o077:
        parser.error("Use an isolated private socket directory outside the repository")
    SOCKET = str(directory)
    counts = execute("select count(*) from public.kokkai_question_groups;"
                     "select count(*) from public.kokkai_speeches;")
    if list(map(int, counts.splitlines())) != [args.groups, args.speeches] or min(args.groups, args.speeches) < 1:
        raise ValueError("Incomplete copy")
    size = "select pg_database_size(current_database());"
    initial = int(execute(size))
    original = snapshot()
    migration("fix_kokkai_oniki")
    corrected = snapshot()
    migration("fix_kokkai_oniki")
    if corrected != snapshot() or original == corrected:
        raise ValueError("Speaker repair mismatch or already corrected input")
    migration("rollback_kokkai_oniki")
    migration("rollback_kokkai_oniki")
    if original != snapshot():
        raise ValueError("Speaker rollback mismatch")
    migration("fix_kokkai_oniki")
    if corrected != snapshot():
        raise ValueError("Speaker replay mismatch")
    print("baseline bytes", initial)
    before = snapshot()
    old = benchmark()
    check_staged_guards()
    if before != snapshot():
        raise ValueError("Cancellation mismatch")
    migration("prepare_kokkai_groups")
    verify_and_switch(args.groups)
    execute("""do $$
      begin
        begin
          update public.kokkai_meetings set date = date where false;
          raise exception 'Unexpected meeting write';
        exception when raise_exception then
          if sqlerrm <> 'Kokkai verification in progress' then raise; end if;
        end;
        begin
          delete from public.kokkai_speeches where false;
          raise exception 'Unexpected speech write';
        exception when raise_exception then
          if sqlerrm <> 'Kokkai verification in progress' then raise; end if;
        end;
      end $$;""")
    print("extra bytes with original retained", int(execute(size)) - initial)
    if before != snapshot():
        raise ValueError("API data mismatch")
    new = benchmark()
    for case in old:
        print(*case, f"{old[case]:.6f}s -> {new[case]:.6f}s")
    migration("revert_kokkai_groups")
    if before != snapshot():
        raise ValueError("Rollback mismatch")
    migration("prepare_kokkai_groups")
    verify_and_switch(args.groups)
    execute((ROOT / "data/finalize_kokkai_groups.sql").read_text(), expected_error=b"Retirement not enabled")
    migration("finalize_kokkai_groups")
    if before != snapshot():
        raise ValueError("Retirement mismatch")
    print("final bytes", int(execute(size)))
    check_meeting_transaction()
    execute("""begin;
      set constraints all immediate;
      do $$ begin
        delete from public.kokkai_speeches where source_speech_id =
          (select source_speech_ids[1] from public.kokkai_question_group_meta limit 1);
        raise exception 'Unexpected speech deletion';
      exception when raise_exception then
        if sqlerrm not like 'Review speech reassignment:%' then raise; end if;
      end $$; rollback;""")
    for table in ("kokkai_meetings", "kokkai_speeches", "kokkai_question_group_meta"):
        execute(f"""begin; set local role service_role;
        do $$ declare sample jsonb; begin
          select jsonb_build_array(to_jsonb(t)) into strict sample from public.{table} t limit 1;
          if public.save_kokkai_delta('{table}', sample) <> 0 then
            raise exception 'Identical row rewritten';
          end if;
        end $$; rollback;""")
    execute("""begin; set local role service_role;
      do $$ declare sample jsonb; begin
        select jsonb_build_array(to_jsonb(t) || jsonb_build_object('speech', t.speech || '追記'))
          into strict sample from public.kokkai_speeches t limit 1;
        if public.save_kokkai_delta('kokkai_speeches', sample) <> 1 then raise exception 'Missing change'; end if;
        if public.save_kokkai_delta('kokkai_speeches', sample) <> 0 then raise exception 'Repeat change'; end if;
      end $$; rollback;""")
    print("Rehearsal passed")


if __name__ == "__main__":
    main()
