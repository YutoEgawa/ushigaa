from datetime import date, timedelta
from io import BytesIO
from unittest.mock import MagicMock, Mock
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from urllib.error import HTTPError

import pytest

from scripts import import_kokkai_batch as batch


MEMBERS = [
    {"id": "s", "name_kanji": "鬼木 誠", "house": "sangiin"},
    {"id": "h", "name_kanji": "鬼木 誠", "house": "shugiin"},
]
DAY = "2026-07-02"


def meeting(issue="a"):
    speech = dict(speaker="鬼木誠", speakerPosition=None, speechID=issue+"1",
                  speakerGroup="自由民主党・無所属の会", speech="○鬼木委員 自由民主党の鬼木誠です。質問", speechOrder=1)
    return dict(issueID=issue, date=DAY, nameOfHouse="衆議院", nameOfMeeting="本会議",
                speechRecord=[speech, dict(speech, speakerPosition="大臣"), dict(speech, speaker="別人")])


def test_meetings_throttle_and_read_only(monkeypatch):
    fetch = Mock(side_effect=[
        dict(numberOfRecords=2, meetingRecord=[meeting()], nextRecordPosition=2),
        dict(numberOfRecords=2, meetingRecord=[meeting("b")]),
    ])
    sleep = Mock()
    monkeypatch.setattr(batch, "fetch_json", fetch)
    monkeypatch.setattr(batch.time, "sleep", sleep)
    client = Mock()
    report = batch.import_delta(client, MEMBERS, DAY, DAY, 0, True)
    assert report["speeches_prepared"] == report["groups_prepared"] == 2
    assert [m["speech_count"] for m in report["members"]] == [0, 2]
    for call, start in zip(fetch.call_args_list, ("1", "2"), strict=True):
        parsed = urlsplit(call.args[0])
        assert parsed.path == "/api/meeting"
        assert parse_qs(parsed.query) == {
            "from": [DAY], "until": [DAY], "maximumRecords": ["10"],
            "startRecord": [start], "recordPacking": ["json"],
        }
    sleep.assert_called_once_with(5)
    client.post.assert_not_called()
    client.save_changed.assert_not_called()


@pytest.mark.parametrize("page", [
    {}, {"numberOfRecords": 2, "meetingRecord": [meeting()]},
    {"numberOfRecords": 2, "meetingRecord": [meeting(), meeting()]},
])
def test_incomplete_response_never_writes(monkeypatch, page):
    monkeypatch.setattr(batch, "fetch_json", lambda url: page)
    client = Mock()
    with pytest.raises((KeyError, ValueError)):
        batch.import_delta(client, MEMBERS, DAY, DAY, 5, False)
    client.post.assert_not_called()
    client.save_changed.assert_not_called()


def test_no_success_marker_if_save_fails(monkeypatch):
    monkeypatch.setattr(batch, "fetch_json", lambda url: dict(numberOfRecords=1, meetingRecord=[meeting()]))
    client = Mock()
    client.get.return_value = [{"id": "meeting", "source_issue_id": "a"}]
    client.save_changed.side_effect = RuntimeError("failed")
    with pytest.raises(RuntimeError):
        batch.import_delta(client, MEMBERS, DAY, DAY, 5, False)
    client.save_changed.assert_called_once()
    assert client.save_changed.call_args.args[0] == "meeting_bundle"
    client.post.assert_not_called()


def test_zero_meetings_is_valid(monkeypatch):
    monkeypatch.setattr(batch, "fetch_json", lambda url: dict(numberOfRecords=0))
    client = Mock()
    client.get.return_value = []
    batch.import_delta(client, MEMBERS, DAY, DAY, 5, False)
    assert client.post.call_count == 1
    table, rows, _ = client.post.call_args.args
    assert table == "kokkai_legislator_import_status"
    assert len(rows) == 2 and all(row["speech_count"] == 0 for row in rows)


def test_rate_limit_stops_fetch(monkeypatch):
    request = Mock(side_effect=HTTPError("https://example.org", 429, "limit", {}, None))
    monkeypatch.setattr(batch, "urlopen", request)
    with pytest.raises(HTTPError):
        batch.fetch_json("https://example.org")
    request.assert_called_once()


def test_prior_success_not_latest_meeting_controls_retry():
    client = Mock()
    client.get.return_value = [{"checked_at": "2026-12-28T03:00:00+09:00", "from_date": "2026-11-27"}]
    # A failed attempt inserted the Dec 25 meeting but no speeches.
    start = batch.latest_import_from_date(client, 180, date(2027, 1, 11))
    assert start == (date(2026, 12, 28) - timedelta(days=180)).isoformat()
    assert start <= "2026-11-27"
    assert client.get.call_args.args[0] == "kokkai_legislator_import_status"


def test_long_outage_keeps_prior_range_without_pinning_future_runs():
    client = Mock()
    marker = {"checked_at": "2026-07-26T18:00:00Z", "from_date": "2026-01-01"}
    client.get.return_value = [marker]
    assert batch.latest_import_from_date(client, 180, date(2026, 12, 30)) == "2026-01-01"
    marker["checked_at"] = "2026-12-29T18:00:00Z"
    start = batch.latest_import_from_date(client, 180, date(2027, 1, 4))
    assert start == "2026-07-03"
    client.get.return_value = []
    assert batch.latest_import_from_date(client, 180, date(2026, 12, 30)) == batch.FROM_DATE


def test_late_publication_included(monkeypatch):
    client = Mock()
    client.get.return_value = [{"checked_at": "2026-12-21T03:00:00+09:00", "from_date": DAY}]
    start = batch.latest_import_from_date(client, 180, date(2026, 12, 28))
    delayed = dict(meeting(), date="2026-08-13")
    fetch = Mock(return_value=dict(numberOfRecords=1, meetingRecord=[delayed]))
    monkeypatch.setattr(batch, "fetch_json", fetch)
    report = batch.import_delta(client, MEMBERS, start, "2026-12-28", 5, True)
    assert report["speeches_prepared"] == 1
    assert start <= delayed["date"]


def test_new_api_key_is_not_sent_as_bearer(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.invalid")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_test")
    assert "Authorization" not in batch.SupabaseRest().read_headers


def test_same_name_in_same_house_aborts():
    with pytest.raises(ValueError, match="ambiguous"):
        batch.fetch_meeting_records([MEMBERS[0], MEMBERS[0]], DAY, DAY)


def test_saved_counts_only_after_all_writes(monkeypatch):
    monkeypatch.setattr(batch, "fetch_json", lambda url: dict(numberOfRecords=1, meetingRecord=[meeting()]))
    client = Mock()
    client.get.return_value = [{"id": "meeting", "source_issue_id": "a"}]
    batch.import_delta(client, MEMBERS, DAY, DAY, 5, False)
    client.save_changed.assert_called_once()
    assert client.save_changed.call_args.args[0] == "meeting_bundle"
    assert client.post.call_args.args[0] == "kokkai_legislator_import_status"
    assert [row["speech_count"] for row in client.post.call_args.args[1]] == [0, 1]


def test_unexpected_empty_range_fails(monkeypatch):
    client = Mock()
    client.get.return_value = [{"id": "existing"}]
    monkeypatch.setattr(batch, "fetch_json", lambda url: dict(numberOfRecords=0))
    with pytest.raises(batch.InvalidImport, match="populated range"):
        batch.import_delta(client, MEMBERS, DAY, DAY, 5, False)
    client.post.assert_not_called()
    client.save_changed.assert_not_called()


def make_client(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.invalid")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_fake")
    return batch.SupabaseRest()


def test_read_connection_and_server_errors_are_retried(monkeypatch, capsys):
    client = make_client(monkeypatch)
    response = MagicMock()
    response.__enter__.return_value.read.return_value = b'[{"ok": true}]'
    errors = [URLError(ConnectionResetError("private")), HTTPError("private", 503, "private", {}, None)]
    request = Mock(side_effect=[*errors, response])
    monkeypatch.setattr(batch, "database_open", request)
    sleep = Mock()
    monkeypatch.setattr(batch.time, "sleep", sleep)
    rows = client.get("table", {})
    assert rows == [{"ok": True}]
    assert [call.args[0] for call in sleep.call_args_list] == [5, 10]
    assert "private" not in capsys.readouterr().out


def test_errors_are_bounded_and_redacted(monkeypatch):
    client = make_client(monkeypatch)
    error = HTTPError("private", 403, "private", {}, BytesIO(b'{"code":"42501","message":"private"}'))
    request = Mock(side_effect=error)
    monkeypatch.setattr(batch, "database_open", request)
    with pytest.raises(HTTPError) as exc:
        client.get("table", {})
    assert batch.failure_kind(exc.value) == "HTTP 403 code=42501"
    request.assert_called_once()
    request.reset_mock()
    request.side_effect = URLError(TimeoutError("private"))
    monkeypatch.setattr(batch.time, "sleep", Mock())
    with pytest.raises(URLError) as exc:
        client.get("table", {})
    assert batch.failure_kind(exc.value) == "URLError TimeoutError"
    assert request.call_count == 4
    assert batch.failure_kind(ValueError("private")) == "ValueError"


@pytest.mark.parametrize("suffix", ["", " private"])
def test_reassignment_logs_only_public_id(suffix):
    import json

    message = "Review speech reassignment: 121114319X00320230309_005"
    body = json.dumps({"code": "P0001", "message": message + suffix, "details": "private"})
    error = HTTPError("private", 400, "private", {}, BytesIO(body.encode()))
    assert batch.failure_kind(error) == ("HTTP 400 code=P0001" if suffix else message)


def test_cli_dry_run_is_read_only(monkeypatch):
    client = Mock()
    client.get.side_effect = [[], MEMBERS]
    monkeypatch.setattr(batch, "load_dotenv", Mock())
    monkeypatch.setattr(batch, "SupabaseRest", lambda: client)
    monkeypatch.setattr(batch, "fetch_json", lambda url: dict(numberOfRecords=1, meetingRecord=[meeting()]))
    monkeypatch.setattr("sys.argv", ["import", "--dry-run", "--limit", "2"])
    monkeypatch.setattr(batch.Path, "mkdir", Mock())
    output = Mock()
    monkeypatch.setattr(batch.Path, "write_text", output)
    assert batch.main() == 0
    report = batch.json.loads(output.call_args.args[0])
    assert report["dry_run"] and report["mode"] == "delta"
    client.post.assert_not_called()
    client.save_changed.assert_not_called()


@pytest.mark.parametrize("args", [["--limit", "2"], ["--lookback-days", "14"], ["--limit", "-1"]])
def test_cli_rejects_unsafe_scope(monkeypatch, args):
    monkeypatch.setattr("sys.argv", ["import", *args])
    with pytest.raises(batch.InvalidImport):
        batch.main()


def test_monthly_watermark_advances_across_year_and_late_run():
    client = Mock()
    last = date(2026, 12, 2)
    start = date(2026, 1, 1)
    for today in (date(2027, 1, 4), date(2027, 2, 2), date(2027, 3, 2), date(2027, 4, 2)):
        client.get.return_value = [{"checked_at": f"{last}T03:00:00+09:00", "from_date": str(start)}]
        next_start = date.fromisoformat(batch.latest_import_from_date(client, 180, today))
        assert next_start == last - timedelta(days=180)
        assert start < next_start <= last
        last, start = today, next_start


def test_missed_february_replays_january_and_advances_again():
    client = Mock()
    marker = {"checked_at": "2027-01-01T18:00:00Z", "from_date": "2026-06-05"}
    client.get.return_value = [marker]
    assert batch.latest_import_from_date(client, 180, date(2027, 3, 2)) == "2026-06-05"
    marker["checked_at"] = "2027-03-02T03:00:00+09:00"
    assert batch.latest_import_from_date(client, 180, date(2027, 4, 2)) == str(date(2027, 3, 2) - timedelta(days=180))


def test_monthly_late_publication_boundary():
    client = Mock()
    client.get.return_value = [{"checked_at": "2027-01-01T18:00:00Z", "from_date": "2026-06-05"}]
    start = batch.latest_import_from_date(client, 180, date(2027, 2, 2))
    assert date.fromisoformat(start) == date(2027, 2, 2) - timedelta(days=211)


def test_monthly_monitor_delays_and_missed_run():
    from scripts.check_kokkai_schedule import JST, check
    from datetime import datetime

    run = dict(event="schedule", head_branch="main", created_at="2026-12-01T18:04:00Z",
               status="completed", conclusion="success")
    assert check("active", [run], datetime(2027, 1, 1, 12, tzinfo=JST)) == "ok"
    assert check("active", [run], datetime(2027, 1, 2, 9, tzinfo=JST)) == "waiting"
    now = datetime(2027, 1, 2, 10, tzinfo=JST)
    new = dict(run, created_at="2027-01-01T18:01:00Z")
    assert check("active", [run, dict(new, event="workflow_dispatch")], now) == "missing"
    assert check("active", [run, new], now) == "ok"
    assert check("active", [dict(new, conclusion="failure")], now) == "failed"
    assert check("active", [dict(new, status="in_progress")], now) == "overdue"
    assert check("disabled_inactivity", [new], now) == "disabled_inactivity"
    assert check("disabled_manually", [], now) == "disabled_manually"


def test_disabled_monitor_never_requests_runs(monkeypatch):
    from scripts import check_kokkai_schedule as monitor

    api = Mock(return_value={"state": "disabled_inactivity"})
    monkeypatch.setattr(monitor, "read_api", api)
    assert monitor.main() == 1
    api.assert_called_once_with(monitor.WORKFLOW)


def test_schedule_matches_second_day_jst():
    from pathlib import Path
    from datetime import datetime, timezone

    workflow = Path(".github/workflows/kokkai-weekly-import.yml").read_text()
    assert 'cron: "0 18 1 * *"' in workflow
    assert datetime(2027, 1, 1, 18, tzinfo=timezone.utc).astimezone(batch.JST) == datetime(2027, 1, 2, 3, tzinfo=batch.JST)


def test_github_utc_time_works_with_legacy_parser(monkeypatch):
    from datetime import datetime, timezone
    from scripts import check_kokkai_schedule as monitor

    class LegacyDatetime(datetime):
        @classmethod
        def fromisoformat(cls, value):
            if value.endswith("Z"):
                raise ValueError("unsupported by Python 3.9")
            return super().fromisoformat(value)

    monkeypatch.setattr(monitor, "datetime", LegacyDatetime)
    assert monitor.run_time("2026-12-01T18:03:00Z") == datetime(2026, 12, 1, 18, 3, tzinfo=timezone.utc)
    assert monitor.run_time("2026-12-02T03:03:00+09:00") == monitor.run_time("2026-12-01T18:03:00Z")
    run = dict(event="schedule", head_branch="main", created_at="2026-12-01T18:03:00Z",
               status="completed", conclusion="success")
    assert monitor.check("active", [run], datetime(2026, 12, 2, 10, tzinfo=monitor.JST)) == "ok"


def test_monitor_github_unavailable(monkeypatch, capsys):
    from scripts import check_kokkai_schedule as monitor

    for responses in ([OSError("private")], [{"state": "active"}, monitor.subprocess.TimeoutExpired("private", 30)]):
        monkeypatch.setattr(monitor, "read_api", Mock(side_effect=responses))
        assert monitor.main() == 1
        assert capsys.readouterr().out.strip() == "Kokkai monthly import: unavailable"


@pytest.mark.parametrize("has_marker", [True, False])
@pytest.mark.parametrize("days_late,dry_run", [(0, False), (1, False), (1, True), (0, True)])
def test_start_date_write_guard(monkeypatch, capsys, has_marker, days_late, dry_run):
    from datetime import datetime

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 30, 12, tzinfo=tz)

    monkeypatch.setattr(batch, "datetime", FixedDatetime)
    client = Mock()
    marker = {"checked_at": "2026-07-27T04:02:45+09:00", "from_date": "2026-06-18"}
    client.get.return_value = [marker] if has_marker else []
    allowed = date(2026, 1, 28) if has_marker else date(2023, 1, 1)
    requested = str(allowed + timedelta(days=days_late))
    monkeypatch.setattr("sys.argv", ["import", "--from-date", requested] + (["--dry-run", "--lookback-days", "14"] if dry_run else []))
    monkeypatch.setattr(batch, "load_dotenv", Mock())
    monkeypatch.setattr(batch, "SupabaseRest", lambda: client)
    monkeypatch.setattr(batch, "active_legislators", Mock(return_value=MEMBERS))
    importer = Mock(return_value={})
    monkeypatch.setattr(batch, "import_delta", importer)
    monkeypatch.setattr(batch.Path, "mkdir", Mock())
    monkeypatch.setattr(batch.Path, "write_text", Mock())
    if days_late and not dry_run:
        with pytest.raises(batch.InvalidImport, match="cannot skip unprocessed dates"):
            batch.main()
        importer.assert_not_called()
    else:
        assert batch.main() == 0
        assert importer.call_args.args[2] == requested
        assert importer.call_args.args[-1] is dry_run
        output = capsys.readouterr().out
        assert ("::warning::" in output) == bool(days_late)
        if days_late:
            assert str(allowed) in output
    client.post.assert_not_called()
    client.save_changed.assert_not_called()


def test_only_ids_in_group_and_stable_order():
    common = dict(issueID="a", speaker="A", _legislator_id="l", speech="本文")
    records = [dict(common, speechOrder=n, speechID=k) for n, k in
               [(None, "d"), (2, "c"), (1, "a"), (2, "b")]]
    group, = batch.build_question_groups(records, {"a": "m"})
    assert "speech" not in group
    assert group["source_speech_ids"] == ["a", "b", "c", "d"]
    assert group["speech_count"] == 4


@pytest.mark.parametrize("changed", [0, 1, 2, None, True, []])
def test_delta_rpc(monkeypatch, changed):
    import json

    client = object.__new__(batch.SupabaseRest)
    client.url, client.key = "https://example.invalid", "test"
    request = Mock(return_value=changed)
    monkeypatch.setattr(batch, "request_json", request)
    rows = [{"source_issue_id": "a"}]
    if type(changed) is int and changed in (0, 1):
        client.save_changed("kokkai_meetings", rows)
    else:
        with pytest.raises(batch.InvalidImport):
            client.save_changed("kokkai_meetings", rows)
    sent = request.call_args.args[0]
    assert sent.full_url.endswith("/rpc/save_kokkai_delta")
    assert json.loads(sent.data) == {"target": "kokkai_meetings", "batch": rows}


def test_sql_generator_scopes_group_changes():
    from scripts.build_kokkai_speech_import_sql import build_sql

    item = meeting()
    sql = build_sql([{**item, **item["speechRecord"][0], "_legislator_id": "l"}], from_date=DAY)
    assert "insert into public.kokkai_question_group_meta" in sql
    assert "string_agg" not in sql
    assert sql.count("is distinct from") == 3
    assert "as a(member, issue, speaker)" in sql
    assert sql.strip().endswith("commit;")
    check_sql_delimiters(sql)


def check_sql_delimiters(sql):
    import re

    assert not re.search(r"(?<!\$)\$(?!\$)", sql)
    assert sql.count("$$") >= 2 and sql.count("$$") % 2 == 0


@pytest.mark.parametrize("name", [
    "prepare_kokkai_groups", "verify_kokkai_groups", "switch_kokkai_groups",
    "cancel_kokkai_groups", "revert_kokkai_groups", "finalize_kokkai_groups",
])
def test_kokkai_sql_delimiters(name):
    from pathlib import Path

    sql = (Path(__file__).resolve().parents[2] / "data" / f"{name}.sql").read_text()
    if "$" in sql or name.startswith(("prepare_", "finalize_")):
        check_sql_delimiters(sql)
    assert "set local statement_timeout" in sql and "set local lock_timeout = '2s'" in sql
    assert sql.rstrip().endswith("commit;")
    if name.startswith(("cancel_", "revert_", "switch_", "finalize_")):
        assert "full join" not in sql.lower()
    if name.startswith("finalize_"):
        assert sql.count("'not-approved'") == 1
        assert "check_stage(true,true)" in sql


def test_all_buckets_once():
    from scripts.rehearse_kokkai import bucket_sql

    for i in range(0, 256, 4):
        assert f"verify_range({i},4)" in bucket_sql(i, 4)
    assert "verify_range(255,1)" in bucket_sql(255, 1)
    for pair in [(-1, 1), (0, 0), (0, 5), (254, 3), (256, 1)]:
        with pytest.raises(ValueError):
            bucket_sql(*pair)


def test_rehearsal_detects_body_and_order_changes(monkeypatch):
    import json
    from scripts import rehearse_kokkai as rehearsal

    row = dict(id="a", legislator_id="l", date=DAY, name_of_meeting="本会議",
               speaker="A", speech_count=2, source_speech_ids=["1", "2"],
               source_issue_ids=["a"], speech="本文一\\n\\n本文二")
    monkeypatch.setattr(rehearsal, "execute", lambda query, **kw:
                        b"" if query == rehearsal.RANK else json.dumps(row).encode())
    baseline = rehearsal.snapshot()
    row["source_speech_ids"].reverse()
    assert rehearsal.snapshot()[1] != baseline[1]
    row["source_speech_ids"].reverse()
    row["speech"] += "追加"
    assert rehearsal.snapshot()[1] != baseline[1]


def test_one_transaction_per_meeting(monkeypatch):
    page = dict(numberOfRecords=2, meetingRecord=[meeting(), meeting("b")])
    monkeypatch.setattr(batch, "fetch_json", lambda url: page)
    client = Mock()
    client.save_changed.side_effect = [None, RuntimeError("second meeting failed")]
    with pytest.raises(RuntimeError):
        batch.import_delta(client, MEMBERS, DAY, DAY, 5, False)
    client.post.assert_not_called()
    for issue, call in zip(("a", "b"), client.save_changed.call_args_list, strict=True):
        target, (bundle,) = call.args
        assert target == "meeting_bundle"
        assert bundle["meeting"]["source_issue_id"] == issue
        speech, = bundle["speeches"]
        group, = bundle["groups"]
        assert speech["source_issue_id"] == issue
        assert group["source_speech_ids"] == [speech["source_speech_id"]]
        assert "meeting_id" not in speech and "meeting_id" not in group
        assert "speech" not in group


@pytest.mark.parametrize("stage", ["meeting", "status"])
@pytest.mark.parametrize("failure", ["503", "timeout", "incomplete", "empty"])
def test_uncertain_write_stops_once(monkeypatch, capsys, stage, failure):
    client = make_client(monkeypatch)
    monkeypatch.setattr(batch, "fetch_json", lambda url: dict(
        numberOfRecords=3, meetingRecord=[meeting(i) for i in ("a", "b", "c")]))
    ok = MagicMock()
    ok.__enter__.return_value.read.return_value = b"1"
    broken = MagicMock()
    broken.__enter__.return_value.read.side_effect = batch.http.client.IncompleteRead(b"private")
    empty = MagicMock()
    empty.__enter__.return_value.read.return_value = b""
    error = {"503": HTTPError("private", 503, "private", {}, None),
             "timeout": TimeoutError("private"), "incomplete": broken, "empty": empty}[failure]
    before = 1 if stage == "meeting" else 3
    send = Mock(side_effect=[ok] * before + [error])
    monkeypatch.setattr(batch, "database_open", send)
    sleep = Mock()
    monkeypatch.setattr(batch.time, "sleep", sleep)
    with pytest.raises((HTTPError, TimeoutError, batch.http.client.IncompleteRead, batch.InvalidImport)):
        batch.import_delta(client, MEMBERS, DAY, DAY, 5, False)
    assert send.call_count == before + 1
    sleep.assert_not_called()
    output = capsys.readouterr().out
    assert ("会議 b で停止" if stage == "meeting" else "更新記録で停止") in output
    assert "保存の成否は不明" in output and "private" not in output


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_database_redirect_never_reaches_destination(monkeypatch, code):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.command, self.path))
            if self.path == "/destination":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"1")
                return
            self.send_response(code)
            self.send_header("Location", "/destination")
            self.end_headers()

        do_POST = do_GET

        def log_message(self, *args):
            pass

    monkeypatch.setenv("no_proxy", "127.0.0.1")
    client = make_client(monkeypatch)
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        client.url = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            with pytest.raises(HTTPError) as write:
                client.save_changed("meeting_bundle", [{}])
            with pytest.raises(HTTPError) as read:
                client.get("table", {})
            assert write.value.code == read.value.code == code
            assert requests == [("POST", "/rest/v1/rpc/save_kokkai_delta"), ("GET", "/rest/v1/table?")]
        finally:
            server.shutdown()
            thread.join()


def test_meeting_id_flushed_before_send(monkeypatch):
    client = Mock()
    output = Mock()
    monkeypatch.setattr(batch, "print", output, raising=False)

    def interrupt(target, rows):
        output.assert_called_with("issue=a", flush=True)
        raise KeyboardInterrupt

    client.save_changed.side_effect = interrupt
    record = dict(meeting()["speechRecord"][0], issueID="a", _legislator_id="h")
    with pytest.raises(KeyboardInterrupt):
        batch.import_records(client, [record])
    client.save_changed.assert_called_once()
