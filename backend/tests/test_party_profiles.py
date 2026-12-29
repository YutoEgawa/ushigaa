import pytest

from scripts import enrich_shugiin_party_profiles as profiles

MEMBER = dict(name_kanji="前原 誠司", name_kana="まえはら せいじ", party_name="日本維新の会",
              district_type="single", district_name="京都2")
INDEX = profiles.ISHIN_SHUGIIN_URL
RIGHT = INDEX + "detail/post_1333.html"
WRONG = INDEX + "detail/post_1330.html"


def card(url, name="まえはら 誠司", kana="まえはら せいじ", area="京都2区"):
    return f"""<div><dl><dt>{name}<span>{kana}</span></dt><dd>
        <li class="member_label02">衆議院議員</li><li class="member_label04">{area}</li>
        </dd></dl><a href="{url}"></a></div>"""


def detail(name="まえはら 誠司", kana="まえはら せいじ", area="京都2区", house="衆議院議員"):
    return f"""<meta charset="utf-8"><h3 class="membername">{name}<span>{kana}</span></h3>
        <p class="member_label02">{house}</p><p class="member_label04">{area}</p>
        <dl class="member_profile"><dd><table>
        <tr><th>経歴</th><td>京都府議<br>外務大臣</td></tr>
        <tr><th>生年月日</th><td>1962年04月30日</td></tr></table></dd></dl>""".encode()


def test_secretarys_biography_is_not_the_employers_profile():
    wrong = detail("斎藤 アレックス", "さいとう あれっくす", "滋賀1区").decode()
    wrong = wrong.replace("京都府議", "前原誠司事務所 秘書").replace("1962年04月30日", "1985年06月30日")
    for page in (wrong.encode(), detail(kana="別の読み"), detail(area="京都1区"),
                 detail(house="参議院議員"), detail() + detail(), detail(name="前原誠司郎")):
        assert profiles.parse_party_profile(WRONG, page, MEMBER, "日本維新の会") is None


def test_roster_selects_only_reviewed_spelling_and_checks_detail(monkeypatch):
    index = '<meta charset="utf-8">' + card(WRONG, "斎藤 アレックス", "さいとう あれっくす", "滋賀1区") + card(RIGHT)
    pages = {INDEX: index.encode(), RIGHT: detail()}
    monkeypatch.setattr(profiles, "fetch", pages.__getitem__)
    row, urls = profiles.find_enrichment(MEMBER)
    assert urls == [RIGHT]
    assert row.birth_date == "1962-04-30"
    assert row.career_summary == "京都府議 外務大臣"
    assert row.profile_source_url == RIGHT
    assert "is distinct from 'diet_official'" in profiles.build_sql([row])
    pages[RIGHT] = detail(area="京都1区")
    assert profiles.find_enrichment(MEMBER) == (None, [RIGHT])


def test_ambiguous_or_missing_match_never_falls_back_to_search(monkeypatch):
    monkeypatch.setattr(profiles, "search_urls", lambda *_: pytest.fail("unexpected search"))
    for cards in (card(WRONG, area="京都1区"), card(WRONG) + card(RIGHT)):
        pages = {INDEX: ('<meta charset="utf-8">' + cards).encode()}
        monkeypatch.setattr(profiles, "fetch", pages.__getitem__)
        assert profiles.find_enrichment(MEMBER)[0] is None


def test_biography_alone_cannot_identify_any_party_profile():
    for title in ("別人", "前原 誠司郎", ""):
        page = f"""<meta charset="utf-8"><title>{title}</title>
        <p>前原 誠司事務所 秘書</p><table><tr><th>生年月日</th><td>1985年6月30日</td></tr></table>""".encode()
        assert profiles.parse_party_profile("https://example.org/", page, MEMBER, "別党") is None
        assert profiles.parse_craj_profile("https://example.org/", page, MEMBER) is None
