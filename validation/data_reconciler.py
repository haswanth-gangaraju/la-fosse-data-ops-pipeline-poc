"""
Data Reconciliation & Validation Framework.

SQL-style data quality checks for operational financial data feeds:
1. RowCountReconciler  — validates actual row counts against expected thresholds
2. ValueRangeValidator — detects out-of-range, null, and duplicate values
3. ExceptionClassifier — classifies exceptions by severity and generates runbook entries
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class ReconciliationResult:
    feed_name: str
    expected_rows: int
    actual_rows: int
    passed: bool
    variance_pct: float
    details: str = ""


@dataclass
class ValidationFinding:
    column: str
    check_type: str     # "NULL_RATE" | "RANGE" | "DUPLICATE"
    passed: bool
    observed_value: Any
    threshold: Any
    details: str = ""


@dataclass
class ExceptionRecord:
    feed_name: str
    severity: str       # "CRITICAL" | "WARNING" | "INFO"
    exception_type: str
    description: str
    recommended_action: str
    auto_resolvable: bool = False


@dataclass
class ReconciliationReport:
    feed_name: str
    row_check: Optional[ReconciliationResult]
    validation_findings: List[ValidationFinding] = field(default_factory=list)
    exceptions: List[ExceptionRecord] = field(default_factory=list)

    @property
    def has_critical(self) -> bool:
        return any(e.severity == "CRITICAL" for e in self.exceptions)

    @property
    def passed(self) -> bool:
        return not self.has_critical and all(f.passed for f in self.validation_findings)


# ---------------------------------------------------------------------------
# 1. Row Count Reconciler
# ---------------------------------------------------------------------------

class RowCountReconciler:
    """
    Validates that actual feed row counts fall within acceptable tolerance
    of expected counts. Used to detect missing or truncated data feeds.
    """

    def reconcile(
        self,
        feed_name: str,
        expected_rows: int,
        actual_rows: int,
        tolerance_pct: float = 5.0,
    ) -> ReconciliationResult:
        """
        Check if actual_rows is within tolerance_pct% of expected_rows.

        Args:
            feed_name: Name of the data feed
            expected_rows: Expected row count (from SLA spec or prior run)
            actual_rows: Actual row count received
            tolerance_pct: Acceptable variance percentage (default 5%)

        Returns:
            ReconciliationResult
        """
        if expected_rows == 0:
            variance_pct = 0.0 if actual_rows == 0 else 100.0
        else:
            variance_pct = abs(actual_rows - expected_rows) / expected_rows * 100

        passed = variance_pct <= tolerance_pct
        details = (
            f"Row count within {tolerance_pct}% tolerance"
            if passed
            else f"Row count variance {variance_pct:.1f}% exceeds {tolerance_pct}% threshold "
                 f"(expected={expected_rows}, actual={actual_rows})"
        )

        return ReconciliationResult(
            feed_name=feed_name,
            expected_rows=expected_rows,
            actual_rows=actual_rows,
            passed=passed,
            variance_pct=round(variance_pct, 2),
            details=details,
        )

    def reconcile_many(
        self,
        checks: List[Dict],
        tolerance_pct: float = 5.0,
    ) -> List[ReconciliationResult]:
        """
        Reconcile multiple feeds.
        Each check dict: {feed_name, expected_rows, actual_rows}
        """
        return [
            self.reconcile(
                c["feed_name"],
                c["expected_rows"],
                c["actual_rows"],
                c.get("tolerance_pct", tolerance_pct),
            )
            for c in checks
        ]


# ---------------------------------------------------------------------------
# 2. Value Range Validator
# ---------------------------------------------------------------------------

class ValueRangeValidator:
    """
    Validates data values within a feed — null rates, value ranges,
    and duplicate detection for key columns.
    """

    def check_null_rate(
        self,
        records: List[Dict],
        column: str,
        max_null_rate_pct: float = 0.0,
    ) -> ValidationFinding:
        """Check that null rate for a column does not exceed threshold."""
        total = len(records)
        if total == 0:
            return ValidationFinding(
                column=column, check_type="NULL_RATE",
                passed=True, observed_value=0.0, threshold=max_null_rate_pct,
                details="No records to validate",
            )
        nulls = sum(1 for r in records if r.get(column) is None or r.get(column) == "")
        null_rate_pct = nulls / total * 100
        passed = null_rate_pct <= max_null_rate_pct
        return ValidationFinding(
            column=column, check_type="NULL_RATE",
            passed=passed,
            observed_value=round(null_rate_pct, 2),
            threshold=max_null_rate_pct,
            details=(
                f"Null rate {null_rate_pct:.1f}% exceeds threshold {max_null_rate_pct}%"
                if not passed
                else f"Null rate {null_rate_pct:.1f}% within threshold"
            ),
        )

    def check_value_range(
        self,
        records: List[Dict],
        column: str,
        min_value: Optional[float] = None,
        max_value: Optional[float] = None,
    ) -> ValidationFinding:
        """Check that all numeric values for a column are within [min_value, max_value]."""
        violations = []
        for r in records:
            val = r.get(column)
            if val is None:
                continue
            try:
                numeric = float(val)
                if min_value is not None and numeric < min_value:
                    violations.append(numeric)
                elif max_value is not None and numeric > max_value:
                    violations.append(numeric)
            except (TypeError, ValueError):
                violations.append(val)

        passed = len(violations) == 0
        threshold = f"[{min_value}, {max_value}]"
        return ValidationFinding(
            column=column, check_type="RANGE",
            passed=passed,
            observed_value=len(violations),
            threshold=threshold,
            details=(
                f"{len(violations)} values outside range {threshold}"
                if not passed
                else f"All values within range {threshold}"
            ),
        )

    def check_duplicates(
        self,
        records: List[Dict],
        key_column: str,
    ) -> ValidationFinding:
        """Check for duplicate values in a key column."""
        values = [r.get(key_column) for r in records]
        seen: Dict[Any, int] = {}
        for v in values:
            seen[v] = seen.get(v, 0) + 1
        dupes = {v: c for v, c in seen.items() if c > 1}
        passed = len(dupes) == 0
        return ValidationFinding(
            column=key_column, check_type="DUPLICATE",
            passed=passed,
            observed_value=len(dupes),
            threshold=0,
            details=(
                f"Duplicate keys found: {list(dupes.keys())[:5]}"
                if not passed
                else "No duplicates"
            ),
        )


# ---------------------------------------------------------------------------
# 3. Exception Classifier
# ---------------------------------------------------------------------------

class ExceptionClassifier:
    """
    Classifies validation findings and reconciliation failures into
    structured exception records with severity and recommended actions.

    Severity rules:
    - CRITICAL: row count variance > 20%, missing columns, null rate on mandatory fields > 5%
    - WARNING: row count variance 5-20%, schema additions, duplicate keys
    - INFO: null rate within tolerance but non-zero, value range minor violations
    """

    CRITICAL_ROW_VARIANCE_PCT = 20.0
    WARNING_ROW_VARIANCE_PCT = 5.0

    def classify_reconciliation(self, result: ReconciliationResult) -> Optional[ExceptionRecord]:
        """Classify a row count reconciliation result."""
        if result.passed:
            return None

        severity = (
            "CRITICAL" if result.variance_pct > self.CRITICAL_ROW_VARIANCE_PCT
            else "WARNING"
        )
        return ExceptionRecord(
            feed_name=result.feed_name,
            severity=severity,
            exception_type="ROW_COUNT_VARIANCE",
            description=result.details,
            recommended_action=(
                "Immediately investigate upstream feed truncation or partial delivery. "
                "Check S3 landing zone for partial file. Escalate to vendor if SFTP."
                if severity == "CRITICAL"
                else "Monitor next run. Check upstream pipeline job logs for warnings."
            ),
            auto_resolvable=False,
        )

    def classify_findings(
        self,
        feed_name: str,
        findings: List[ValidationFinding],
    ) -> List[ExceptionRecord]:
        """Classify a list of validation findings into exception records."""
        exceptions: List[ExceptionRecord] = []

        for finding in findings:
            if finding.passed:
                continue

            if finding.check_type == "NULL_RATE":
                null_pct = finding.observed_value
                severity = "CRITICAL" if null_pct > 5.0 else "WARNING"
                exceptions.append(ExceptionRecord(
                    feed_name=feed_name,
                    severity=severity,
                    exception_type="NULL_RATE_BREACH",
                    description=f"Column '{finding.column}': {finding.details}",
                    recommended_action=(
                        "Investigate upstream data extraction — check if source field is populated. "
                        "Block downstream processing if mandatory column."
                        if severity == "CRITICAL"
                        else "Flag to upstream team. Monitor next 3 runs for trend."
                    ),
                    auto_resolvable=False,
                ))
            elif finding.check_type == "RANGE":
                exceptions.append(ExceptionRecord(
                    feed_name=feed_name,
                    severity="WARNING",
                    exception_type="VALUE_RANGE_BREACH",
                    description=f"Column '{finding.column}': {finding.details}",
                    recommended_action="Investigate source data for erroneous values. "
                                       "Check vendor data quality controls.",
                    auto_resolvable=False,
                ))
            elif finding.check_type == "DUPLICATE":
                exceptions.append(ExceptionRecord(
                    feed_name=feed_name,
                    severity="WARNING",
                    exception_type="DUPLICATE_KEY",
                    description=f"Column '{finding.column}': {finding.details}",
                    recommended_action="Apply deduplication logic if expected (e.g., CDC updates). "
                                       "Escalate to upstream if unexpected.",
                    auto_resolvable=True,
                ))

        return exceptions

    def build_report(
        self,
        feed_name: str,
        row_result: Optional[ReconciliationResult],
        findings: List[ValidationFinding],
    ) -> ReconciliationReport:
        """Build a full reconciliation report for a feed."""
        exceptions: List[ExceptionRecord] = []

        if row_result and not row_result.passed:
            exc = self.classify_reconciliation(row_result)
            if exc:
                exceptions.append(exc)

        exceptions.extend(self.classify_findings(feed_name, findings))

        return ReconciliationReport(
            feed_name=feed_name,
            row_check=row_result,
            validation_findings=findings,
            exceptions=exceptions,
        )
