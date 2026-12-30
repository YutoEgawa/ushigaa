from collections import Counter
from unittest.mock import Mock

import pytest

from scripts import build_kokkai_speech_import_sql as legacy
from scripts import import_kokkai_batch as batch
from scripts.kokkai_identity import HOUSES, reviewed


ROSTER = [{"id": key, "name_kanji": "鬼木 誠", "house": key} for key in HOUSES]


def appearance(sid, body, group):
    return dict(speechID=sid, speaker="鬼木誠", speech=body, speakerGroup=group, speakerPosition=None)


def collect(monkeypatch, meetings, roster=ROSTER):
    page = dict(numberOfRecords=len(meetings), meetingRecord=meetings)
    monkeypatch.setattr(batch, "fetch_json", lambda url: page)
    return batch.fetch_meeting_records(roster, "2023-01-01", "2026-12-30")


def meeting(issue, host, speeches):
    return dict(issueID=issue, nameOfHouse=host, date=issue[-8:-4]+"-"+issue[-4:-2]+"-"+issue[-2:],
                nameOfMeeting="委員会", speechRecord=speeches)


def test_reviewed_appearances(monkeypatch):
    issues = {}
    for sid, (host, group, _) in reviewed().items():
        issue = sid.split("_")[0]
        text = "○鬼木誠君 質問"
        if issue == "121914260X00420251202":
            text = "○衆議院議員（鬼木誠君） 説明"
        if sid == "121114319X00320230309_005":
            text = "○鬼木誠君 立憲民主・社民の鬼木誠でございます。"
        item = issues.setdefault(issue, meeting(issue, host, []))
        item["speechRecord"].append(appearance(sid, text, group))
    rows = collect(monkeypatch, list(issues.values()))
    assert len(rows) == 739
    assert rows == collect(monkeypatch, list(issues.values()))
    upper = [r for r in rows if r["nameOfHouse"] == "参議院"]
    assert Counter(r["_legislator_id"] for r in upper) == {"sangiin": 508, "shugiin": 3}
    groups = batch.build_question_groups(upper, {issue: issue for issue in issues})
    assert Counter(g["legislator_id"] for g in groups) == {"sangiin": 59, "shugiin": 1}
    assert all(r["_legislator_id"] == "shugiin" for r in rows if r["nameOfHouse"] == "衆議院")


def test_mixed_meeting(monkeypatch):
    speeches = [appearance("new1", "○衆議院議員（鬼木誠君） 説明", "自由民主党・無所属の会"),
                appearance("new2", "○鬼木誠君 立憲民主・無所属の鬼木誠です。", "立憲民主・無所属")]
    rows = collect(monkeypatch, [meeting("20261201", "参議院", speeches)])
    groups = batch.build_question_groups(rows, {"20261201": "m"})
    assert {g["legislator_id"]: g["source_speech_ids"] for g in groups} == {
        "shugiin": ["new1"], "sangiin": ["new2"]}


@pytest.mark.parametrize("name,body,group", [
    ("鬼木誠", "○鬼木誠君 質問", "自由民主党・無所属の会"),
    ("鬼木誠", "○衆議院議員（鬼木誠君）", "立憲民主・無所属"),
    ("鬼木誠", "○鬼木誠君 立憲民主・社民の鬼木誠です", "自由民主党・無所属の会"),
    ("同名太郎", "○同名太郎君 質問", None),
])
def test_unresolved_members_held_others_saved(monkeypatch, capsys, name, body, group):
    speech = dict(appearance("new1", body, group), speaker=name)
    roster = [dict(m, name_kanji=name) for m in ROSTER]
    item = meeting("20261201", "参議院", [speech])
    roster.append(dict(id="other", name_kanji="別人", house="sangiin"))
    item["speechRecord"].append(dict(speech, speaker="別人", speechID="other", speech="質問"))
    monkeypatch.setattr(batch, "fetch_json", lambda url: dict(numberOfRecords=1, meetingRecord=[item]))
    client = Mock()
    client.get.return_value = [{"source_issue_id": "20261201", "id": "m"}]
    report = batch.import_delta(client, roster, "2026-01-01", "2026-12-30", 5, False)
    assert report["review_speech_ids"] == ["new1"]
    assert report["speeches_prepared"] == 1
    status = client.post.call_args.args[1]
    assert [row["status"] for row in status] == ["error", "error", "success"]
    assert "new1" in status[0]["error_message"]
    assert "speechID=new1" in capsys.readouterr().out


@pytest.mark.parametrize("active,expected", [(True, "2026-01-01"), (False, "2026-07-01")])
def test_pending_uses_original_range_only_for_active_members(active, expected):
    from datetime import date

    client = Mock()
    markers = [
        dict(status="success", checked_at="2026-12-28T04:00:00+09:00", from_date="2026-05-01"),
        dict(status="error", legislator_id="held", checked_at="2026-12-28T04:00:00+09:00", from_date="2026-01-01"),
        dict(status="error", legislator_id="former", checked_at="2026-12-28T04:00:00+09:00", from_date="2023-01-01"),
    ]
    client.get.side_effect = [markers, [{"id": "held"}] if active else [{"id": "other"}]]
    assert batch.latest_import_from_date(client, 180, date(2027, 1, 2)) == expected
    assert client.get.call_args.args[0] == "legislators"
    assert client.get.call_args.args[1]["status"] == "eq.active"


def test_main_reports_pending_after_saving_report(monkeypatch, capsys):
    import json

    client = Mock()
    client.get.side_effect = [[], ROSTER]
    item = meeting("20261201", "参議院", [appearance("check1", "質問", None)])
    monkeypatch.setattr(batch, "fetch_json", lambda url: dict(numberOfRecords=1, meetingRecord=[item]))
    monkeypatch.setattr(batch, "load_dotenv", Mock())
    monkeypatch.setattr(batch, "SupabaseRest", lambda: client)
    monkeypatch.setattr("sys.argv", ["import"])
    monkeypatch.setattr(batch.Path, "mkdir", Mock())
    output = Mock()
    monkeypatch.setattr(batch.Path, "write_text", output)
    assert batch.main() == 2
    assert json.loads(output.call_args.args[0])["review_speech_ids"] == ["check1"]
    assert all(r["status"] == "error" for r in client.post.call_args.args[1])
    assert "確認待ち" in capsys.readouterr().out


def test_official_2026_followup_and_visiting_member(monkeypatch):
    # Public record IDs and abbreviated speaker labels, checked 2026-12-30.
    followup = "122214601X00420261112"
    visit = "122114183X00820260722"
    rows = collect(monkeypatch, [
        meeting(followup, "参議院", [
            appearance(followup+"_005", "○鬼木誠君 立憲民主・無所属の鬼木誠でございます。", "立憲民主・無所属"),
            appearance(followup+"_007", "○鬼木誠君 今警察と消防を例に", "立憲民主・無所属"),
        ]),
        meeting(visit, "参議院", [
            appearance(visit+"_033", "○衆議院議員（鬼木誠君） 御指摘の国民投票", "自由民主党・無所属の会")
        ]),
    ])
    assert [r["_legislator_id"] for r in rows] == ["sangiin", "sangiin", "shugiin"]


def test_other_visitors_and_joint_meetings_unchanged(monkeypatch):
    roster = [dict(ROSTER[0], name_kanji="別人")]
    speech = dict(appearance("x", "○衆議院議員（別人君）", None), speaker="別人")
    for host in ("両院", "参議院"):
        assert collect(monkeypatch, [meeting("20261201", host, [speech])], roster) == []


def test_previous_chamber_is_not_reassigned_by_name(monkeypatch):
    speech = dict(appearance("prev", "質問", None), speaker="移籍太郎")
    roster = [dict(ROSTER[0], name_kanji="移籍 太郎")]
    assert collect(monkeypatch, [meeting("20230101", "参議院", [speech])], roster) == []


def test_legacy_builder_uses_speaker_not_host(monkeypatch):
    speech = dict(appearance("new1", "○衆議院議員（鬼木誠君） 説明", "自由民主党・無所属の会"),
                  issueID="20261201", nameOfHouse="参議院")
    monkeypatch.setattr(legacy, "fetch_kokkai_page", lambda *args: {"speechRecord": [speech]})
    for member in ROSTER:
        rows = legacy.fetch_question_records(legacy.Legislator(**member, name_kana=""), from_date="2026-01-01",
                                             page_size=1, max_pages=1, sleep_seconds=5, namesakes={"鬼木誠"})
        assert len(rows) == int(member["house"] == "shugiin")


def test_repair_and_rollback_match_reviewed_ids():
    from pathlib import Path
    import re

    data = Path(__file__).resolve().parents[2] / "data"
    fix = (data / "fix_kokkai_oniki.sql").read_text()
    undo = (data / "rollback_kokkai_oniki.sql").read_text()
    assert undo == fix.replace("undo constant boolean := false", "undo constant boolean := true")
    assert "REVERSE_FLAG" not in fix
    assert fix.count("$$") == 2
    parsed = {}
    for issue, house, suffixes in re.findall(r"\('([0-9A-Z]+)', '(\w+)', '([0-9,]+)'\)", fix):
        for suffix in suffixes.split(","):
            key = f"{issue}_{suffix}"
            assert key not in parsed
            parsed[key] = HOUSES[house]
    assert len(parsed) == 511
    assert parsed == {key: owner for key, (host, _, owner) in reviewed().items() if host == "参議院"}
