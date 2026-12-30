"""Local compressed archives. Never accept a restore target or log secrets."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from getpass import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
import warnings
import zipfile
from getpass import GetPassWarning

ROOT = Path(__file__).resolve().parents[1]
LOCAL = Path.home() / "Library/Application Support/Ushigaa/Backups"
CLOUD = Path.home() / "Library/CloudStorage"
SCHEMAS = "('public','member_review')"
REVIEWED_TABLES = {
    "member_review.history": set("seq batch legislator_id field before_value after_value before_source_url before_checked_on term_id source_url checked_on recorded_at".split()),
    "public.careers": set("id legislator_id category year_start year_end institution role source_url created_at".split()),
    "public.districts": set("id house type name block_name created_at".split()),
    "public.kokkai_legislator_import_status": set("legislator_id from_date checked_at speech_count group_count status error_message updated_at".split()),
    "public.kokkai_meetings": set("id source_issue_id name_of_house name_of_meeting date created_at updated_at meeting_topic".split()),
    "public.kokkai_question_groups": set("id legislator_id meeting_id speaker speech_count speech source_issue_ids source_speech_ids first_speech_order last_speech_order created_at updated_at".split()),
    "public.kokkai_speeches": set("id legislator_id meeting_id source_speech_id source_issue_id speech_order speaker speaker_position speech created_at updated_at".split()),
    "public.legislator_government_roles": set("id legislator_id name_kanji normalized_name role_type role_title cabinet_name cabinet_started_on cabinet_ended_on source_name source_url source_checked_at created_at updated_at".split()),
    "public.legislator_social_accounts": set("id legislator_id platform account_id account_url source_url source_type checked_at note created_at updated_at".split()),
    "public.legislator_terms": set("id legislator_id district_id party_id election_year election_type term_start term_end created_at".split()),
    "public.legislators": set("id name_kanji name_kana house status photo_url scraped_at updated_at birth_date birth_date_precision birth_date_source_url election_count election_count_note election_count_source_url career_summary career_source_url profile_source_url profile_source_type profile_source_checked_at confirmed_party party_checked_at caucus_name government_role diet_role party_role".split()),
    "public.parties": set("id name name_short color_hex created_at updated_at alignment alignment_rank alignment_rank_member_count alignment_basis alignment_source_url alignment_source_checked_at".split()),
    "public.scrape_logs": set("id source status records_updated error_message ran_at".split()),
    "public.kokkai_question_group_meta": set("id legislator_id meeting_id speaker speech_count source_issue_ids source_speech_ids first_speech_order last_speech_order created_at updated_at".split()),
}
QUERY = ["psql", "-XqAtw", "-v", "ON_ERROR_STOP=1"]
QUIET = subprocess.DEVNULL


def require(valid):
    if not valid:
        raise ValueError("Verification failed")


def run(cmd, env, data=None):
    return subprocess.run(cmd, env=env, input=data, stdout=subprocess.PIPE,
                          stderr=QUIET, check=True).stdout


def clean_env():
    return {"PATH": os.environ["PATH"], "PGPASSFILE": "/dev/null",
            "PGCLIENTENCODING": "UTF8", "LC_ALL": "C", "PGCONNECT_TIMEOUT": "12"}


def private(path):
    require(not path.is_symlink())
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(path.stat().st_uid == os.getuid() and not path.stat().st_mode & 0o077)
    return path.resolve()


def fingerprint(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_archive(directory):
    data = directory / "database.zip"
    require(data.is_file() and not data.is_symlink())
    checksum = directory / "verified.sha256"
    require(not checksum.is_symlink() and checksum.is_file())
    require(fingerprint(data) == checksum.read_text().strip())
    return data


def publish(directory, destination):
    data = check_archive(directory)
    require(destination.is_dir())
    copy = destination / directory.name
    copy.mkdir(mode=0o700)
    target = copy / data.name
    with data.open("rb") as source, target.open("xb") as output:
        shutil.copyfileobj(source, output)
        output.flush()
        os.fsync(output.fileno())
    require(fingerprint(target) == fingerprint(data))
    (copy / "verified.sha256").write_text(fingerprint(data) + "\n")
    check_archive(copy)


def drive_folder():
    # Never select an arbitrary account when two drives are mounted.
    cloud = CLOUD.resolve(strict=True)
    matches = {p.resolve() for account in cloud.glob("GoogleDrive-*")
               for p in (account / "マイドライブ", account / "My Drive")
               if p.is_dir() and p.resolve().parent == account and account.parent == cloud}
    require(len(matches) == 1)
    dest = matches.pop() / "Ushigaa Backups"
    require(not dest.is_symlink() and not dest.resolve().is_relative_to(ROOT))
    dest.mkdir(exist_ok=True)
    return dest


def compare(directory, download):
    local = directory.resolve(strict=True)
    other = download.resolve(strict=True)
    require(local.parent == LOCAL.resolve() and not download.is_symlink())
    require(not other.is_relative_to(LOCAL.resolve()) and not other.is_relative_to(CLOUD.resolve()))
    source, copy = check_archive(local), check_archive(other)
    require(not source.samefile(copy) and fingerprint(source) == fingerprint(copy))


def connection(uri, password, cert):
    # Python treats literal square brackets in the dashboard placeholder as IPv6.
    parsed = urlsplit(uri.strip().replace("[YOUR-PASSWORD]", "%5BYOUR-PASSWORD%5D")
                      .replace("[YOUR_PASSWORD]", "%5BYOUR_PASSWORD%5D"))
    require(parsed.scheme in ("postgres", "postgresql") and not parsed.query and not parsed.fragment)
    require(parsed.path == "/postgres" and parsed.port == 5432)
    require(parsed.password in ("%5BYOUR_PASSWORD%5D", "%5BYOUR-PASSWORD%5D"))
    require(password and "\n" not in password and cert.is_file() and cert.is_absolute())
    host, user = parsed.hostname or "", parsed.username or ""
    direct = re.fullmatch(r"db\.[a-z0-9]+\.supabase\.co", host) and user == "postgres"
    pool = (re.fullmatch(r"[a-z0-9-]+\.pooler\.supabase\.com", host)
            and re.fullmatch(r"postgres\.[a-z0-9]+", user))
    require(direct or pool)
    return dict(clean_env(), PGHOST=host, PGDATABASE="postgres", PGPORT="5432",
                PGUSER=user, PGPASSWORD=password, PGSSLMODE="verify-full",
                PGSSLROOTCERT=str(cert.resolve()), PGOPTIONS="-c default_transaction_read_only=on")


@contextmanager
def snapshot(env):
    # Keep one read-only exported snapshot alive through both the audit and dump.
    with subprocess.Popen(QUERY, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=QUIET) as db:
        try:
            db.stdin.write(b"begin isolation level repeatable read read only;\n"
                           b"set local idle_in_transaction_session_timeout=0;\n"
                           b"select pg_export_snapshot();\n")
            db.stdin.flush()
            token = db.stdout.readline().decode().strip()
            require(re.fullmatch("[A-F0-9]+-[A-F0-9]+-[0-9]+", token))
            yield token
        finally:
            db.stdin.close()


def audit(env, token):
    def read(sql):
        prefix = ("begin isolation level repeatable read read only;"
                  f"set transaction snapshot '{token}';set local row_security=off;"
                  "set local statement_timeout=0;set local timezone='UTC';set local datestyle='ISO,YMD';"
                  "set local search_path=pg_catalog;")
        return run(QUERY, env, (prefix + sql + ";commit;").encode()).decode().splitlines()

    require(read("select to_regnamespace('kokkai_frozen') is null") == ["t"])
    tables = read(f"select schemaname||'.'||tablename from pg_tables "
                  f"where schemaname in {SCHEMAS} order by 1")
    if set(tables) - REVIEWED_TABLES.keys() or read(
        f"select 1 from pg_class c join pg_namespace n on n.oid=c.relnamespace "
        f"where n.nspname in {SCHEMAS} and c.relkind in ('f','m') limit 1"
    ):
        print("未確認の表があるため停止しました。保存内容と暗号化の必要性を確認してください。")
        raise ValueError("Unreviewed relation")
    require({"member_review.history", "public.kokkai_speeches"} <= set(tables))
    require(bool({"public.kokkai_question_groups", "public.kokkai_question_group_meta"} & set(tables)))
    columns = read(f"""select n.nspname||'.'||c.relname||'|'||a.attname
        from pg_attribute a join pg_class c on a.attrelid=c.oid
        join pg_namespace n on n.oid=c.relnamespace
        where n.nspname in {SCHEMAS} and c.relkind in ('r','p') and a.attnum>0 and not a.attisdropped""")
    for column in columns:
        relation, _, field = column.partition("|")
        if field not in REVIEWED_TABLES.get(relation, set()):
            print("未確認の列があるため停止しました。保存内容と暗号化の必要性を確認してください。")
            raise ValueError("Unreviewed column")
    result = {}
    for name in tables:
        require(re.fullmatch(r"(public|member_review)\.[a-z_][a-z_0-9]*", name))
        # Hash sorted row digests on the server. Do not transfer raw rows into a log.
        result[name] = read(
            "select count(*),encode(sha256(convert_to(coalesce(string_agg(d,'' order by d collate \"C\"),''),'UTF8')),'hex') "
            f"from (select encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex') d from {name} t) rows")
    show_counts(result)
    checks = {
        "indexes": f"select schemaname,tablename,indexname,indexdef from pg_indexes where schemaname in {SCHEMAS}",
        "triggers": f"select n.nspname,c.relname,t.tgname,t.tgenabled,pg_get_triggerdef(t.oid,true) from pg_trigger t join pg_class c on c.oid=t.tgrelid join pg_namespace n on n.oid=c.relnamespace where n.nspname in {SCHEMAS} and not t.tgisinternal",
        "constraints": f"select conrelid::regclass,conname,pg_get_constraintdef(oid) from pg_constraint where connamespace in (select oid from pg_namespace where nspname in {SCHEMAS})",
        "views": f"select schemaname,viewname,definition from pg_views where schemaname in {SCHEMAS}",
        "functions": f"select n.nspname,p.proname,pg_get_functiondef(p.oid) from pg_proc p join pg_namespace n on p.pronamespace=n.oid where n.nspname in {SCHEMAS} and p.prokind in ('f','p')",
        "policies": f"select schemaname,tablename,policyname,roles,cmd,qual,with_check from pg_policies where schemaname in {SCHEMAS}",
        "rls": f"select n.nspname,c.relname,c.relrowsecurity,c.relforcerowsecurity from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname in {SCHEMAS} and c.relkind in ('r','v','p')",
        "access": f"select n.nspname,c.relname,r,priv,has_table_privilege(r,c.oid,priv) from pg_class c join pg_namespace n on c.relnamespace=n.oid cross join unnest(array['anon','authenticated','service_role']) r cross join unnest(array['SELECT','INSERT','UPDATE','DELETE']) priv where n.nspname in {SCHEMAS} and c.relkind in ('r','v','p')",
        "execute": f"select n.nspname,p.oid::regprocedure,r,has_function_privilege(r,p.oid,'EXECUTE') from pg_proc p join pg_namespace n on p.pronamespace=n.oid cross join unnest(array['anon','authenticated','service_role']) r where n.nspname in {SCHEMAS}",
        "schema": f"select nspname,r,has_schema_privilege(r,oid,'USAGE') from pg_namespace cross join unnest(array['anon','authenticated','service_role']) r where nspname in {SCHEMAS}",
    }
    for key, query in checks.items():
        values = sorted(read(f"select to_jsonb(x)::text from ({query}) x"))
        result[key] = hashlib.sha256("\n".join(values).encode()).hexdigest()
    return result


def show_counts(result):
    groups = "kokkai_question_group_meta" if "public.kokkai_question_group_meta" in result else "kokkai_question_groups"
    for label, table in [("会議", "kokkai_meetings"), ("発言", "kokkai_speeches"),
                         ("質疑", groups), ("議員", "legislators")]:
        count = int(result["public." + table][0].split("|")[0])
        print(f"{label} {count:,}件", flush=True)
        require(count > 0)


def backup(env, root, tier):
    private(root)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    directory = root / f"{tier}-{stamp}"
    directory.mkdir(mode=0o700)
    output = directory / "database.zip"
    with snapshot(env) as token:
        metadata = json.dumps(audit(env, token), sort_keys=True).encode() + b"\n"
        cmd = ["pg_dump", "-w", "-Fc", "--schema=public", "--schema=member_review",
               "--lock-wait-timeout=30s", "--snapshot=" + token]
        # pg_dump -Fc compresses the data. Package it with the audit in a single ZIP.
        with zipfile.ZipFile(output, "x") as package:
            package.writestr("verification.json", metadata)
            with package.open("database.dump", "w", force_zip64=True) as target:
                with subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=QUIET) as dump:
                    shutil.copyfileobj(dump.stdout, target)
                    require(not dump.wait())
    require(output.stat().st_size > 0)
    (directory / "verified.sha256").write_text(fingerprint(output) + "\n")
    check_archive(directory)
    return directory


def interrupt(signum, frame):
    raise InterruptedError


@contextmanager
def isolated_cluster(root, *, cleanup=True):
    parent = private(root) if root else Path("/private/tmp")
    work = Path(tempfile.mkdtemp(dir=parent, prefix="ushigaa-verify-"))
    created = work.stat()
    require(len(str(work)) < 88 and re.fullmatch(r"[/a-zA-Z0-9_.-]+", str(work)))
    cluster = work / "db"
    env = clean_env()
    env.update(PGHOST=str(work), PGUSER="verify_owner", PGDATABASE="postgres")
    ctl = ["pg_ctl", "-D", str(cluster)]
    handlers = {s: signal.signal(s, interrupt) for s in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)}
    try:
        run(["initdb", "-U", "verify_admin", "-D", str(cluster), "--locale=C", "-E", "UTF8",
             "--auth-local=trust", "--auth-host=reject"], env)
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, handlers)
        try:
            run(ctl + ["-o", "-c listen_addresses='' -c log_min_messages=panic "
                       "-c log_min_error_statement=panic -c log_statement=none -c unix_socket_directories="
                       + str(work), "-l", os.devnull, "-w", "start"], env)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        yield work, env
    finally:
        for sig in handlers:
            signal.signal(sig, signal.SIG_IGN)
        try:
            require(not work.is_symlink() and work.parent == parent and work.stat().st_ino == created.st_ino
                    and work.stat().st_dev == created.st_dev and not cluster.is_symlink())
            if (cluster / "postmaster.pid").exists():
                run(ctl + ["-m", "fast", "-w", "stop"], env)
            if cleanup:
                require(not (cluster / "postmaster.pid").exists())
                shutil.rmtree(work)
        finally:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)
            if work.exists():
                print(f"暗号化されていない試験用DBの作業フォルダが残っています。保管場所は {work} です。", flush=True)


def verify(directory, root=None):
    data = check_archive(directory)
    with isolated_cluster(root) as (work, env):
        run(QUERY, dict(env, PGUSER="verify_admin"), b"""
          create role anon;
          create role authenticated;
          create role service_role bypassrls;
          create role postgres nologin;
          create role supabase_admin nologin;
          create role verify_owner login;
          grant postgres, supabase_admin to verify_owner;
          grant create on database postgres to verify_owner;
          create schema extensions;
          create extension "uuid-ossp" with schema extensions;
          create extension pgcrypto with schema extensions;
          grant usage on schema extensions to public;
          alter schema public owner to verify_owner;
        """)
        # Preserve the empty cluster's built-in public schema and its default
        # USAGE. Keep the archive's ACL entries. Only numeric IDs go to disk.
        with zipfile.ZipFile(data) as package:
            require(sorted(package.namelist()) == ["database.dump", "verification.json"])
            require(package.getinfo("verification.json").file_size <= 1048576)
            expected = json.loads(package.read("verification.json"))
            # pg_restore --list stops reading as soon as it has the table of contents.
            # A private, short-lived file allows random access without buffering the database.
            with tempfile.TemporaryFile(dir=work) as dump:
                with package.open("database.dump") as stream:
                    shutil.copyfileobj(stream, dump)
                dump.seek(0)
                listing = subprocess.run(["pg_restore", "--list"], stdin=dump, env=env,
                                         stdout=subprocess.PIPE, stderr=QUIET, check=True).stdout
                toc = work / "objects.list"
                toc.write_bytes(b"".join(row.split(b";", 1)[0] + b";\n" for row in listing.splitlines()
                                         if re.match(rb"^[0-9]+;", row) and b" SCHEMA - public " not in row))
                dump.seek(0)
                subprocess.run(["pg_restore", "--no-owner", "--exit-on-error", "--single-transaction",
                                "-L", str(toc), "-w", "-d", "postgres"], env=env, stdin=dump,
                               stdout=QUIET, stderr=QUIET, check=True)
        with snapshot(env) as token:
            actual = audit(env, token)
        require(actual == expected)
        print("復元後の件数、内容、制約、権限、ビュー、関数、索引、トリガーが一致しました。")


def hidden(prompt):
    require(sys.stdin.isatty() and sys.stderr.isatty())
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        return getpass(prompt + "（入力は表示されません） ")


@contextmanager
def clear_after_input():
    # Restore the caller's handlers even if the terminal closes during a prompt.
    handlers = {s: signal.signal(s, interrupt) for s in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)}
    try:
        yield
    finally:
        for sig in handlers:
            signal.signal(sig, signal.SIG_IGN)
        try:
            run(["/usr/bin/pbcopy"], clean_env(), b"")
        finally:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)


def paste_secret(prompt):
    with clear_after_input():
        return hidden(prompt)


def choose(kind, prompt):
    require(kind in ("file", "folder"))
    value = run(["/usr/bin/osascript", "-e", f'POSIX path of (choose {kind} with prompt "{prompt}")'],
                clean_env())
    return Path(value.decode().strip()).resolve(strict=True)


def tools_ready():
    env = clean_env()
    require(sys.version_info >= (3, 11))
    for tool in ("pg_dump", "pg_restore", "psql", "initdb", "pg_ctl"):
        require(b" 17." in run([tool, "--version"], env))


def download_for(local):
    print("ドライブの同期完了を確認し、ブラウザから今回のフォルダをダウンロードして展開してください。")
    print("対象の世代", local.name)
    input("準備ができたらEnter。次の画面で展開後のフォルダを選びます。")
    download = choose("folder", "ダウンロードして展開した世代を選択")
    compare(local, download)
    print("Macの控えとダウンロードした控えが一致しました。")
    return download


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", nargs="?", default="guide", choices=["guide", "create", "verify", "compare"])
    parser.add_argument("--tier", choices=["weekly", "monthly", "before-change"], default="before-change")
    args = parser.parse_args()
    os.umask(0o077)
    stage = "準備"
    advice = "Python 3.11以上、PostgreSQL 17 が使えるか確認してください。"
    try:
        tools_ready()
        require(sys.stdin.isatty() and sys.stderr.isatty())
        require(LOCAL.resolve() == LOCAL and not LOCAL.is_relative_to(ROOT))
        action = args.action
        if action == "guide":
            stage, advice = "操作選択", "1 または 2 を選んでください。"
            choice = input("1 新しい控えを取得して復元確認まで進む　2 取得済みの控えを照合・復元する　")
            require(choice in ("1", "2"))
            action = "create" if choice == "1" else "verify"
        if action == "create":
            stage, advice = "保存先の確認", "Google ドライブで1アカウントのマイドライブを開いてください。"
            drive = drive_folder()
            input("マイドライブの「Ushigaa Backups」が本人専用であることを確認してEnter。")
            stage, advice = "接続の準備", "証明書と入力内容を確認してください。パスワード不明時は再設定せず相談してください。"
            cert = choose("file", "Supabaseの管理画面から取得した証明書を選択")
            print("パスワードが不明なら再設定せず、Ctrl+Cで中止して相談してください。")
            uri = paste_secret("接続文字列を貼り付けてください。パスワードは仮の文字のままです。").strip()
            password = paste_secret("データベースのパスワードを入力してください。")
            env = connection(uri, password, cert)
            stage, advice = "取得と圧縮", "証明書、接続、件数、移行状況、Macの空き容量を確認してください。"
            directory = backup(env, LOCAL, args.tier)
            del env, password, uri
            stage, advice = "同期先への複製", "Macの控えを保持し、同期先の容量と権限を確認して操作1からもう一度取得してください。"
            publish(directory, drive)
            print("同期フォルダへの複製が済みました。まだ完了していません。ダウンロード照合と復元確認が必要です。")
        else:
            stage, advice = "保存済みの控えの選択", "MacのBackups直下の世代フォルダを選んでください。"
            directory = choose("folder", "Macに保存した世代フォルダを選択")
            require(directory.parent == LOCAL.resolve())
        stage, advice = "ダウンロード照合", "同期完了後、同じ世代を同期対象外に再取得し、操作2で再開してください。"
        downloaded = download_for(directory)
        if action != "compare":
            stage, advice = "復元確認", "空き容量、権限を確認し、操作2で再試行してください。本番変更は中止してください。"
            verify(downloaded)
            print("バックアップの照合と復元確認が完了しました。")
    except (Exception, KeyboardInterrupt):
        sys.exit(f"「{stage}」で停止しました。{advice}")


if __name__ == "__main__":
    main()
