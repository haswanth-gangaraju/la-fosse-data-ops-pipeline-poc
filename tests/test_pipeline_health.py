"""Tests for Pipeline Health Monitor — FeedArrivalMonitor, SchemaChangeDetector, PipelineHealthChecker."""

import pytest
from monitor.pipeline_health import (
    FeedArrivalMonitor,
    SchemaChangeDetector,
    PipelineHealthChecker,
    FeedStatus,
)

SLA_DATE = "2024-02-15"

EXPECTED_FEEDS = [
    {"feed_name": "pricing_feed", "expected_by": "08:00"},
    {"feed_name": "reference_data", "expected_by": "09:00"},
    {"feed_name": "custodian_positions", "expected_by": "10:00"},
]


class TestFeedArrivalMonitor:

    def setup_method(self):
        self.monitor = FeedArrivalMonitor(grace_minutes=15)

    def test_on_time_feed_classified_correctly(self):
        arrivals = {"pricing_feed": "2024-02-15T07:50:00"}
        results = self.monitor.check_feeds(
            [{"feed_name": "pricing_feed", "expected_by": "08:00"}],
            arrivals, SLA_DATE
        )
        assert results[0].status == "ON_TIME"

    def test_feed_arriving_within_grace_is_on_time(self):
        arrivals = {"pricing_feed": "2024-02-15T08:10:00"}  # 10 min late but within 15min grace
        results = self.monitor.check_feeds(
            [{"feed_name": "pricing_feed", "expected_by": "08:00"}],
            arrivals, SLA_DATE
        )
        assert results[0].status == "ON_TIME"

    def test_late_feed_classified_correctly(self):
        arrivals = {"pricing_feed": "2024-02-15T08:30:00"}  # 30 min late, grace=15
        results = self.monitor.check_feeds(
            [{"feed_name": "pricing_feed", "expected_by": "08:00"}],
            arrivals, SLA_DATE
        )
        assert results[0].status == "LATE"
        assert results[0].minutes_late == 30

    def test_missing_feed_classified_correctly(self):
        arrivals = {}  # no arrivals
        results = self.monitor.check_feeds(
            [{"feed_name": "pricing_feed", "expected_by": "08:00"}],
            arrivals, SLA_DATE
        )
        assert results[0].status == "MISSING"

    def test_multiple_feeds_checked(self):
        arrivals = {
            "pricing_feed": "2024-02-15T07:55:00",
            "reference_data": "2024-02-15T09:30:00",  # late
            # custodian_positions not arrived
        }
        results = self.monitor.check_feeds(EXPECTED_FEEDS, arrivals, SLA_DATE)
        statuses = {r.feed_name: r.status for r in results}
        assert statuses["pricing_feed"] == "ON_TIME"
        assert statuses["reference_data"] == "LATE"
        assert statuses["custodian_positions"] == "MISSING"

    def test_result_count_matches_expected_feeds(self):
        results = self.monitor.check_feeds(EXPECTED_FEEDS, {}, SLA_DATE)
        assert len(results) == 3

    def test_empty_expected_feeds_returns_empty(self):
        results = self.monitor.check_feeds([], {}, SLA_DATE)
        assert results == []


class TestSchemaChangeDetector:

    def setup_method(self):
        self.detector = SchemaChangeDetector()

    def test_passes_when_schemas_match(self):
        schema = {"trade_id": "STRING", "amount": "DECIMAL", "trade_date": "DATE"}
        result = self.detector.check("trade_feed", schema, schema.copy())
        assert result.passed is True
        assert result.added_columns == []
        assert result.removed_columns == []

    def test_detects_added_columns(self):
        expected = {"trade_id": "STRING", "amount": "DECIMAL"}
        actual = {"trade_id": "STRING", "amount": "DECIMAL", "new_field": "STRING"}
        result = self.detector.check("trade_feed", expected, actual)
        assert result.passed is False
        assert "new_field" in result.added_columns

    def test_detects_removed_columns(self):
        expected = {"trade_id": "STRING", "amount": "DECIMAL", "settlement_date": "DATE"}
        actual = {"trade_id": "STRING", "amount": "DECIMAL"}
        result = self.detector.check("trade_feed", expected, actual)
        assert result.passed is False
        assert "settlement_date" in result.removed_columns

    def test_detects_type_changes(self):
        expected = {"trade_id": "STRING", "amount": "DECIMAL"}
        actual = {"trade_id": "STRING", "amount": "STRING"}  # type changed
        result = self.detector.check("trade_feed", expected, actual)
        assert result.passed is False
        assert len(result.type_changes) == 1

    def test_check_many_returns_results_for_all_feeds(self):
        feeds = [
            {"feed_name": "F1", "expected_schema": {"id": "INT"}, "actual_schema": {"id": "INT"}},
            {"feed_name": "F2", "expected_schema": {"id": "INT"}, "actual_schema": {"id": "INT", "extra": "STRING"}},
        ]
        results = self.detector.check_many(feeds)
        assert len(results) == 2
        assert results[0].passed is True
        assert results[1].passed is False


class TestPipelineHealthChecker:

    def setup_method(self):
        self.checker = PipelineHealthChecker()

    def _make_status(self, feed_name, status, minutes_late=0):
        return FeedStatus(
            feed_name=feed_name,
            expected_by="08:00",
            actual_arrival="2024-02-15T08:00:00" if status != "MISSING" else None,
            sla_date=SLA_DATE,
            status=status,
            minutes_late=minutes_late,
        )

    def test_green_when_all_on_time_no_schema_issues(self):
        statuses = [self._make_status("F1", "ON_TIME"), self._make_status("F2", "ON_TIME")]
        summary = self.checker.summarise(SLA_DATE, statuses)
        assert summary.overall_status == "GREEN"
        assert summary.on_time == 2

    def test_amber_when_late_feed(self):
        statuses = [self._make_status("F1", "ON_TIME"), self._make_status("F2", "LATE", 25)]
        summary = self.checker.summarise(SLA_DATE, statuses)
        assert summary.overall_status == "AMBER"
        assert summary.late == 1

    def test_red_when_missing_feed(self):
        statuses = [self._make_status("F1", "ON_TIME"), self._make_status("F2", "MISSING")]
        summary = self.checker.summarise(SLA_DATE, statuses)
        assert summary.overall_status == "RED"
        assert summary.missing == 1

    def test_grafana_payload_contains_status(self):
        statuses = [self._make_status("F1", "ON_TIME")]
        summary = self.checker.summarise(SLA_DATE, statuses)
        payload = summary.grafana_payload()
        assert payload["status"] == "GREEN"
        assert payload["feeds_checked"] == 1

    def test_schema_alerts_counted_in_amber(self):
        from monitor.pipeline_health import SchemaCheckResult
        statuses = [self._make_status("F1", "ON_TIME")]
        schema_issues = [SchemaCheckResult("F1", passed=False, added_columns=["new_col"])]
        summary = self.checker.summarise(SLA_DATE, statuses, schema_results=schema_issues)
        assert summary.overall_status == "AMBER"
        assert summary.schema_alerts == 1

    def test_empty_feeds_returns_green(self):
        summary = self.checker.summarise(SLA_DATE, [])
        assert summary.overall_status == "GREEN"
        assert summary.feeds_checked == 0
