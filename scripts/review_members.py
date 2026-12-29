"""Quarterly, read-only roster comparison. No SQL execution or HTTP writes."""
import argparse
import csv
import json
import re
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

from scripts import build_shugiin_import_sql as lower
from scripts import build_sangiin_import_sql as upper

ELECTIONS = "https://www.shugiin.go.jp/internet/itdb_annai.nsf/html/statics/shiryo/senkyolist.htm"
LOWER_CAUCUS_URL = "https://www.shugiin.go.jp/Internet/itdb_annai.nsf/html/statics/shiryo/kaiha_m.htm"


def compact(value):
    return re.sub(r"\s+", "", value or "")


def key(row):
    return row["house"], compact(row["name_kanji"]), compact(row["name_kana"])


def group(rows):
    result = defaultdict(list)
    for row in rows:
        result[key(row)].append(row)
    return result


def compare(current, roster, checked_on):
    old, new = group(current), group(roster)
    differences = []
    for identity in sorted(old.keys() | new.keys()):
        left, right = old.get(identity, []), new.get(identity, [])
        item = (left or right)[0]
        base = {k: item.get(k) for k in ("id", "house", "name_kanji", "name_kana")}
        source = right[0]["source_url"] if right else (
            lower.BASE_URL + "/1giin.htm" if identity[0] == "shugiin" else upper.CURRENT_URL
        )

        def record(field, before, after, url=source, review=False):
            differences.append(dict(base, field=field, old=before, proposed=after,
                                    displayed_party=item.get("party_name"),
                                    checked_on=checked_on, source_url=url, review=review))

        if len(left) != 1 or len(right) != 1 or not all(identity):
            reason = "重複・表記確認" if len(left) > 1 or len(right) > 1 or not all(identity) else (
                "新規・表記確認" if not left else "離職・表記確認")
            record("status", "active" if left else None, reason, review=True)
            continue
        db, official = left[0], right[0]
        for field in ("district_name", "caucus_name", "election_count", "term",
                      "confirmed_party", "government_role", "diet_role", "party_role"):
            previous = db.get(field)
            if field == "confirmed_party" and db.get("party_checked_at"):
                previous = db.get("party_name")
            if field == "term" and db.get("term_start"):
                previous = f"{db['election_year']}/{db['term_start']}/{db['term_end']}"
            if field == "term" and identity[0] == "sangiin" and db.get("term_end") != official.get("term_end"):
                record("term_end", db.get("term_end"), official.get("term_end"), review=True)
                continue
            value = official.get(field)
            if value is None:
                if field in ("confirmed_party", "election_count", "caucus_name") or (
                        previous and field.endswith("_role")):
                    record(field, previous, "要確認", review=True)
                continue
            if value != previous:
                record(field, previous, value, official.get(field+"_url", source),
                       field in ("term", "confirmed_party", "district_name") or field.endswith("_role"))
    return differences


def jp_date(value):
    m = re.search(r"令和(元|\d+)年(\d+)月(\d+)日", compact(value))
    if not m:
        raise ValueError("日付を確認できません")
    y, month, day = m.groups()
    return date(2018 + (1 if y == "元" else int(y)), int(month), int(day))


def as_of_date(doc):
    label = re.search(r"令和[\d元]+年\d+月\d+日現在", compact(doc.text_content()))
    if not label:
        raise ValueError("名簿の基準日がありません")
    return jp_date(label[0])


def latest_election(doc):
    values = []
    for row in doc.xpath("//tr"):
        cells = [compact(c.text_content()) for c in row.xpath("./td|./th")]
        if len(cells) == 6 and re.fullmatch(r"第\d+回", cells[0]) and "令和" in cells[3]:
            # 3列目は解散日。4列目が総選挙期日。
            values.append(jp_date(cells[3]))
        elif len(cells) == 7 and re.fullmatch(r"第\d+回", cells[0]) and "令和" in cells[2]:
            raise ValueError("任期満了選挙の任期開始日を確認してください")
    return max(values)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def database(reader):
    """Read the same public, active-only pages as the site. No DB credentials."""
    url = "https://api.ushigaa.com/v1/legislators"
    rows = []
    expected = None
    for offset in range(0, 1000, 100):
        page = json.loads(reader.get(f"{url}?limit=100&offset={offset}"))
        if offset == 0:
            expected = page["count"]
        if expected is None or page["count"] != expected:
            raise ValueError("照合中に人数が変わりました")
        rows.extend(page["items"])
        if len(rows) >= expected:
            break
    if expected != len(rows) or len({row["id"] for row in rows}) != expected:
        raise ValueError("ページの重複・取得不足")
    validate(rows)
    return rows


def validate(rows):
    for house, low, high in (("shugiin", 450, 465), ("sangiin", 235, 248)):
        if not low <= sum(r["house"] == house for r in rows) <= high:
            raise ValueError("取得件数を確認してください: " + house)


class Reader:
    def __init__(self):
        self.policies = {}
        self.cache = {}
        self.agent = "UshigaaRoster"
        self.last = 0.0

    def read(self, url, delay=8):
        time.sleep(max(0, self.last + delay - time.monotonic()))
        try:
            req = Request(url, headers={"User-Agent": self.agent + "/1.0 (+https://ushigaa.com)"})
            with build_opener(NoRedirect).open(req, timeout=35) as response:
                return response.read()
        finally:
            self.last = time.monotonic()

    def get(self, url):
        if url in self.cache:
            return self.cache[url]
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("unexpected URL")
        if parts.netloc not in self.policies:
            policy = RobotFileParser()
            try:
                raw = self.read(urljoin(url, "/robots.txt"))
            except HTTPError as exc:
                if exc.code != 404:
                    raise
                raw = b""
            policy.parse(raw.decode("utf8", "replace").splitlines())
            self.policies[parts.netloc] = policy
        policy = self.policies[parts.netloc]
        if not policy.can_fetch(self.agent, url):
            raise ValueError("取得不可: " + parts.netloc)
        rate = policy.request_rate(self.agent)
        delay = max(8, policy.crawl_delay(self.agent) or 0, rate.seconds/rate.requests if rate else 0)
        data = self.read(url, delay)
        if "/profile/" not in url:
            self.cache[url] = data
        return data


def decode(raw):
    for encoding in ("utf-8-sig", "cp932", "euc_jp"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise ValueError("unknown source encoding")


def upper_page(reader, url):
    from lxml import html
    raw = reader.get(url)
    doc = html.fromstring(decode(raw))
    if doc.xpath("//tr"):
        return url, raw
    target = urljoin(url, doc.xpath("//a/@href")[0])
    if not target.startswith("https://www.sangiin.go.jp/japanese/joho1/kousei/giin/"):
        raise ValueError("unexpected redirect")
    return target, reader.get(target)


def optional(reader, url, issues):
    """Only a missing or moved secondary page is recoverable. Never retry throttling."""
    try:
        return reader.get(url)
    except HTTPError as exc:
        if exc.code not in (301, 302, 303, 307, 308, 404, 410):
            raise
        issues.append([url, "掲載先の確認が必要"])
        return None


def caucuses(doc):
    """Read official abbreviations; never convert them to political party names."""
    result = {"無所属": "無所属", "無": "無所属"}
    for tr in doc.xpath("//tr"):
        cells = [compact(c.text_content()) for c in tr.xpath("./td")]
        if len(cells) < 2:
            continue
        title, short = cells[:2]
        if not short or not title or title in ("会派名", "計", "欠員", "各派に属しない議員"):
            continue
        if short in result and title != result[short]:
            raise ValueError("会派略称の重複")
        result[short] = title
    if len(result) <= 2:
        raise ValueError("会派名一覧を確認してください")
    return result


def read_roster(reader, today, profiles=True, issues=None):
    from lxml import html
    if issues is None:
        issues = []
    election = latest_election(html.fromstring(decode(reader.get(ELECTIONS))))
    if election > today:
        raise ValueError("future election")
    rows, dates = [], set()
    lower_names = caucuses(html.fromstring(decode(reader.get(LOWER_CAUCUS_URL))))
    for page in range(1, 11):
        url = f"{lower.BASE_URL}/{page}giin.htm"
        body = decode(reader.get(url))
        dates.add(as_of_date(html.fromstring(body)))
        members = lower.parse_members(body)
        if not members:
            raise ValueError("empty page")
        for m in members:
            rows.append(dict(house="shugiin", name_kanji=m.name_kanji, name_kana=m.name_kana,
                             district_name=m.district_name, election_count=m.election_count,
                             caucus_name=lower_names.get(m.caucus_short),
                             source_url=url, caucus_list_url=LOWER_CAUCUS_URL, term_url=ELECTIONS,
                             term=f"{election.year}/{election}/{election.replace(year=election.year+4)-timedelta(days=1)}"))
    if len(dates) != 1 or not election <= min(dates) <= today:
        raise ValueError("名簿の基準日を確認してください")
    url, raw = upper_page(reader, upper.CURRENT_URL)
    doc = html.fromstring(decode(raw))
    as_of = as_of_date(doc)
    names_url = urljoin(url, doc.xpath("//a[contains(@href, 'kaiha')]/@href")[0])
    if not names_url.startswith("https://www.sangiin.go.jp/japanese/joho1/kousei/giin/kaiha/"):
        raise ValueError("参議院会派名の掲載先を確認してください")
    upper_names = caucuses(html.fromstring(decode(reader.get(names_url))))
    if not today - timedelta(days=45) <= as_of <= today or (today-min(dates)).days > 45:
        raise ValueError("名簿の更新日を確認してください")
    senators = upper.parse_members(url, raw)
    if not 235 <= len(senators) <= 248:
        raise ValueError("参議院名簿の人数を確認してください")
    for m in senators:
        end = jp_date(m.term_end_jp)
        row = dict(house="sangiin", name_kanji=m.name_kanji, name_kana=m.name_kana,
                   district_name=m.district_name, caucus_name=upper_names.get(m.caucus_short),
                   source_url=url, caucus_list_url=names_url, term_end=end.isoformat())
        if profiles and m.profile_url and m.profile_url.startswith("https://www.sangiin.go.jp/"):
            raw = optional(reader, m.profile_url, issues)
            if not raw:
                rows.append(row)
                continue
            doc = html.fromstring(decode(raw))
            body = compact(doc.text_content())
            count = re.search(r"当選(\d+)回", compact(" ".join(doc.xpath("//dd//text()"))))
            if count and compact(m.name_kanji) in body and compact(m.name_kana) in body:
                row.update(election_count=int(count[1]), election_count_url=m.profile_url)
        rows.append(row)
    validate(rows)
    return rows


BLOCKS = "北海道 東北 北関東 南関東 東京 北陸信越 東海 近畿 中国 四国 九州".split()
PARTIES = {
    "立憲民主党": ["https://cdp-japan.jp/members/all" + (f"?page={i}" if i > 1 else "") for i in range(1, 5)],
    "国民民主党": ["https://new-kokumin.jp/member-councillors", "https://new-kokumin.jp/member-representatives"],
    "日本維新の会": ["https://o-ishin.jp/member/"],
    "日本共産党": ["https://www.jcp.or.jp/giin/"],
    "公明党": [f"https://www.komei.or.jp/member/result/kokai%3A{i}" for i in (1, 2)],
    "チームみらい": ["https://team-mir.ai/"],
    "日本保守党": ["https://hoshuto.jp/member/parliament/"],
    "社会民主党": ["https://sdp.or.jp/member/"],
    "いのちの党": ["https://inochinoto.jp/member/"],
    "中道改革連合": ["https://craj.jp/members/?block=" + quote(b) for b in BLOCKS],
}
LDP = "https://www.jimin.jp/member/data/member.json"
LDP_OFFICERS = "https://www.jimin.jp/member/data/officer.json"
SANSEI = "https://sanseito.jp/2020/wp-content/themes/twentynineteen/member.json"
SANSEI_BOARD = "https://sanseito.jp/nppoj/wp-content/themes/wp_310/member_for_newpage.json"


def reviewed_names():
    """A spelling match still requires a current listing from the same party."""
    path = Path(__file__).with_name("member_aliases.csv")
    with path.open(encoding="utf-8", newline="") as fp:
        return {(r["house"], r["name"], r["kana"], r["district"], r["party"]):
                (r["listed_name"], r["listed_kana"]) for r in csv.DictReader(fp)}


ALIASES = reviewed_names()


def listed_identity(row, party):
    identity = key(row)
    return ALIASES.get((*identity, row.get("district_name"), party), identity[1:])


def defer_party_checks(rows, today, issues):
    if today >= date(2027, 1, 31):
        return
    path = Path(__file__).resolve().parents[1] / "docs/member-review-2026-12-29.csv"
    with path.open(encoding="utf-8", newline="") as fp:
        held = {({"衆": "shugiin", "参": "sangiin"}[r["院"]], compact(r["氏名"]))
                for r in csv.DictReader(fp) if r["所属政党案"] == "保留"}
    for row in rows:
        if key(row)[:2] in held:
            row.pop("confirmed_party", None)
            row.pop("confirmed_party_url", None)
            issues.append([row["source_url"], row["name_kanji"] + " 党籍は2027年1月31日に再確認"])


def directory_records(url, data):
    if url == LDP:
        for person in data:
            if str(person["status"]) == "0":
                yield ("自由民主党", person["parliament"], person["lastName"]+person["firstName"],
                       person["lastNameKana"]+person["firstNameKana"], None)
    else:
        for person in (data["candidate_posts"] if url == SANSEI else data):
            if (person.get("所属議会") or "").startswith(("衆議院議員", "参議院議員")):
                yield ("参政党", person["所属議会"], person["名前大"], person.get("名前小"),
                       (person.get("役職") or "").split("、")[0].strip())


def match_directory(rows, url, data, assign, issues):
    lookup = group(rows)
    directory_party = "自由民主党" if url == LDP else "参政党"
    for row in rows:
        alias = listed_identity(row, directory_party)
        if alias != key(row)[1:]:
            lookup[(row["house"], *alias)].append(row)
    for party, house, name, kana, title in directory_records(url, data):
        chamber = {"衆議院議員": "shugiin", "参議院議員": "sangiin"}.get(house[:5])
        candidates = lookup.get((chamber, compact(name), compact(kana)), [])
        if len(candidates) != 1:
            issues.append([url, "表記要確認 " + name])
            continue
        assign(candidates[0], "confirmed_party", party, url)
        if title:
            assign(candidates[0], "party_role", party + " " + title, url)


OFFICERS = {
    "shugiin": "https://www.shugiin.go.jp/Internet/itdb_annai.nsf/html/statics/shiryo/officer.htm",
    "sangiin": upper.CURRENT_URL.replace("giin.htm", "yakuin.htm"),
}
PARTY_OFFICERS = {
    "立憲民主党": "https://cdp-japan.jp/about/officers",
    "公明党": "https://www.komei.or.jp/about/board/jonin_yakuinkai/",
    "国民民主党": "https://new-kokumin.jp/about/board-member",
    "中道改革連合": "https://craj.jp/party/officers/",
    "日本維新の会": "https://o-ishin.jp/member/",
}


def enrich(reader, rows, cabinet):
    from lxml import html
    issues = []
    names = defaultdict(list)
    for row in rows:
        names[compact(row["name_kanji"])].append(row)

    def assign(row, field, value, url):
        if field in row and row[field] != value:
            issues.append([url, row["name_kanji"] + " 複数候補 " + field])
            row[field] = None
        else:
            row[field], row[field+"_url"] = value, url

    def get_doc(url):
        return html.fromstring(decode(optional(reader, url, issues) or b"<html></html>"))

    for house, url in OFFICERS.items():
        if house == "sangiin":
            url, _ = upper_page(reader, url)
        doc = get_doc(url)
        found = 0
        for tr in doc.xpath("//tr"):
            cells = [compact(c.text_content()) for c in tr.xpath("./th|./td")]
            for i, name in enumerate(cells):
                matches = [r for r in names.get(name, []) if r["house"] == house]
                if len(matches) != 1:
                    continue
                titles = cells[:i] or [compact(x.text_content()) for x in tr.xpath("preceding::h3[1]")]
                titles = [title for title in titles if title]
                if titles and re.fullmatch(r"(副?議長|.{1,40}(委員長|会長))", titles[-1]):
                    assign(matches[0], "diet_role", titles[-1], url)
                    found += 1
        if found < 15:
            issues.append([url, "役員名簿の取得不足"])
    for url in (LDP, SANSEI, SANSEI_BOARD, LDP_OFFICERS):
        raw = optional(reader, url, issues)
        if not raw:
            continue
        data = json.loads(decode(raw))
        if url != LDP_OFFICERS:
            match_directory(rows, url, data, assign, issues)
            continue
        for officer in data:
            if officer["post"] in ("総裁", "副総裁", "幹事長", "政務調査会長", "総務会長",
                                   "選挙対策委員長", "国会対策委員長"):
                matches = names.get(compact(officer["name"]), [])
                if len(matches) == 1:
                    assign(matches[0], "party_role", "自由民主党 " + officer["post"], url)
    for party, pages in PARTIES.items():
        for url in pages:
            doc = get_doc(url)
            if party == "いのちの党" and "いのちの党" not in doc.text_content():
                issues.append([url, "新旧党名と離党届の取扱いを要確認"])
                continue
            body = compact(doc.text_content()).replace("（", "").replace("）", "")
            image_names = {compact(alt).removesuffix("の写真") for alt in doc.xpath("//img/@alt") if alt.endswith("の写真")}
            found = 0
            spellings = defaultdict(list)
            for member in rows:
                spellings[listed_identity(member, party)].append(member)
            for name, matches in names.items():
                if len(matches) != 1:
                    continue
                row = matches[0]
                alias, reading = listed_identity(row, party)
                if len(spellings[alias, reading]) != 1 or (alias != name and alias in names):
                    issues.append([url, name + " 別表記が別の議員と重複"])
                    continue
                if (alias+reading in body or reading+alias in body or
                        (alias != name and (name+reading in body or reading+name in body)) or
                        (party == "チームみらい" and name in image_names)):
                    assign(row, "confirmed_party", party, url)
                    found += 1
            if not found and party != "中道改革連合":
                issues.append([url, "所属議員を照合できません"])
    for party, url in PARTY_OFFICERS.items():
        found = 0
        doc = get_doc(url)
        for entry in doc.xpath("//tr|//dt|//li"):
            cells = [compact(x.text_content()) for x in entry.xpath("./td|./th|following-sibling::dd[1]")]
            if entry.tag == "dt":
                cells.insert(0, compact(entry.text_content()))
            if entry.tag == "li":
                cells = [compact(x.text_content()) for x in entry.xpath("./*")]
            if len(cells) < 2 or not re.fullmatch(r"(総裁|代表|共同代表|幹事長|政務調査会長|国会対策委員長|選挙対策委員長)(（※）)?", cells[0]):
                continue
            matches = names.get(cells[-1], [])
            if len(matches) == 1:
                assign(matches[0], "party_role", party + " " + cells[0], url)
                found += 1
        if not found:
            issues.append([url, "役職の確認が必要"])
    index_url = "https://www.kantei.go.jp/jp/rekidainaikaku/index.html"
    index = get_doc(index_url)
    numbers = [int(m[1]) for href in index.xpath("//a/@href")
               if (m := re.search(r"(?:^|/)(\d{2,3})\.html$", href))]
    if not numbers or (cabinet != "auto" and cabinet != str(max(numbers))):
        issues.append([index_url, "最新の内閣番号を要確認"])
        return issues
    cabinet = str(max(numbers))
    for page in ("index", "fukudaijin", "seimukan"):
        url = f"https://www.kantei.go.jp/jp/{cabinet}/meibo/{page}.html"
        doc = get_doc(url)
        found = 0
        for li in doc.xpath("//li[not(.//li)]"):
            body = compact(li.text_content())
            if "～" in body or "退任" in body or len(body) > 250:
                continue
            for name, matches in names.items():
                if len(matches) != 1 or name not in body:
                    continue
                row = matches[0]
                title = body.split(name)[0]
                if compact(row["name_kana"]) in body and re.search("大臣|長官|政務官|委員長", title):
                    assign(row, "government_role", title, url)
                    found += 1
        if found < 10:
            issues.append([url, "官邸名簿の確認が必要"])
    return issues


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cabinet", default="auto", help="内閣番号の照合。省略時は官邸の一覧を使用")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    today = datetime.now(ZoneInfo("Asia/Tokyo")).date()
    reader = Reader()
    current = database(reader)
    issues = []
    roster = read_roster(reader, today, issues=issues)
    try:
        issues.extend(enrich(reader, roster, args.cabinet))
    except (HTTPError, URLError, ValueError, KeyError, IndexError, TimeoutError) as exc:
        issues.append(["補足情報の取得を中止", type(exc).__name__])
    defer_party_checks(roster, today, issues)
    diff = compare(current, roster, today.isoformat())
    report = dict(checked_on=today.isoformat(), official_count=len(roster),
                  issues=issues, changes=diff, roster=roster)
    with Path(args.out).open("x", encoding="utf-8") as fp:
        json.dump(report, fp, ensure_ascii=False, indent=2)
    print(f"公式 {len(roster)}人 / 差分・要確認 {len(diff)}件 / 取得要確認 {len(issues)}件")
    if issues:
        print("::warning::取得不足または表記差があります。反映せず手動で確認してください。")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Never include URLs, environment variables or HTTP headers in Actions logs.
        raise SystemExit("取得停止: " + type(error).__name__) from None
