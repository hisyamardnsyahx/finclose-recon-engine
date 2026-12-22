# FinClose Reconciliation Engine

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![SQLite SQL](https://img.shields.io/badge/SQLite-SQL%20Ledger%20%26%20Views-003B57?logo=sqlite&logoColor=white)
![Excel openpyxl + VBA](https://img.shields.io/badge/Excel-.xlsx%20Formulas%20%2B%20VBA%20(.bas)-217346?logo=microsoftexcel&logoColor=white)
![Power Automate](https://img.shields.io/badge/Power%20Automate-Logic%20Apps%20Flow%20%2B%20Webhook-0066FF)
![KNIME 5.2+](https://img.shields.io/badge/KNIME-5.2%2B%20XML%20Workflow%20DAG-FFD800?logoColor=black)
![License MIT](https://img.shields.io/badge/License-MIT-0F2744)

**FinClose Reconciliation Engine** automates the monthly financial close workflow for multi-currency industrial engineering operations—ingesting ERP CSV extracts, enforcing a deterministic data quality gate, running 3-way AP matching and multi-pass Bank-to-GL Proof of Cash clearing with exact `Decimal` arithmetic, and generating an audit-ready SQLite close ledger, formula-driven Excel close pack, self-contained HTML/SVG executive reports, and schema-verified Excel VBA, Power Automate, and KNIME companion workflows. It eliminates spreadsheet-heavy manual close checks and routes prioritized, owner-assigned exception queues before Trial Balance lock.

> **Simulated Dataset Disclaimer:** All ERP extracts, vendor names, bank accounts, and transaction figures in this repository belong to a fictional Indonesian industrial/infrastructure engineering company (**PT Nusantara Grid Solutions**, entities `ID01`, `ID02`, `SG01`) created exclusively for technical portfolio demonstration. This project is an independent showcase and claims no official affiliation with or endorsement by Siemens or any real-world organization.

---

## Business Problem vs. Digitalized Workflow

| Close Activity | Manual Finance Process (Legacy Pain Point) | Digitalized Control in `finclose-recon-engine` | Measurable Control Output |
|---|---|---|---|
| **ERP Extract Validation** | Broken dates, missing FX rates, or malformed rows break VLOOKUP sheets mid-close. | Pre-reconciliation Data Quality Gate (`data_quality.py`) checks required fields, ISO currencies, numeric positivity, dates, FX coverage, and duplicate IDs. | `479` rows checked; `2` malformed rows quarantined cleanly (`99.58%` pass rate) without crashing batch runs. |
| **3-Way AP Matching & Tax Checks** | Manual PO-to-GR-to-Invoice cross-checks miss partial deliveries, FX timing vs. true price drift, duplicate billings, PPN/PPh 23 errors, and split-PO DoA evasion. | Exact `Decimal` 3-way matcher (`ap_reconciler.py`) prorates expected net at invoice-date FX, validates Indonesian PPN (`11%` effective under UU HPP / PMK 131/2024) & PPh 23 (`2%` domestic services), and detects 7-day sub-threshold PO splitting. | `70` validated invoices classified deterministically (`4` valid partial deliveries matched, `47` auto-matched, `23` AP exceptions + `1` split-PO alert). |
| **Multi-Currency Bank-to-GL Clearing** | Manual ticking of bank wires against GL cash postings struggles with 1:N batch wires, transposed-digit errors, cutoff timing, and foreign-currency revaluation. | 4-pass greedy deterministic matcher (`bank_reconciler.py`) clears 1:1 exact, 1:N batch wires, transposed-digit posting errors (`diff % 9 == 0`), bank charges/credits, and cutoff items, then ties out native Proof of Cash and translates at PSAK 221 / IAS 21 closing FX. | All `3` cash accounts (`101100-IDR`, `101200-USD`, `101300-EUR`) tie out to `IDR 0` unexplained difference (`TIED`). |
| **Audit Trail & Repeatable Re-Runs** | Ad-hoc spreadsheet edits overwrite prior runs and produce duplicate lines when extracts are refreshed. | Transactional SQLite close ledger (`ledger_db.py`) atomically replaces period facts per re-run while appending immutable audit rows to `recon_runs` and exposing 3 analytical SQL views. | Idempotent re-runs with zero duplicate fact rows and SQL-queryable close KPIs. |
| **Controller Review & Exception Routing** | Exceptions sit in static emails without clear owners, SLAs, or adjusting journal templates. | Live-formula 6-sheet Excel pack (`excel_builder.py`, `379` formulas) paired with importable Excel VBA macros, Power Automate HTTP webhook flow, and KNIME 5.2+ XML escalation DAG. | `38` prioritized tickets routed across `8` Finance owners with SLA tiers and SAP FB50-ready JE CSV export. |

---

## Architecture & End-to-End Data Flow

```mermaid
flowchart TB
    subgraph Inputs["Bundled ERP Extracts (data/period_2026_11/)"]
        ERP["7 ERP CSV Files (479 rows)<br/>purchase_orders, goods_receipts, vendor_invoices,<br/>bank_statements, gl_cash_ledger, bank_account_balances, fx_rates"]
        CFG["rules_config.json<br/>Tolerances, PPN 11%, PPh 23 2%,<br/>DoA Split Threshold &amp; Exception Routing"]
    end

    subgraph Runtime["Runtime-Executed Python Engine (uv run finclose)"]
        DQ["data_quality.py<br/>Schema, FX &amp; Key Gate<br/>(Quarantine Malformed Rows)"]
        AP["ap_reconciler.py<br/>3-Way AP Matching,<br/>Tax Compliance &amp; Split-PO Alert"]
        BK["bank_reconciler.py<br/>4-Pass Cash Clearing &amp;<br/>PSAK 221 Proof of Cash"]
        DB["ledger_db.py<br/>Idempotent SQLite Ledger<br/>(6 Tables + 3 SQL Views)"]
        XL["excel_builder.py<br/>6-Sheet Formula Workbook<br/>(379 Live Excel Formulas)"]
        EX["workflow_exports.py<br/>HTML5/SVG/Markdown Reports,<br/>Webhook JSON/POST &amp; KNIME Handoffs"]
    end

    subgraph Companion["Importable Companion Integration Packs (integrations/)"]
        VBA["Excel VBA (.bas)<br/>FinCloseReviewMacro.bas<br/>5 Controller Review Macros"]
        PA["Power Automate (.json)<br/>exception_routing_flow.json<br/>Teams + Outlook + SharePoint"]
        KN["KNIME 5.2+ XML DAG<br/>FinClose_3Way_Recon_Workflow/<br/>8 Nodes -> Escalation Pack"]
    end

    ERP --> DQ
    CFG --> DQ
    DQ --> AP
    DQ --> BK
    AP --> DB
    BK --> DB
    DQ --> DB
    DB --> XL
    DB --> EX
    XL -. "Import .bas into .xlsm" .-> VBA
    EX -. "HTTP POST / Import Flow" .-> PA
    EX -. "CSV + JSON Handoff" .-> KN
    ERP -. "Cost Center &amp; WBS Join" .-> KN
```

---

## Visual Preview & Verified Output Metrics (`Period 2026-11`)

![Month-End Reconciliation Summary](docs/preview/recon_summary_chart.svg)

*Generated deterministically by `uv run finclose run --data-dir data/period_2026_11 --output-dir output --period 2026-11`. Full executive write-up: [docs/preview/sample_close_brief.md](docs/preview/sample_close_brief.md).*

### Verified Pipeline Metrics (Verbatim from `output/close_brief.md` & `output/knime_handoff_summary.json`)

| Control Domain | Metric | Verified Output (`2026-11`) |
|---|---|---|
| **Data Quality Gate** | Source Rows Checked / Passed / Quarantined | `479` / `477` / `2` (`99.58%` pass rate; `8` error issues, `2` warnings) |
| **AP 3-Way Matching** | Validated Vendor Invoices Processed | `70` (`4` valid partial deliveries matched cleanly) |
| **AP 3-Way Matching** | Auto-Match Rate (`MATCHED_EXACT` + `MATCHED_WITHIN_TOLERANCE`) | `67.14%` (`47` / `70`: `41` exact, `6` within tolerance) |
| **AP 3-Way Matching** | Exception Invoices by Primary Status | `23` (`3` duplicate, `3` missing PO, `3` missing GR, `4` qty variance, `5` price variance, `5` tax discrepancy) |
| **AP 3-Way Matching** | Secondary Compliance Alerts | `1` `SPLIT_PO_ALERT` (`IDR 116,000,000` clustered across `INV-2026-11-0035..0037`) |
| **AP Monetary Totals** | Total Invoiced Net / Expected Prorated Net / Abs. Price Variance | `IDR 14,871,485,210` / `IDR 14,566,807,000` / `IDR 304,878,210` |
| **Bank-to-GL Clearing** | Reconciled Cash Rows / GL Lines Accounted | `72` rows (`70` GL lines): `48` exact, `4` batch wires, `2` GL posting errors, `4` deposits in transit, `4` outstanding checks, `4` bank credits, `6` bank fees |
| **Proof of Cash (PSAK 221)** | `101100-IDR` (Close FX `1`) | Adjusted Bank `IDR 12,207,680,000` vs. Adjusted GL `IDR 12,207,680,000` (`IDR 0` diff, `TIED`) |
| **Proof of Cash (PSAK 221)** | `101200-USD` (Close FX `15,900`) | Adjusted Bank `USD 318,974.50` (`IDR 5,071,694,550`) vs. Adjusted GL `USD 318,974.50` (`IDR 0` diff, `TIED`) |
| **Proof of Cash (PSAK 221)** | `101300-EUR` (Close FX `17,200`) | Adjusted Bank `EUR 226,545.00` (`IDR 3,896,574,000`) vs. Adjusted GL `EUR 226,545.00` (`IDR 0` diff, `TIED`) |
| **Proof of Cash (PSAK 221)** | Consolidated Adjusted Cash & Tie-Out Status | `IDR 21,175,948,550` vs. `IDR 21,175,948,550` (`IDR 0` unexplained difference, **`TIED`**) |
| **Exception Action Queue** | Routed Open Tickets & Total Exposure | `38` tickets (`7` CRITICAL, `21` HIGH, `4` MEDIUM, `6` LOW) totaling `IDR 1,798,245,780` |
| **Excel Close Pack** | Verified Worksheets & Live Formulas (`data_only=False`) | `6` sheets, **`379` live Excel formulas** (`SUM`, `SUMIF`, `SUMIFS`, `COUNTIF`, `COUNTA`, `ABS`, `IF`) |

---

## Quickstart & Verification (Windows PowerShell)

### Prerequisites
- [`uv`](https://docs.astral.sh/uv/) (`0.7+`). Python `3.12` is pinned via `.python-version` (`3.12`) and `pyproject.toml` (`requires-python = ">=3.12,<3.14"`), so `uv sync` runs cleanly with zero external cloud accounts or API keys.

### Run End-to-End Pipeline & Full Verification Suite

```powershell
cd D:\siemen\finclose-recon-engine
uv sync
uv run pytest -v
uv run finclose run --data-dir data/period_2026_11 --output-dir output --period 2026-11
uv run finclose verify-pack --xlsx output/MonthEnd_Recon_Pack_2026-11.xlsx
uv run finclose query --db output/recon_ledger.db --view v_close_kpi_summary
```

### Additional CLI Queries & Optional Live Webhook Delivery

```powershell
# Inspect owner workload aging and vendor variance leaderboards from SQLite
uv run finclose query --db output/recon_ledger.db --view v_exception_aging_by_owner
uv run finclose query --db output/recon_ledger.db --view v_vendor_variance_ranking

# Optional: POST exception_webhooks.json live to a Power Automate HTTP Request Trigger URL
uv run finclose run --data-dir data/period_2026_11 --output-dir output --period 2026-11 --webhook-url "<POWER_AUTOMATE_HTTP_TRIGGER_URL>"
```

---

## Output Artifacts & Integration Boundary Guide

This project explicitly separates **runtime-executed Python engines** (which execute locally on every `uv run finclose` invocation) from **importable companion integration packs** (designed to be imported into desktop Microsoft Excel, Power Automate, and KNIME Analytics Platform, and continuously parity-tested in `tests/test_excel_and_exports.py`).

### A. Runtime-Executed Artifacts (`output/`, git-ignored on fresh clones)

| Generated File | Producer Module | Contents & Purpose |
|---|---|---|
| `output/recon_ledger.db` | `src/finclose/ledger_db.py` | Idempotent SQLite ledger with 6 tables (`recon_runs`, `dq_issues`, `ap_three_way_results`, `bank_gl_results`, `proof_of_cash_summary`, `exceptions`) and 3 analytical views (`v_close_kpi_summary`, `v_exception_aging_by_owner`, `v_vendor_variance_ranking`). |
| `output/MonthEnd_Recon_Pack_2026-11.xlsx` | `src/finclose/excel_builder.py` | 6-sheet corporate workbook (`Executive_Summary`, `AP_3Way_Recon`, `Bank_GL_Recon`, `Exception_Action_Log`, `Data_Quality_Report`, `SQL_Summary_Views`) containing `379` live Excel formulas, frozen panes, auto-filters, currency formats, and conditional formatting. |
| `output/close_report.html` | `src/finclose/workflow_exports.py` | Self-contained HTML5 month-end close report with zero external CDN dependencies, inline executive SVG dashboard, full exception queue, and DQ issue table. |
| `output/recon_summary_chart.svg` | `src/finclose/workflow_exports.py` | Deterministic 1200x640 vector summary chart (committed preview copy at `docs/preview/recon_summary_chart.svg`). |
| `output/close_brief.md` | `src/finclose/workflow_exports.py` | Executive Markdown close brief with KPI scorecard, AP breakdown, Proof of Cash table, and top priority tickets (committed preview copy at [docs/preview/sample_close_brief.md](docs/preview/sample_close_brief.md)). |
| `output/exception_webhooks.json` | `src/finclose/workflow_exports.py` | Schema v1.0 Power Automate HTTP trigger payload (`+ webhook_delivery_log.json` when `--webhook-url` is passed; live HTTP POST tested offline against Python `ThreadingHTTPServer`). |
| `output/knime_handoff_exceptions.csv` | `src/finclose/workflow_exports.py` | UTF-8 13-column exception table matching `knime_workflow_spec.json` and KNIME Node #1 (`CSV Reader`). |
| `output/knime_handoff_summary.json` | `src/finclose/workflow_exports.py` | 10-key JSON close summary consumed and validated by KNIME Node #7 (`Python Script`). |

### B. Importable Companion Integration Packs (`integrations/`, schema- & XML-verified in `pytest`)

| Finance Tool | Repository Artifacts | What It Provides & How Parity Is Verified | Guide |
|---|---|---|---|
| **Excel VBA** | `integrations/vba/FinCloseReviewMacro.bas` | Standard `.bas` VBA module (`Attribute VB_Name`, `Option Explicit`) implementing 5 controller review macros (`HighlightCriticalExceptions`, `FilterExceptionsByOwner`, `GenerateOwnerActionSheets`, `VerifyProofOfCashTieOut`, `ExportApprovedJournalCSV`) plus 2 sign-off helpers (`MarkSelectedTicketReviewed`, `ResetAllReconFilters`). `pytest` verifies exact macro declarations and all 6 worksheet names against `excel_builder.py`. | [integrations/vba/README.md](integrations/vba/README.md) |
| **Power Automate** | `integrations/power_automate/exception_routing_flow.json` | Azure Logic Apps / Power Automate (`2016-06-01`) workflow definition with HTTP Request trigger, `Parse_JSON`, Proof-of-Cash `BREAK` controller hold alert, `Apply_to_each`, and `Switch_By_Severity` (`CRITICAL`, `HIGH`, `MEDIUM`, default) routing to Teams Adaptive Cards, Outlook Email, and SharePoint Tracker. `pytest` verifies 100% trigger/parser schema parity against `output/exception_webhooks.json`. | [integrations/power_automate/README.md](integrations/power_automate/README.md) |
| **KNIME Analytics Platform** | `integrations/knime/FinClose_3Way_Recon_Workflow/` + `integrations/knime/knime_workflow_spec.json` | Authentic importable KNIME 5.2+ workflow folder (`workflowset.meta`, `workflow.knime`, and 8 per-node `settings.xml` files: `CSV Reader (#1)`, `CSV Reader (#2)`, `Joiner (#3)`, `Rule Engine (#4)`, `Math Formula (#5)`, `GroupBy (#6)`, `Python Script (#7)`, `Excel Writer (#8)`). `pytest` XML-parses every file, confirms an acyclic DAG matching `knime_workflow_spec.json`, and asserts exact 13-column CSV and 10-key JSON parity. | [integrations/knime/README.md](integrations/knime/README.md) |

---

## Repository Structure

```text
finclose-recon-engine/
├── .github/workflows/ci.yml              # GitHub Actions CI (uv sync, pytest, run, verify-pack, query)
├── .gitignore                            # Ignores output/, .venv/, .pytest_cache/, __pycache__/
├── .python-version                       # Pinned to 3.12 for clean Windows/Linux uv execution
├── LICENSE                               # MIT License
├── pyproject.toml                        # Hatchling package & `finclose` CLI entrypoint
├── uv.lock                               # Reproducible locked dependency graph
├── data/period_2026_11/                  # 7 ERP CSV extracts (479 rows) + rules_config.json
├── docs/preview/
│   ├── recon_summary_chart.svg           # Committed deterministic SVG dashboard preview
│   └── sample_close_brief.md             # Committed deterministic executive close brief
├── integrations/
│   ├── vba/                              # FinCloseReviewMacro.bas + import guide
│   ├── power_automate/                   # exception_routing_flow.json + deployment guide
│   └── knime/
│       ├── FinClose_3Way_Recon_Workflow/ # Authentic KNIME XML DAG (workflow.knime, workflowset.meta, 8 settings.xml)
│       ├── knime_workflow_spec.json      # Machine-readable node/edge/schema contract
│       └── README.md                     # KNIME import & execution guide
├── src/finclose/                         # Core Python reconciliation, SQLite, Excel & export modules
└── tests/                                # Automated unit, parity & end-to-end pytest suite
```

---

## License

Released under the [MIT License](LICENSE).
