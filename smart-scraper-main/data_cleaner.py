"""
Data Cleaning Module
Standardizes, deduplicates, and normalizes scraped data before DB storage.
"""

import hashlib
import re
from datetime import datetime
from typing import Any

from logger import ScraperLogger


class DataCleaner:
    """
    Cleans and normalizes raw scraped data.

    Responsibilities:
    - Remove duplicates (content-hash based)
    - Standardize text fields (strip whitespace, normalize Unicode)
    - Parse/normalize dates to ISO format
    - Parse/normalize prices to float
    - Handle missing/null values with sensible defaults
    - Tag data quality (complete / partial / minimal)
    """

    DATE_FORMATS = [
        "%Y-%m-%dT%H:%M:%S%z",   # ISO 8601 with timezone
        "%Y-%m-%dT%H:%M:%SZ",    # ISO 8601 UTC
        "%Y-%m-%dT%H:%M:%S",     # ISO 8601 no tz
        "%Y-%m-%d %H:%M:%S",     # SQL format
        "%Y-%m-%d",              # Date only
        "%B %d, %Y",             # "January 15, 2024"
        "%b %d, %Y",             # "Jan 15, 2024"
        "%d %B %Y",              # "15 January 2024"
        "%d/%m/%Y",              # UK format
        "%m/%d/%Y",              # US format
        "%d-%m-%Y",
        "%b. %d, %Y",            # "Jan. 15, 2024"
    ]

    def __init__(self):
        self.logger = ScraperLogger("data_cleaner")
        self._seen_hashes: set[str] = set()
        self.stats = {"total": 0, "duplicates": 0, "cleaned": 0, "dropped": 0}

    # ── Public Interface ─────────────────────────────────────────────────────

    def clean(self, records: list[dict], data_type: str = "generic") -> list[dict]:
        """
        Clean a list of scraped records.
        Returns cleaned, deduplicated records with quality tags.
        """
        self.stats["total"] += len(records)
        cleaned = []

        for record in records:
            record = self._clean_record(record, data_type)
            if record is None:
                self.stats["dropped"] += 1
                continue

            # Deduplication by content hash
            content_hash = self._hash_record(record, data_type)
            if content_hash in self._seen_hashes:
                self.stats["duplicates"] += 1
                continue
            self._seen_hashes.add(content_hash)

            record["_hash"] = content_hash
            record["_scraped_at"] = datetime.utcnow().isoformat()
            record["_quality"] = self._assess_quality(record)
            cleaned.append(record)

        self.stats["cleaned"] += len(cleaned)
        self.logger.info(
            f"Cleaned {len(cleaned)}/{len(records)} records "
            f"({self.stats['duplicates']} dupes, {self.stats['dropped']} dropped)"
        )
        return cleaned

    def reset_dedup(self) -> None:
        """Reset the seen-hashes set (e.g., for a new scrape session)."""
        self._seen_hashes.clear()

    def report(self) -> dict:
        return dict(self.stats)

    # ── Record-Level Cleaning ────────────────────────────────────────────────

    def _clean_record(self, record: dict, data_type: str) -> dict | None:
        """Apply all cleaning steps to a single record."""
        cleaned = {}
        for key, value in record.items():
            cleaned[key] = self._clean_value(key, value)

        # Type-specific cleaning
        if data_type == "jobs":
            return self._clean_job(cleaned)
        elif data_type == "news":
            return self._clean_news(cleaned)
        elif data_type == "ecommerce":
            return self._clean_product(cleaned)
        return cleaned

    def _clean_job(self, record: dict) -> dict | None:
        # Require at minimum a title
        if not record.get("title"):
            return None
        record["salary_normalized"] = self._parse_salary(record.get("salary"))
        record["title"] = self._title_case(record.get("title", ""))
        record["company"] = self._title_case(record.get("company", ""))
        record["location"] = self._standardize_location(record.get("location"))
        return record

    def _clean_news(self, record: dict) -> dict | None:
        if not record.get("title"):
            return None
        record["date_normalized"] = self._parse_date(record.get("date"))
        record["title"] = record.get("title", "").strip()
        record["word_count"] = self._word_count(record.get("body", ""))
        # Truncate body for storage
        if record.get("body") and len(record["body"]) > 3000:
            record["body"] = record["body"][:3000] + "..."
        return record

    def _clean_product(self, record: dict) -> dict | None:
        if not record.get("name"):
            return None
        record["price_normalized"] = self._parse_price(record.get("price"))
        record["original_price_normalized"] = self._parse_price(record.get("original_price"))
        record["rating_normalized"] = self._parse_rating(record.get("rating"))
        record["discount_pct"] = self._calc_discount(
            record.get("price_normalized"), record.get("original_price_normalized")
        )
        return record

    # ── Field Cleaners ───────────────────────────────────────────────────────

    def _clean_value(self, key: str, value: Any) -> Any:
        """Generic cleaning for any value."""
        if value is None:
            return None
        if isinstance(value, str):
            # Normalize whitespace
            value = re.sub(r"\s+", " ", value).strip()
            # Remove zero-width characters
            value = re.sub(r"[\u200b-\u200d\ufeff]", "", value)
            return value if value else None
        if isinstance(value, list):
            return [self._clean_value(key, v) for v in value if v]
        return value

    def _parse_date(self, raw: str | None) -> str | None:
        """Parse date string to ISO 8601 format."""
        if not raw:
            return None
        raw = raw.strip()

        # Handle relative dates ("2 hours ago", "yesterday")
        relative = self._parse_relative_date(raw)
        if relative:
            return relative

        for fmt in self.DATE_FORMATS:
            try:
                dt = datetime.strptime(raw, fmt)
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                continue

        # Last resort: extract 4-digit year
        year_match = re.search(r"\b(20\d{2})\b", raw)
        if year_match:
            return year_match.group(1)

        return raw  # Return as-is if we can't parse

    def _parse_relative_date(self, raw: str) -> str | None:
        """Convert 'N hours/days ago' to ISO date."""
        from datetime import timedelta
        now = datetime.utcnow()
        raw_lower = raw.lower()

        patterns = [
            (r"(\d+)\s*hour", "hours"),
            (r"(\d+)\s*day", "days"),
            (r"(\d+)\s*week", "weeks"),
            (r"(\d+)\s*month", "months"),
        ]
        for pattern, unit in patterns:
            m = re.search(pattern, raw_lower)
            if m:
                n = int(m.group(1))
                if unit == "hours":
                    return (now - timedelta(hours=n)).strftime("%Y-%m-%d")
                elif unit == "days":
                    return (now - timedelta(days=n)).strftime("%Y-%m-%d")
                elif unit == "weeks":
                    return (now - timedelta(weeks=n)).strftime("%Y-%m-%d")
                elif unit == "months":
                    return (now - timedelta(days=n * 30)).strftime("%Y-%m-%d")

        if "yesterday" in raw_lower:
            return (now - timedelta(days=1)).strftime("%Y-%m-%d")
        if "today" in raw_lower or "just now" in raw_lower:
            return now.strftime("%Y-%m-%d")
        return None

    def _parse_price(self, raw: str | None) -> float | None:
        """Extract numeric price from strings like '$1,299.99' or '₹45,000'."""
        if not raw:
            return None
        # Remove currency symbols and thousands separators
        cleaned = re.sub(r"[^\d.,]", "", str(raw))
        cleaned = cleaned.replace(",", "")
        try:
            return round(float(cleaned), 2)
        except ValueError:
            return None

    def _parse_salary(self, raw: str | None) -> str | None:
        """Normalize salary to a standard range string."""
        if not raw:
            return None
        # Extract numbers from strings like "$80k-$120k" or "$80,000 - $120,000"
        numbers = re.findall(r"[\d,]+(?:k)?", raw.lower())
        normalized = []
        for n in numbers:
            n = n.replace(",", "")
            if n.endswith("k"):
                normalized.append(str(int(n[:-1]) * 1000))
            elif n.isdigit():
                normalized.append(n)
        if len(normalized) >= 2:
            return f"{normalized[0]}-{normalized[1]}"
        if len(normalized) == 1:
            return normalized[0]
        return raw

    def _parse_rating(self, raw: str | None) -> float | None:
        """Extract numeric rating from '4.5 out of 5' or '4.5/5'."""
        if not raw:
            return None
        match = re.search(r"(\d+\.?\d*)", str(raw))
        if match:
            try:
                val = float(match.group(1))
                return val if val <= 10 else None  # Sanity check
            except ValueError:
                pass
        return None

    def _calc_discount(self, price: float | None, original: float | None) -> float | None:
        """Calculate discount percentage."""
        if price and original and original > price:
            return round((1 - price / original) * 100, 1)
        return None

    def _title_case(self, text: str | None) -> str | None:
        """Smart title case that preserves acronyms."""
        if not text:
            return None
        words = text.split()
        result = []
        for word in words:
            if word.isupper() and len(word) > 1:
                result.append(word)  # Keep acronyms (e.g., "AWS", "API")
            else:
                result.append(word.capitalize())
        return " ".join(result)

    def _standardize_location(self, location: str | None) -> str | None:
        if not location:
            return None
        location = location.strip()
        # Standardize remote indicators
        if re.search(r"\bremote\b", location, re.I):
            return "Remote"
        return location

    def _word_count(self, text: str | None) -> int:
        if not text:
            return 0
        return len(text.split())

    # ── Hashing & Quality ────────────────────────────────────────────────────

    def _hash_record(self, record: dict, data_type: str) -> str:
        """Generate a content hash for deduplication."""
        key_fields = {
            "jobs": ["title", "company", "url"],
            "news": ["title", "url"],
            "ecommerce": ["name", "url"],
            "generic": list(record.keys())[:5],
        }
        fields = key_fields.get(data_type, key_fields["generic"])
        content = "|".join(str(record.get(f, "")) for f in fields).lower()
        return hashlib.md5(content.encode()).hexdigest()

    def _assess_quality(self, record: dict) -> str:
        """Tag record quality based on completeness."""
        non_null = sum(1 for v in record.values() if v is not None and v != "" and not str(v).startswith("_"))
        total = len([k for k in record.keys() if not k.startswith("_")])
        ratio = non_null / total if total > 0 else 0

        if ratio >= 0.8:
            return "complete"
        if ratio >= 0.5:
            return "partial"
        return "minimal"
