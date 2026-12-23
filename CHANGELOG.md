# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [2.1.0] - 2026-12-23

### Changed
- Runs on the `mcp` 2.x Python SDK (`mcp>=2,<3`; 1.x is no longer supported), which adds the
  [2026-07-28 protocol](https://modelcontextprotocol.io/specification/2026-07-28) and keeps the
  `initialize` handshake for older clients
- The server reports its own version to clients
- Dates in responses are ISO 8601 instead of .NET `/Date(...)/` strings, and Bing's "never"
  value is `null` (from #10 by @Leafgard)

## [2.0.0] - 2026-12-23

### Security
- The API key is no longer written to stderr in request URLs (httpx INFO logging), and is removed from error messages

### Fixed
- Installing with `npx` works: `run.js` installs the Python dependencies with uv, or into a cached virtualenv
- A fresh install no longer crashes on import with MCP SDK 2.x (`mcp` is now bounded below 2)
- List results no longer fail validation (rank and traffic, query page detail, keyword, fetched URL, feed detail and query traffic tools)
- Request parameters now match Bing's `IWebmasterApi` for the keyword, URL traffic, child URL, link count, site role, blocked URL, content submission, connected page, deep link, query parameter, crawl settings, country setting, page preview and site move tools

### Changed
- Tools whose arguments Bing does not accept have new ones:
  - `get_keyword_data`, `get_related_keywords`, `get_keyword_stats`: no `site_url`; optional `country`, `language` (and dates for the first two)
  - `get_url_traffic_info`: `url` instead of `urls`
  - `get_children_url_info`, `get_children_url_traffic_info`: `page`; `limit` removed
  - `get_query_traffic_stats`: `period` removed
  - `add_blocked_url`: requires `request_type`
  - `add_deep_link_block`, `remove_deep_link_block`: `market`, `search_url`, `deep_link_url`
  - `add_page_preview_block`: `reason` instead of `block_type`
  - `add_country_region_settings`: `url`, `settings_type` instead of `region_code`
  - `add_site_roles`: `authentication_code`, `delegated_url`, `is_administrator`, `is_read_only`
  - `update_crawl_settings`: numeric `crawl_rate` or `hourly_crawl_rates`, `crawl_boost_enabled`
  - `submit_content`: `structured_data`, `dynamic_serving` instead of `content_length`
  - `submit_site_move`: `move_type` is `Local` or `Global`; adds `move_scope`

### Removed
- The `postinstall` script

## [1.0.2] - 2026-02-09

### Security
- Fix API key exposure in URL query strings — now passed via httpx `params` dict
- Fix URL injection / parameter pollution across all 60 tools
- Fix API key override via caller-supplied params (defense-in-depth)
- Remove self-referential npm dependency (supply chain risk)

### Fixed
- Concurrency race condition on shared HTTP client — replaced with lazy persistent client
- No connection pooling — persistent client with httpx.Limits and granular timeouts
- API key validation deferred from import-time to app() startup
- Version desync between package.json and version.py
- False "Python installed automatically via npm" claim in README
- Inaccurate tool count in CLAUDE.md (was "70+", actual is 60)
- Dev setup instructions now use uv instead of pip/venv

### Removed
- Unused datetime import
- Dead close() method on BingWebmasterAPI

## [1.0.1] - 2025-01-06

### Changed
- Add CLAUDE.md with comprehensive development guide
- Correct FastMCP initialization parameters

## [1.0.0] - 2025-01-06

### Added
- Initial release with Bing Webmaster Tools integration
- Support for site management and analytics features
- Full MCP (Model Context Protocol) specification compliance
- Comprehensive error handling and logging
- Complete documentation and examples

### Features
- Site Management
- Traffic Analysis
- Crawling & Indexing
- URL Submission
- Content Management
- Sitemap Management
- Keyword Analysis
- Link Analysis
- Settings Configuration
