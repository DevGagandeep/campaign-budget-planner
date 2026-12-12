from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path
from typing import Any


class DataRepo:
    """Read-only access to the challenge's CSV, briefs and SQLite evidence."""

    DATABASES = {
        "scopes": "case_scopes.sqlite",
        "ads": "ads.sqlite",
        "delivery": "delivery_report.sqlite",
        "outcomes": "outcome_reports.sqlite",
        "secondary": "secondary_reports.sqlite",
        "limits": "ad_limits.sqlite",
        "tests": "ab_tests.sqlite",
        "segments": "video_segment_metrics.sqlite",
    }

    def __init__(self, dataset: Path):
        self.dataset = dataset.resolve()
        self._db: dict[str, sqlite3.Connection] = {}

    def connection(self, name: str) -> sqlite3.Connection:
        if name not in self._db:
            path = (self.dataset / self.DATABASES[name]).resolve()
            uri = f"file:{path.as_posix()}?mode=ro"
            con = sqlite3.connect(uri, uri=True)
            con.row_factory = sqlite3.Row
            self._db[name] = con
        return self._db[name]

    def close(self) -> None:
        for con in self._db.values():
            con.close()
        self._db.clear()

    def requests(self, sample: bool = False) -> list[dict[str, str]]:
        name = "sample_marketing_requests.csv" if sample else "marketing_requests.csv"
        with (self.dataset / name).open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    def brief(self, campaign_id: str) -> str | None:
        for path in self.dataset.joinpath("campaign_briefs").glob("*.md"):
            content = path.read_text(encoding="utf-8")
            if f"`{campaign_id}`" in content:
                return content
        return None

    def rows(self, db: str, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        return list(self.connection(db).execute(sql, params))

    def scopes(self, case_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.rows("scopes", "SELECT * FROM case_scopes WHERE case_id=? ORDER BY scope_id", (case_id,))]

    def ads(self, campaign_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.rows("ads", "SELECT * FROM ads WHERE campaign_id=? AND ad_source='campaign' ORDER BY ad_id", (campaign_id,))]

    def deliveries(self, scope_ids: list[str], as_of: str) -> list[dict[str, Any]]:
        if not scope_ids:
            return []
        marks = ",".join("?" for _ in scope_ids)
        return [dict(r) for r in self.rows("delivery", f"SELECT * FROM delivery_report WHERE scope_id IN ({marks}) AND delivery_date<=? ORDER BY delivery_id", (*scope_ids, as_of))]

    def reports(self, db: str, delivery_ids: list[str], as_of: str) -> list[dict[str, Any]]:
        if not delivery_ids:
            return []
        table = "outcome_reports" if db == "outcomes" else "secondary_reports"
        marks = ",".join("?" for _ in delivery_ids)
        return [dict(r) for r in self.rows(db, f"SELECT * FROM {table} WHERE delivery_id IN ({marks}) AND reported_on<=? ORDER BY reported_on, report_id", (*delivery_ids, as_of))]

    def limits(self, scope_ids: list[str], as_of: str) -> list[dict[str, Any]]:
        if not scope_ids:
            return []
        marks = ",".join("?" for _ in scope_ids)
        return [dict(r) for r in self.rows("limits", f"SELECT * FROM ad_limits WHERE scope_id IN ({marks}) AND reported_on<=? AND effective_on<=? ORDER BY effective_on, reported_on, limit_id", (*scope_ids, as_of, as_of))]


def compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
