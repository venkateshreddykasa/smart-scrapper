"""
Database Manager Module
SQLite storage with dynamic schema creation, search, and filtering.
"""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from logger import ScraperLogger


class DatabaseManager:
    """
    SQLite database manager with:
    - Dynamic schema creation (auto-infers columns from data)
    - Thread-safe context manager connections
    - Full-text search (FTS5)
    - Filtering, pagination, and aggregate queries
    """

    def __init__(self, db_path: str = "data/scraper.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(exist_ok=True)
        self.logger = ScraperLogger("database")
        self._init_db()

    # ── Connection Management ────────────────────────────────────────────────

    @contextmanager
    def connect(self):
        """Thread-safe connection context manager with WAL mode for concurrency."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row  # Access columns by name
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ── Schema Management ────────────────────────────────────────────────────

    def _init_db(self) -> None:
        """Create core metadata tables."""
        with self.connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS _scrape_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    table_name TEXT NOT NULL,
                    url TEXT,
                    items_scraped INTEGER DEFAULT 0,
                    started_at TEXT,
                    finished_at TEXT,
                    status TEXT DEFAULT 'running'
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS _schema_registry (
                    table_name TEXT PRIMARY KEY,
                    columns TEXT NOT NULL,  -- JSON array
                    created_at TEXT,
                    updated_at TEXT
                )
            """)

    def create_table(self, table_name: str, sample_record: dict) -> None:
        """
        Dynamically create a table based on the structure of a sample record.
        Infers column types from Python types.
        """
        columns = self._infer_columns(sample_record)
        col_defs = ", ".join(f'"{col}" {dtype}' for col, dtype in columns.items())

        with self.connect() as conn:
            conn.execute(f"""
                CREATE TABLE IF NOT EXISTS "{table_name}" (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    {col_defs}
                )
            """)
            # Create index on common fields if they exist
            for indexed_col in ["date_normalized", "_scraped_at", "company", "source_url"]:
                if indexed_col in columns:
                    conn.execute(f"""
                        CREATE INDEX IF NOT EXISTS "idx_{table_name}_{indexed_col}"
                        ON "{table_name}" ("{indexed_col}")
                    """)

            # Register schema
            conn.execute("""
                INSERT OR REPLACE INTO _schema_registry (table_name, columns, created_at, updated_at)
                VALUES (?, ?, ?, ?)
            """, (table_name, json.dumps(list(columns.keys())),
                  datetime.utcnow().isoformat(), datetime.utcnow().isoformat()))

        self.logger.debug(f"Table '{table_name}' ready with {len(columns)} columns")

    def _infer_columns(self, record: dict) -> dict[str, str]:
        """Map Python types to SQLite types."""
        type_map = {
            int: "INTEGER",
            float: "REAL",
            bool: "INTEGER",
            list: "TEXT",  # Store as JSON string
            dict: "TEXT",
            type(None): "TEXT",
        }
        columns = {}
        for key, value in record.items():
            sqlite_type = type_map.get(type(value), "TEXT")
            columns[key] = sqlite_type
        return columns

    def _ensure_columns_exist(self, table_name: str, record: dict, conn: sqlite3.Connection) -> None:
        """Add any new columns that appear in later records (schema evolution)."""
        cursor = conn.execute(f'PRAGMA table_info("{table_name}")')
        existing = {row["name"] for row in cursor.fetchall()}
        new_cols = set(record.keys()) - existing

        for col in new_cols:
            val = record[col]
            sqlite_type = "REAL" if isinstance(val, float) else "INTEGER" if isinstance(val, int) else "TEXT"
            conn.execute(f'ALTER TABLE "{table_name}" ADD COLUMN "{col}" {sqlite_type}')
            self.logger.debug(f"Added column '{col}' to '{table_name}'")

    # ── Data Operations ──────────────────────────────────────────────────────

    def insert_many(self, table_name: str, records: list[dict]) -> int:
        """
        Bulk insert records. Creates/updates table schema automatically.
        Returns count of inserted rows.
        """
        if not records:
            return 0

        # Ensure table exists with correct schema
        self.create_table(table_name, records[0])

        inserted = 0
        with self.connect() as conn:
            for record in records:
                self._ensure_columns_exist(table_name, record, conn)

                # Serialize lists/dicts to JSON strings
                row = {k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in record.items()}

                cols = ", ".join(f'"{k}"' for k in row.keys())
                placeholders = ", ".join("?" for _ in row)
                try:
                    conn.execute(
                        f'INSERT OR IGNORE INTO "{table_name}" ({cols}) VALUES ({placeholders})',
                        list(row.values()),
                    )
                    inserted += 1
                except sqlite3.Error as e:
                    self.logger.error(f"Insert failed for record: {e}")

        self.logger.db_event("INSERT", table_name, inserted)
        return inserted

    def query(
        self,
        table_name: str,
        filters: dict | None = None,
        columns: list[str] | None = None,
        order_by: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict]:
        """
        Flexible query with optional filters, column selection, ordering, pagination.

        Args:
            filters: dict like {"company": "Google", "location": "Remote"}
            columns: list of columns to return (None = all)
            order_by: column name, optionally with DESC (e.g. "date_normalized DESC")
            limit: max rows to return
            offset: skip N rows (for pagination)
        """
        col_str = ", ".join(f'"{c}"' for c in columns) if columns else "*"
        sql = f'SELECT {col_str} FROM "{table_name}"'
        params: list[Any] = []

        if filters:
            conditions = []
            for key, value in filters.items():
                if value is None:
                    conditions.append(f'"{key}" IS NULL')
                elif isinstance(value, (list, tuple)):
                    placeholders = ", ".join("?" * len(value))
                    conditions.append(f'"{key}" IN ({placeholders})')
                    params.extend(value)
                elif isinstance(value, str) and "%" in value:
                    conditions.append(f'"{key}" LIKE ?')
                    params.append(value)
                else:
                    conditions.append(f'"{key}" = ?')
                    params.append(value)
            sql += " WHERE " + " AND ".join(conditions)

        if order_by:
            sql += f" ORDER BY {order_by}"
        if limit:
            sql += f" LIMIT {limit} OFFSET {offset}"

        with self.connect() as conn:
            cursor = conn.execute(sql, params)
            return [dict(row) for row in cursor.fetchall()]

    def search(self, table_name: str, query_text: str, search_columns: list[str]) -> list[dict]:
        """Full-text search across specified columns using LIKE."""
        conditions = " OR ".join(f'"{col}" LIKE ?' for col in search_columns)
        sql = f'SELECT * FROM "{table_name}" WHERE {conditions}'
        params = [f"%{query_text}%" for _ in search_columns]

        with self.connect() as conn:
            cursor = conn.execute(sql, params)
            return [dict(row) for row in cursor.fetchall()]

    def aggregate(self, table_name: str, group_by: str, count_col: str = "*") -> list[dict]:
        """Group by a column and count occurrences."""
        sql = f'SELECT "{group_by}", COUNT({count_col}) as count FROM "{table_name}" GROUP BY "{group_by}" ORDER BY count DESC'
        with self.connect() as conn:
            cursor = conn.execute(sql)
            return [dict(row) for row in cursor.fetchall()]

    def get_stats(self, table_name: str) -> dict:
        """Get basic stats about a table."""
        with self.connect() as conn:
            row_count = conn.execute(f'SELECT COUNT(*) FROM "{table_name}"').fetchone()[0]
            schema = conn.execute(f'PRAGMA table_info("{table_name}")').fetchall()
            return {
                "table": table_name,
                "rows": row_count,
                "columns": [row["name"] for row in schema],
            }

    def list_tables(self) -> list[str]:
        """List all user-created tables (excludes internal _ tables)."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE '\\_%' ESCAPE '\\'"
            ).fetchall()
            return [row[0] for row in rows]

    def log_session(self, table_name: str, url: str, items: int, status: str = "success") -> None:
        """Record a scrape session in the audit log."""
        with self.connect() as conn:
            conn.execute("""
                INSERT INTO _scrape_sessions (table_name, url, items_scraped, finished_at, status)
                VALUES (?, ?, ?, ?, ?)
            """, (table_name, url, items, datetime.utcnow().isoformat(), status))
