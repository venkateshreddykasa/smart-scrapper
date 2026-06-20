# Smart Web Scraper & Analytics Platform

A modular, production-quality Python application that scrapes websites, cleans data, stores it in SQLite, runs analytics, and generates Excel/CSV reports — all with an object-oriented architecture designed for extensibility.

---

## Architecture

```
Website → Scraper → DataCleaner → SQLite DB → AnalyticsEngine → Reports
                                      ↑
                              Logger (all layers)
```

### The Core Design Challenge: Different HTML Structures

Every website structures its HTML differently. The solution used here is a **3-tier detection system**:

1. **Exact config match** — If you've defined selectors for a specific domain in `configs/selectors.json`, those are used first.
2. **Heuristic ordered fallbacks** — Each scraper carries a prioritized list of CSS selectors (e.g., `[itemprop='name'], h1[class*='product'], h1`). The first match wins.
3. **JSON-LD / schema.org** (e-commerce only) — Many modern sites embed machine-readable `<script type="application/ld+json">` data. This is parsed first as it's the most reliable source.

This design means the scraper **works out of the box on most sites** and improves with config additions.

---

## Project Structure

```
smart_scraper/
├── main.py                  # CLI entry point & pipeline orchestrator
├── data_cleaner.py          # Cleans, deduplicates, normalizes data
├── database.py              # SQLite manager with dynamic schema
├── analytics.py             # Stats, trends, frequency analysis
├── report_generator.py      # CSV + multi-sheet Excel exports
├── logger.py                # Centralized logger (file + console)
├── requirements.txt
├── configs/
│   └── selectors.json       # Per-site CSS selector configs
├── scrapers/
│   ├── base_scraper.py      # Abstract base: fetch, retry, heuristics
│   ├── job_scraper.py       # Job board scraper
│   ├── news_scraper.py      # News article scraper
│   └── ecommerce_scraper.py # Product page scraper
├── data/                    # SQLite database stored here
├── reports/                 # Generated CSV and Excel files
└── logs/                    # Daily log files
```

---

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Run demo (uses books.toscrape.com — a free practice site)
python main.py --demo

# Scrape remote job listings
python main.py --type jobs --url https://remoteok.com --pages 2

# Scrape a news site
python main.py --type news --url https://news.ycombinator.com

# Scrape an e-commerce site
python main.py --type ecommerce --url https://books.toscrape.com

# Re-run analytics on existing data
python main.py --analyze jobs_remoteok_com --type jobs

# Export existing table to CSV + Excel
python main.py --export jobs_remoteok_com

# List all stored tables
python main.py --list
```

---

## Module Details

### `BaseScraper` (scrapers/base_scraper.py)
- Rotates User-Agent headers to avoid blocks
- Exponential backoff retry logic (handles 429 rate limits, timeouts, connection errors)
- Polite scraping with configurable delays
- `extract_field(soup, selectors, attr, multiple)` — tries selectors in order, returns first match

### `JobScraper`
- Auto-detects job listing containers by finding repeating elements with similar class names
- Falls back to generic heuristics if no config found
- Handles `?page=N` pagination

### `NewsScraper`
- Scrapes index pages to collect article links
- Per-article scraping with semantic extraction (OpenGraph, Twitter cards, schema.org)
- Handles `time[datetime]` attribute for accurate date extraction

### `EcommerceScraper`
- Parses `<script type="application/ld+json">` (schema.org/Product) when present
- Falls back to heuristic CSS selectors
- Extracts price, rating, availability, description, SKU, brand

### `DataCleaner`
- Deduplication via MD5 hash of key fields
- Date normalization: parses 20+ date formats + relative dates ("2 days ago")
- Price extraction: handles `$1,299.99`, `₹45,000`, `£99.99`, `120k`
- Salary normalization: extracts min-max ranges from text
- Quality scoring: `complete` / `partial` / `minimal`

### `DatabaseManager`
- Dynamic schema: infers SQLite column types from Python types
- Schema evolution: adds columns automatically as new fields appear
- WAL journal mode for concurrency
- Flexible `query()` with filters, pagination, ordering
- `search()` for full-text LIKE queries
- Audit log of all scrape sessions

### `AnalyticsEngine`
- `jobs_summary()`: top companies, skills, locations, salary stats, remote %
- `news_summary()`: top authors, categories, keywords, publishing timeline
- `ecommerce_summary()`: price distribution, rating stats, discount analysis
- `trend_over_time()`: monthly grouping
- `frequency_distribution()`: top-N value counts
- `correlate()`: Pearson correlation between two numeric columns

### `ReportGenerator`
- `export_csv()` with UTF-8 BOM for Excel compatibility
- `export_excel()` — multi-sheet workbook: Raw Data + Analytics Summary + Quick Stats
- Auto-fitted column widths, frozen header row
- `export_analytics_csv()` — each analytics section as its own CSV

---

## Adding Support for a New Site

Edit `configs/selectors.json`:

```json
{
  "jobs": {
    "sites": {
      "yoursite.com": {
        "list_selector": "div.job-listing",
        "fields": {
          "title": {"selector": "h2.role-title", "attr": "text"},
          "company": {"selector": ".company-name", "attr": "text"},
          "url": {"selector": "a.job-link", "attr": "href"}
        }
      }
    }
  }
}
```

No code changes needed — the scraper will pick up the config automatically.

---

## OOP Class Hierarchy

```
BaseScraper (ABC)
 ├── JobScraper
 ├── NewsScraper
 └── EcommerceScraper

DatabaseManager
DataCleaner
AnalyticsEngine
ReportGenerator
ScraperLogger          ← Singleton registry pattern
```

---

## CV Description

> Developed a modular Smart Web Scraper and Analytics Platform in Python using BeautifulSoup, SQLite, and pandas. Implemented a 3-tier HTML detection system (config-driven selectors, ordered heuristic fallbacks, JSON-LD structured data) enabling broad cross-site compatibility without per-site code changes. Features include multi-page scraping with retry/rate-limit handling, automated data cleaning (deduplication, date/price normalization, quality scoring), dynamic SQLite schema evolution, domain-specific analytics (trends, frequency distributions, salary stats), and multi-sheet Excel report generation. Built with an object-oriented architecture using abstract base classes and the singleton pattern.

---

## Interview Talking Points

**"How does it work on any website?"** — 3-tier detection: exact config → ordered heuristic selectors → JSON-LD. Each field tries a list of selectors in specificity order; first match wins.

**"How do you handle blocking?"** — Rotates User-Agent headers, adds random jitter on delays, exponential backoff on 429s and timeouts.

**"How is the DB schema managed?"** — Dynamic: inferred from the first record's Python types; new columns added automatically as data varies across sites.

**"How do you avoid duplicates?"** — MD5 hash of key fields (title + company + URL for jobs) compared against an in-memory set; `INSERT OR IGNORE` at DB level for persistence.

**"What's the data quality system?"** — Each record gets a `_quality` tag (complete/partial/minimal) based on the ratio of non-null fields to total fields.
