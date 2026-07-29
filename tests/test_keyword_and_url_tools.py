from typing import Any
from unittest.mock import AsyncMock

import pytest

import mcp_server_bwt.main as server


@pytest.fixture
def request_mock(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock()
    monkeypatch.setattr(server.api, "_make_request", mock)
    return mock


@pytest.mark.asyncio
async def test_get_keyword_data_maps_mcp_arguments_to_bing_params(
    request_mock: AsyncMock,
) -> None:
    request_mock.return_value = {"Impressions": 42}

    result = await server.get_keyword_data(
        query="mcp server",
        start_date="2026-07-01",
        end_date="2026-07-28",
        country="us",
        language="en",
    )

    request_mock.assert_awaited_once_with(
        "GetKeyword",
        params={
            "q": "mcp server",
            "country": "us",
            "language": "en",
            "startDate": "2026-07-01",
            "endDate": "2026-07-28",
        },
    )
    assert result["__type"] == "Keyword:#Microsoft.Bing.Webmaster.Api"


@pytest.mark.asyncio
async def test_get_related_keywords_maps_params_and_normalizes_list(
    request_mock: AsyncMock,
) -> None:
    request_mock.return_value = [{"Query": "mcp tools"}]

    result = await server.get_related_keywords(
        query="mcp server",
        start_date="2026-07-01",
        end_date="2026-07-28",
    )

    request_mock.assert_awaited_once_with(
        "GetRelatedKeywords",
        params={
            "q": "mcp server",
            "country": "",
            "language": "",
            "startDate": "2026-07-01",
            "endDate": "2026-07-28",
        },
    )
    assert result == [
        {
            "Query": "mcp tools",
            "__type": "Keyword:#Microsoft.Bing.Webmaster.Api",
        }
    ]


@pytest.mark.asyncio
async def test_get_keyword_stats_uses_bing_wide_params_and_list_response(
    request_mock: AsyncMock,
) -> None:
    request_mock.return_value = [{"Query": "mcp server", "Impressions": 10}]

    result = await server.get_keyword_stats("mcp server", country="us", language="en")

    request_mock.assert_awaited_once_with(
        "GetKeywordStats",
        params={"q": "mcp server", "country": "us", "language": "en"},
    )
    assert result[0]["__type"] == "KeywordStats:#Microsoft.Bing.Webmaster.Api"


@pytest.mark.asyncio
async def test_get_url_traffic_info_uses_get_params_for_one_url(
    request_mock: AsyncMock,
) -> None:
    request_mock.return_value = {"Url": "https://example.com/page", "Clicks": 3}

    result = await server.get_url_traffic_info(
        site_url="https://example.com",
        url="https://example.com/page",
    )

    request_mock.assert_awaited_once_with(
        "GetUrlTrafficInfo",
        params={
            "siteUrl": "https://example.com",
            "url": "https://example.com/page",
        },
    )
    assert result["__type"] == "UrlTrafficInfo:#Microsoft.Bing.Webmaster.Api"


@pytest.mark.asyncio
async def test_tool_schemas_use_mcp_facing_argument_names() -> None:
    tools = {tool.name: tool for tool in await server.mcp.list_tools()}

    keyword_schema: dict[str, Any] = tools["get_keyword_data"].input_schema
    assert set(keyword_schema["properties"]) == {
        "query",
        "start_date",
        "end_date",
        "country",
        "language",
    }
    assert set(keyword_schema["required"]) == {"query", "start_date", "end_date"}

    stats_schema: dict[str, Any] = tools["get_keyword_stats"].input_schema
    assert set(stats_schema["properties"]) == {"query", "country", "language"}
    assert set(stats_schema["required"]) == {"query"}

    traffic_schema: dict[str, Any] = tools["get_url_traffic_info"].input_schema
    assert set(traffic_schema["properties"]) == {"site_url", "url"}
    assert set(traffic_schema["required"]) == {"site_url", "url"}

    children_schema: dict[str, Any] = tools["get_children_url_traffic_info"].input_schema
    assert set(children_schema["properties"]) == {"site_url", "url", "page"}
    assert set(children_schema["required"]) == {"site_url", "url"}


@pytest.mark.asyncio
async def test_get_children_url_traffic_info_uses_get_with_url_and_page(
    request_mock: AsyncMock,
) -> None:
    request_mock.return_value = [{"Url": "https://example.com/a", "Clicks": 1}]

    result = await server.get_children_url_traffic_info(
        site_url="https://example.com",
        url="https://example.com/dir",
        page=2,
    )

    request_mock.assert_awaited_once_with(
        "GetChildrenUrlTrafficInfo",
        params={
            "siteUrl": "https://example.com",
            "url": "https://example.com/dir",
            "page": 2,
        },
    )
    assert result[0]["__type"] == "UrlTrafficInfo:#Microsoft.Bing.Webmaster.Api"


@pytest.mark.asyncio
async def test_get_link_counts_sends_required_page_param(request_mock: AsyncMock) -> None:
    request_mock.return_value = {"TotalLinks": 5}

    await server.get_link_counts(site_url="https://example.com")

    request_mock.assert_awaited_once_with(
        "GetLinkCounts",
        params={"siteUrl": "https://example.com", "page": 0},
    )


@pytest.mark.asyncio
async def test_get_children_url_info_posts_url_page_and_filter_properties(
    request_mock: AsyncMock,
) -> None:
    request_mock.return_value = [{"Url": "https://example.com/a"}]

    result = await server.get_children_url_info(
        site_url="https://example.com",
        url="https://example.com/dir",
    )

    request_mock.assert_awaited_once_with(
        "GetChildrenUrlInfo",
        "POST",
        {
            "siteUrl": "https://example.com",
            "url": "https://example.com/dir",
            "page": 0,
            "filterProperties": {
                "__type": "FilterProperties:#Microsoft.Bing.Webmaster.Api",
                "CrawlDateFilter": 0,
                "DiscoveredDateFilter": 0,
                "DocFlagsFilters": 0,
                "HttpCodeFilters": 0,
            },
        },
    )
    assert result[0]["__type"] == "UrlInfo:#Microsoft.Bing.Webmaster.Api"
