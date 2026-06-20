"""
Smart Web Scraper & Analytics Platform
=======================================
Main orchestrator. Run this to scrape, clean, store, analyze, and export.

Usage:
    python main.py --type jobs --url https://remoteok.com --pages 2
    python main.py --type news --url https://news.ycombinator.com
    python main.py --type ecommerce --url https://books.toscrape.com
    python main.py --analyze jobs_data   # Run analytics on existing table
    python main.py --export jobs_data    # Export existing table to Excel
"""

import argparse
import json
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))

from analytics import AnalyticsEngine
from data_cleaner import DataCleaner
from database import DatabaseManager
from logger import ScraperLogger
from report_generator import ReportGenerator
from scrapers.ecommerce_scraper import EcommerceScraper
from scrapers.job_scraper import JobScraper
from scrapers.news_scraper import NewsScraper


def build_table_name(scraper_type: str, url: str) -> str:
    """Build a clean table name from type + domain."""
    from urllib.parse import urlparse
    domain = urlparse(url).netloc.replace("www.", "").replace(".", "_").replace("-", "_")
    return f"{scraper_type}_{domain}"


def run_scrape(args, logger: ScraperLogger) -> None:
    """Full scrape → clean → store → analyze → export pipeline."""

    # ── 1. Initialize components ─────────────────────────────────────────────
    db = DatabaseManager(db_path="data/scraper.db")
    cleaner = DataCleaner()
    analytics = AnalyticsEngine(db)
    reporter = ReportGenerator(db)

    table_name = args.table or build_table_name(args.type, args.url)
    logger.info(f"Pipeline starting: type={args.type}, url={args.url}, table={table_name}")

    # ── 2. Scrape ────────────────────────────────────────────────────────────
    logger.info(f"Scraping {args.pages} page(s)...")
    scraper_map = {
        "jobs": JobScraper,
        "news": NewsScraper,
        "ecommerce": EcommerceScraper,
    }
    ScraperClass = scraper_map[args.type]
    scraper = ScraperClass(base_url=args.url, delay=args.delay)
    raw_records = scraper.scrape(pages=args.pages)

    logger.info(f"Scraped {len(raw_records)} raw records")

    if not raw_records:
        logger.warning("No records scraped. Check the URL or try a different site.")
        return

    # ── 3. Clean ─────────────────────────────────────────────────────────────
    logger.info("Cleaning and normalizing data...")
    clean_records = cleaner.clean(raw_records, data_type=args.type)
    logger.info(f"Cleaned: {len(clean_records)} records | Stats: {json.dumps(cleaner.report())}")

    # ── 4. Store ─────────────────────────────────────────────────────────────
    logger.info(f"Storing to table '{table_name}'...")
    inserted = db.insert_many(table_name, clean_records)
    db.log_session(table_name, args.url, inserted)
    logger.info(f"Inserted {inserted} records into '{table_name}'")

    # ── 5. Analyze ───────────────────────────────────────────────────────────
    logger.info("Running analytics...")
    summary_fn = {
        "jobs": analytics.jobs_summary,
        "news": analytics.news_summary,
        "ecommerce": analytics.ecommerce_summary,
    }
    summary = summary_fn[args.type](table_name)

    print("\n" + "═" * 60)
    print(f"  ANALYTICS SUMMARY — {table_name}")
    print("═" * 60)
    for key, value in summary.items():
        if isinstance(value, list):
            print(f"\n  {key.upper()}:")
            for item in value[:5]:  # Show top 5 in console
                print(f"    {item}")
        elif isinstance(value, dict):
            print(f"\n  {key.upper()}:")
            for k, v in value.items():
                print(f"    {k}: {v}")
        else:
            print(f"  {key}: {value}")
    print("═" * 60 + "\n")

    # ── 6. Export ─────────────────────────────────────────────────────────────
    if not args.no_export:
        logger.info("Generating reports...")
        csv_path = reporter.export_csv(table_name)
        xlsx_path = reporter.export_excel(table_name, analytics_summary=summary)
        analytics_csvs = reporter.export_analytics_csv(summary, table_name)

        print(f"  📄 CSV:   {csv_path}")
        print(f"  📊 Excel: {xlsx_path}")
        for section, path in analytics_csvs.items():
            print(f"  📈 {section}: {path}")

    logger.info("Pipeline complete.")


def run_analyze(table_name: str, scraper_type: str) -> None:
    """Run analytics on an existing table."""
    db = DatabaseManager()
    analytics = AnalyticsEngine(db)
    reporter = ReportGenerator(db)
    logger = ScraperLogger("main")

    tables = db.list_tables()
    if table_name not in tables:
        print(f"Table '{table_name}' not found. Available: {tables}")
        return

    summary_fn = {
        "jobs": analytics.jobs_summary,
        "news": analytics.news_summary,
        "ecommerce": analytics.ecommerce_summary,
    }
    fn = summary_fn.get(scraper_type, analytics.jobs_summary)
    summary = fn(table_name)
    print(json.dumps(summary, indent=2))

    xlsx_path = reporter.export_excel(table_name, analytics_summary=summary)
    logger.info(f"Report saved: {xlsx_path}")


def run_export(table_name: str) -> None:
    """Export an existing table to CSV + Excel."""
    db = DatabaseManager()
    reporter = ReportGenerator(db)
    csv_path = reporter.export_csv(table_name)
    xlsx_path = reporter.export_excel(table_name)
    print(f"CSV:   {csv_path}")
    print(f"Excel: {xlsx_path}")


def demo_mode() -> None:
    """
    Demo mode: runs a full pipeline against books.toscrape.com,
    a free scraping practice site that's always available.
    """
    logger = ScraperLogger("demo")
    logger.info("Running DEMO against books.toscrape.com")

    db = DatabaseManager(db_path="data/scraper.db")
    cleaner = DataCleaner()
    analytics = AnalyticsEngine(db)
    reporter = ReportGenerator(db)

    # books.toscrape.com has a well-known structure — let's scrape it
    from bs4 import BeautifulSoup
    import requests

    logger.info("Fetching books.toscrape.com...")
    try:
        resp = requests.get("https://books.toscrape.com", timeout=15, headers={
            "User-Agent": "Mozilla/5.0 (compatible; ScraperBot/1.0)"
        })
        soup = BeautifulSoup(resp.text, "lxml")

        books = []
        for article in soup.select("article.product_pod"):
            title_el = article.select_one("h3 a")
            price_el = article.select_one("p.price_color")
            rating_el = article.select_one("p.star-rating")
            avail_el = article.select_one("p.availability")

            # Map word-ratings to numbers
            rating_map = {"One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5}
            rating_word = rating_el.get("class", ["", ""])[1] if rating_el else ""

            books.append({
                "title": title_el.get("title", "") if title_el else "",
                "url": "https://books.toscrape.com/catalogue/" + title_el.get("href", "").lstrip("../") if title_el else "",
                "price": price_el.get_text(strip=True) if price_el else "",
                "rating": rating_map.get(rating_word, 0),
                "availability": avail_el.get_text(strip=True) if avail_el else "",
            })

        logger.info(f"Scraped {len(books)} books")

        # Clean
        cleaner_instance = DataCleaner()
        for book in books:
            book["price_normalized"] = cleaner_instance._parse_price(book.get("price"))
        cleaned = cleaner_instance.clean(books, data_type="ecommerce")
        # Add required name field
        for b in cleaned:
            b["name"] = b.get("title", "Unknown")

        # Store
        table_name = "demo_books"
        db.insert_many(table_name, cleaned)
        logger.info(f"Stored {len(cleaned)} books to '{table_name}'")

        # Analyze
        summary = analytics.ecommerce_summary(table_name)
        print("\n" + "═" * 60)
        print("  DEMO RESULTS — books.toscrape.com")
        print("═" * 60)
        print(f"  Total books: {summary['total_products']}")
        print(f"  Price range: £{summary['price_stats'].get('min', '?')} - £{summary['price_stats'].get('max', '?')}")
        print(f"  Avg price:   £{summary['price_stats'].get('mean', '?')}")
        print(f"  Avg rating:  {summary.get('avg_rating', '?')}/5")
        print("═" * 60)

        # Export
        csv_path = reporter.export_csv(table_name)
        xlsx_path = reporter.export_excel(table_name, analytics_summary=summary)
        print(f"\n  Reports saved to: reports/")
        print(f"  CSV:   {csv_path.name}")
        print(f"  Excel: {xlsx_path.name}")
        print(f"\n  Run 'python main.py --list' to see all tables.\n")

    except Exception as e:
        logger.error(f"Demo failed: {e}", exc_info=True)
        print(f"\nDemo failed: {e}\nTry running with a specific URL instead.")


# ── CLI ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Smart Web Scraper & Analytics Platform",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py --demo
  python main.py --type jobs --url https://remoteok.com --pages 2
  python main.py --type news --url https://news.ycombinator.com
  python main.py --type ecommerce --url https://books.toscrape.com
  python main.py --analyze jobs_remoteok_com --type jobs
  python main.py --export jobs_remoteok_com
  python main.py --list
        """,
    )

    parser.add_argument("--demo", action="store_true", help="Run demo against books.toscrape.com")
    parser.add_argument("--type", choices=["jobs", "news", "ecommerce"], help="Scraper type")
    parser.add_argument("--url", help="Target URL to scrape")
    parser.add_argument("--pages", type=int, default=1, help="Number of pages to scrape (default: 1)")
    parser.add_argument("--delay", type=float, default=2.0, help="Delay between requests in seconds")
    parser.add_argument("--table", help="Custom table name (default: auto-generated from URL)")
    parser.add_argument("--analyze", metavar="TABLE_NAME", help="Run analytics on existing table")
    parser.add_argument("--export", metavar="TABLE_NAME", help="Export existing table to CSV + Excel")
    parser.add_argument("--list", action="store_true", help="List all stored tables")
    parser.add_argument("--no-export", action="store_true", help="Skip report generation after scraping")

    args = parser.parse_args()
    logger = ScraperLogger("main")

    if args.demo:
        demo_mode()
    elif args.list:
        db = DatabaseManager()
        tables = db.list_tables()
        print("Stored tables:")
        for t in tables:
            stats = db.get_stats(t)
            print(f"  {t}: {stats['rows']} rows, {len(stats['columns'])} columns")
    elif args.analyze:
        run_analyze(args.analyze, args.type or "jobs")
    elif args.export:
        run_export(args.export)
    elif args.url and args.type:
        run_scrape(args, logger)
    else:
        parser.print_help()
        print("\n  → Try: python main.py --demo")


if __name__ == "__main__":
    main()
