import asyncio
from datetime import date
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from lxml import html

from app.routes import get_legislator, list_legislator_questions
from scripts import review_members as review


def test_lower_roster_caucus_not_party():
    member, = review.lower.parse_members(
        "<table><tr><td>畑野　君枝君</td><td>はたの　きみえ</td>"
        "<td>共産</td><td>（比）南関東</td><td>3（参1）</td></tr></table>"
    )
    assert member.name_kanji == "畑野 君枝"
    assert member.caucus_short == "共産"
    assert member.election_count == 3
    assert member.district_name == "比例（南関東ブロック）"


def test_upper_keeps_term_end_and_alias():
    member, = review.upper.parse_members(
        review.upper.CURRENT_URL,
        '<table><tr><td><a href="../profile/1.htm">通称[本名]</a></td>'
        '<td>つうしょう</td><td>自由</td><td>比例</td><td>令和13年7月28日</td></tr></table>'.encode(),
    )
    assert member.name_kanji == "通称"
    assert review.jp_date(member.term_end_jp) == date(2031, 7, 28)
    assert member.district_name == "比例"


def test_election_day_is_not_dissolution_day():
    doc = html.fromstring("<table><tr><td>第51回</td><td>第220回</td>"
                          "<td>令和8年1月23日</td><td>令和8年2月8日</td>"
                          "<td>第221回</td><td>令和8年2月18日</td></tr></table>")
    assert review.latest_election(doc) == date(2026, 2, 8)


ROW = dict(house="sangiin", name_kanji="鬼木 誠", name_kana="おにき まこと",
           district_name="比例", election_count=1, caucus_name="立憲民主・無所属",
           source_url=review.upper.CURRENT_URL)


def test_same_name_other_house_and_missing_are_held():
    db = [dict(ROW, id="1"), dict(ROW, house="shugiin", id="2")]
    diff = review.compare(db, [dict(ROW, name_kanji="鬼木　誠")], "2026-12-29")
    assert [r["id"] for r in diff if r["field"] == "status"] == ["2"]
    assert all(r["review"] for r in diff)
    assert not any(r["proposed"] == "inactive" for r in diff)


def test_duplicate_and_new_identity_are_not_auto_matched():
    for current in ([], [ROW, ROW]):
        diff = review.compare(current, [ROW], "2026-12-29")
        assert len(diff) == 1 and diff[0]["review"]


def test_caucus_never_infers_party():
    diff = review.compare([dict(ROW, caucus_name=None)], [ROW], "2026-12-29")
    assert {r["field"]: r["proposed"] for r in diff} == {
        "caucus_name": "立憲民主・無所属", "confirmed_party": "要確認"
    }
    assert all(r["source_url"] and r["checked_on"] for r in diff)


def test_incomplete_roster_is_rejected():
    with pytest.raises(ValueError):
        review.validate([ROW])


def test_inactive_detail_and_questions_return_404():
    client = AsyncMock()
    client.get.return_value = ([], None)
    for route in (get_legislator, list_legislator_questions):
        with pytest.raises(HTTPException) as error:
            asyncio.run(route("1", client))
        assert error.value.status_code == 404


def test_profile_includes_all_three_roles():
    client = AsyncMock()
    client.get.return_value = ([dict(ROW, id="1", party_name="立憲民主党",
        government_role="副大臣", diet_role="委員長", party_role="幹事長")], None)
    result = asyncio.run(get_legislator("1", client))
    assert result.caucus_name != result.party_name
    assert (result.government_role, result.diet_role, result.party_role) == ("副大臣", "委員長", "幹事長")


def test_membership_requires_house_spelling_and_reading():
    source = {"status": "0", "parliament": "衆議院議員", "lastName": "鬼木",
              "firstName": "誠", "lastNameKana": "おにき", "firstNameKana": "まこと"}
    matched, issues = [], []
    review.match_directory([ROW, dict(ROW, house="shugiin")], review.LDP, [source],
                           lambda r, f, v, u: matched.append((r["house"], f, v)), issues)
    assert matched == [("shugiin", "confirmed_party", "自由民主党")]
    review.match_directory([ROW], review.LDP, [source], lambda *args: pytest.fail(), issues)
    assert len(issues) == 1


def test_official_abbreviations_may_change():
    doc = html.fromstring("<table><tr><td>連合・無所属の会</td><td>連合</td></tr></table>")
    names = review.caucuses(doc)
    assert names["連合"] == "連合・無所属の会"
    assert names["無"] == "無所属"
    assert names.get("不明") is None


def test_current_role_flags_do_not_override_history():
    from app.routes import include_current_role
    history = {"has_minister_experience": True}
    result = include_current_role(history, "内閣府大臣政務官")
    assert result["has_minister_experience"] and result["has_parliamentary_vice_minister_experience"]
    assert include_current_role({}, "法務副大臣")["has_senior_vice_minister_experience"]
    assert include_current_role({}, "内閣総理大臣")["has_prime_minister_experience"]
    assert include_current_role({}, "内閣官房副長官") == {}


def test_new_party_in_current_filter():
    from app.routes import apply_house_alignment_ranks
    rows = apply_house_alignment_ranks([{"name": "過去の党"}],
                                       [{"party_name": "新党"}, {"party_name": "新党"}])
    assert len(rows) == 1 and rows[0]["name"] == "新党"
    assert rows[0]["alignment_rank_member_count"] == 2


def test_read_only_pages_and_duplicate_check():
    import json
    from urllib.parse import parse_qs, urlsplit

    class Pages:
        duplicate = False

        def get(self, url):
            start = int(parse_qs(urlsplit(url).query)["offset"][0])
            items = [{"id": 0 if self.duplicate else i, "house": "shugiin" if i < 464 else "sangiin"}
                     for i in range(start, min(710, start+100))]
            return json.dumps(dict(items=items, count=710))

    pages = Pages()
    assert len(review.database(pages)) == 710
    pages.duplicate = True
    with pytest.raises(ValueError):
        review.database(pages)


def test_no_retry_for_rate_limit():
    from unittest.mock import Mock
    reader = Mock()
    reader.get.side_effect = review.HTTPError("https://example.invalid", 429, "rate", {}, None)
    with pytest.raises(review.HTTPError):
        review.optional(reader, "https://example.invalid", [])
    reader.get.assert_called_once()


def test_legacy_api_uses_existing_columns(monkeypatch):
    from types import SimpleNamespace
    import httpx
    from app.supabase_client import LEGACY_SELECT, LEGISLATOR_SELECT, SupabaseClient

    client = SupabaseClient(SimpleNamespace(supabase_anon_key="test",
        rest_url="https://example.invalid", request_timeout_seconds=1))
    request = httpx.Request("GET", "https://example.invalid")
    fake = AsyncMock(side_effect=[
        httpx.Response(400, json={"code": "42703"}, request=request),
        httpx.Response(200, json=[{"name_kanji": "試験"}], request=request),
    ])
    monkeypatch.setattr(httpx.AsyncClient, "get", fake)
    result, _ = asyncio.run(client.get("active_legislators", {"select": LEGISLATOR_SELECT, "limit": 1}))
    assert result[0]["name_kanji"] == "試験"
    assert fake.await_args.kwargs["params"] == {"select": LEGACY_SELECT, "limit": 1}


def test_member_sql_is_transactional_and_functions_are_closed():
    from pathlib import Path
    sql = (Path(__file__).resolve().parents[2] / "data/member_updates.sql").read_text()
    assert sql.count("pg_catalog as $$\n") == sql.count("\n$$;") == 2
    assert sql.count("revoke all on function member_review.") == 2
    assert "\nbegin;\n" in sql and sql.strip().endswith("commit;")
    assert "delete from" not in sql.lower()


def test_reviewed_party_spellings_and_holds():
    import csv
    from pathlib import Path
    from collections import Counter

    path = Path(__file__).resolve().parents[2] / "docs/member-review-2026-12-29.csv"
    with path.open(encoding="utf-8", newline="") as fp:
        active = [r for r in csv.DictReader(fp) if r["在職_変更案"] == "現職"]
    rows = [dict(house={"衆": "shugiin", "参": "sangiin"}[r["院"]], name_kanji=r["氏名"],
                 name_kana=r["読み"], district_name=r["選挙区_照合済"], source_url=r["現職名簿出典"],
                 confirmed_party=r["所属政党案"]) for r in active]
    assert len(rows) == 710
    assert sum(r["政党出典"].startswith("https://") for r in active) == 674
    matched = [row for row in rows if review.listed_identity(row, row["confirmed_party"]) != review.key(row)[1:]]
    assert len(review.ALIASES) == len(matched) == 42
    assert Counter(row["confirmed_party"] for row in matched) == {
        "自由民主党": 9, "日本維新の会": 27, "参政党": 1, "立憲民主党": 1, "公明党": 2, "国民民主党": 2}
    for row in matched:
        assert review.listed_identity(dict(row, district_name="別区"), row["confirmed_party"]) == review.key(row)[1:]
        assert review.listed_identity(row, "別党") == review.key(row)[1:]
    issues = []
    review.defer_party_checks(rows, date(2027, 1, 1), issues)
    assert len(issues) == 36
    assert sum("confirmed_party" in row for row in rows) == 674
    for row in rows:
        row.setdefault("confirmed_party", "再照合候補")
    later = []
    review.defer_party_checks(rows, date(2027, 1, 31), later)
    assert not later
    assert sum(row.get("confirmed_party") == "再照合候補" for row in rows) == 36


def test_alias_needs_current_listing_and_unique_identity():
    row = dict(house="sangiin", name_kanji="塩入 清香", name_kana="しおいり さやか", district_name="東京")
    person = {"所属議会": "参議院議員（東京都選挙区）", "名前大": "塩入清香", "名前小": "さや"}
    calls = []
    def check(rows, people):
        review.match_directory(rows, review.SANSEI, {"candidate_posts": people},
                               lambda *args: calls.append(args), [])
    check([row], [])
    check([row, row.copy()], [person])
    check([dict(row, house="shugiin")], [person])
    assert not calls
    check([row], [person])
    assert calls == [(row, "confirmed_party", "参政党", review.SANSEI)]
