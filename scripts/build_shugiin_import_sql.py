from __future__ import annotations

import re
from dataclasses import dataclass


BASE_URL = "https://www.shugiin.go.jp/Internet/itdb_annai.nsf/html/statics/syu"


@dataclass(frozen=True)
class ShugiinMember:
    name_kanji: str
    name_kana: str
    caucus_short: str
    district_name: str
    district_type: str
    block_name: str | None
    election_count: int


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\u3000", " ")).strip()


def clean_name(text: str) -> str:
    return clean_text(text).removesuffix("君").strip()


def normalize_district(raw: str) -> tuple[str, str, str | None]:
    raw = clean_text(raw)
    if raw.startswith("（比）"):
        name = raw.replace("（比）", "", 1)
        return f"比例（{name}ブロック）", "proportional", name
    return raw, "single", None


def parse_members(body: str) -> list[ShugiinMember]:
    from lxml import html

    members: list[ShugiinMember] = []
    doc = html.fromstring(body)
    for row in doc.xpath("//tr"):
        cells = row.xpath("./td")
        values = [clean_text(cell.text_content()) for cell in cells]
        if len(values) != 5 or values[0] == "氏名":
            continue

        caucus_short = values[2]
        district_name, district_type, block_name = normalize_district(values[3])
        members.append(
            ShugiinMember(
                name_kanji=clean_name(values[0]),
                name_kana=clean_text(values[1]),
                caucus_short=caucus_short,
                district_name=district_name,
                district_type=district_type,
                block_name=block_name,
                election_count=int(re.match(r"[0-9０-９]+", values[4])[0]),
            )
        )
    return members



# 旧形式のSQLは会派を政党に変換し、任期を固定していたため生成しない。
if __name__ == "__main__":
    raise SystemExit("両院の更新候補は python -m scripts.review_members で作成してください。")
