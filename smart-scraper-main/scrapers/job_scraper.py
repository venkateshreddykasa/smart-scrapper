"""
Job Scraper
Scrapes job listings from sites like RemoteOK, We Work Remotely, or any
generic job board using heuristic selector detection.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from urllib.parse import urljoin

from bs4 import BeautifulSoup

from scrapers.base_scraper import BaseScraper


class JobScraper(BaseScraper):
    """
    Scrapes job listings from remote job boards.

    Supports:
    - Config-driven scraping for known sites (remoteok.com, etc.)
    - Heuristic detection for any unknown job board
    - Pagination handling
    """

    # Heuristic patterns — ordered by specificity (most specific first)
    HEURISTIC_PATTERNS = {
        "title": [
            "h2[class*='title']", "h1[class*='title']",
            ".job-title", ".position-title", ".role-title",
            "[itemprop='title']", "[class*='job-title']",
            "h2 a", "h3 a", "h2", "h3",
        ],
        "company": [
            "[class*='company-name']", "[class*='employer']",
            ".company", ".organization", "[itemprop='hiringOrganization'] [itemprop='name']",
            "[class*='company']", "[class*='org']",
        ],
        "location": [
            "[class*='location']", "[class*='city']",
            "[itemprop='jobLocation']", ".remote", "[class*='remote']",
            ".place", "[class*='place']",
        ],
        "salary": [
            "[class*='salary']", "[class*='compensation']", "[class*='pay']",
            "[class*='wage']", "[class*='ctc']",
        ],
        "tags": [
            ".tag", ".skill", ".tech-tag", "[class*='tag']",
            "[class*='skill']", "[class*='tech']",
        ],
        "date": [
            "time[datetime]", "[class*='date']", "[class*='posted']",
            "[class*='time']", ".ago",
        ],
        "url": ["a[href*='job']", "a[href*='position']", "h2 a", "h3 a", ".title a"],
    }

    # Common containers that hold job listings
    CONTAINER_PATTERNS = [
        "[class*='job-listing']", "[class*='job-card']", "[class*='job-item']",
        "[class*='job-post']", ".job", "article[class*='job']",
        "[class*='listing']", "[class*='vacancy']", "[class*='opening']",
        "li[class*='job']", "div[class*='result']",
    ]

    def __init__(self, base_url: str, delay: float = 2.0):
        super().__init__(base_url=base_url, scraper_type="jobs", delay=delay)
        self.site_config = self._get_site_config()

    def _detect_job_containers(self, soup: BeautifulSoup) -> list:
        """
        Auto-detect the repeating element that wraps each job listing.
        Tries known patterns; falls back to finding repeating elements.
        """
        # Try known container selectors
        for pattern in self.CONTAINER_PATTERNS:
            containers = soup.select(pattern)
            if len(containers) >= 2:  # At least 2 = likely a list
                self.logger.debug(f"Detected containers via pattern: {pattern} ({len(containers)} found)")
                return containers

        # Fallback: find divs/articles/li that repeat with similar class names
        for tag in ["article", "li", "div"]:
            elements = soup.find_all(tag, class_=True)
            # Group by class name
            class_counts: dict[str, list] = {}
            for el in elements:
                classes = " ".join(el.get("class", []))
                class_counts.setdefault(classes, []).append(el)

            # Find the most common repeating class with 3+ occurrences
            candidates = [(cls, els) for cls, els in class_counts.items() if len(els) >= 3]
            if candidates:
                best_class, best_els = max(candidates, key=lambda x: len(x[1]))
                self.logger.debug(f"Auto-detected container: <{tag} class='{best_class}'> ({len(best_els)} items)")
                return best_els

        return []

    def _extract_job_from_container(self, container: BeautifulSoup, base_url: str) -> dict | None:
        """Extract a single job dict from a container element."""
        job = {}

        # Use config selectors if available, else use heuristics
        if self.site_config.get("fields"):
            fields = self.site_config["fields"]
            for field_name, field_cfg in fields.items():
                selectors = [field_cfg["selector"]]
                attr = field_cfg.get("attr", "text")
                multiple = field_cfg.get("multiple", False)
                job[field_name] = self.extract_field(container, selectors, attr, multiple)
        else:
            # Heuristic extraction
            for field, selectors in self.HEURISTIC_PATTERNS.items():
                if field == "tags":
                    job[field] = self.extract_field(container, selectors, "text", multiple=True) or []
                elif field == "url":
                    href = self.extract_field(container, selectors, "href")
                    job[field] = self.make_absolute_url(href) if href else ""
                    # If URL points to same page, skip
                    if job[field] == base_url:
                        job[field] = ""
                else:
                    job[field] = self.extract_field(container, selectors, "text")

        # Skip if we couldn't get a title (not a real job listing)
        if not job.get("title"):
            return None

        # Normalize tags to comma string for DB storage
        if isinstance(job.get("tags"), list):
            job["tags"] = ", ".join(job["tags"])

        job["source_url"] = base_url
        return job

    def scrape_page(self, url: str) -> list[dict]:
        """Scrape a single jobs page."""
        soup = self.fetch(url)
        if not soup:
            return []

        jobs = []

        # Config has an explicit list selector (e.g., remoteok uses "tr.job")
        if self.site_config.get("list_selector"):
            containers = soup.select(self.site_config["list_selector"])
        else:
            containers = self._detect_job_containers(soup)

        self.logger.info(f"Found {len(containers)} potential job containers on {url}")

        for container in containers:
            job = self._extract_job_from_container(container, url)
            if job:
                jobs.append(job)

        self.logger.scrape_event(url, len(jobs))
        return jobs

    def scrape(self, pages: int = 1) -> list[dict]:
        """
        Scrape multiple pages of job listings.
        Handles pagination via URL patterns (?page=N, /page/N, etc.)
        """
        all_jobs = []
        urls_to_scrape = self._build_page_urls(pages)

        for url in urls_to_scrape:
            if url in self.scraped_urls:
                continue
            self.scraped_urls.add(url)

            page_jobs = self.scrape_page(url)
            all_jobs.extend(page_jobs)
            self.logger.info(f"Running total: {len(all_jobs)} jobs scraped")

        return all_jobs

    def _build_page_urls(self, pages: int) -> list[str]:
        """Generate paginated URLs — tries common patterns."""
        if pages == 1:
            return [self.base_url]

        urls = [self.base_url]
        # Try both common pagination patterns
        for page in range(2, pages + 1):
            urls.append(f"{self.base_url}?page={page}")
        return urls
