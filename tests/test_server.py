"""Tool-level tests against a stubbed Bing API. Nothing here touches the network."""

import json
import logging
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
import pytest
from mcp import Client

from mcp_server_bwt import main as server

ROOT = Path(__file__).resolve().parent.parent
KEY = "sentinel-api-key-0123456789"
SITE = "https://example.com/"
PAGE = "https://example.com/page"
OTHER = "https://other.example/"

Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture
def requests(monkeypatch: pytest.MonkeyPatch) -> List[httpx.Request]:
    """Route the shared client to a stub and record what was sent."""
    sent: List[httpx.Request] = []
    monkeypatch.setattr(server.api, "api_key", KEY)
    return sent


def stub(monkeypatch: pytest.MonkeyPatch, handler: Handler) -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(server.api, "_client", client)


ENTRY: Dict[str, Any] = {
    "Url": PAGE,
    "Email": "someone@example.com",
    "TwoLetterIsoCountryCode": "us",
}

# Reads that answer with a list.
LIST_ENDPOINTS = {
    "GetUserSites",
    "GetQueryStats",
    "GetPageStats",
    "GetRankAndTrafficStats",
    "GetCrawlStats",
    "GetCrawlIssues",
    "GetRelatedKeywords",
    "GetBlockedUrls",
    "GetQueryPageStats",
    "GetQueryPageDetailStats",
    "GetKeywordStats",
    "GetDeepLinkBlocks",
    "GetQueryParameters",
    "GetSiteRoles",
    "GetFeeds",
    "GetCountryRegionSettings",
    "GetActivePagePreviewBlocks",
    "GetFetchedUrls",
    "GetFetchedUrlDetails",
    "GetConnectedPages",
    "GetChildrenUrlInfo",
    "GetChildrenUrlTrafficInfo",
    "GetFeedDetails",
    "GetPageQueryStats",
    "GetQueryTrafficStats",
    "GetSiteMoves",
}
OBJECT_ENDPOINTS = {
    "GetUrlSubmissionQuota",
    "GetKeyword",
    "GetLinkCounts",
    "GetUrlLinks",
    "GetUrlInfo",
    "GetContentSubmissionQuota",
    "GetUrlTrafficInfo",
    "GetCrawlSettings",
}


def answer(request: httpx.Request) -> httpx.Response:
    endpoint = request.url.path.rsplit("/", 1)[-1]
    data: Any = None
    if endpoint in LIST_ENDPOINTS:
        data = [dict(ENTRY)]
    elif endpoint in OBJECT_ENDPOINTS:
        data = dict(ENTRY)
    elif endpoint == "VerifySite":
        data = True
    return httpx.Response(200, json={"d": data})


S = {"site_url": SITE}
SQ = {"site_url": SITE, "query": "q"}
SU = {"site_url": SITE, "url": PAGE}
PAR = {"siteUrl": SITE}
DEEP = {"site_url": SITE, "market": "en-US", "search_url": PAGE, "deep_link_url": PAGE}
DEEP_SENT = {"siteUrl": SITE, "market": "en-US", "searchUrl": PAGE, "deepLinkUrl": PAGE}
DATES = {"start_date": "2026-01-01", "end_date": "2026-02-01"}
KEYWORD_SENT = {
    "q": "q",
    "country": "",
    "language": "",
    "startDate": "2026-01-01",
    "endDate": "2026-02-01",
}

# tool, arguments, endpoint of the last request, its query (GET) or JSON body (POST)
Case = Tuple[str, Dict[str, Any], str, str, Optional[Dict[str, Any]]]
READS: List[Case] = [
    ("get_sites", {}, "GET", "GetUserSites", {}),
    ("get_query_stats", S, "GET", "GetQueryStats", PAR),
    ("get_page_stats", S, "GET", "GetPageStats", PAR),
    ("get_rank_and_traffic_stats", S, "GET", "GetRankAndTrafficStats", PAR),
    ("get_crawl_stats", S, "GET", "GetCrawlStats", PAR),
    ("get_crawl_issues", S, "GET", "GetCrawlIssues", PAR),
    ("get_url_submission_quota", S, "GET", "GetUrlSubmissionQuota", PAR),
    ("get_keyword_data", {"query": "q", **DATES}, "GET", "GetKeyword", KEYWORD_SENT),
    ("get_related_keywords", {"query": "q", **DATES}, "GET", "GetRelatedKeywords", KEYWORD_SENT),
    (
        "get_keyword_stats",
        {"query": "q"},
        "GET",
        "GetKeywordStats",
        {"q": "q", "country": "", "language": ""},
    ),
    ("get_link_counts", S, "GET", "GetLinkCounts", {**PAR, "page": "0"}),
    (
        "get_url_links",
        {**S, "link": PAGE},
        "GET",
        "GetUrlLinks",
        {**PAR, "link": PAGE, "page": "0"},
    ),
    ("get_blocked_urls", S, "GET", "GetBlockedUrls", PAR),
    ("get_query_page_stats", SQ, "GET", "GetQueryPageStats", {**PAR, "query": "q"}),
    (
        "get_query_page_detail_stats",
        {**SQ, "page": PAGE},
        "GET",
        "GetQueryPageDetailStats",
        {**PAR, "query": "q", "page": PAGE},
    ),
    ("get_url_info", SU, "GET", "GetUrlInfo", {**PAR, "url": PAGE}),
    ("get_deep_link_blocks", S, "GET", "GetDeepLinkBlocks", PAR),
    ("get_query_parameters", S, "GET", "GetQueryParameters", PAR),
    ("get_site_roles", S, "GET", "GetSiteRoles", {**PAR, "includeAllSubdomains": "false"}),
    ("get_feeds", S, "GET", "GetFeeds", PAR),
    ("get_content_submission_quota", S, "GET", "GetContentSubmissionQuota", PAR),
    ("get_url_traffic_info", SU, "GET", "GetUrlTrafficInfo", {**PAR, "url": PAGE}),
    ("get_crawl_settings", S, "GET", "GetCrawlSettings", PAR),
    ("get_country_region_settings", S, "GET", "GetCountryRegionSettings", PAR),
    ("get_active_page_preview_blocks", S, "GET", "GetActivePagePreviewBlocks", PAR),
    ("get_fetched_urls", S, "GET", "GetFetchedUrls", PAR),
    ("get_fetched_url_details", SU, "GET", "GetFetchedUrlDetails", {**PAR, "url": PAGE}),
    ("get_connected_pages", S, "GET", "GetConnectedPages", PAR),
    (
        "get_children_url_info",
        {**S, "parent_url": PAGE},
        "POST",
        "GetChildrenUrlInfo",
        {
            **PAR,
            "url": PAGE,
            "page": 0,
            "filterProperties": {
                "__type": "FilterProperties:#Microsoft.Bing.Webmaster.Api",
                "CrawlDateFilter": 0,
                "DiscoveredDateFilter": 0,
                "DocFlagsFilters": 0,
                "HttpCodeFilters": 0,
            },
        },
    ),
    (
        "get_children_url_traffic_info",
        {**S, "parent_url": PAGE},
        "GET",
        "GetChildrenUrlTrafficInfo",
        {**PAR, "url": PAGE, "page": "0"},
    ),
    (
        "get_feed_details",
        {**S, "feed_url": PAGE},
        "GET",
        "GetFeedDetails",
        {**PAR, "feedUrl": PAGE},
    ),
    (
        "get_page_query_stats",
        {**S, "page": PAGE},
        "GET",
        "GetPageQueryStats",
        {**PAR, "page": PAGE},
    ),
    ("get_query_traffic_stats", SQ, "GET", "GetQueryTrafficStats", {**PAR, "query": "q"}),
    ("get_site_moves", S, "GET", "GetSiteMoves", PAR),
]

# Writes whose request body is not stamped with the current time.
WRITES: List[Case] = [
    ("add_site", S, "POST", "AddSite", PAR),
    ("verify_site", S, "POST", "VerifySite", PAR),
    ("remove_site", S, "POST", "RemoveSite", PAR),
    ("submit_url", SU, "POST", "SubmitUrl", {**PAR, "url": PAGE}),
    (
        "submit_url_batch",
        {**S, "urls": [PAGE]},
        "POST",
        "SubmitUrlBatch",
        {**PAR, "urlList": [PAGE]},
    ),
    (
        "submit_sitemap",
        {**S, "sitemap_url": PAGE},
        "POST",
        "SubmitFeed",
        {**PAR, "feedUrl": PAGE},
    ),
    (
        "remove_sitemap",
        {**S, "sitemap_url": PAGE},
        "POST",
        "RemoveFeed",
        {**PAR, "feedUrl": PAGE},
    ),
    ("remove_feed", {**S, "feed_url": PAGE}, "POST", "RemoveFeed", {**PAR, "feedUrl": PAGE}),
    (
        "add_connected_page",
        {**S, "connected_url": OTHER},
        "POST",
        "AddConnectedPage",
        {**PAR, "masterUrl": OTHER},
    ),
    ("add_deep_link_block", DEEP, "POST", "AddDeepLinkBlock", DEEP_SENT),
    ("remove_deep_link_block", DEEP, "POST", "RemoveDeepLinkBlock", DEEP_SENT),
    (
        "add_query_parameter",
        {**S, "parameter": "utm"},
        "POST",
        "AddQueryParameter",
        {**PAR, "queryParameter": "utm"},
    ),
    (
        "remove_query_parameter",
        {**S, "parameter": "utm"},
        "POST",
        "RemoveQueryParameter",
        {**PAR, "queryParameter": "utm"},
    ),
    (
        "enable_disable_query_parameter",
        {**S, "parameter": "utm", "enabled": False},
        "POST",
        "EnableDisableQueryParameter",
        {**PAR, "queryParameter": "utm", "isEnabled": False},
    ),
    (
        "add_site_roles",
        {**S, "user_email": "someone@example.com", "authentication_code": "code"},
        "POST",
        "AddSiteRoles",
        {
            **PAR,
            "delegatedUrl": SITE,
            "userEmail": "someone@example.com",
            "authenticationCode": "code",
            "isAdministrator": False,
            "isReadOnly": True,
        },
    ),
    (
        "add_page_preview_block",
        {**S, "block_url": PAGE},
        "POST",
        "AddPagePreviewBlock",
        {**PAR, "url": PAGE, "reason": 0},
    ),
    (
        "remove_page_preview_block",
        {**S, "block_url": PAGE},
        "POST",
        "RemovePagePreviewBlock",
        {**PAR, "url": PAGE},
    ),
    ("fetch_url", SU, "POST", "FetchUrl", {**PAR, "url": PAGE}),
    (
        "submit_content",
        {**SU, "content": "hi", "content_type": "text/html"},
        "POST",
        "SubmitContent",
        {
            **PAR,
            "url": PAGE,
            "httpMessage": "SFRUUC8xLjEgMjAwIE9LDQpDb250ZW50LVR5cGU6IHRleHQvaHRtbA0K"
            "Q29udGVudC1MZW5ndGg6IDINCg0KaGk=",
            "structuredData": "",
            "dynamicServing": 0,
        },
    ),
    (
        "remove_blocked_url",
        SU,
        "POST",
        "RemoveBlockedUrl",
        {**PAR, "blockedUrl": {"__type": "BlockedUrl:#Microsoft.Bing.Webmaster.Api", **ENTRY}},
    ),
    (
        "remove_site_role",
        {**S, "user_email": "someone@example.com"},
        "POST",
        "RemoveSiteRole",
        {**PAR, "siteRole": {"__type": "SiteRoles:#Microsoft.Bing.Webmaster.Api", **ENTRY}},
    ),
    (
        "remove_country_region_settings",
        {**S, "country_code": "US"},
        "POST",
        "RemoveCountryRegionSettings",
        {
            **PAR,
            "settings": {
                "__type": "CountryRegionSettings:#Microsoft.Bing.Webmaster.Api",
                **ENTRY,
            },
        },
    ),
]

# Writes that send a new data contract: the fields that matter, without the date.
CONTRACT_WRITES: List[Tuple[str, Dict[str, Any], str, str, Dict[str, Any]]] = [
    (
        "add_blocked_url",
        {**SU, "request_type": "FullRemoval", "block_type": "Directory"},
        "AddBlockedUrl",
        "blockedUrl",
        {"Url": PAGE, "EntityType": 1, "RequestType": 1},
    ),
    (
        "add_country_region_settings",
        {**S, "country_code": "us"},
        "AddCountryRegionSettings",
        "settings",
        {"TwoLetterIsoCountryCode": "us", "Type": 2, "Url": SITE},
    ),
    (
        "submit_site_move",
        {"old_site_url": SITE, "new_site_url": OTHER},
        "SubmitSiteMove",
        "settings",
        {"SourceUrl": SITE, "TargetUrl": OTHER, "MoveType": 1, "MoveScope": 0},
    ),
    (
        "update_crawl_settings",
        {**S, "crawl_rate": 5},
        "SaveCrawlSettings",
        "crawlSettings",
        {"CrawlRate": [5] * 24},
    ),
]


async def test_every_tool_is_covered() -> None:
    covered = {case[0] for case in READS + WRITES} | {case[0] for case in CONTRACT_WRITES}
    assert covered == {tool.name for tool in await server.mcp.list_tools()}
    assert len(covered) == 60


@pytest.mark.parametrize("case", READS + WRITES, ids=lambda case: str(case[0]))
async def test_tool_request(
    case: Case, requests: List[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    name, arguments, method, endpoint, sent = case

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return answer(request)

    stub(monkeypatch, handler)
    # call_tool also checks the result against the tool's declared return type.
    await server.mcp.call_tool(name, arguments)

    last = requests[-1]
    assert last.method == method
    assert last.url.path.endswith(f"/{endpoint}")
    query = dict(last.url.params)
    assert query.pop("apikey") == KEY
    assert (query if method == "GET" else json.loads(last.content)) == sent


@pytest.mark.parametrize("case", CONTRACT_WRITES, ids=lambda case: str(case[0]))
async def test_contract_write(
    case: Tuple[str, Dict[str, Any], str, str, Dict[str, Any]],
    requests: List[httpx.Request],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name, arguments, endpoint, field, expected = case

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return answer(request)

    stub(monkeypatch, handler)
    await server.mcp.call_tool(name, arguments)

    assert requests[-1].url.path.endswith(f"/{endpoint}")
    contract = json.loads(requests[-1].content)[field]
    assert next(iter(contract)) == "__type"
    assert expected.items() <= contract.items()


@pytest.mark.parametrize("name", ["get_keyword_data", "get_url_info", "get_url_traffic_info"])
async def test_null_object_response(
    name: str, requests: List[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    stub(monkeypatch, lambda request: httpx.Response(200, json={"d": None}))
    await server.mcp.call_tool(name, {"query": "q"} if name == "get_keyword_data" else SU)


async def test_remove_of_missing_entry_sends_no_write(
    requests: List[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"d": []})

    stub(monkeypatch, handler)
    with pytest.raises(Exception, match="Nothing to remove"):
        await server.mcp.call_tool("remove_blocked_url", SU)
    assert [request.method for request in requests] == ["GET"]


def raise_connect_error(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(f"cannot reach {request.url}", request=request)


def raise_timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout(f"timed out on {request.url}", request=request)


FAILURES: Dict[str, Handler] = {
    "status": lambda request: httpx.Response(400, text=f"bad request: {request.url}"),
    "not-json": lambda request: httpx.Response(200, text=str(request.url)),
    "connect": raise_connect_error,
    "timeout": raise_timeout,
}


@pytest.mark.parametrize("failure", FAILURES)
async def test_api_key_stays_out_of_errors_and_logs(
    failure: str,
    requests: List[httpx.Request],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    stub(monkeypatch, FAILURES[failure])

    with pytest.raises(Exception) as raised:
        await server.mcp.call_tool("get_sites", {})

    # The SDK hides unexpected exceptions; ours must still say what went wrong.
    assert "GetUserSites" in str(raised.value)
    assert KEY not in str(raised.value)
    assert KEY not in caplog.text


async def test_api_key_is_not_logged_on_success(
    requests: List[httpx.Request],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    stub(monkeypatch, answer)
    await server.mcp.call_tool("get_sites", {})
    assert KEY not in caplog.text


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("/Date(1786830532000)/", "2026-08-15T21:48:52+00:00"),
        ("/Date(1786830532000-0700)/", "2026-08-15T14:48:52-07:00"),
        ("/Date(-62135568000000-0800)/", None),  # DateTime.MinValue: "never"
        ("not a date", "not a date"),
    ],
)
async def test_dotnet_dates_become_iso_8601(
    raw: str, expected: Optional[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    stub(monkeypatch, lambda request: httpx.Response(200, json={"d": [{"Date": raw}]}))
    assert await server.api._make_request("GetCrawlStats") == [{"Date": expected}]


@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_both_protocol_eras(mode: str, monkeypatch: pytest.MonkeyPatch) -> None:
    stub(monkeypatch, FAILURES["status"])
    async with Client(server.mcp, mode=mode) as client:
        assert client.server_info.version == server.__version__
        assert (client.protocol_version == "2026-07-28") == (mode == "auto")
        assert (await client.list_tools()).tools
        result = await client.call_tool("get_sites", {})
    assert result.is_error
    assert "API error 400 from GetUserSites" in result.content[0].text
    assert KEY not in result.content[0].text


@pytest.mark.skipif(not shutil.which("node") or sys.version_info < (3, 11), reason="needs tomllib")
def test_launcher_reads_the_pyproject_dependencies() -> None:
    import tomllib

    script = "process.stdout.write(JSON.stringify(require('./run.js').readDependencies()))"
    output = subprocess.run(
        ["node", "-e", script], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert json.loads(output) == project["dependencies"]
