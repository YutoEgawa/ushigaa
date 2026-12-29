from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin



CURRENT_URL = "https://www.sangiin.go.jp/japanese/joho1/kousei/giin/current/giin.htm"


@dataclass(frozen=True)
class SangiinMember:
    name_kanji: str
    name_kana: str
    caucus_short: str
    district_name: str
    district_type: str
    term_end_jp: str
    profile_url: str | None


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def clean_name(text: str) -> str:
    text = clean_text(text)
    text = re.sub(r"\s*\[.*?\]\s*", "", text)
    return text.strip()


def parse_members(page_url: str, body: bytes) -> list[SangiinMember]:
    from lxml import html

    doc = html.fromstring(body.decode("utf-8-sig"))
    members: list[SangiinMember] = []

    for row in doc.xpath("//tr"):
        cells = row.xpath("./th|./td")
        values = [clean_text(cell.text_content()) for cell in cells]
        if not values or "議員氏名" in values:
            continue

        link_cell_index = next(
            (idx for idx, cell in enumerate(cells) if cell.xpath(".//a[contains(@href, 'profile')]")),
            None,
        )
        if link_cell_index is None:
            continue

        values = values[link_cell_index:]
        if len(values) < 5:
            continue

        link = cells[link_cell_index].xpath(".//a[contains(@href, 'profile')]/@href")[0]
        name_kanji, name_kana, caucus_short, district_name, term_end_jp = values[:5]

        members.append(
            SangiinMember(
                name_kanji=clean_name(name_kanji),
                name_kana=clean_text(name_kana),
                caucus_short=caucus_short,
                district_name=clean_text(district_name),
                district_type="proportional" if district_name == "比例" else "single",
                term_end_jp=clean_text(term_end_jp),
                profile_url=urljoin(page_url, link) if link else None,
            )
        )

    return members



# 旧形式のSQLは会派を政党に変換し、任期を固定していたため生成しない。
if __name__ == "__main__":
    raise SystemExit("両院の更新候補は python -m scripts.review_members で作成してください。")
