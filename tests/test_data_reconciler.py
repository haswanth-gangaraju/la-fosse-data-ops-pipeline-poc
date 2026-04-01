"""Tests for Data Reconciler — RowCountReconciler, ValueRangeValidator, ExceptionClassifier."""

import pytest
from validation.data_reconciler import (
    RowCountReconciler,
    ValueRangeValidator,
    ExceptionClassifier,
    ReconciliationResult,
)


class TestRowCountReconciler:

    def setup_method(self):
        self.reconciler = RowCountReconciler()

    def test_passes_when_count_matches_exactly(self):
        result = self.reconciler.reconcile("feed_A", 1000, 1000)
        assert result.passed is True
        assert result.variance_pct == 0.0

    def test_passes_within_tolerance(self):
        result = self.reconciler.reconcile("feed_A", 1000, 1040, tolerance_pct=5.0)
        assert result.passed is True

    def test_fails_when_variance_exceeds_tolerance(self):
        result = self.reconciler.reconcile("feed_A", 1000, 900, tolerance_pct=5.0)
        assert result.passed is False
        assert result.variance_pct == pytest.approx(10.0)

    def test_zero_expected_and_zero_actual_passes(self):
        result = self.reconciler.reconcile("feed_A", 0, 0)
        assert result.passed is True

    def test_zero_expected_nonzero_actual_fails(self):
        result = self.reconciler.reconcile("feed_A", 0, 100)
        assert result.passed is False

    def test_reconcile_many_processes_all_feeds(self):
        checks = [
            {"feed_name": "F1", "expected_rows": 500, "actual_rows": 500},
            {"feed_name": "F2", "expected_rows": 1000, "actual_rows": 800},
        ]
        results = self.reconciler.reconcile_many(checks)
        assert len(results) == 2
        assert results[0].passed is True
        assert results[1].passed is False

    def test_feed_name_preserved_in_result(self):
        result = self.reconciler.reconcile("pricing_feed", 100, 100)
        assert result.feed_name == "pricing_feed"


class TestValueRangeValidator:

    def setup_method(self):
        self.validator = ValueRangeValidator()

    def test_null_rate_passes_when_no_nulls(self):
        records = [{"price": 100.0}, {"price": 200.0}]
        finding = self.validator.check_null_rate(records, "price", max_null_rate_pct=0.0)
        assert finding.passed is True

    def test_null_rate_fails_when_nulls_exceed_threshold(self):
        records = [{"price": 100.0}, {"price": None}]
        finding = self.validator.check_null_rate(records, "price", max_null_rate_pct=0.0)
        assert finding.passed is False
        assert finding.observed_value == 50.0

    def test_null_rate_passes_within_threshold(self):
        records = [{"price": 100.0}, {"price": None}]
        finding = self.validator.check_null_rate(records, "price", max_null_rate_pct=60.0)
        assert finding.passed is True

    def test_value_range_passes_when_all_in_range(self):
        records = [{"amount": 100.0}, {"amount": 500.0}]
        finding = self.validator.check_value_range(records, "amount", min_value=0.0, max_value=1000.0)
        assert finding.passed is True

    def test_value_range_fails_for_out_of_range(self):
        records = [{"amount": 100.0}, {"amount": -50.0}]
        finding = self.validator.check_value_range(records, "amount", min_value=0.0)
        assert finding.passed is False
        assert finding.observed_value == 1

    def test_duplicate_check_passes_when_unique(self):
        records = [{"trade_id": "T001"}, {"trade_id": "T002"}]
        finding = self.validator.check_duplicates(records, "trade_id")
        assert finding.passed is True

    def test_duplicate_check_fails_with_duplicates(self):
        records = [{"trade_id": "T001"}, {"trade_id": "T001"}]
        finding = self.validator.check_duplicates(records, "trade_id")
        assert finding.passed is False
        assert finding.observed_value == 1

    def test_empty_records_null_check_passes(self):
        finding = self.validator.check_null_rate([], "price")
        assert finding.passed is True


class TestExceptionClassifier:

    def setup_method(self):
        self.classifier = ExceptionClassifier()

    def test_no_exception_when_reconciliation_passes(self):
        result = ReconciliationResult("F1", 1000, 1000, True, 0.0)
        exc = self.classifier.classify_reconciliation(result)
        assert exc is None

    def test_warning_for_moderate_row_variance(self):
        result = ReconciliationResult("F1", 1000, 900, False, 10.0)
        exc = self.classifier.classify_reconciliation(result)
        assert exc is not None
        assert exc.severity == "WARNING"

    def test_critical_for_large_row_variance(self):
        result = ReconciliationResult("F1", 1000, 700, False, 30.0)
        exc = self.classifier.classify_reconciliation(result)
        assert exc.severity == "CRITICAL"

    def test_findings_classified_by_severity(self):
        from validation.data_reconciler import ValidationFinding
        findings = [
            ValidationFinding("price", "NULL_RATE", False, 10.0, 0.0, "10% nulls"),
        ]
        exceptions = self.classifier.classify_findings("pricing_feed", findings)
        assert len(exceptions) == 1
        assert exceptions[0].severity == "CRITICAL"  # 10% > 5% threshold

    def test_duplicate_finding_classified_as_warning(self):
        from validation.data_reconciler import ValidationFinding
        findings = [
            ValidationFinding("trade_id", "DUPLICATE", False, 3, 0, "3 duplicates"),
        ]
        exceptions = self.classifier.classify_findings("trade_feed", findings)
        assert exceptions[0].severity == "WARNING"
        assert exceptions[0].auto_resolvable is True

    def test_build_report_no_exceptions_when_all_pass(self):
        row_result = ReconciliationResult("F1", 500, 500, True, 0.0)
        report = self.classifier.build_report("F1", row_result, [])
        assert report.passed is True
        assert len(report.exceptions) == 0

    def test_build_report_has_critical_on_row_failure(self):
        row_result = ReconciliationResult("F1", 1000, 600, False, 40.0)
        report = self.classifier.build_report("F1", row_result, [])
        assert report.has_critical is True

    def test_passed_findings_produce_no_exceptions(self):
        from validation.data_reconciler import ValidationFinding
        findings = [
            ValidationFinding("trade_id", "DUPLICATE", True, 0, 0, "no dupes"),
        ]
        exceptions = self.classifier.classify_findings("trade_feed", findings)
        assert exceptions == []
