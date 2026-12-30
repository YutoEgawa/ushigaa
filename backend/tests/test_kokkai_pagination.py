import asyncio
from datetime import date
from unittest.mock import AsyncMock

import pytest

from app.routes import load_topic_question_counts


@pytest.mark.parametrize("year,order", [(2023, "legislator_id.asc,meeting_topic.asc"), (2024, "id.asc")])
def test_rankings_use_stable_page_order(year, order):
    client = AsyncMock()
    row = {"legislator_id": "a", "meeting_topic": "調査会", "question_count": 1}
    client.get.side_effect = [([row] * 1000, None), ([], None)]
    asyncio.run(load_topic_question_counts(client, date(year, 1, 1)))
    assert [(c.args[1]["order"], c.args[1]["offset"]) for c in client.get.call_args_list] == [
        (order, 0), (order, 1000)]
