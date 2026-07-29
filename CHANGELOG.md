# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.0.0] - 2026-07-29

### Breaking
- Keyword tools now use Bing-wide research parameters instead of accepting `site_url`
- `get_keyword_data` and `get_related_keywords` require `query`, `start_date`, and `end_date`
- `get_url_traffic_info` accepts one `url` and returns one object instead of accepting and returning lists

### Fixed
- `get_keyword_data` — map to Bing `GetKeyword` params (`q`, `country`, `language`, `startDate`, `endDate`) instead of incorrect `siteUrl`/`query` (fixes API 400 ErrorCode 2)
- `get_related_keywords` — map to Bing `GetRelatedKeywords` with the same correct params and required date range
- `get_keyword_stats` — map to Bing `GetKeywordStats` (`q`, `country`, `language`); drop unsupported `siteUrl`; return a list as defined by the API
- `get_url_traffic_info` — call Bing `GetUrlTrafficInfo` as GET with a single `url` instead of POST with a `urls` array (fixes API 405 Method not allowed)

### Changed
- Keyword research tools are documented as Bing-wide (not site-scoped)
- `get_url_traffic_info` accepts one page URL per call to match the Bing API contract
- Pin the MCP Python SDK below 1.29 while this server uses the legacy `FastMCP` import path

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
