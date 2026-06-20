"""
Analytics Engine
Computes statistics, trends, and summaries from scraped data.
"""

import json
import re
from collections import Counter
from datetime import datetime
from statistics import mean, median, mode, stdev
from typing import Any

from database import DatabaseManager
from logger import ScraperLogger


class AnalyticsEngine:
    """
    Runs analytics on stored scraped data.
    Produces summaries, trends, distributions, and insights.
    """

    def __init__(self, db: DatabaseManager):
        self.db = db
        self.logger = ScraperLogger("analytics")

    # ── Generic Analytics ────────────────────────────────────────────────────

    def basic_stats(self, table_name: str, numeric_col: str) -> dict:
        """Compute descriptive statistics for a numeric column."""
        records = self.db.query(table_name, columns=[numeric_col])
        values = [r[numeric_col] for r in records if r[numeric_col] is not None]
        values = [float(v) for v in values if self._is_numeric(v)]

        if not values:
            return {"column": numeric_col, "count": 0}

        return {
            "column": numeric_col,
            "count": len(values),
            "min": min(values),
            "max": max(values),
            "mean": round(mean(values), 2),
            "median": round(median(values), 2),
            "std_dev": round(stdev(values), 2) if len(values) > 1 else 0,
        }

    def frequency_distribution(self, table_name: str, col: str, top_n: int = 20) -> list[dict]:
        """Get top N most common values in a column."""
        records = self.db.query(table_name, columns=[col])
        values = [r[col] for r in records if r[col]]
        counter = Counter(values)
        total = len(values)
        return [
            {"value": val, "count": cnt, "pct": round(cnt / total * 100, 1)}
            for val, cnt in counter.most_common(top_n)
        ]

    def trend_over_time(self, table_name: str, date_col: str, value_col: str | None = None) -> list[dict]:
        """
        Count records grouped by month.
        If value_col is provided, averages it per month.
        """
        records = self.db.query(table_name, columns=[date_col, value_col] if value_col else [date_col])
        monthly: dict[str, list] = {}

        for record in records:
            raw_date = record.get(date_col)
            if not raw_date:
                continue
            month = self._extract_month(str(raw_date))
            if not month:
                continue
            if month not in monthly:
                monthly[month] = []
            if value_col and record.get(value_col):
                try:
                    monthly[month].append(float(record[value_col]))
                except (ValueError, TypeError):
                    pass
            else:
                monthly[month].append(1)

        result = []
        for month in sorted(monthly.keys()):
            entry = {"month": month, "count": len(monthly[month])}
            if value_col:
                vals = monthly[month]
                entry["avg_value"] = round(mean(vals), 2) if vals else 0
            result.append(entry)
        return result

    def correlate(self, table_name: str, col_a: str, col_b: str) -> dict:
        """Simple Pearson correlation between two numeric columns."""
        records = self.db.query(table_name, columns=[col_a, col_b])
        pairs = []
        for r in records:
            a, b = r.get(col_a), r.get(col_b)
            if self._is_numeric(a) and self._is_numeric(b):
                pairs.append((float(a), float(b)))

        if len(pairs) < 3:
            return {"col_a": col_a, "col_b": col_b, "correlation": None, "note": "insufficient data"}

        xs = [p[0] for p in pairs]
        ys = [p[1] for p in pairs]
        correlation = self._pearson(xs, ys)
        return {
            "col_a": col_a, "col_b": col_b,
            "n": len(pairs),
            "correlation": round(correlation, 4),
            "strength": self._interpret_correlation(correlation),
        }

    # ── Domain-Specific Analytics ────────────────────────────────────────────

    def jobs_summary(self, table_name: str) -> dict:
        """Full analytics report for job listings."""
        self.logger.info(f"Running jobs analytics on '{table_name}'")
        records = self.db.query(table_name)

        if not records:
            return {"error": "No data found"}

        # Top companies
        companies = [r.get("company") for r in records if r.get("company")]
        top_companies = Counter(companies).most_common(10)

        # Skills / tags frequency
        all_tags = []
        for r in records:
            tags = r.get("tags", "") or ""
            all_tags.extend([t.strip() for t in tags.split(",") if t.strip()])
        top_skills = Counter(all_tags).most_common(15)

        # Location distribution
        locations = [r.get("location") or "Unknown" for r in records]
        remote_count = sum(1 for l in locations if "remote" in l.lower())
        top_locations = Counter(locations).most_common(10)

        # Salary analysis
        salaries = []
        for r in records:
            sal = r.get("salary_normalized")
            if sal and "-" in str(sal):
                parts = str(sal).split("-")
                try:
                    avg = (int(parts[0]) + int(parts[1])) / 2
                    salaries.append(avg)
                except (ValueError, IndexError):
                    pass

        salary_stats = {}
        if salaries:
            salary_stats = {
                "min": min(salaries),
                "max": max(salaries),
                "mean": round(mean(salaries), 0),
                "median": round(median(salaries), 0),
            }

        return {
            "total_jobs": len(records),
            "unique_companies": len(set(companies)),
            "remote_jobs": remote_count,
            "remote_pct": round(remote_count / len(records) * 100, 1),
            "top_companies": [{"company": c, "count": n} for c, n in top_companies],
            "top_skills": [{"skill": s, "count": n} for s, n in top_skills],
            "top_locations": [{"location": l, "count": n} for l, n in top_locations],
            "salary_stats": salary_stats,
            "quality_breakdown": self._quality_breakdown(records),
        }

    def news_summary(self, table_name: str) -> dict:
        """Full analytics report for news articles."""
        self.logger.info(f"Running news analytics on '{table_name}'")
        records = self.db.query(table_name)

        if not records:
            return {"error": "No data found"}

        # Word count stats
        word_counts = [r.get("word_count") or 0 for r in records]
        word_counts = [w for w in word_counts if w > 0]

        # Authors
        authors = [r.get("author") for r in records if r.get("author")]
        top_authors = Counter(authors).most_common(10)

        # Categories
        categories = [r.get("category") for r in records if r.get("category")]
        top_categories = Counter(categories).most_common(10)

        # Publishing timeline
        timeline = self.trend_over_time(table_name, "date_normalized")

        # Keyword frequency from titles
        top_keywords = self._extract_keywords([r.get("title", "") for r in records])

        return {
            "total_articles": len(records),
            "unique_authors": len(set(authors)),
            "word_count_stats": {
                "mean": round(mean(word_counts), 0) if word_counts else 0,
                "median": round(median(word_counts), 0) if word_counts else 0,
                "max": max(word_counts) if word_counts else 0,
            },
            "top_authors": [{"author": a, "count": n} for a, n in top_authors],
            "top_categories": [{"category": c, "count": n} for c, n in top_categories],
            "top_keywords": top_keywords,
            "publishing_timeline": timeline,
            "quality_breakdown": self._quality_breakdown(records),
        }

    def ecommerce_summary(self, table_name: str) -> dict:
        """Full analytics report for product listings."""
        self.logger.info(f"Running e-commerce analytics on '{table_name}'")
        records = self.db.query(table_name)

        if not records:
            return {"error": "No data found"}

        # Price analysis
        prices = [r.get("price_normalized") for r in records if r.get("price_normalized")]
        prices = [float(p) for p in prices if self._is_numeric(p)]

        price_stats = {}
        if prices:
            price_stats = {
                "min": min(prices),
                "max": max(prices),
                "mean": round(mean(prices), 2),
                "median": round(median(prices), 2),
            }

        # Rating distribution
        ratings = [r.get("rating_normalized") for r in records if r.get("rating_normalized")]
        ratings = [float(r) for r in ratings if self._is_numeric(r)]

        # Discounts
        discounts = [r.get("discount_pct") for r in records if r.get("discount_pct")]
        discounts = [float(d) for d in discounts if self._is_numeric(d)]

        # Price buckets
        price_buckets = self._bucket_prices(prices)

        return {
            "total_products": len(records),
            "price_stats": price_stats,
            "avg_rating": round(mean(ratings), 2) if ratings else None,
            "rated_products": len(ratings),
            "avg_discount_pct": round(mean(discounts), 1) if discounts else None,
            "discounted_products": len(discounts),
            "price_distribution": price_buckets,
            "quality_breakdown": self._quality_breakdown(records),
        }

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _is_numeric(self, val: Any) -> bool:
        try:
            float(val)
            return True
        except (TypeError, ValueError):
            return False

    def _extract_month(self, date_str: str) -> str | None:
        m = re.search(r"(20\d{2})-(\d{2})", date_str)
        if m:
            return f"{m.group(1)}-{m.group(2)}"
        m = re.search(r"(20\d{2})", date_str)
        if m:
            return m.group(1)
        return None

    def _pearson(self, xs: list[float], ys: list[float]) -> float:
        n = len(xs)
        mean_x, mean_y = mean(xs), mean(ys)
        num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
        den = (sum((x - mean_x) ** 2 for x in xs) * sum((y - mean_y) ** 2 for y in ys)) ** 0.5
        return num / den if den else 0

    def _interpret_correlation(self, r: float) -> str:
        abs_r = abs(r)
        if abs_r >= 0.9:
            return "very strong"
        if abs_r >= 0.7:
            return "strong"
        if abs_r >= 0.4:
            return "moderate"
        if abs_r >= 0.2:
            return "weak"
        return "negligible"

    def _quality_breakdown(self, records: list[dict]) -> dict:
        qualities = Counter(r.get("_quality", "unknown") for r in records)
        return dict(qualities)

    def _extract_keywords(self, texts: list[str], top_n: int = 20) -> list[dict]:
        stopwords = {
            "the", "a", "an", "in", "is", "it", "of", "to", "and", "for",
            "on", "at", "by", "with", "this", "that", "are", "was", "be", "as"
        }
        words = []
        for text in texts:
            if text:
                words.extend([
                    w.lower() for w in re.findall(r"\b[a-zA-Z]{4,}\b", text)
                    if w.lower() not in stopwords
                ])
        counter = Counter(words)
        return [{"keyword": kw, "count": cnt} for kw, cnt in counter.most_common(top_n)]

    def _bucket_prices(self, prices: list[float]) -> list[dict]:
        if not prices:
            return []
        min_p, max_p = min(prices), max(prices)
        step = (max_p - min_p) / 5 if max_p > min_p else 1
        buckets = []
        for i in range(5):
            lo = min_p + i * step
            hi = min_p + (i + 1) * step
            count = sum(1 for p in prices if lo <= p < hi)
            buckets.append({"range": f"{lo:.0f}–{hi:.0f}", "count": count})
        return buckets
