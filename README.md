# Data Operations Pipeline Monitor POC

**Role:** Data Operations Engineer — La Fosse (Global Financial Services Client)
**Stack:** Python · SQL · AWS (S3, Athena, Glue) · dbt · Grafana · Azure DevOps

---

## Architecture

```
Inbound Data Feeds
  ├── Vendor SFTP feeds (market data, pricing, reference data)
  ├── AWS S3 landing zone (daily batch / event-driven)
  └── Internal pipeline outputs (Glue jobs, MWAA DAGs)
          │
          ▼  Pipeline Health Monitor
  ┌──────────────────────────────────────────┐
  │  monitor/pipeline_health.py              │
  │  - FeedArrivalMonitor  (SLA tracking)    │
  │  - SchemaChangeDetector (drift detect)   │
  │  - PipelineHealthChecker (status rollup) │
  └──────────────────────────────────────────┘
          │
          ▼  Data Validation & Reconciliation
  ┌──────────────────────────────────────────┐
  │  validation/data_reconciler.py           │
  │  - RowCountReconciler  (feed vs expected) │
  │  - ValueRangeValidator (anomaly detect)  │
  │  - ExceptionClassifier (triage + report) │
  └──────────────────────────────────────────┘
          │
          ▼
  Grafana Dashboards / SLA Reports / Exception Runbooks
```

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Monitoring | Python (feed arrival tracking, SLA checks, schema drift detection) |
| Validation | SQL-style reconciliation logic, value range checks, exception classification |
| Data Quality | dbt-style source freshness + schema validation patterns |
| Infrastructure | AWS S3, Athena, Glue, MWAA |
| CI/CD | Azure DevOps YAML pipelines |

---

## Project Structure

```
la-fosse-data-ops-pipeline-poc/
├── monitor/
│   └── pipeline_health.py        # Feed arrival SLA, schema drift, health rollup
├── validation/
│   └── data_reconciler.py        # Row-count reconciliation, value validation, exceptions
├── tests/
│   ├── test_pipeline_health.py
│   └── test_data_reconciler.py
├── azure-pipelines.yml           # CI/CD: pytest + exception gate + deploy
└── requirements.txt
```

---

## Key Capabilities Demonstrated

1. **Feed arrival SLA monitoring** — track expected vs actual arrival times, classify late/missing feeds
2. **Schema drift detection** — compare current schema against expected, report column changes
3. **SQL-based reconciliation** — row-count, value-range, and null-rate validation
4. **Exception classification** — triage by severity (CRITICAL/WARNING/INFO), generate runbook entries
5. **Operational health rollup** — aggregate feed status for Grafana-compatible dashboard payloads
