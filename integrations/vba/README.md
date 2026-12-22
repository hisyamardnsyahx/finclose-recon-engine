# Excel VBA Companion Review Suite (`FinCloseReviewMacro.bas`)

> **Integration Boundary:** The Python `finclose` engine executes the reconciliation and writes the live-formula workbook (`output/MonthEnd_Recon_Pack_2026-11.xlsx`). `FinCloseReviewMacro.bas` is an **importable Excel VBA companion module** designed for Finance controllers and close accountants who review, delegate, verify tie-outs, and export SAP adjusting journal entries directly inside Microsoft Excel.

## Included Macros

| Macro (`Sub`) | Target Worksheet(s) | Purpose |
|---|---|---|
| `HighlightCriticalExceptions` | `Exception_Action_Log` | Highlights `CRITICAL` (red) and `HIGH` (amber) tickets, activates AutoFilter on urgent blockers, and reports combined IDR exposure. |
| `FilterExceptionsByOwner` | `Exception_Action_Log` | Interactive owner filter (column `H`) for daily month-end close standups across AP, Tax, Treasury, Procurement, Warehouse, and GL teams. |
| `GenerateOwnerActionSheets` | `Exception_Action_Log` | Splits open tickets into per-owner `ACT_<Owner>` tabs with live `=SUM(J4:J...)` exposure totals for clean delegation. |
| `VerifyProofOfCashTieOut` | `Executive_Summary` | Recalculates and audits Row 42 (`Unexplained Difference (IDR)`) and Row 43 (`Tie-Out Status`) across `101100-IDR`, `101200-USD`, `101300-EUR`, and `Consolidated IDR`. |
| `ExportApprovedJournalCSV` | `Bank_GL_Recon`, `Exception_Action_Log` | Exports SAP FB50-ready adjusting journal entry CSV (`FinClose_SAP_Journal_Upload.csv`) for unrecorded bank fees, bank credits, transposed-digit GL corrections, and reviewer-approved AP tickets. |
| `MarkSelectedTicketReviewed` | `Exception_Action_Log` | Stamps column `M` (`ReviewStatus = APPROVED`) and timestamped reviewer notes in column `N`. |
| `ResetAllReconFilters` | `AP_3Way_Recon`, `Bank_GL_Recon`, `Exception_Action_Log`, `Data_Quality_Report` | Clears active filters across all detail tabs and returns focus to `Executive_Summary`. |

## Step-by-Step Import & Execution in Microsoft Excel

1. Generate the close workbook via the Python CLI:
   ```powershell
   uv run finclose run --data-dir data/period_2026_11 --output-dir output --period 2026-11
   ```
2. Open `output/MonthEnd_Recon_Pack_2026-11.xlsx` in Microsoft Excel and save a macro-enabled review copy (`File -> Save As -> Excel Macro-Enabled Workbook (.xlsm)`).
3. Press **`Alt + F11`** to open the Visual Basic for Applications (VBA) Editor.
4. Choose **`File -> Import File...`** and select `integrations/vba/FinCloseReviewMacro.bas`.
5. Confirm `FinCloseReviewMacro` appears under `Modules` in the Project Explorer, then press **`Alt + Q`** to return to Excel.
6. Press **`Alt + F8`** (Macro Dialog) to run any macro (for example, `VerifyProofOfCashTieOut`, `HighlightCriticalExceptions`, `GenerateOwnerActionSheets`, or `ExportApprovedJournalCSV`).

## Verified Schema Parity

Automated tests in `tests/test_excel_and_exports.py` verify that `FinCloseReviewMacro.bas` includes `Attribute VB_Name`, `Option Explicit`, all 5 primary Finance review macros, and exact references to all 6 worksheet names emitted by `src/finclose/excel_builder.py`.
