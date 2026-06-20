"""
E-commerce Scraper
Scrapes product listings from any e-commerce site using heuristic detection.
Handles structured data (schema.org JSON-LD) for precision when available.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from bs4 import BeautifulSoup

from scrapers.base_scraper import BaseScraper


class EcommerceScraper(BaseScraper):
    """
    Scrapes product data from e-commerce websites.

    Priority order for extraction:
    1. JSON-LD structured data (schema.org/Product) — most reliable
    2. Open Graph / meta tags
    3. Heuristic CSS selectors
    """

    HEURISTIC_PATTERNS = {
        "name": [
            "h1[class*='product']", "[itemprop='name']",
            "[class*='product-title']", "[class*='product-name']",
            "[class*='item-title']", "h1",
        ],
        "price": [
            "[itemprop='price']", "[class*='sale-price']",
            "[class*='current-price']", "[class*='product-price']",
            "[class*='price']:not([class*='original'])",
            ".price", "[class*='amount']",
        ],
        "original_price": [
            "[class*='original-price']", "[class*='was-price']",
            "[class*='list-price']", "[class*='regular-price']",
            "del[class*='price']", "s[class*='price']",
        ],
        "rating": [
            "[itemprop='ratingValue']", "[class*='rating-value']",
            "[class*='stars']", "[class*='review-score']",
            "[class*='rating']:not([class*='count'])",
        ],
        "reviews_count": [
            "[itemprop='reviewCount']", "[class*='review-count']",
            "[class*='reviews-count']", "[class*='ratings-count']",
        ],
        "availability": [
            "[itemprop='availability']", "[class*='stock-status']",
            "[class*='availability']", "[class*='in-stock']",
            "[class*='out-of-stock']",
        ],
        "description": [
            "[itemprop='description']", "[class*='product-description']",
            "[class*='product-detail']", "[class*='item-description']",
            ".description", "article.product",
        ],
        "sku": [
            "[itemprop='sku']", "[class*='product-sku']",
            "[class*='item-sku']", "[class*='model-number']",
        ],
        "brand": [
            "[itemprop='brand'] [itemprop='name']",
            "[class*='brand-name']", "[class*='manufacturer']",
        ],
    }

    PRODUCT_LINK_PATTERNS = [
        "a[href*='/product']", "a[href*='/item']", "a[href*='/p/']",
        "[class*='product-card'] a", "[class*='product-item'] a",
        "[class*='product-tile'] a", ".product a",
    ]

    def __init__(self, base_url: str, delay: float = 2.0):
        super().__init__(base_url=base_url, scraper_type="ecommerce", delay=delay)
        self.site_config = self._get_site_config()

    def _extract_jsonld(self, soup: BeautifulSoup) -> dict | None:
        """
        Extract schema.org/Product data from JSON-LD scripts.
        Many modern e-commerce sites embed this — it's the most reliable source.
        """
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
                # Handle both single objects and arrays
                if isinstance(data, list):
                    data = next((d for d in data if d.get("@type") == "Product"), None)
                if data and data.get("@type") == "Product":
                    self.logger.debug("Found schema.org/Product JSON-LD")
                    return self._normalize_jsonld(data)
            except (json.JSONDecodeError, AttributeError):
                continue
        return None

    def _normalize_jsonld(self, data: dict) -> dict:
        """Normalize JSON-LD product data to our schema."""
        product = {
            "name": data.get("name", ""),
            "description": data.get("description", ""),
            "brand": data.get("brand", {}).get("name", "") if isinstance(data.get("brand"), dict) else data.get("brand", ""),
            "sku": data.get("sku", ""),
        }

        # Offers (price, availability)
        offers = data.get("offers", {})
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        product["price"] = str(offers.get("price", ""))
        product["availability"] = offers.get("availability", "").replace("http://schema.org/", "")
        product["currency"] = offers.get("priceCurrency", "")

        # Aggregate rating
        agg = data.get("aggregateRating", {})
        product["rating"] = str(agg.get("ratingValue", ""))
        product["reviews_count"] = str(agg.get("reviewCount", ""))

        return product

    def _scrape_product(self, url: str) -> dict | None:
        """Scrape a single product page."""
        soup = self.fetch(url)
        if not soup:
            return None

        # 1. Try JSON-LD first (most reliable)
        product = self._extract_jsonld(soup)

        if product:
            product["url"] = url
            product["source"] = "json-ld"
        else:
            # 2. Fall back to heuristic CSS selectors
            product = {"url": url, "source": "heuristic"}
            patterns = self.site_config.get("patterns", self.HEURISTIC_PATTERNS)
            for field, selectors in patterns.items():
                product[field] = self.extract_field(soup, selectors, "text")

        return product if product.get("name") else None

    def _get_product_links(self, listing_soup: BeautifulSoup) -> list[str]:
        """Extract product page URLs from a category/listing page."""
        links = set()
        for pattern in self.PRODUCT_LINK_PATTERNS:
            for a_tag in listing_soup.select(pattern):
                href = a_tag.get("href", "")
                if href:
                    abs_url = self.make_absolute_url(href)
                    if abs_url and abs_url != self.base_url:
                        links.add(abs_url)
            if len(links) >= 5:  # Stop early if we found enough
                break

        return list(links)[:20]  # Cap at 20 products per page

    def scrape_page(self, url: str) -> list[dict]:
        """
        Scrape a listing/category page.
        Extracts product links, then scrapes each product page.
        """
        listing_soup = self.fetch(url)
        if not listing_soup:
            return []

        product_links = self._get_product_links(listing_soup)
        self.logger.info(f"Found {len(product_links)} product links on {url}")

        products = []
        for link in product_links:
            if link in self.scraped_urls:
                continue
            self.scraped_urls.add(link)
            product = self._scrape_product(link)
            if product:
                products.append(product)

        self.logger.scrape_event(url, len(products))
        return products

    def scrape(self, pages: int = 1) -> list[dict]:
        """Scrape multiple listing pages."""
        all_products = []

        for page in range(1, pages + 1):
            page_url = self.base_url if page == 1 else f"{self.base_url}?page={page}"
            products = self.scrape_page(page_url)
            all_products.extend(products)
            self.logger.info(f"Total products scraped: {len(all_products)}")

        return all_products
