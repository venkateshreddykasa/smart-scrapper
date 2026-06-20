"""
News Scraper
Scrapes article data from news sites using heuristic detection.
Focuses on: title, author, date, category, summary, body.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from bs4 import BeautifulSoup

from scrapers.base_scraper import BaseScraper


class NewsScraper(BaseScraper):
    """
    Scrapes news articles from any news website.

    Uses semantic HTML heuristics (article tags, schema.org metadata,
    OpenGraph tags) for broad compatibility.
    """

    HEURISTIC_PATTERNS = {
        "title": [
            "h1.article-title", "h1.post-title", "h1.entry-title",
            "[class*='article-title']", "[class*='post-title']",
            "[property='og:title']",  # OpenGraph
            "[name='twitter:title']",  # Twitter cards
            "article h1", "main h1", "h1",
        ],
        "author": [
            "[class*='author-name']", "[class*='byline']",
            "[itemprop='author'] [itemprop='name']",
            "[rel='author']", ".author", "[class*='author']",
        ],
        "date": [
            "time[datetime]", "[itemprop='datePublished']",
            "[property='article:published_time']",
            "[class*='publish-date']", "[class*='post-date']",
            "[class*='article-date']", "[class*='date']",
        ],
        "category": [
            "[class*='category']", "[class*='section-name']",
            "[itemprop='articleSection']",
            "[class*='topic']", "[class*='tag']",
            "nav[class*='breadcrumb'] li:last-child",
        ],
        "summary": [
            "[name='description']",          # meta description (attr=content)
            "[property='og:description']",
            "[class*='article-summary']", "[class*='excerpt']",
            "[class*='deck']", "[class*='subtitle']",
            "article p:first-of-type",
        ],
        "body": [
            "article", "[itemprop='articleBody']",
            "[class*='article-body']", "[class*='post-body']",
            "[class*='entry-content']", "[class*='story-body']",
            "main article", ".content",
        ],
    }

    ARTICLE_LINK_PATTERNS = [
        "h2 a", "h3 a", "h4 a",
        "[class*='headline'] a", "[class*='title'] a",
        "article a", ".article-link",
    ]

    def __init__(self, base_url: str, delay: float = 2.0):
        super().__init__(base_url=base_url, scraper_type="news", delay=delay)
        self.site_config = self._get_site_config()

    def _get_article_links(self, index_soup: BeautifulSoup) -> list[str]:
        """Extract article URLs from an index/homepage."""
        links = set()
        for pattern in self.ARTICLE_LINK_PATTERNS:
            for a_tag in index_soup.select(pattern):
                href = a_tag.get("href", "")
                if href:
                    abs_url = self.make_absolute_url(href)
                    # Filter out navigation/section links — articles usually have /YYYY/ or long slugs
                    if abs_url and abs_url != self.base_url and len(abs_url) > len(self.base_url) + 5:
                        links.add(abs_url)

        return list(links)[:30]  # Cap at 30 articles per page

    def _scrape_article(self, url: str) -> dict | None:
        """Scrape a single article page."""
        soup = self.fetch(url)
        if not soup:
            return None

        article = {"url": url}
        patterns = self.site_config.get("patterns", self.HEURISTIC_PATTERNS)

        for field, selectors in patterns.items():
            if field == "body":
                # For body, extract text from the best container found
                el = None
                for sel in selectors:
                    el = soup.select_one(sel)
                    if el:
                        break
                if el:
                    # Remove script/style noise
                    for noise in el.select("script, style, nav, footer, aside, [class*='ad']"):
                        noise.decompose()
                    article[field] = el.get_text(separator="\n", strip=True)[:5000]  # Cap at 5k chars
                else:
                    article[field] = None
            elif field in ("summary", "title") and any("og:" in s or "name=" in s for s in selectors):
                # Meta tags need attr=content extraction
                val = self.extract_field(soup, [s for s in selectors if "og:" not in s and "name=" not in s], "text")
                if not val:
                    # Try meta tags
                    meta_selectors = [s for s in selectors if "og:" in s or "name=" in s or "property=" in s]
                    val = self.extract_field(soup, meta_selectors, "content")
                article[field] = val
            elif field == "date":
                # Prefer datetime attribute from <time> tag
                time_el = soup.select_one("time[datetime]")
                if time_el:
                    article[field] = time_el.get("datetime") or time_el.get_text(strip=True)
                else:
                    article[field] = self.extract_field(soup, selectors, "text")
            else:
                article[field] = self.extract_field(soup, selectors, "text")

        return article if article.get("title") else None

    def scrape_page(self, url: str) -> list[dict]:
        """
        Scrape articles from an index page.
        First gets article links, then scrapes each article.
        """
        index_soup = self.fetch(url)
        if not index_soup:
            return []

        article_links = self._get_article_links(index_soup)
        self.logger.info(f"Found {len(article_links)} article links on {url}")

        articles = []
        for link in article_links:
            if link in self.scraped_urls:
                continue
            self.scraped_urls.add(link)
            article = self._scrape_article(link)
            if article:
                articles.append(article)

        self.logger.scrape_event(url, len(articles))
        return articles

    def scrape(self, pages: int = 1) -> list[dict]:
        """Scrape articles from N index pages."""
        all_articles = []

        for page in range(1, pages + 1):
            page_url = self.base_url if page == 1 else f"{self.base_url}/page/{page}"
            articles = self.scrape_page(page_url)
            all_articles.extend(articles)
            self.logger.info(f"Total articles scraped: {len(all_articles)}")

        return all_articles
