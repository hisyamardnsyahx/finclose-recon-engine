# Month-End Financial Close Executive Brief — Period 2026-11

**Company:** PT Nusantara Grid Solutions  
**Accounting Period:** `2026-11`  
**Proof-of-Cash Status:** `TIED` (Consolidated Unexplained Difference: `IDR 0`)

## 1. Executive KPI Scorecard

| Control Domain | Metric | Verified Output |
|---|---|---|
| Data Quality Gate | Source Rows Checked / Passed / Quarantined | 479 / 477 / 2 (99.58%) |
| AP 3-Way Matching | Validated Vendor Invoices Processed | 70 (4 valid partial deliveries matched) |
| AP 3-Way Matching | Auto-Match Rate (Exact + Tolerance) | 67.1% (47 / 70) |
| AP 3-Way Matching | Total Invoiced Net (IDR) | IDR 14,871,485,210 |
| AP 3-Way Matching | Total Expected Prorated Net (IDR) | IDR 14,566,807,000 |
| AP 3-Way Matching | Total Absolute Price Variance (IDR) | IDR 304,878,210 |
| Bank-to-GL Clearing | Reconciled Cash Lines (Exact / Batch / Posting Error) | 48 / 4 / 2 |
| Proof of Cash | Consolidated Adjusted Bank vs Adjusted GL (PSAK 221) | IDR 21,175,948,550 vs IDR 21,175,948,550 (Diff: IDR 0) |
| Exception Queue | Open Routed Tickets (Critical / High / Medium / Low) | 38 (7 / 21 / 4 / 6) |
| Exception Queue | Total Monetary Exposure Routed | IDR 1,798,245,780 |

## 2. AP 3-Way Match Status Breakdown

| Primary Match Status | Invoice Count | Invoiced Net (IDR) | Share |
|---|---:|---:|---:|
| `MATCHED_EXACT` | 41 | IDR 10,743,574,200 | 58.6% |
| `MATCHED_WITHIN_TOLERANCE` | 6 | IDR 761,750,130 | 8.6% |
| `DUPLICATE_INVOICE` | 3 | IDR 412,700,800 | 4.3% |
| `MISSING_PO` | 3 | IDR 215,000,000 | 4.3% |
| `MISSING_GR` | 3 | IDR 493,600,000 | 4.3% |
| `QTY_VARIANCE` | 4 | IDR 749,385,200 | 5.7% |
| `PRICE_VARIANCE` | 5 | IDR 987,474,880 | 7.1% |
| `TAX_DISCREPANCY` | 5 | IDR 508,000,000 | 7.1% |

## 3. Bank-to-GL Proof of Cash Tie-Out (Native & PSAK 221 Closing FX IDR)

| Account | Currency | Close FX | Adjusted Bank (Native) | Adjusted GL (Native) | Adjusted Bank (IDR) | Unexplained Diff (IDR) | Status |
|---|---|---:|---:|---:|---:|---:|---|
| `101100-IDR` | IDR | 1 | IDR 12,207,680,000 | IDR 12,207,680,000 | IDR 12,207,680,000 | IDR 0 | `TIED` |
| `101200-USD` | USD | 15,900 | USD 318,974.50 | USD 318,974.50 | IDR 5,071,694,550 | IDR 0 | `TIED` |
| `101300-EUR` | EUR | 17,200 | EUR 226,545.00 | EUR 226,545.00 | IDR 3,896,574,000 | IDR 0 | `TIED` |
| **CONSOLIDATED** | **IDR** | — | — | — | **IDR 21,175,948,550** | **IDR 0** | **`TIED`** |

## 4. Top Priority Close Exceptions Requiring Action

| Ticket ID | Severity | Exception Type | Owner | SLA (Days) | Exposure (IDR) | Reference |
|---|---|---|---|---:|---:|---|
| `EXC-2026-11-AP-023` | `CRITICAL` | `DUPLICATE_INVOICE` | AP Operations Lead | 1 | IDR 202,700,800 | `INV-2026-11-0063-DUP` |
| `EXC-2026-11-AP-021` | `CRITICAL` | `DUPLICATE_INVOICE` | AP Operations Lead | 1 | IDR 135,000,000 | `INV-2026-11-0061` |
| `EXC-2026-11-AP-024` | `CRITICAL` | `SPLIT_PO_ALERT` | Internal Controls & Audit | 2 | IDR 116,000,000 | `INV-2026-11-0035, INV-2026-11-0036, INV-2026-11-0037` |
| `EXC-2026-11-AP-018` | `CRITICAL` | `MISSING_PO` | Procurement & Sourcing Lead | 2 | IDR 88,000,000 | `INV-2026-11-0065` |
| `EXC-2026-11-AP-022` | `CRITICAL` | `DUPLICATE_INVOICE` | AP Operations Lead | 1 | IDR 75,000,000 | `INV-2026-11-0062R` |
| `EXC-2026-11-AP-020` | `CRITICAL` | `MISSING_PO` | Procurement & Sourcing Lead | 2 | IDR 64,000,000 | `INV-2026-11-0067` |
| `EXC-2026-11-AP-019` | `CRITICAL` | `MISSING_PO` | Procurement & Sourcing Lead | 2 | IDR 63,000,000 | `INV-2026-11-0066` |
| `EXC-2026-11-AP-017` | `HIGH` | `MISSING_GR` | Warehouse & Receiving Lead | 2 | IDR 223,600,000 | `INV-2026-11-0060` |
| `EXC-2026-11-AP-015` | `HIGH` | `MISSING_GR` | Warehouse & Receiving Lead | 2 | IDR 145,000,000 | `INV-2026-11-0058` |
| `EXC-2026-11-AP-016` | `HIGH` | `MISSING_GR` | Warehouse & Receiving Lead | 2 | IDR 125,000,000 | `INV-2026-11-0059` |
| `EXC-2026-11-AP-008` | `HIGH` | `QTY_VARIANCE` | Warehouse & Receiving Lead | 2 | IDR 90,128,400 | `INV-2026-11-0051` |
| `EXC-2026-11-AP-007` | `HIGH` | `QTY_VARIANCE` | Warehouse & Receiving Lead | 2 | IDR 66,000,000 | `INV-2026-11-0050` |

---
*Generated deterministically by `finclose-recon-engine` using simulated industrial ERP data for PT Nusantara Grid Solutions.*
