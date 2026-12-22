# KNIME Analytics Platform Companion Workflow (`FinClose_3Way_Recon_Workflow`)

> **Integration Boundary:** The Python `finclose` CLI executes the core reconciliation and writes deterministic KNIME handoff files (`output/knime_handoff_exceptions.csv` and `output/knime_handoff_summary.json`). This directory provides an **importable KNIME Analytics Platform workflow folder** (`FinClose_3Way_Recon_Workflow/`) plus machine-readable schema contract (`knime_workflow_spec.json`) for low-code Finance analytics teams running KNIME 5.2+.

## KNIME Node Pipeline Graph

```mermaid
flowchart LR
    N1["#1 CSV Reader<br/>knime_handoff_exceptions.csv<br/>(13 columns)"] --> N3["#3 Joiner<br/>Left Outer Join<br/>reference_id = invoice_id"]
    N2["#2 CSV Reader<br/>vendor_invoices.csv<br/>(Cost Center / WBS)"] --> N3
    N3 --> N4["#4 Rule Engine<br/>Escalation Tier<br/>P1..P4"]
    N4 --> N5["#5 Math Formula<br/>Exposure IDR M &<br/>SLA Risk Score"]
    N5 --> N6["#6 GroupBy<br/>Owner x Severity<br/>Workload Rollup"]
    N6 --> N7["#7 Python Script<br/>Validate knime_handoff_summary.json<br/>& Proof-of-Cash Gate"]
    N7 --> N8["#8 Excel Writer<br/>KNIME_Close_Escalation_Pack.xlsx"]
```

## Node Inventory

| Node ID | Node Type | Key Configuration |
|---:|---|---|
| 1 | `CSV Reader` | Reads `../../../output/knime_handoff_exceptions.csv` (relative to `FinClose_3Way_Recon_Workflow/`, UTF-8, exact 13 columns). |
| 2 | `CSV Reader` | Reads `../../../data/period_2026_11/vendor_invoices.csv` (17 ERP columns) for Cost Center & WBS enrichment. |
| 3 | `Joiner` | Left outer join matching `reference_id` (left) to `invoice_id` (right). |
| 4 | `Rule Engine` | Maps `severity`, `exposure_idr`, and `sla_days` to `P1_IMMEDIATE`, `P2_URGENT`, `P3_STANDARD`, or `P4_MONITOR`. |
| 5 | `Math Formula` | Computes `exposure_millions_idr = $exposure_idr$ / 1000000.0` and SLA-weighted priority score. |
| 6 | `GroupBy` | Groups by `owner`, `severity`, and `escalation_tier`, computing `COUNT(ticket_id)`, `SUM(exposure_idr)`, `SUM(exposure_millions_idr)`, and `MIN(sla_days)`. |
| 7 | `Python Script` | Validates all 10 top-level keys of `../../../output/knime_handoff_summary.json`, verifies upstream ERP source provenance across all 7 CSV extracts (`purchase_orders.csv`, `goods_receipts.csv`, `vendor_invoices.csv`, `bank_statements.csv`, `gl_cash_ledger.csv`, `bank_account_balances.csv`, `fx_rates.csv`), enforces `proof_of_cash.status == "TIED"`, and appends close gate metadata. |
| 8 | `Excel Writer` | Writes `Owner_Escalation_Summary` and `KPI_Gate_Check` sheets to `../../../output/KNIME_Close_Escalation_Pack.xlsx`. |

## Step-by-Step Import in KNIME Analytics Platform

1. Run the Python close engine to generate fresh handoff files:
   ```powershell
   uv run finclose run --data-dir data/period_2026_11 --output-dir output --period 2026-11
   ```
2. Open **KNIME Analytics Platform (5.2+)** and select **`File -> Import KNIME Workflow...`**.
3. Choose **`Select root directory`** and browse to `integrations/knime/FinClose_3Way_Recon_Workflow`.
4. Confirm relative workflow paths in `CSV Reader (#1)` (`knime_handoff_exceptions.csv`), `CSV Reader (#2)` (`vendor_invoices.csv`), and `Python Script (#7)` (`knime_handoff_summary.json`).
5. Click **`Execute All`** (`Shift + F7`) to generate `KNIME_Close_Escalation_Pack.xlsx`.

## Verified Schema & XML Parity

`tests/test_excel_and_exports.py` parses `workflow.knime`, `workflowset.meta`, and all 8 node `settings.xml` files with `xml.etree.ElementTree`, asserting well-formed XML, node-to-spec parity, exact 13-column header parity against `output/knime_handoff_exceptions.csv`, and exact 10-key top-level parity against `output/knime_handoff_summary.json`.
