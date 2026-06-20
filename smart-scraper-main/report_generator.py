"""
Report Generator Module
Exports data and analytics to CSV and Excel (xlsx) with formatting.
"""

import json
from datetime import datetime
from pathlib import Path

import pandas as pd

from database import DatabaseManager
from logger import ScraperLogger


class ReportGenerator:
    """
    Generates CSV and Excel reports from scraped + analyzed data.

    Features:
    - Raw data exports to CSV
    - Multi-sheet Excel workbooks (data + analytics summary + charts)
    - Auto-formatted tables with column widths
    - Timestamped filenames to avoid overwriting
    """

    def __init__(self, db: DatabaseManager, output_dir: str = "reports"):
        self.db = db
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(exist_ok=True)
        self.logger = ScraperLogger("report_generator")

    # ── CSV Export ───────────────────────────────────────────────────────────

    def export_csv(self, table_name: str, filters: dict | None = None) -> Path:
        """Export table data to a CSV file."""
        records = self.db.query(table_name, filters=filters)
        if not records:
            self.logger.warning(f"No records found in '{table_name}'")
            return None

        df = pd.DataFrame(records)
        df = self._drop_internal_cols(df)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = self.output_dir / f"{table_name}_{timestamp}.csv"
        df.to_csv(filename, index=False, encoding="utf-8-sig")  # utf-8-sig for Excel compatibility

        self.logger.info(f"CSV exported: {filename} ({len(df)} rows)")
        return filename

    # ── Excel Export ─────────────────────────────────────────────────────────

    def export_excel(self, table_name: str, analytics_summary: dict | None = None) -> Path:
        """
        Export to a multi-sheet Excel workbook:
        - Sheet 1: Raw data (filtered, cleaned)
        - Sheet 2: Analytics summary (if provided)
        - Sheet 3: Key metrics table
        """
        records = self.db.query(table_name)
        if not records:
            self.logger.warning(f"No records in '{table_name}'")
            return None

        df = pd.DataFrame(records)
        df = self._drop_internal_cols(df)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = self.output_dir / f"{table_name}_report_{timestamp}.xlsx"

        with pd.ExcelWriter(filename, engine="openpyxl") as writer:
            # ── Sheet 1: Raw Data ────────────────────────────────────────────
            df.to_excel(writer, sheet_name="Raw Data", index=False)
            self._auto_format_sheet(writer, "Raw Data", df)

            # ── Sheet 2: Analytics Summary ───────────────────────────────────
            if analytics_summary:
                summary_df = self._analytics_to_df(analytics_summary)
                summary_df.to_excel(writer, sheet_name="Analytics Summary", index=False)
                self._auto_format_sheet(writer, "Analytics Summary", summary_df)

            # ── Sheet 3: Quick Stats ─────────────────────────────────────────
            stats_df = self._quick_stats_df(df, table_name)
            stats_df.to_excel(writer, sheet_name="Quick Stats", index=False)
            self._auto_format_sheet(writer, "Quick Stats", stats_df)

        self.logger.info(f"Excel exported: {filename} ({len(df)} rows, {writer.book.sheetnames} sheets)")
        return filename

    def export_analytics_csv(self, analytics_summary: dict, table_name: str) -> dict[str, Path]:
        """
        Export each analytics section to its own CSV.
        Returns dict of {section_name: file_path}.
        """
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        exported = {}

        for section_name, section_data in analytics_summary.items():
            if isinstance(section_data, list) and section_data:
                df = pd.DataFrame(section_data)
                filename = self.output_dir / f"{table_name}_{section_name}_{timestamp}.csv"
                df.to_csv(filename, index=False)
                exported[section_name] = filename
                self.logger.debug(f"Analytics CSV: {filename}")

        return exported

    # ── Formatting Helpers ───────────────────────────────────────────────────

    def _auto_format_sheet(self, writer: pd.ExcelWriter, sheet_name: str, df: pd.DataFrame) -> None:
        """Auto-fit column widths and freeze the header row."""
        try:
            ws = writer.sheets[sheet_name]

            # Freeze header row
            ws.freeze_panes = "A2"

            # Auto-fit column widths (cap at 50 chars)
            for i, col in enumerate(df.columns, 1):
                max_len = max(
                    len(str(col)),
                    df[col].astype(str).str.len().max() if len(df) > 0 else 0,
                )
                ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = min(max_len + 2, 50)
        except Exception as e:
            self.logger.debug(f"Format sheet skipped: {e}")

    def _drop_internal_cols(self, df: pd.DataFrame) -> pd.DataFrame:
        """Remove internal tracking columns from user-facing exports."""
        internal = [c for c in df.columns if c.startswith("_")]
        return df.drop(columns=internal, errors="ignore")

    def _analytics_to_df(self, summary: dict) -> pd.DataFrame:
        """Flatten analytics dict into a two-column DataFrame for display."""
        rows = []
        for key, value in summary.items():
            if isinstance(value, dict):
                for sub_key, sub_val in value.items():
                    rows.append({"Metric": f"{key} → {sub_key}", "Value": sub_val})
            elif isinstance(value, list):
                rows.append({"Metric": key, "Value": f"[{len(value)} items — see separate CSV]"})
            else:
                rows.append({"Metric": key, "Value": value})
        return pd.DataFrame(rows)

    def _quick_stats_df(self, df: pd.DataFrame, table_name: str) -> pd.DataFrame:
        """Generate a quick numeric stats table."""
        numeric_cols = df.select_dtypes(include=["number"]).columns.tolist()
        if not numeric_cols:
            return pd.DataFrame([{"Note": "No numeric columns found"}])
        stats = df[numeric_cols].describe().reset_index()
        stats.rename(columns={"index": "Statistic"}, inplace=True)
        return stats

    def list_reports(self) -> list[str]:
        """List all generated report files."""
        return [f.name for f in self.output_dir.glob("*.*") if f.is_file()]
