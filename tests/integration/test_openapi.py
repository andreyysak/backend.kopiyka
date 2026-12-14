import json
from pathlib import Path

from httpx import AsyncClient

from app.core.config import Settings
from app.scripts.export_openapi import openapi_json

CONTRACT = Path(__file__).parents[2] / "openapi.json"


def test_committed_contract_is_current() -> None:
    assert CONTRACT.read_text() == openapi_json(), (
        "run: uv run python -m app.scripts.export_openapi > openapi.json"
    )


def test_operation_ids_are_stable_and_unique() -> None:
    paths = json.loads(openapi_json())["paths"]
    ids = [operation["operationId"] for path in paths.values() for operation in path.values()]

    assert len(ids) == len(set(ids))
    assert {
        "auth_me",
        "categories_list",
        "expenses_get",
        "expenses_export_csv",
        "analytics_summary",
        "analytics_by_category",
        "analytics_timeseries",
        "analytics_heatmap",
        "analytics_top_merchants",
        "analytics_top_items",
        "analytics_budgets",
        "budgets_create",
        "budgets_update",
    } <= set(ids)


async def test_cors_allows_only_configured_origins(client: AsyncClient, settings: Settings) -> None:
    async def preflight(origin: str) -> str | None:
        headers = {"Origin": origin, "Access-Control-Request-Method": "PATCH"}
        response = await client.options("/api/v1/auth/me", headers=headers)
        return response.headers.get("access-control-allow-origin")

    assert await preflight(settings.cors_origins[0]) == settings.cors_origins[0]
    assert await preflight("https://evil.example") is None
