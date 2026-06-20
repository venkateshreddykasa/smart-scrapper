"""
Base Scraper Module
Handles HTTP fetching, heuristic selector detection, and retry logic.
Every specific scraper inherits from BaseScraper.
"""

import json
import random
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from logger import ScraperLogger

# ── Constants ────────────────────────────────────────────────────────────────

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64; rv:120.0) Gecko/20100101 Firefox/120.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/115.0",
]

CONFIG_PATH = Path(__file__).parent / "configs" / "selectors.json"


class BaseScraper(ABC):
    """
    Abstract base class for all scrapers.

    Key design decisions:
    - Config-driven: each site has a JSON selector config
    - Heuristic fallback: if no config, auto-detect fields from common patterns
    - Polite scraping: rate limiting + random delays between requests
    - Retry logic: exponential backoff on failures
    """

    def __init__(
        self,
        base_url: str,
        scraper_type: str,
        delay: float = 1.5,
        max_retries: int = 3,
    ):
        self.base_url = base_url.rstrip("/")
        self.scraper_type = scraper_type  # "jobs", "news", "ecommerce"
        self.delay = delay
        self.max_retries = max_retries
        self.session = self._build_session()
        self.logger = ScraperLogger(name=f"{scraper_type}_scraper")
        self.config = self._load_config()
        self.domain = urlparse(base_url).netloc.replace("www.", "")
        self.scraped_urls: set = set()  # Dedup tracker

    # ── Session Setup ────────────────────────────────────────────────────────

    def _build_session(self) -> requests.Session:
        session = requests.Session()
        session.headers.update(
            {
                "User-Agent": random.choice(USER_AGENTS),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.5",
                "Accept-Encoding": "gzip, deflate, br",
                "DNT": "1",
                "Connection": "keep-alive",
            }
        )
        return session

    # ── Config Loading ───────────────────────────────────────────────────────

    def _load_config(self) -> dict:
        """Load selector config for this scraper type."""
        try:
            with open(CONFIG_PATH) as f:
                all_configs = json.load(f)
            return all_configs.get(self.scraper_type, {})
        except (FileNotFoundError, json.JSONDecodeError) as e:
            self.logger.warning(f"Config load failed: {e} — using heuristics only")
            return {}

    def _get_site_config(self) -> dict:
        """
        Find the best config for the current domain.
        Priority: exact domain match → generic heuristic fallback.
        """
        sites = self.config.get("sites", {})

        # Exact domain match
        if self.domain in sites:
            self.logger.info(f"Using exact config for: {self.domain}")
            return sites[self.domain]

        # Partial domain match (e.g., "indeed" matches "uk.indeed.com")
        for site_key, site_cfg in sites.items():
            if site_key in self.domain or self.domain in site_key:
                self.logger.info(f"Using partial config match: {site_key}")
                return site_cfg

        # Generic heuristic fallback
        generic_key = f"generic_{self.scraper_type}"
        if generic_key in sites:
            self.logger.info(f"No config for {self.domain} — using heuristic detection")
            return sites[generic_key]

        return {}

    # ── HTTP Fetching ────────────────────────────────────────────────────────

    def fetch(self, url: str) -> BeautifulSoup | None:
        """
        Fetch a URL with retry logic and exponential backoff.
        Returns a BeautifulSoup object or None on failure.
        """
        for attempt in range(1, self.max_retries + 1):
            try:
                # Rotate user agent each attempt
                self.session.headers["User-Agent"] = random.choice(USER_AGENTS)

                response = self.session.get(url, timeout=15)
                response.raise_for_status()

                self.logger.debug(f"Fetched [{response.status_code}]: {url}")
                time.sleep(self.delay + random.uniform(0, 0.8))  # Polite delay

                return BeautifulSoup(response.text, "lxml")

            except requests.exceptions.HTTPError as e:
                status = e.response.status_code if e.response else "?"
                if status == 429:  # Rate limited
                    wait = 2**attempt * 5
                    self.logger.warning(f"Rate limited. Waiting {wait}s before retry.")
                    time.sleep(wait)
                elif status == 404:
                    self.logger.warning(f"404 Not Found: {url}")
                    return None
                else:
                    self.logger.error(f"HTTP {status} on attempt {attempt}: {url}")

            except requests.exceptions.ConnectionError:
                self.logger.error(f"Connection error on attempt {attempt}: {url}")
                time.sleep(2**attempt)

            except requests.exceptions.Timeout:
                self.logger.error(f"Timeout on attempt {attempt}: {url}")
                time.sleep(2**attempt)

            except Exception as e:
                self.logger.error(f"Unexpected error: {e}", exc_info=True)
                return None

        self.logger.error(f"All {self.max_retries} attempts failed for: {url}")
        return None

    # ── Smart Field Extraction ───────────────────────────────────────────────

    def extract_field(
        self,
        soup: BeautifulSoup,
        selectors: list[str],
        attr: str = "text",
        multiple: bool = False,
    ) -> Any:
        """
        Try a list of CSS selectors in order, return the first match.
        This is the core of the heuristic detection system.

        Args:
            soup: BeautifulSoup parsed HTML
            selectors: Ordered list of CSS selectors to try
            attr: "text" for inner text, or an HTML attribute name like "href"
            multiple: Return all matches as a list instead of first match

        Returns:
            Extracted value (str, list, or None)
        """
        for selector in selectors:
            try:
                if multiple:
                    elements = soup.select(selector)
                    if elements:
                        return [
                            (el.get_text(strip=True) if attr == "text" else el.get(attr, ""))
                            for el in elements
                            if (el.get_text(strip=True) if attr == "text" else el.get(attr, ""))
                        ]
                else:
                    el = soup.select_one(selector)
                    if el:
                        # Special handling for meta tags
                        if el.name == "meta":
                            return el.get("content", "").strip()
                        if attr == "text":
                            return el.get_text(separator=" ", strip=True)
                        return el.get(attr, "").strip()
            except Exception:
                continue  # Try next selector silently

        return None

    def make_absolute_url(self, href: str) -> str:
        """Convert relative URLs to absolute."""
        if not href:
            return ""
        return urljoin(self.base_url, href)

    # ── Abstract Interface ───────────────────────────────────────────────────

    @abstractmethod
    def scrape_page(self, url: str) -> list[dict]:
        """Scrape a single page and return a list of item dicts."""
        pass

    @abstractmethod
    def scrape(self, pages: int = 1) -> list[dict]:
        """Entry point — scrape N pages and return all items."""
        pass
