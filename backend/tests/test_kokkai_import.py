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
    speech = dict(speaker="鬼木誠", speakerPosition=None, speechID=issue+"1", speech="質問", speechOrder=1)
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


def test_no_success_marker_if_save_fails(monkeypatch):
    monkeypatch.setattr(batch, "fetch_json", lambda url: dict(numberOfRecords=1, meetingRecord=[meeting()]))
    client = Mock()
    client.get.return_value = [{"id": "meeting", "source_issue_id": "a"}]
    client.post.side_effect = [[], [], RuntimeError("failed")]
    with pytest.raises(RuntimeError):
        batch.import_delta(client, MEMBERS, DAY, DAY, 5, False)
    assert [call.args[0] for call in client.post.call_args_list] == [
        "kokkai_meetings", "kokkai_speeches", "kokkai_question_groups"]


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
    assert [call.args[0] for call in client.post.call_args_list] == [
        "kokkai_meetings", "kokkai_speeches", "kokkai_question_groups", "kokkai_legislator_import_status"]
    assert [row["speech_count"] for row in client.post.call_args.args[1]] == [0, 1]


def test_unexpected_empty_range_fails(monkeypatch):
    client = Mock()
    client.get.return_value = [{"id": "existing"}]
    monkeypatch.setattr(batch, "fetch_json", lambda url: dict(numberOfRecords=0))
    with pytest.raises(batch.InvalidImport, match="populated range"):
        batch.import_delta(client, MEMBERS, DAY, DAY, 5, False)
    client.post.assert_not_called()


def make_client(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.invalid")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_fake")
    return batch.SupabaseRest()


@pytest.mark.parametrize("method", ["get", "post"])
def test_connection_and_server_errors_are_retried(monkeypatch, method, capsys):
    client = make_client(monkeypatch)
    response = MagicMock()
    response.__enter__.return_value.read.return_value = b'[{"ok": true}]'
    errors = [URLError(ConnectionResetError("private")), HTTPError("private", 503, "private", {}, None)]
    request = Mock(side_effect=[*errors, response])
    monkeypatch.setattr(batch, "urlopen", request)
    sleep = Mock()
    monkeypatch.setattr(batch.time, "sleep", sleep)
    rows = client.get("table", {}) if method == "get" else client.post("table", [{"id": 1}], "id")
    assert rows == [{"ok": True}]
    assert [call.args[0] for call in sleep.call_args_list] == [5, 10]
    assert "private" not in capsys.readouterr().out


def test_errors_are_bounded_and_redacted(monkeypatch):
    client = make_client(monkeypatch)
    error = HTTPError("private", 403, "private", {}, BytesIO(b'{"code":"42501","message":"private"}'))
    request = Mock(side_effect=error)
    monkeypatch.setattr(batch, "urlopen", request)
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


@pytest.mark.parametrize("args", [["--limit", "2"], ["--lookback-days", "14"], ["--limit", "-1"]])
def test_cli_rejects_unsafe_scope(monkeypatch, args):
    monkeypatch.setattr("sys.argv", ["import", *args])
    with pytest.raises(batch.InvalidImport):
        batch.main()
