from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import get_supabase, router


@pytest.mark.parametrize("result, expected", [
    ([{"id": "fixture"}], 200), ([], 503), ({"error": "private"}, 503),
    (httpx.ConnectError("private"), 503), (TimeoutError("private"), 503),
    (401, 503),
])
def test_database_health(monkeypatch, result, expected):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_supabase] = lambda: SimpleNamespace(
        settings=SimpleNamespace(rest_url="https://example.invalid"), headers={}
    )
    probe = AsyncMock()
    if isinstance(result, Exception):
        probe.side_effect = result
    else:
        probe.return_value = httpx.Response(
            result if isinstance(result, int) else 200, json=result,
            request=httpx.Request("GET", "https://example.invalid"),
        )
    monkeypatch.setattr(httpx.AsyncClient, "get", probe)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        for _ in range(2):
            response = client.get("/health/db")
            assert response.status_code == expected
            assert response.json() == {"status": "ok" if expected == 200 else "unavailable"}
            assert response.headers["cache-control"] == "no-store"
        probe.assert_awaited_once()
        assert probe.await_args.kwargs["params"] == {"select": "id", "limit": 1}
        app.state.db_probe_until = 0
        client.get("/health/db")
        assert probe.await_count == 2
