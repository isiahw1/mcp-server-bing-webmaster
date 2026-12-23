"""
MCP Server for Bing Webmaster Tools

An MCP server that provides integration with Bing Webmaster Tools,
enabling site management and analytics through AI assistants.
"""

import base64
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Dict, List, Optional
from urllib.parse import quote

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .version import __version__

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Bing takes the API key as a query parameter, and httpx logs every request URL at
# INFO. MCP clients save this server's stderr to disk, so keep those loggers quiet.
for _noisy_logger in ("httpx", "httpcore"):
    logging.getLogger(_noisy_logger).setLevel(logging.WARNING)

# Initialize MCP server with capabilities
mcp = MCPServer(
    name="mcp-server-bing-webmaster",
    version=__version__,
    instructions="Direct access to Bing Webmaster Tools API with OData compatibility",
)

# API configuration
API_BASE_URL = "https://ssl.bing.com/webmaster/api.svc/json"
API_KEY = os.getenv("BING_WEBMASTER_API_KEY", "")


# .NET date serialization, e.g. "/Date(1786830532000)/" or "/Date(1786830532000-0700)/"
DOTNET_DATE_RE = re.compile(r"/Date\((?P<millis>-?\d+)(?P<offset>[+-]\d{4})?\)/")
# DateTime.MinValue (0001-01-01) is the API's "never" sentinel; any timestamp at or
# below this is that sentinel, whatever timezone offset it is rendered in.
DOTNET_MIN_VALUE_MILLIS = -62135000000000


class BingAPIError(ToolError):
    """A failed Bing API call. The message never contains the API key.

    A ToolError, so the message reaches the client: the SDK hides the text of
    any other exception raised by a tool.
    """


class BingWebmasterAPI:
    """Client for Bing Webmaster Tools API with OData response handling."""

    def __init__(self, api_key: str):
        self.api_key = api_key
        self.base_url = API_BASE_URL
        self._client: Optional[httpx.AsyncClient] = None

    async def _ensure_client(self) -> httpx.AsyncClient:
        """Get or create the persistent HTTP client with connection pooling."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(connect=5.0, read=30.0, write=10.0, pool=5.0),
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            )
        return self._client

    async def _make_request(
        self,
        endpoint: str,
        method: str = "GET",
        json_data: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Make a request to the Bing API and handle OData responses."""
        client = await self._ensure_client()

        headers = {"Content-Type": "application/json; charset=utf-8"}

        # Build URL with httpx params for proper encoding
        # Set apikey AFTER merging caller params to prevent override
        url = f"{self.base_url}/{endpoint}"
        all_params: Dict[str, Any] = dict(params) if params else {}
        all_params["apikey"] = self.api_key

        # httpx exceptions carry the request URL, so none of them may escape.
        try:
            response = await client.request(
                method, url, headers=headers, json=json_data, params=all_params
            )
        except httpx.TimeoutException:
            logger.error("Request timeout for %s", endpoint)
            raise BingAPIError(f"Request to {endpoint} timed out") from None
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            reason = f"{type(exc).__name__}: {self._redact(str(exc))}"
            logger.error("Request failed for %s: %s", endpoint, reason)
            raise BingAPIError(f"Request to {endpoint} failed: {reason}") from None

        if response.status_code != 200:
            logger.error("API error %d for %s", response.status_code, endpoint)
            body = self._redact(response.text)[:1000]
            raise BingAPIError(f"API error {response.status_code} from {endpoint}: {body}")

        try:
            data = response.json()
        except ValueError:
            raise BingAPIError(f"Invalid JSON in the response from {endpoint}") from None

        # Handle OData response format
        if isinstance(data, dict) and "d" in data:
            data = data["d"]
        return self._normalize_dates(data)

    def _normalize_dates(self, data: Any) -> Any:
        """Convert .NET ``/Date(...)/`` strings to ISO 8601.

        The Bing API serializes timestamps as ``/Date(1786830532000)/`` or
        ``/Date(1786830532000-0700)/``. Consumers of this server are language
        models, which read ISO 8601 reliably and .NET epoch strings not at all.
        ``DateTime.MinValue`` is the API's "never" sentinel and becomes ``None``
        rather than a year-1 date that would be reported as fact.
        """
        if isinstance(data, dict):
            return {k: self._normalize_dates(v) for k, v in data.items()}
        if isinstance(data, list):
            return [self._normalize_dates(v) for v in data]
        if isinstance(data, str):
            match = DOTNET_DATE_RE.fullmatch(data)
            if match:
                millis = int(match.group("millis"))
                if millis <= DOTNET_MIN_VALUE_MILLIS:
                    return None
                offset = match.group("offset")
                tz = timezone.utc
                if offset:
                    sign = 1 if offset[0] == "+" else -1
                    tz = timezone(
                        sign * timedelta(hours=int(offset[1:3]), minutes=int(offset[3:5]))
                    )
                return datetime.fromtimestamp(millis / 1000, tz).isoformat()
        return data

    def _redact(self, text: str) -> str:
        """Remove the API key from text that may be shown or logged."""
        if self.api_key:
            for secret in (self.api_key, quote(self.api_key, safe="")):
                text = text.replace(secret, "***")
        return re.sub(r"(?i)apikey=[^&\s\"'<>]+", "apikey=***", text)

    def _ensure_type_field(self, data: Any, type_name: str) -> Any:
        """Ensure __type field is present for MCP compatibility."""
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and "__type" not in item:
                    item["__type"] = f"{type_name}:#Microsoft.Bing.Webmaster.Api"
        elif isinstance(data, dict) and "__type" not in data:
            data["__type"] = f"{type_name}:#Microsoft.Bing.Webmaster.Api"
        return data


# Create global API instance
api = BingWebmasterAPI(API_KEY)


# Request-object helpers. Bing's IWebmasterApi takes data contracts for several
# operations; WCF wants "__type" first and enums as integers.
BLOCK_ENTITY_TYPES = {"Page": 0, "Directory": 1}
BLOCK_REQUEST_TYPES = {"CacheOnly": 0, "FullRemoval": 1}
COUNTRY_SETTING_TYPES = {"Page": 0, "Directory": 1, "Domain": 2, "Subdomain": 3}
SITE_MOVE_TYPES = {"Local": 0, "Global": 1}
SITE_MOVE_SCOPES = {"Domain": 0, "Host": 1, "Directory": 2}


def _contract(type_name: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    rest = {key: value for key, value in fields.items() if key != "__type"}
    return {"__type": f"{type_name}:#Microsoft.Bing.Webmaster.Api", **rest}


def _enum(value: str, choices: Dict[str, int], label: str) -> int:
    for name, number in choices.items():
        if name.lower() == value.lower():
            return number
    raise ToolError(f"{label} must be one of: {', '.join(choices)}")


def _dotnet_now() -> str:
    return f"/Date({int(time.time() * 1000)})/"


def _date_window(start_date: str, end_date: str) -> Dict[str, str]:
    """Date range for the keyword endpoints, defaulting to the last 90 days."""
    now = datetime.now(timezone.utc)
    return {
        "startDate": start_date or (now - timedelta(days=90)).strftime("%Y-%m-%d"),
        "endDate": end_date or now.strftime("%Y-%m-%d"),
    }


async def _find_entries(
    endpoint: str, params: Dict[str, Any], field: str, value: str
) -> List[Dict[str, Any]]:
    """Return the existing entries whose field matches, to pass back to a remove call."""
    entries = await api._make_request(endpoint, params=params) or []
    matches = [e for e in entries if str(e.get(field, "")).lower() == value.lower()]
    if not matches:
        raise ToolError(f"Nothing to remove: {endpoint} has no entry matching {value}")
    return matches


# Site Management Tools
@mcp.tool(
    name="get_sites",
    description="Retrieve all sites in the user's Bing Webmaster Tools account",
)
async def get_sites() -> List[Dict[str, Any]]:
    """
    Retrieve all sites in the user's Bing Webmaster Tools account.

    Returns:
        List of sites with their details including URL, verification status, etc.
    """
    sites = await api._make_request("GetUserSites")
    return api._ensure_type_field(sites, "Site")


@mcp.tool(name="add_site", description="Add a new site to Bing Webmaster Tools")
async def add_site(site_url: Annotated[str, "The URL of the site to add"]) -> Dict[str, str]:
    """
    Add a new site to Bing Webmaster Tools.

    Args:
        site_url: The URL of the site to add

    Returns:
        Success message
    """
    await api._make_request("AddSite", "POST", {"siteUrl": site_url})
    return {"message": f"Site {site_url} added successfully"}


@mcp.tool(name="verify_site", description="Attempt to verify ownership of a site")
async def verify_site(site_url: Annotated[str, "The URL of the site to verify"]) -> Dict[str, Any]:
    """
    Attempt to verify ownership of a site.

    Args:
        site_url: The URL of the site to verify

    Returns:
        Verification result
    """
    result = await api._make_request("VerifySite", "POST", {"siteUrl": site_url})
    return {"verified": result, "site_url": site_url}


@mcp.tool(name="remove_site", description="Remove a site from Bing Webmaster Tools")
async def remove_site(site_url: Annotated[str, "The URL of the site to remove"]) -> Dict[str, str]:
    """
    Remove a site from Bing Webmaster Tools.

    Args:
        site_url: The URL of the site to remove

    Returns:
        Success message
    """
    await api._make_request("RemoveSite", "POST", {"siteUrl": site_url})
    return {"message": f"Site {site_url} removed successfully"}


# Traffic Analysis Tools
@mcp.tool(
    name="get_query_stats",
    description="Get detailed traffic statistics for top queries.",
)
async def get_query_stats(site_url: Annotated[str, "The URL of the site"]) -> List[Dict[str, Any]]:
    """
    Get detailed traffic statistics for top queries.

    Args:
        site_url: The URL of the site

    Returns:
        List of query statistics with clicks, impressions, CTR, and position
    """
    stats = await api._make_request("GetQueryStats", params={"siteUrl": site_url})
    return api._ensure_type_field(stats, "QueryStats")


@mcp.tool(name="get_page_stats", description="Get traffic statistics for top pages.")
async def get_page_stats(site_url: Annotated[str, "The URL of the site"]) -> List[Dict[str, Any]]:
    """
    Get traffic statistics for top pages.

    Args:
        site_url: The URL of the site

    Returns:
        List of page statistics
    """
    stats = await api._make_request("GetPageStats", params={"siteUrl": site_url})
    return api._ensure_type_field(stats, "PageStats")


@mcp.tool(
    name="get_rank_and_traffic_stats",
    description="Get overall ranking and traffic statistics.",
)
async def get_rank_and_traffic_stats(
    site_url: Annotated[str, "The URL of the site"],
) -> List[Dict[str, Any]]:
    """
    Get overall ranking and traffic statistics.

    Args:
        site_url: The URL of the site

    Returns:
        Overall site statistics
    """
    stats = await api._make_request("GetRankAndTrafficStats", params={"siteUrl": site_url})
    return api._ensure_type_field(stats, "RankAndTrafficStats")


# Crawling Tools
@mcp.tool(name="get_crawl_stats", description="Retrieve crawl statistics for a specific site.")
async def get_crawl_stats(site_url: Annotated[str, "The URL of the site"]) -> List[Dict[str, Any]]:
    """
    Retrieve crawl statistics for a specific site.

    Args:
        site_url: The URL of the site

    Returns:
        List of daily crawl statistics
    """
    stats = await api._make_request("GetCrawlStats", params={"siteUrl": site_url})
    return api._ensure_type_field(stats, "CrawlStats")


@mcp.tool(name="get_crawl_issues", description="Get crawl issues and errors for a site.")
async def get_crawl_issues(site_url: Annotated[str, "The URL of the site"]) -> List[Dict[str, Any]]:
    """
    Get crawl issues and errors for a site.

    Args:
        site_url: The URL of the site

    Returns:
        List of crawl issues
    """
    issues = await api._make_request("GetCrawlIssues", params={"siteUrl": site_url})
    return api._ensure_type_field(issues, "CrawlIssue")


# URL Submission Tools
@mcp.tool(name="submit_url", description="Submit a single URL for indexing.")
async def submit_url(
    site_url: Annotated[str, "The URL of the site"],
    url: Annotated[str, "The specific URL to submit"],
) -> Dict[str, str]:
    """
    Submit a single URL for indexing.

    Args:
        site_url: The URL of the site
        url: The specific URL to submit

    Returns:
        Success message
    """
    await api._make_request("SubmitUrl", "POST", {"siteUrl": site_url, "url": url})
    return {"message": f"URL {url} submitted successfully"}


@mcp.tool(name="submit_url_batch", description="Submit multiple URLs for indexing.")
async def submit_url_batch(
    site_url: Annotated[str, "The URL of the site"], urls: List[str]
) -> Dict[str, Any]:
    """
    Submit multiple URLs for indexing.

    Args:
        site_url: The URL of the site
        urls: List of URLs to submit

    Returns:
        Submission result
    """
    result = await api._make_request(
        "SubmitUrlBatch", "POST", {"siteUrl": site_url, "urlList": urls}
    )
    return {"message": f"Submitted {len(urls)} URLs", "result": result}


@mcp.tool(
    name="get_url_submission_quota",
    description="Get information about URL submission quota and usage.",
)
async def get_url_submission_quota(
    site_url: Annotated[str, "The URL of the site"],
) -> Dict[str, Any]:
    """
    Get information about URL submission quota and usage.

    Args:
        site_url: The URL of the site

    Returns:
        Quota information
    """
    quota = await api._make_request("GetUrlSubmissionQuota", params={"siteUrl": site_url})
    return api._ensure_type_field(quota, "UrlSubmissionQuota")


# Sitemap Tools


@mcp.tool(name="submit_sitemap", description="Submit a sitemap to Bing.")
async def submit_sitemap(
    site_url: Annotated[str, "The URL of the site"],
    sitemap_url: Annotated[str, "The URL of the sitemap"],
) -> Dict[str, str]:
    """
    Submit a sitemap to Bing.

    Args:
        site_url: The URL of the site
        sitemap_url: The URL of the sitemap

    Returns:
        Success message
    """
    await api._make_request("SubmitFeed", "POST", {"siteUrl": site_url, "feedUrl": sitemap_url})
    return {"message": f"Sitemap {sitemap_url} submitted successfully"}


@mcp.tool(name="remove_sitemap", description="Remove a sitemap from Bing.")
async def remove_sitemap(
    site_url: Annotated[str, "The URL of the site"],
    sitemap_url: Annotated[str, "The URL of the sitemap to remove"],
) -> Dict[str, str]:
    """
    Remove a sitemap from Bing.

    Args:
        site_url: The URL of the site
        sitemap_url: The URL of the sitemap to remove

    Returns:
        Success message
    """
    await api._make_request("RemoveFeed", "POST", {"siteUrl": site_url, "feedUrl": sitemap_url})
    return {"message": f"Sitemap {sitemap_url} removed successfully"}


# Keyword Analysis Tools
@mcp.tool(
    name="get_keyword_data",
    description="Get impressions for a keyword across all of Bing (not specific to a site).",
)
async def get_keyword_data(
    query: Annotated[str, "The keyword/query to analyze"],
    country: Annotated[str, "Two-letter country code, e.g. 'us'. Empty for all"] = "",
    language: Annotated[str, "Language tag, e.g. 'en-US'. Empty for all"] = "",
    start_date: Annotated[str, "Start date YYYY-MM-DD (default: 90 days ago)"] = "",
    end_date: Annotated[str, "End date YYYY-MM-DD (default: today)"] = "",
) -> Optional[Dict[str, Any]]:
    """Get keyword impressions for a date range."""
    data = await api._make_request(
        "GetKeyword",
        params={
            "q": query,
            "country": country,
            "language": language,
            **_date_window(start_date, end_date),
        },
    )
    return api._ensure_type_field(data, "Keyword")


@mcp.tool(
    name="get_related_keywords",
    description="Get keywords related to a query across all of Bing (not specific to a site).",
)
async def get_related_keywords(
    query: Annotated[str, "The base keyword/query"],
    country: Annotated[str, "Two-letter country code, e.g. 'us'. Empty for all"] = "",
    language: Annotated[str, "Language tag, e.g. 'en-US'. Empty for all"] = "",
    start_date: Annotated[str, "Start date YYYY-MM-DD (default: 90 days ago)"] = "",
    end_date: Annotated[str, "End date YYYY-MM-DD (default: today)"] = "",
) -> List[Dict[str, Any]]:
    """Get related keywords for a date range."""
    keywords = await api._make_request(
        "GetRelatedKeywords",
        params={
            "q": query,
            "country": country,
            "language": language,
            **_date_window(start_date, end_date),
        },
    )
    return api._ensure_type_field(keywords, "Keyword")


# Link Analysis Tools
@mcp.tool(name="get_link_counts", description="Get inbound link counts for a site.")
async def get_link_counts(
    site_url: Annotated[str, "The URL of the site"],
    page: Annotated[int, "Page number of results, starting at 0"] = 0,
) -> Dict[str, Any]:
    """Get inbound link counts for a site."""
    counts = await api._make_request("GetLinkCounts", params={"siteUrl": site_url, "page": page})
    return api._ensure_type_field(counts, "LinkCounts")


@mcp.tool(name="get_url_links", description="Get inbound links for specific site URL.")
async def get_url_links(
    site_url: Annotated[str, "The URL of the site"],
    link: Annotated[str, "Specific link to retrieve details for"],
    page: Annotated[int, "Page number of results"] = 0,
) -> Optional[Dict[str, Any]]:
    """
    Get inbound links for specific site URL.

    Args:
        site_url: The URL of the site
        link: Specific link to retrieve details for
        page: Page number of results (default: 0)

    Returns:
        LinkDetails object with inbound link information
    """
    details = await api._make_request(
        "GetUrlLinks", params={"siteUrl": site_url, "link": link, "page": page}
    )
    return api._ensure_type_field(details, "LinkDetails")


# Content Blocking Tools
@mcp.tool(name="get_blocked_urls", description="Get list of blocked URLs for a site.")
async def get_blocked_urls(site_url: Annotated[str, "The URL of the site"]) -> List[Dict[str, Any]]:
    """
    Get list of blocked URLs for a site.

    Args:
        site_url: The URL of the site

    Returns:
        List of blocked URLs
    """
    urls = await api._make_request("GetBlockedUrls", params={"siteUrl": site_url})
    return api._ensure_type_field(urls, "BlockedUrl")


@mcp.tool(name="add_blocked_url", description="Block a URL or directory from Bing search results.")
async def add_blocked_url(
    site_url: Annotated[str, "The URL of the site"],
    url: Annotated[str, "The URL or directory to block"],
    request_type: Annotated[
        str, "CacheOnly (remove cached copy) or FullRemoval (remove from results)"
    ],
    block_type: Annotated[str, "Page or Directory"] = "Page",
) -> Dict[str, str]:
    """Block a page or directory."""
    blocked = _contract(
        "BlockedUrl",
        {
            "Date": _dotnet_now(),
            "DaysToExpire": 0,
            "EntityType": _enum(block_type, BLOCK_ENTITY_TYPES, "block_type"),
            "RequestType": _enum(request_type, BLOCK_REQUEST_TYPES, "request_type"),
            "Url": url,
        },
    )
    await api._make_request("AddBlockedUrl", "POST", {"siteUrl": site_url, "blockedUrl": blocked})
    return {"message": f"URL {url} blocked successfully"}


@mcp.tool(name="remove_blocked_url", description="Remove a URL from the blocked list.")
async def remove_blocked_url(
    site_url: Annotated[str, "The URL of the site"],
    url: Annotated[str, "The blocked URL to remove, as get_blocked_urls lists it"],
) -> Dict[str, str]:
    """Unblock a URL."""
    for entry in await _find_entries("GetBlockedUrls", {"siteUrl": site_url}, "Url", url):
        await api._make_request(
            "RemoveBlockedUrl",
            "POST",
            {"siteUrl": site_url, "blockedUrl": _contract("BlockedUrl", entry)},
        )
    return {"message": f"URL {url} unblocked successfully"}


# Advanced Query and Page Statistics
@mcp.tool(
    name="get_query_page_stats",
    description="Get detailed traffic statistics for a specific query.",
)
async def get_query_page_stats(
    site_url: Annotated[str, "The URL of the site"],
    query: Annotated[str, "The search query to analyze"],
) -> List[Dict[str, Any]]:
    """
    Get detailed traffic statistics for a specific query.

    Args:
        site_url: The URL of the site
        query: The search query to analyze

    Returns:
        List of page statistics for the given query
    """
    stats = await api._make_request(
        "GetQueryPageStats", params={"siteUrl": site_url, "query": query}
    )
    return api._ensure_type_field(stats, "QueryPageStats")


@mcp.tool(
    name="get_query_page_detail_stats",
    description="Get detailed statistics for a specific query and page combination.",
)
async def get_query_page_detail_stats(
    site_url: Annotated[str, "The URL of the site"],
    query: Annotated[str, "The search query"],
    page: Annotated[str, "The specific page URL"],
) -> List[Dict[str, Any]]:
    """
    Get detailed statistics for a specific query and page combination.

    Args:
        site_url: The URL of the site
        query: The search query
        page: The specific page URL

    Returns:
        Detailed statistics for the query-page combination
    """
    stats = await api._make_request(
        "GetQueryPageDetailStats",
        params={"siteUrl": site_url, "query": query, "page": page},
    )
    return api._ensure_type_field(stats, "DetailedQueryStats")


# URL Information and Analysis
@mcp.tool(
    name="get_url_info",
    description="Get detailed index information for a specific URL.",
)
async def get_url_info(
    site_url: Annotated[str, "The URL of the site"],
    url: Annotated[str, "The specific URL to check"],
) -> Optional[Dict[str, Any]]:
    """
    Get detailed index information for a specific URL.

    Args:
        site_url: The URL of the site
        url: The specific URL to check

    Returns:
        Detailed information about the URL's index status
    """
    info = await api._make_request("GetUrlInfo", params={"siteUrl": site_url, "url": url})
    return api._ensure_type_field(info, "UrlInfo")


# Content Submission
@mcp.tool(
    name="submit_content",
    description="Submit page content directly to Bing without crawling.",
)
async def submit_content(
    site_url: Annotated[str, "The URL of the site"],
    url: Annotated[str, "The URL of the content"],
    content: Annotated[str, "The HTML content to submit"],
    content_type: Annotated[str, "MIME type of the content"] = "text/html; charset=utf-8",
    structured_data: Annotated[str, "Structured data for the page, if any"] = "",
    dynamic_serving: Annotated[
        int, "0 none, 1 desktop, 2 mobile, 3 AMP, 4 tablet, 5 non-visual browser"
    ] = 0,
) -> Dict[str, str]:
    """Submit a page as the base64-encoded HTTP response that Bing expects."""
    body = content.encode("utf-8")
    head = f"HTTP/1.1 200 OK\r\nContent-Type: {content_type}\r\nContent-Length: {len(body)}\r\n\r\n"
    await api._make_request(
        "SubmitContent",
        "POST",
        {
            "siteUrl": site_url,
            "url": url,
            "httpMessage": base64.b64encode(head.encode("utf-8") + body).decode("ascii"),
            "structuredData": base64.b64encode(structured_data.encode("utf-8")).decode("ascii"),
            "dynamicServing": dynamic_serving,
        },
    )
    return {"message": f"Content for {url} submitted successfully"}


# Keyword Analysis
@mcp.tool(
    name="get_keyword_stats",
    description="Get historical statistics for a keyword across all of Bing (not specific to a site).",
)
async def get_keyword_stats(
    query: Annotated[str, "The keyword/query to analyze"],
    country: Annotated[str, "Two-letter country code, e.g. 'us'. Empty for all"] = "",
    language: Annotated[str, "Language tag, e.g. 'en-US'. Empty for all"] = "",
) -> List[Dict[str, Any]]:
    """Get historical keyword statistics."""
    stats = await api._make_request(
        "GetKeywordStats", params={"q": query, "country": country, "language": language}
    )
    return api._ensure_type_field(stats, "KeywordStats")


# Connected Pages Management
@mcp.tool(name="add_connected_page", description="Add a page that has a link to your website.")
async def add_connected_page(
    site_url: Annotated[str, "The URL of your site"],
    connected_url: Annotated[str, "The URL of the page linking to your site"],
) -> Dict[str, str]:
    """Add a page that links to your website."""
    await api._make_request(
        "AddConnectedPage", "POST", {"siteUrl": site_url, "masterUrl": connected_url}
    )
    return {"message": f"Connected page {connected_url} added successfully"}


# Deep Link Management
@mcp.tool(name="get_deep_link_blocks", description="Get list of blocked deep links.")
async def get_deep_link_blocks(
    site_url: Annotated[str, "The URL of the site"],
) -> List[Dict[str, Any]]:
    """
    Get list of blocked deep links.

    Args:
        site_url: The URL of the site

    Returns:
        List of blocked deep links
    """
    blocks = await api._make_request("GetDeepLinkBlocks", params={"siteUrl": site_url})
    return api._ensure_type_field(blocks, "DeepLinkBlock")


@mcp.tool(name="add_deep_link_block", description="Block a deep link from a search result.")
async def add_deep_link_block(
    site_url: Annotated[str, "The URL of the site"],
    market: Annotated[str, "Market code, e.g. 'en-US'"],
    search_url: Annotated[str, "The search result URL that shows the deep link"],
    deep_link_url: Annotated[str, "The deep link to block"],
) -> Dict[str, str]:
    """Block a deep link."""
    await api._make_request(
        "AddDeepLinkBlock",
        "POST",
        {
            "siteUrl": site_url,
            "market": market,
            "searchUrl": search_url,
            "deepLinkUrl": deep_link_url,
        },
    )
    return {"message": f"Deep link block for {deep_link_url} added successfully"}


# URL Query Parameters
@mcp.tool(
    name="get_query_parameters",
    description="Get URL normalization parameters. Note: May require special permissions.",
)
async def get_query_parameters(
    site_url: Annotated[str, "The URL of the site"],
) -> List[Dict[str, Any]]:
    """
    Get URL normalization parameters.

    Args:
        site_url: The URL of the site

    Returns:
        List of query parameters used for URL normalization
    """
    params = await api._make_request("GetQueryParameters", params={"siteUrl": site_url})
    return api._ensure_type_field(params, "QueryParameter")


@mcp.tool(name="add_query_parameter", description="Add URL normalization parameter.")
async def add_query_parameter(
    site_url: Annotated[str, "The URL of the site"],
    parameter: Annotated[str, "The query parameter to normalize"],
) -> Dict[str, str]:
    """Add a URL normalization parameter."""
    await api._make_request(
        "AddQueryParameter", "POST", {"siteUrl": site_url, "queryParameter": parameter}
    )
    return {"message": f"Query parameter {parameter} added successfully"}


# Site Roles Management
@mcp.tool(name="get_site_roles", description="Get list of users with access to the site.")
async def get_site_roles(
    site_url: Annotated[str, "The URL of the site"],
    include_all_subdomains: Annotated[bool, "Also list roles on subdomains"] = False,
) -> List[Dict[str, Any]]:
    """Get the users with access to the site."""
    roles = await api._make_request(
        "GetSiteRoles",
        params={
            "siteUrl": site_url,
            "includeAllSubdomains": str(include_all_subdomains).lower(),
        },
    )
    return api._ensure_type_field(roles, "SiteRoles")


@mcp.tool(name="add_site_roles", description="Delegate site access to another user.")
async def add_site_roles(
    site_url: Annotated[str, "The URL of the site"],
    user_email: Annotated[str, "Email of the user to grant access"],
    authentication_code: Annotated[str, "The user's authentication code from Bing Webmaster Tools"],
    delegated_url: Annotated[str, "URL to delegate (default: the whole site)"] = "",
    is_administrator: Annotated[bool, "Grant administrator access"] = False,
    is_read_only: Annotated[bool, "Grant read-only access"] = True,
) -> Dict[str, str]:
    """Delegate site access."""
    await api._make_request(
        "AddSiteRoles",
        "POST",
        {
            "siteUrl": site_url,
            "delegatedUrl": delegated_url or site_url,
            "userEmail": user_email,
            "authenticationCode": authentication_code,
            "isAdministrator": is_administrator,
            "isReadOnly": is_read_only,
        },
    )
    return {"message": f"Access granted to {user_email} successfully"}


# Feed/Sitemap Management Enhancement
@mcp.tool(name="get_feeds", description="Get all RSS/Atom feeds for a site.")
async def get_feeds(site_url: Annotated[str, "The URL of the site"]) -> List[Dict[str, Any]]:
    """
    Get all RSS/Atom feeds for a site.

    Args:
        site_url: The URL of the site

    Returns:
        List of feeds
    """
    feeds = await api._make_request("GetFeeds", params={"siteUrl": site_url})
    return api._ensure_type_field(feeds, "Feed")


# Content Submission Quota
@mcp.tool(
    name="get_content_submission_quota",
    description="Get content submission quota information.",
)
async def get_content_submission_quota(
    site_url: Annotated[str, "The URL of the site"],
) -> Dict[str, Any]:
    """
    Get content submission quota information.

    Args:
        site_url: The URL of the site

    Returns:
        Content submission quota details
    """
    quota = await api._make_request("GetContentSubmissionQuota", params={"siteUrl": site_url})
    return api._ensure_type_field(quota, "ContentSubmissionQuota")


# Traffic Information
@mcp.tool(
    name="get_url_traffic_info",
    description="Get traffic information for one URL.",
)
async def get_url_traffic_info(
    site_url: Annotated[str, "The URL of the site"],
    url: Annotated[str, "The page URL"],
) -> Optional[Dict[str, Any]]:
    """Get traffic information for one URL."""
    traffic_info = await api._make_request(
        "GetUrlTrafficInfo", params={"siteUrl": site_url, "url": url}
    )
    return api._ensure_type_field(traffic_info, "UrlTrafficInfo")


# Crawl Settings Management
@mcp.tool(name="get_crawl_settings", description="Get crawl settings for a site.")
async def get_crawl_settings(site_url: Annotated[str, "The URL of the site"]) -> Dict[str, Any]:
    """
    Get crawl settings for a site.

    Args:
        site_url: The URL of the site

    Returns:
        Crawl settings configuration
    """
    settings = await api._make_request("GetCrawlSettings", params={"siteUrl": site_url})
    return api._ensure_type_field(settings, "CrawlSettings")


@mcp.tool(name="update_crawl_settings", description="Update crawl settings for a site.")
async def update_crawl_settings(
    site_url: Annotated[str, "The URL of the site"],
    crawl_rate: Annotated[Optional[int], "One rate, 1 (slow) to 10 (fast), for every hour"] = None,
    hourly_crawl_rates: Annotated[
        Optional[List[int]], "24 rates, one per hour; use instead of crawl_rate"
    ] = None,
    crawl_boost_enabled: Annotated[Optional[bool], "Turn crawl boost on or off"] = None,
) -> Dict[str, str]:
    """Change the site's crawl settings, keeping the ones not given."""
    if crawl_rate is not None and hourly_crawl_rates is not None:
        raise ToolError("Give crawl_rate or hourly_crawl_rates, not both")
    rates = [crawl_rate] * 24 if crawl_rate is not None else hourly_crawl_rates
    if rates is not None and (len(rates) != 24 or not all(1 <= r <= 10 for r in rates)):
        raise ToolError("Crawl rates must be 24 values from 1 to 10")
    if rates is None and crawl_boost_enabled is None:
        raise ToolError("Nothing to change")

    current = await api._make_request("GetCrawlSettings", params={"siteUrl": site_url})
    settings = _contract("CrawlSettings", current or {})
    if rates is not None:
        settings["CrawlRate"] = rates
    if crawl_boost_enabled is not None:
        settings["CrawlBoostEnabled"] = crawl_boost_enabled

    await api._make_request(
        "SaveCrawlSettings", "POST", {"siteUrl": site_url, "crawlSettings": settings}
    )
    return {"message": "Crawl settings updated successfully"}


# Country/Region Settings
@mcp.tool(
    name="get_country_region_settings",
    description="Get country/region targeting settings. Note: May require special permissions.",
)
async def get_country_region_settings(
    site_url: Annotated[str, "The URL of the site"],
) -> List[Dict[str, Any]]:
    """
    Get country/region targeting settings.

    Args:
        site_url: The URL of the site

    Returns:
        List of country/region settings
    """
    settings = await api._make_request("GetCountryRegionSettings", params={"siteUrl": site_url})
    return api._ensure_type_field(settings, "CountryRegionSettings")


@mcp.tool(
    name="add_country_region_settings",
    description="Add country/region targeting settings.",
)
async def add_country_region_settings(
    site_url: Annotated[str, "The URL of the site"],
    country_code: Annotated[str, "Two-letter ISO country code"],
    url: Annotated[str, "URL the setting applies to (default: the site)"] = "",
    settings_type: Annotated[str, "Page, Directory, Domain or Subdomain"] = "Domain",
) -> Dict[str, str]:
    """Target a URL at a country."""
    settings = _contract(
        "CountryRegionSettings",
        {
            "Date": _dotnet_now(),
            "TwoLetterIsoCountryCode": country_code,
            "Type": _enum(settings_type, COUNTRY_SETTING_TYPES, "settings_type"),
            "Url": url or site_url,
        },
    )
    await api._make_request(
        "AddCountryRegionSettings", "POST", {"siteUrl": site_url, "settings": settings}
    )
    return {"message": "Country/region settings added successfully"}


# Remove Methods
@mcp.tool(name="remove_query_parameter", description="Remove a URL normalization parameter.")
async def remove_query_parameter(
    site_url: Annotated[str, "The URL of the site"],
    parameter: Annotated[str, "The query parameter to remove"],
) -> Dict[str, str]:
    """Remove a URL normalization parameter."""
    await api._make_request(
        "RemoveQueryParameter", "POST", {"siteUrl": site_url, "queryParameter": parameter}
    )
    return {"message": f"Query parameter {parameter} removed successfully"}


@mcp.tool(name="remove_deep_link_block", description="Remove a deep link block.")
async def remove_deep_link_block(
    site_url: Annotated[str, "The URL of the site"],
    market: Annotated[str, "Market code of the block, e.g. 'en-US'"],
    search_url: Annotated[str, "The search result URL of the block"],
    deep_link_url: Annotated[str, "The blocked deep link"],
) -> Dict[str, str]:
    """Remove a deep link block."""
    await api._make_request(
        "RemoveDeepLinkBlock",
        "POST",
        {
            "siteUrl": site_url,
            "market": market,
            "searchUrl": search_url,
            "deepLinkUrl": deep_link_url,
        },
    )
    return {"message": f"Deep link block for {deep_link_url} removed successfully"}


# Page Preview Block Management
@mcp.tool(
    name="add_page_preview_block",
    description="Add a page preview block to prevent rich snippets.",
)
async def add_page_preview_block(
    site_url: Annotated[str, "The URL of the site"],
    block_url: Annotated[str, "URL to block"],
    reason: Annotated[int, "Bing BlockReason number; Microsoft does not document the values"] = 0,
) -> Dict[str, str]:
    """Block the page preview for a URL."""
    await api._make_request(
        "AddPagePreviewBlock",
        "POST",
        {"siteUrl": site_url, "url": block_url, "reason": reason},
    )
    return {"message": f"Page preview block for {block_url} added successfully"}


@mcp.tool(
    name="get_active_page_preview_blocks",
    description="Get list of active page preview blocks.",
)
async def get_active_page_preview_blocks(
    site_url: Annotated[str, "The URL of the site"],
) -> List[Dict[str, Any]]:
    """
    Get list of active page preview blocks.

    Args:
        site_url: The URL of the site

    Returns:
        List of active page preview blocks
    """
    blocks = await api._make_request("GetActivePagePreviewBlocks", params={"siteUrl": site_url})
    return api._ensure_type_field(blocks, "PagePreviewBlock")


@mcp.tool(name="remove_page_preview_block", description="Remove a page preview block.")
async def remove_page_preview_block(
    site_url: Annotated[str, "The URL of the site"],
    block_url: Annotated[str, "URL to unblock"],
) -> Dict[str, str]:
    """Remove a page preview block."""
    await api._make_request(
        "RemovePagePreviewBlock", "POST", {"siteUrl": site_url, "url": block_url}
    )
    return {"message": f"Page preview block for {block_url} removed successfully"}


# Query Parameter Management Enhancement
@mcp.tool(
    name="enable_disable_query_parameter",
    description="Enable or disable a URL query parameter.",
)
async def enable_disable_query_parameter(
    site_url: Annotated[str, "The URL of the site"],
    parameter: Annotated[str, "The query parameter"],
    enabled: Annotated[bool, "Whether to enable or disable"],
) -> Dict[str, str]:
    """Enable or disable a URL query parameter."""
    await api._make_request(
        "EnableDisableQueryParameter",
        "POST",
        {"siteUrl": site_url, "queryParameter": parameter, "isEnabled": enabled},
    )
    status = "enabled" if enabled else "disabled"
    return {"message": f"Query parameter {parameter} {status} successfully"}


# URL Fetching Tools
@mcp.tool(name="fetch_url", description="Request Bing to fetch/crawl a specific URL.")
async def fetch_url(
    site_url: Annotated[str, "The URL of the site"],
    url: Annotated[str, "The specific URL to fetch"],
) -> Dict[str, str]:
    """
    Request Bing to fetch/crawl a specific URL.

    Args:
        site_url: The URL of the site
        url: The specific URL to fetch

    Returns:
        Success message
    """
    await api._make_request("FetchUrl", "POST", {"siteUrl": site_url, "url": url})
    return {"message": f"Fetch request for {url} submitted successfully"}


@mcp.tool(name="get_fetched_urls", description="Get list of URLs that have been fetched.")
async def get_fetched_urls(site_url: Annotated[str, "The URL of the site"]) -> List[Dict[str, Any]]:
    """
    Get list of URLs that have been fetched.

    Args:
        site_url: The URL of the site

    Returns:
        List of fetched URLs
    """
    urls = await api._make_request("GetFetchedUrls", params={"siteUrl": site_url})
    return api._ensure_type_field(urls, "FetchedUrl")


@mcp.tool(
    name="get_fetched_url_details",
    description="Get detailed information about a fetched URL.",
)
async def get_fetched_url_details(
    site_url: Annotated[str, "The URL of the site"],
    url: Annotated[str, "The fetched URL to get details for"],
) -> Any:
    """Get details of a fetched URL (Bing documents one object but can return a list)."""
    details = await api._make_request(
        "GetFetchedUrlDetails", params={"siteUrl": site_url, "url": url}
    )
    return api._ensure_type_field(details, "FetchedUrlDetails")


# Connected Pages Enhancement
@mcp.tool(
    name="get_connected_pages",
    description="Get list of connected pages that link to your site.",
)
async def get_connected_pages(
    site_url: Annotated[str, "The URL of the site"],
) -> List[Dict[str, Any]]:
    """
    Get list of connected pages that link to your site.

    Args:
        site_url: The URL of the site

    Returns:
        List of connected pages
    """
    pages = await api._make_request("GetConnectedPages", params={"siteUrl": site_url})
    return api._ensure_type_field(pages, "ConnectedPage")


# Children URL Information
@mcp.tool(
    name="get_children_url_info",
    description="Get information about child URLs under a parent URL.",
)
async def get_children_url_info(
    site_url: Annotated[str, "The URL of the site"],
    parent_url: Annotated[str, "The parent URL"],
    page: Annotated[int, "Page number of results, starting at 0"] = 0,
) -> List[Dict[str, Any]]:
    """Get index information for child URLs."""
    # Bing requires the filter object; all zeros means no filtering.
    filters = _contract(
        "FilterProperties",
        {
            "CrawlDateFilter": 0,
            "DiscoveredDateFilter": 0,
            "DocFlagsFilters": 0,
            "HttpCodeFilters": 0,
        },
    )
    children = await api._make_request(
        "GetChildrenUrlInfo",
        "POST",
        {"siteUrl": site_url, "url": parent_url, "page": page, "filterProperties": filters},
    )
    return api._ensure_type_field(children, "UrlInfo")


@mcp.tool(
    name="get_children_url_traffic_info",
    description="Get traffic information for child URLs.",
)
async def get_children_url_traffic_info(
    site_url: Annotated[str, "The URL of the site"],
    parent_url: Annotated[str, "The parent URL"],
    page: Annotated[int, "Page number of results, starting at 0"] = 0,
) -> List[Dict[str, Any]]:
    """Get traffic information for child URLs."""
    traffic = await api._make_request(
        "GetChildrenUrlTrafficInfo",
        params={"siteUrl": site_url, "url": parent_url, "page": page},
    )
    return api._ensure_type_field(traffic, "UrlTrafficInfo")


# Feed Management Enhancement
@mcp.tool(
    name="get_feed_details",
    description="Get detailed information about a specific feed.",
)
async def get_feed_details(
    site_url: Annotated[str, "The URL of the site"],
    feed_url: Annotated[str, "The URL of the feed"],
) -> List[Dict[str, Any]]:
    """
    Get detailed information about a specific feed.

    Args:
        site_url: The URL of the site
        feed_url: The URL of the feed

    Returns:
        Detailed feed information
    """
    details = await api._make_request(
        "GetFeedDetails", params={"siteUrl": site_url, "feedUrl": feed_url}
    )
    return api._ensure_type_field(details, "FeedDetails")


@mcp.tool(name="remove_feed", description="Remove a feed from Bing Webmaster Tools.")
async def remove_feed(
    site_url: Annotated[str, "The URL of the site"],
    feed_url: Annotated[str, "The URL of the feed to remove"],
) -> Dict[str, str]:
    """
    Remove a feed from Bing Webmaster Tools.

    Args:
        site_url: The URL of the site
        feed_url: The URL of the feed to remove

    Returns:
        Success message
    """
    await api._make_request("RemoveFeed", "POST", {"siteUrl": site_url, "feedUrl": feed_url})
    return {"message": f"Feed {feed_url} removed successfully"}


# Additional Statistics
@mcp.tool(name="get_page_query_stats", description="Get query statistics for a specific page.")
async def get_page_query_stats(
    site_url: Annotated[str, "The URL of the site"],
    page: Annotated[str, "The specific page URL"],
) -> List[Dict[str, Any]]:
    """
    Get query statistics for a specific page.

    Args:
        site_url: The URL of the site
        page: The specific page URL

    Returns:
        List of query statistics for the page
    """
    stats = await api._make_request("GetPageQueryStats", params={"siteUrl": site_url, "page": page})
    return api._ensure_type_field(stats, "PageQueryStats")


@mcp.tool(
    name="get_query_traffic_stats",
    description="Get traffic statistics for queries over time.",
)
async def get_query_traffic_stats(
    site_url: Annotated[str, "The URL of the site"],
    query: Annotated[str, "The search query"],
) -> List[Dict[str, Any]]:
    """Get traffic statistics for a query over time."""
    stats = await api._make_request(
        "GetQueryTrafficStats", params={"siteUrl": site_url, "query": query}
    )
    return api._ensure_type_field(stats, "RankAndTrafficStats")


# Site Move Management
@mcp.tool(name="get_site_moves", description="Get history of site moves/migrations.")
async def get_site_moves(site_url: Annotated[str, "The URL of the site"]) -> List[Dict[str, Any]]:
    """
    Get history of site moves/migrations.

    Args:
        site_url: The URL of the site

    Returns:
        List of site moves
    """
    moves = await api._make_request("GetSiteMoves", params={"siteUrl": site_url})
    return api._ensure_type_field(moves, "SiteMove")


@mcp.tool(name="submit_site_move", description="Submit a site move/migration notification.")
async def submit_site_move(
    old_site_url: Annotated[str, "The old site URL"],
    new_site_url: Annotated[str, "The new site URL"],
    move_type: Annotated[str, "Local (within the site) or Global (to another site)"] = "Global",
    move_scope: Annotated[str, "Domain, Host or Directory"] = "Domain",
) -> Dict[str, str]:
    """Tell Bing that a site or directory has moved."""
    settings = _contract(
        "SiteMoveSettings",
        {
            "Date": _dotnet_now(),
            "MoveScope": _enum(move_scope, SITE_MOVE_SCOPES, "move_scope"),
            "MoveType": _enum(move_type, SITE_MOVE_TYPES, "move_type"),
            "SourceUrl": old_site_url,
            "TargetUrl": new_site_url,
        },
    )
    await api._make_request(
        "SubmitSiteMove", "POST", {"siteUrl": old_site_url, "settings": settings}
    )
    return {"message": f"Site move from {old_site_url} to {new_site_url} submitted"}


# Site Role Management Enhancement
@mcp.tool(name="remove_site_role", description="Remove a user's access to a site.")
async def remove_site_role(
    site_url: Annotated[str, "The URL of the site"],
    user_email: Annotated[str, "Email of the user to remove"],
) -> Dict[str, str]:
    """Remove a user's access."""
    params = {"siteUrl": site_url, "includeAllSubdomains": "false"}
    for entry in await _find_entries("GetSiteRoles", params, "Email", user_email):
        await api._make_request(
            "RemoveSiteRole",
            "POST",
            {"siteUrl": site_url, "siteRole": _contract("SiteRoles", entry)},
        )
    return {"message": f"Access removed for {user_email}"}


# Country/Region Settings Enhancement
@mcp.tool(
    name="remove_country_region_settings",
    description="Remove country/region targeting settings.",
)
async def remove_country_region_settings(
    site_url: Annotated[str, "The URL of the site"],
    country_code: Annotated[str, "Two-letter ISO country code to remove"],
    url: Annotated[str, "Only remove the setting for this URL (default: all)"] = "",
) -> Dict[str, str]:
    """Remove country targeting."""
    entries = await _find_entries(
        "GetCountryRegionSettings",
        {"siteUrl": site_url},
        "TwoLetterIsoCountryCode",
        country_code,
    )
    if url:
        entries = [e for e in entries if e.get("Url") == url]
        if not entries:
            raise ToolError(f"No {country_code} setting for {url}")
    for entry in entries:
        await api._make_request(
            "RemoveCountryRegionSettings",
            "POST",
            {"siteUrl": site_url, "settings": _contract("CountryRegionSettings", entry)},
        )
    return {"message": f"Country settings for {country_code} removed successfully"}


def app() -> None:
    """MCP server entrypoint."""
    if not API_KEY:
        raise ValueError("BING_WEBMASTER_API_KEY environment variable is required")
    logger.info("Starting Bing Webmaster MCP server")
    mcp.run(transport="stdio")


if __name__ == "__main__":
    app()
