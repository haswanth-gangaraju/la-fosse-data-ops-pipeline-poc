"""
Pipeline Health Monitor.

Implements operational monitoring for AWS data platform feeds:
1. FeedArrivalMonitor   — tracks feed arrival times against SLA windows
2. SchemaChangeDetector — detects schema drift between expected and actual columns
3. PipelineHealthChecker — aggregates feed status for dashboard reporting
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set
from datetime import datetime, timedelta


@dataclass
class FeedStatus:
    feed_name: str
    expected_by: str          # HH:MM (24h)
    actual_arrival: Optional[str]  # ISO timestamp or None if not arrived
    sla_date: str             # YYYY-MM-DD
    status: str = "UNKNOWN"   # "ON_TIME" | "LATE" | "MISSING"
    minutes_late: int = 0


@dataclass
class SchemaCheckResult:
    feed_name: str
    passed: bool
    added_columns: List[str] = field(default_factory=list)
    removed_columns: List[str] = field(default_factory=list)
    type_changes: List[str] = field(default_factory=list)


@dataclass
class HealthSummary:
    sla_date: str
    feeds_checked: int
    on_time: int
    late: int
    missing: int
    schema_alerts: int
    overall_status: str   # "GREEN" | "AMBER" | "RED"
    feed_statuses: List[FeedStatus] = field(default_factory=list)
    schema_issues: List[SchemaCheckResult] = field(default_factory=list)

    def grafana_payload(self) -> Dict:
        """Return a dict suitable for Grafana annotation or alerting webhook."""
        return {
            "title": f"Pipeline Health — {self.sla_date}",
            "status": self.overall_status,
            "feeds_checked": self.feeds_checked,
            "on_time": self.on_time,
            "late": self.late,
            "missing": self.missing,
            "schema_alerts": self.schema_alerts,
        }


# ---------------------------------------------------------------------------
# 1. Feed Arrival Monitor
# ---------------------------------------------------------------------------

class FeedArrivalMonitor:
    """
    Checks whether expected data feeds arrived within their SLA window.
    SLA window = expected_by time + grace_minutes tolerance.
    """

    def __init__(self, grace_minutes: int = 15):
        self.grace_minutes = grace_minutes

    def check_feeds(
        self,
        expected_feeds: List[Dict],
        actual_arrivals: Dict[str, str],
        sla_date: str,
    ) -> List[FeedStatus]:
        """
        Check arrival status for each expected feed.

        Args:
            expected_feeds: List of dicts with keys: feed_name, expected_by (HH:MM)
            actual_arrivals: Dict mapping feed_name → ISO arrival timestamp (or absent if not arrived)
            sla_date: YYYY-MM-DD date of the feed run

        Returns:
            List of FeedStatus
        """
        results: List[FeedStatus] = []

        for feed in expected_feeds:
            feed_name = feed["feed_name"]
            expected_by = feed["expected_by"]   # HH:MM
            arrival_ts = actual_arrivals.get(feed_name)

            status = FeedStatus(
                feed_name=feed_name,
                expected_by=expected_by,
                actual_arrival=arrival_ts,
                sla_date=sla_date,
            )

            if arrival_ts is None:
                status.status = "MISSING"
            else:
                # Compare arrival time against expected_by + grace
                try:
                    arrival_dt = datetime.fromisoformat(arrival_ts)
                    sla_deadline = datetime.strptime(f"{sla_date} {expected_by}", "%Y-%m-%d %H:%M")
                    sla_deadline_grace = sla_deadline + timedelta(minutes=self.grace_minutes)

                    if arrival_dt <= sla_deadline_grace:
                        status.status = "ON_TIME"
                    else:
                        status.status = "LATE"
                        status.minutes_late = int((arrival_dt - sla_deadline).total_seconds() / 60)
                except (ValueError, TypeError):
                    status.status = "UNKNOWN"

            results.append(status)

        return results


# ---------------------------------------------------------------------------
# 2. Schema Change Detector
# ---------------------------------------------------------------------------

class SchemaChangeDetector:
    """
    Compares actual feed schema against expected schema.
    Detects added columns, removed columns, and type changes.
    """

    def check(
        self,
        feed_name: str,
        expected_schema: Dict[str, str],   # column_name → type
        actual_schema: Dict[str, str],
    ) -> SchemaCheckResult:
        """
        Compare expected vs actual schema.

        Returns SchemaCheckResult with lists of drift detected.
        """
        expected_cols: Set[str] = set(expected_schema.keys())
        actual_cols: Set[str] = set(actual_schema.keys())

        added = sorted(actual_cols - expected_cols)
        removed = sorted(expected_cols - actual_cols)
        type_changes = [
            f"{col}: expected={expected_schema[col]}, actual={actual_schema[col]}"
            for col in expected_cols & actual_cols
            if expected_schema[col] != actual_schema[col]
        ]

        passed = len(added) == 0 and len(removed) == 0 and len(type_changes) == 0

        return SchemaCheckResult(
            feed_name=feed_name,
            passed=passed,
            added_columns=added,
            removed_columns=removed,
            type_changes=type_changes,
        )

    def check_many(
        self,
        feeds: List[Dict],
    ) -> List[SchemaCheckResult]:
        """
        Run schema checks for multiple feeds.

        Each feed dict: {feed_name, expected_schema, actual_schema}
        """
        return [
            self.check(
                feed["feed_name"],
                feed["expected_schema"],
                feed["actual_schema"],
            )
            for feed in feeds
        ]


# ---------------------------------------------------------------------------
# 3. Pipeline Health Checker
# ---------------------------------------------------------------------------

class PipelineHealthChecker:
    """
    Aggregates feed arrival statuses and schema check results into
    a single health summary for dashboard reporting.

    Overall status rules:
    - RED: any MISSING feeds or schema removals
    - AMBER: any LATE feeds or schema type changes
    - GREEN: all feeds ON_TIME, no schema issues
    """

    def summarise(
        self,
        sla_date: str,
        feed_statuses: List[FeedStatus],
        schema_results: Optional[List[SchemaCheckResult]] = None,
    ) -> HealthSummary:
        """Build a HealthSummary from feed statuses and schema checks."""
        schema_results = schema_results or []

        on_time = sum(1 for f in feed_statuses if f.status == "ON_TIME")
        late = sum(1 for f in feed_statuses if f.status == "LATE")
        missing = sum(1 for f in feed_statuses if f.status == "MISSING")
        schema_alerts = sum(1 for s in schema_results if not s.passed)

        # Determine overall traffic-light status
        has_schema_removal = any(s.removed_columns for s in schema_results)
        if missing > 0 or has_schema_removal:
            overall_status = "RED"
        elif late > 0 or schema_alerts > 0:
            overall_status = "AMBER"
        else:
            overall_status = "GREEN"

        return HealthSummary(
            sla_date=sla_date,
            feeds_checked=len(feed_statuses),
            on_time=on_time,
            late=late,
            missing=missing,
            schema_alerts=schema_alerts,
            overall_status=overall_status,
            feed_statuses=feed_statuses,
            schema_issues=[s for s in schema_results if not s.passed],
        )
