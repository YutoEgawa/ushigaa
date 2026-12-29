import pytest

from scripts.build_shugiin_import_sql import normalize_district


@pytest.mark.parametrize(
    "block",
    ["北海道", "東北", "北関東", "南関東", "東京", "北陸信越",
     "東海", "近畿", "中国", "四国", "九州"],
)
def test_proportional_district_keeps_plain_block_name(block):
    assert normalize_district(f"（比）{block}") == (
        f"比例（{block}ブロック）", "proportional", block
    )


@pytest.mark.parametrize("name", ["東京1", "北海道10", "大阪14"])
def test_single_district_is_unchanged(name):
    assert normalize_district(name) == (name, "single", None)
