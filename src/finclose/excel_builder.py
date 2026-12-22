"""Formula-driven 6-sheet Excel Month-End Close Reconciliation Pack builder and verifier."""

from __future__ import annotations

from pathlib import Path

import openpyxl
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from finclose.ledger_db import query_view
from finclose.models import PipelineResult, round_idr


REQUIRED_SHEETS: tuple[str, ...] = (
    "Executive_Summary",
    "AP_3Way_Recon",
    "Bank_GL_Recon",
    "Exception_Action_Log",
    "Data_Quality_Report",
    "SQL_Summary_Views",
)

AP_STATUS_ORDER: tuple[str, ...] = (
    "MATCHED_EXACT",
    "MATCHED_WITHIN_TOLERANCE",
    "DUPLICATE_INVOICE",
    "MISSING_PO",
    "MISSING_GR",
    "QTY_VARIANCE",
    "PRICE_VARIANCE",
    "TAX_DISCREPANCY",
)

BANK_STATUS_ORDER: tuple[str, ...] = (
    "CLEARED_EXACT",
    "CLEARED_BATCH",
    "GL_POSTING_ERROR",
    "UNRECORDED_BANK_FEE",
    "UNRECORDED_BANK_CREDIT",
    "DEPOSIT_IN_TRANSIT",
    "OUTSTANDING_CHECK",
    "UNIDENTIFIED_BANK_TX",
    "UNMATCHED_GL_ENTRY",
)

SEVERITY_ORDER: tuple[str, ...] = ("CRITICAL", "HIGH", "MEDIUM", "LOW")

# Corporate color palette (navy/slate/teal, high contrast)
NAVY_FILL = PatternFill("solid", fgColor="0F2744")
SUBHEADER_FILL = PatternFill("solid", fgColor="1E3A5F")
SECTION_FILL = PatternFill("solid", fgColor="DCE6F1")
TOTAL_FILL = PatternFill("solid", fgColor="EDF2F7")
ZEBRA_FILL = PatternFill("solid", fgColor="F8FAFC")

GREEN_FILL = PatternFill("solid", fgColor="DCFCE7")
AMBER_FILL = PatternFill("solid", fgColor="FEF3C7")
RED_FILL = PatternFill("solid", fgColor="FEE2E2")
BLUE_FILL = PatternFill("solid", fgColor="DBEAFE")

WHITE_BOLD_14 = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
WHITE_BOLD_10 = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
NAVY_BOLD_11 = Font(name="Calibri", size=11, bold=True, color="0F2744")
BOLD_10 = Font(name="Calibri", size=10, bold=True, color="0F172A")
REGULAR_10 = Font(name="Calibri", size=10, color="1E293B")
MUTED_9 = Font(name="Calibri", size=9, italic=True, color="475569")

GREEN_FONT = Font(name="Calibri", size=10, bold=True, color="166534")
AMBER_FONT = Font(name="Calibri", size=10, bold=True, color="92400E")
RED_FONT = Font(name="Calibri", size=10, bold=True, color="991B1B")
BLUE_FONT = Font(name="Calibri", size=10, bold=True, color="1E40AF")

THIN_SIDE = Side(style="thin", color="CBD5E1")
MED_NAVY = Side(style="medium", color="0F2744")
CELL_BORDER = Border(left=THIN_SIDE, right=THIN_SIDE, top=THIN_SIDE, bottom=THIN_SIDE)
TOTAL_BORDER = Border(left=THIN_SIDE, right=THIN_SIDE, top=MED_NAVY, bottom=MED_NAVY)

IDR_FMT = "#,##0"
FX_FMT = "#,##0.00"
PCT_FMT = "0.0%"
INT_FMT = "#,##0"


def _apply_banner(ws: Worksheet, title: str, subtitle: str, max_col: int) -> None:
    end_col = get_column_letter(max_col)
    ws.merge_cells(f"A1:{end_col}1")
    ws["A1"] = title
    ws["A1"].font = WHITE_BOLD_14
    ws["A1"].fill = NAVY_FILL
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 30

    ws.merge_cells(f"A2:{end_col}2")
    ws["A2"] = subtitle
    ws["A2"].font = MUTED_9
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[2].height = 18


def _style_header_row(ws: Worksheet, row_idx: int, headers: list[str]) -> None:
    for col_idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=row_idx, column=col_idx, value=text)
        cell.font = WHITE_BOLD_10
        cell.fill = SUBHEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = CELL_BORDER
    ws.row_dimensions[row_idx].height = 24


def _autofit_columns(ws: Worksheet, min_width: int = 11, max_width: int = 44) -> None:
    for col_cells in ws.columns:
        col_letter = get_column_letter(col_cells[0].column)
        longest = min_width
        for cell in col_cells:
            if cell.row in (1, 2):
                continue
            val = cell.value
            if val is None:
                continue
            text = str(val)
            if text.startswith("="):
                # Estimate rendered width for formula cells
                length = 16
            else:
                length = len(text) + 3
            if length > longest:
                longest = length
        ws.column_dimensions[col_letter].width = min(max(longest, min_width), max_width)


def _build_ap_sheet(wb: openpyxl.Workbook, result: PipelineResult) -> int:
    ws = wb.create_sheet("AP_3Way_Recon")
    headers = [
        "ReconLineID",
        "InvoiceID",
        "VendorID",
        "VendorName",
        "EntityID",
        "PO_ID",
        "GR_IDs",
        "CostCenter",
        "WBSCode",
        "ItemType",
        "Currency",
        "InvoiceDate",
        "POQty",
        "GRQty",
        "InvoicedQty",
        "PONetIDR",
        "ExpectedNetIDR",
        "InvoiceNetIDR",
        "PriceVarianceIDR",
        "AbsPriceVarianceIDR",
        "ExpectedPPN_IDR",
        "ActualPPN_IDR",
        "ExpectedPPh23_IDR",
        "ActualPPh23_IDR",
        "NetPayableIDR",
        "MatchStatus",
        "PartialDelivery",
        "SecondaryFlags",
        "RootCause",
    ]
    _apply_banner(
        ws,
        f"{result.company_name} - AP 3-Way Reconciliation ({result.period})",
        "Prorated PO expected net converted at invoice posting-date FX; PPN 11% effective (UU HPP / PMK 131/2024) & PPh 23 2% domestic services.",
        len(headers),
    )
    _style_header_row(ws, 4, headers)

    start_row = 5
    for idx, r in enumerate(result.ap_results):
        row_num = start_row + idx
        values = [
            r.recon_line_id,
            r.invoice_id,
            r.vendor_id,
            r.vendor_name,
            r.entity_id,
            r.po_id,
            r.gr_ids,
            r.cost_center,
            r.wbs_code,
            r.item_type,
            r.currency,
            r.invoice_date.isoformat(),
            float(r.po_qty),
            float(r.gr_qty),
            float(r.invoiced_qty),
            int(round_idr(r.po_net_idr)),
            int(round_idr(r.expected_net_idr)),
            int(round_idr(r.invoice_net_idr)),
            f"=R{row_num}-Q{row_num}",
            f"=ABS(S{row_num})",
            int(round_idr(r.expected_ppn_idr)),
            int(round_idr(r.actual_ppn_idr)),
            int(round_idr(r.expected_pph23_idr)),
            int(round_idr(r.actual_pph23_idr)),
            int(round_idr(r.net_payable_idr)),
            r.status,
            "YES" if r.is_partial_delivery else "NO",
            ",".join(r.secondary_flags),
            r.root_cause,
        ]
        for col_idx, val in enumerate(values, start=1):
            cell = ws.cell(row=row_num, column=col_idx, value=val)
            cell.font = REGULAR_10
            cell.border = CELL_BORDER
            if idx % 2 == 1:
                cell.fill = ZEBRA_FILL
            if col_idx in (13, 14, 15):
                cell.number_format = FX_FMT
                cell.alignment = Alignment(horizontal="right")
            elif 16 <= col_idx <= 25:
                cell.number_format = IDR_FMT
                cell.alignment = Alignment(horizontal="right")
            elif col_idx in (5, 10, 11, 12, 26, 27):
                cell.alignment = Alignment(horizontal="center")

    last_data_row = max(start_row, start_row + len(result.ap_results) - 1)
    total_row = last_data_row + 1
    ws.cell(row=total_row, column=1, value="TOTAL").font = BOLD_10
    ws.cell(row=total_row, column=2, value=f"=COUNTA(B5:B{last_data_row})").number_format = INT_FMT
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=total_row, column=col_idx)
        cell.fill = TOTAL_FILL
        cell.border = TOTAL_BORDER
        if col_idx >= 16 and col_idx <= 25:
            col_ltr = get_column_letter(col_idx)
            cell.value = f"=SUM({col_ltr}5:{col_ltr}{last_data_row})"
            cell.number_format = IDR_FMT
            cell.font = BOLD_10
            cell.alignment = Alignment(horizontal="right")
        elif col_idx in (1, 2):
            cell.font = BOLD_10

    # Conditional formatting on MatchStatus column Z
    status_range = f"Z5:Z{last_data_row}"
    for status in ("MATCHED_EXACT", "MATCHED_WITHIN_TOLERANCE"):
        ws.conditional_formatting.add(
            status_range,
            CellIsRule(operator="equal", formula=[f'"{status}"'], fill=GREEN_FILL, font=GREEN_FONT),
        )
    for status in ("PRICE_VARIANCE", "QTY_VARIANCE", "TAX_DISCREPANCY", "MISSING_GR"):
        ws.conditional_formatting.add(
            status_range,
            CellIsRule(operator="equal", formula=[f'"{status}"'], fill=AMBER_FILL, font=AMBER_FONT),
        )
    for status in ("DUPLICATE_INVOICE", "MISSING_PO"):
        ws.conditional_formatting.add(
            status_range,
            CellIsRule(operator="equal", formula=[f'"{status}"'], fill=RED_FILL, font=RED_FONT),
        )

    ws.freeze_panes = "A5"
    ws.auto_filter.ref = f"A4:AC{last_data_row}"
    _autofit_columns(ws)
    return last_data_row


def _build_bank_sheet(wb: openpyxl.Workbook, result: PipelineResult) -> int:
    ws = wb.create_sheet("Bank_GL_Recon")
    headers = [
        "ReconLineID",
        "AccountCode",
        "Currency",
        "MatchGroupID",
        "BankTxID",
        "GL_ID",
        "GLLineCount",
        "TxDate",
        "Reference",
        "Counterparty",
        "BankAmountNative",
        "GLAmountNative",
        "DifferenceNative",
        "GLPostingCorrectionNative",
        "ClosingFXRate",
        "BankAmountIDR",
        "GLAmountIDR",
        "GLPostingCorrectionIDR",
        "Status",
        "Notes",
    ]
    _apply_banner(
        ws,
        f"{result.company_name} - Bank-to-GL Cash Reconciliation ({result.period})",
        "Multi-pass deterministic cash clearing (1:1 exact, 1:N batch wire, transposed-digit GL errors, cutoff & bank charges); IDR translated at PSAK 221 closing FX.",
        len(headers),
    )
    _style_header_row(ws, 4, headers)

    start_row = 5
    for idx, r in enumerate(result.bank_gl_results):
        row_num = start_row + idx
        native_fmt = IDR_FMT if r.currency == "IDR" else FX_FMT
        values = [
            r.recon_line_id,
            r.account_code,
            r.currency,
            r.match_group_id,
            r.bank_tx_id,
            r.gl_id,
            r.gl_line_count,
            r.tx_date.isoformat(),
            r.reference,
            r.counterparty,
            float(r.bank_amount_native),
            float(r.gl_amount_native),
            f"=K{row_num}-L{row_num}",
            float(r.gl_posting_correction_native),
            float(r.closing_fx_rate),
            int(round_idr(r.bank_amount_idr)),
            int(round_idr(r.gl_amount_idr)),
            int(round_idr(r.gl_posting_correction_idr)),
            r.status,
            r.notes,
        ]
        for col_idx, val in enumerate(values, start=1):
            cell = ws.cell(row=row_num, column=col_idx, value=val)
            cell.font = REGULAR_10
            cell.border = CELL_BORDER
            if idx % 2 == 1:
                cell.fill = ZEBRA_FILL
            if col_idx in (11, 12, 13, 14):
                cell.number_format = native_fmt
                cell.alignment = Alignment(horizontal="right")
            elif col_idx in (15, 16, 17, 18):
                cell.number_format = IDR_FMT
                cell.alignment = Alignment(horizontal="right")
            elif col_idx in (2, 3, 7, 8, 19):
                cell.alignment = Alignment(horizontal="center")

    last_data_row = max(start_row, start_row + len(result.bank_gl_results) - 1)

    # Reconciling subtotal block using live COUNTIF / SUMIF formulas
    sub_hdr_row = last_data_row + 2
    ws.cell(row=sub_hdr_row, column=1, value="Reconciling Subtotals by Status (Live SUMIF)").font = NAVY_BOLD_11
    _style_header_row(
        ws,
        sub_hdr_row + 1,
        ["Status", "RowCount", "BankAmountIDR", "GLAmountIDR", "GLPostingCorrectionIDR"],
    )
    first_sub = sub_hdr_row + 2
    for offset, st in enumerate(BANK_STATUS_ORDER):
        r_idx = first_sub + offset
        ws.cell(row=r_idx, column=1, value=st).font = REGULAR_10
        c_cnt = ws.cell(row=r_idx, column=2, value=f'=COUNTIF($S$5:$S${last_data_row},A{r_idx})')
        c_bnk = ws.cell(row=r_idx, column=3, value=f'=SUMIF($S$5:$S${last_data_row},A{r_idx},$P$5:$P${last_data_row})')
        c_gl = ws.cell(row=r_idx, column=4, value=f'=SUMIF($S$5:$S${last_data_row},A{r_idx},$Q$5:$Q${last_data_row})')
        c_cor = ws.cell(row=r_idx, column=5, value=f'=SUMIF($S$5:$S${last_data_row},A{r_idx},$R$5:$R${last_data_row})')
        c_cnt.number_format = INT_FMT
        c_bnk.number_format = IDR_FMT
        c_gl.number_format = IDR_FMT
        c_cor.number_format = IDR_FMT
        for ci in range(1, 6):
            cell = ws.cell(row=r_idx, column=ci)
            cell.border = CELL_BORDER
            if ci > 1:
                cell.alignment = Alignment(horizontal="right")

    last_sub = first_sub + len(BANK_STATUS_ORDER) - 1
    tot_sub = last_sub + 1
    ws.cell(row=tot_sub, column=1, value="TOTAL").font = BOLD_10
    ws.cell(row=tot_sub, column=2, value=f"=SUM(B{first_sub}:B{last_sub})").number_format = INT_FMT
    ws.cell(row=tot_sub, column=3, value=f"=SUM(C{first_sub}:C{last_sub})").number_format = IDR_FMT
    ws.cell(row=tot_sub, column=4, value=f"=SUM(D{first_sub}:D{last_sub})").number_format = IDR_FMT
    ws.cell(row=tot_sub, column=5, value=f"=SUM(E{first_sub}:E{last_sub})").number_format = IDR_FMT
    for ci in range(1, 6):
        cell = ws.cell(row=tot_sub, column=ci)
        cell.font = BOLD_10
        cell.fill = TOTAL_FILL
        cell.border = TOTAL_BORDER
        if ci > 1:
            cell.alignment = Alignment(horizontal="right")

    status_range = f"S5:S{last_data_row}"
    for st in ("CLEARED_EXACT", "CLEARED_BATCH"):
        ws.conditional_formatting.add(
            status_range,
            CellIsRule(operator="equal", formula=[f'"{st}"'], fill=GREEN_FILL, font=GREEN_FONT),
        )
    for st in ("GL_POSTING_ERROR", "UNRECORDED_BANK_FEE", "UNRECORDED_BANK_CREDIT", "DEPOSIT_IN_TRANSIT", "OUTSTANDING_CHECK"):
        ws.conditional_formatting.add(
            status_range,
            CellIsRule(operator="equal", formula=[f'"{st}"'], fill=AMBER_FILL, font=AMBER_FONT),
        )
    for st in ("UNIDENTIFIED_BANK_TX", "UNMATCHED_GL_ENTRY"):
        ws.conditional_formatting.add(
            status_range,
            CellIsRule(operator="equal", formula=[f'"{st}"'], fill=RED_FILL, font=RED_FONT),
        )

    ws.freeze_panes = "A5"
    ws.auto_filter.ref = f"A4:T{last_data_row}"
    _autofit_columns(ws)
    return last_data_row


def _build_exception_sheet(wb: openpyxl.Workbook, result: PipelineResult) -> int:
    ws = wb.create_sheet("Exception_Action_Log")
    headers = [
        "TicketID",
        "SourceModule",
        "ReferenceID",
        "EntityID",
        "VendorOrAccount",
        "ExceptionType",
        "Severity",
        "Owner",
        "SLA_Days",
        "ExposureIDR",
        "RootCause",
        "RecommendedAction",
        "ReviewStatus",
        "ReviewerNotes",
    ]
    _apply_banner(
        ws,
        f"{result.company_name} - Close Exception Action Log ({result.period})",
        "Owner-routed remediation queue with severity SLA tiers; columns M-N support Excel VBA review sign-off workflow.",
        len(headers),
    )
    _style_header_row(ws, 4, headers)

    sev_rank = {"CRITICAL": 1, "HIGH": 2, "MEDIUM": 3, "LOW": 4}
    ordered = sorted(
        result.exceptions,
        key=lambda e: (sev_rank.get(e.severity, 9), -int(round_idr(e.exposure_idr)), e.ticket_id),
    )

    start_row = 5
    for idx, exc in enumerate(ordered):
        row_num = start_row + idx
        values = [
            exc.ticket_id,
            exc.source_module,
            exc.reference_id,
            exc.entity_id,
            exc.vendor_or_account,
            exc.exception_type,
            exc.severity,
            exc.owner,
            exc.sla_days,
            int(round_idr(exc.exposure_idr)),
            exc.root_cause,
            exc.recommended_action,
            "OPEN",
            "",
        ]
        for col_idx, val in enumerate(values, start=1):
            cell = ws.cell(row=row_num, column=col_idx, value=val)
            cell.font = REGULAR_10
            cell.border = CELL_BORDER
            if idx % 2 == 1:
                cell.fill = ZEBRA_FILL
            if col_idx == 9:
                cell.number_format = INT_FMT
                cell.alignment = Alignment(horizontal="center")
            elif col_idx == 10:
                cell.number_format = IDR_FMT
                cell.alignment = Alignment(horizontal="right")
            elif col_idx in (2, 4, 6, 7, 13):
                cell.alignment = Alignment(horizontal="center")

    last_data_row = max(start_row, start_row + len(ordered) - 1)
    total_row = last_data_row + 1
    ws.cell(row=total_row, column=1, value="TOTAL").font = BOLD_10
    ws.cell(row=total_row, column=2, value=f"=COUNTA(A5:A{last_data_row})").number_format = INT_FMT
    ws.cell(row=total_row, column=10, value=f"=SUM(J5:J{last_data_row})").number_format = IDR_FMT
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=total_row, column=col_idx)
        cell.fill = TOTAL_FILL
        cell.border = TOTAL_BORDER
        if col_idx in (1, 2, 10):
            cell.font = BOLD_10
        if col_idx == 10:
            cell.alignment = Alignment(horizontal="right")

    sev_range = f"G5:G{last_data_row}"
    ws.conditional_formatting.add(sev_range, CellIsRule(operator="equal", formula=['"CRITICAL"'], fill=RED_FILL, font=RED_FONT))
    ws.conditional_formatting.add(sev_range, CellIsRule(operator="equal", formula=['"HIGH"'], fill=AMBER_FILL, font=AMBER_FONT))
    ws.conditional_formatting.add(sev_range, CellIsRule(operator="equal", formula=['"MEDIUM"'], fill=BLUE_FILL, font=BLUE_FONT))
    ws.conditional_formatting.add(sev_range, CellIsRule(operator="equal", formula=['"LOW"'], fill=GREEN_FILL, font=GREEN_FONT))

    ws.freeze_panes = "A5"
    ws.auto_filter.ref = f"A4:N{last_data_row}"
    _autofit_columns(ws)
    return last_data_row


def _build_dq_sheet(wb: openpyxl.Workbook, result: PipelineResult) -> None:
    ws = wb.create_sheet("Data_Quality_Report")
    _apply_banner(
        ws,
        f"{result.company_name} - Data Quality Gate Scorecard ({result.period})",
        "Automated schema, date, currency, FX availability, and primary-key checks executed before reconciliation.",
        8,
    )

    sc = result.scorecard
    _style_header_row(ws, 4, ["Metric", "Value", "TableName", "TotalRows", "PassedRows", "QuarantinedRows", "PassRatePct", "Status"])

    summary_metrics = [
        ("Total Source Rows Checked", sc.total_rows_checked),
        ("Rows Passed Validation", sc.passed_rows),
        ("Rows Quarantined (ERROR)", sc.quarantined_rows),
        ("Total ERROR Issues", sc.error_count),
        ("Total WARNING Advisories", sc.warning_count),
        ("Overall DQ Pass Rate", float(sc.pass_rate_pct) / 100.0),
    ]
    tables = list(sc.per_table_stats.items())
    max_rows = max(len(summary_metrics), len(tables))

    for i in range(max_rows):
        row_num = 5 + i
        if i < len(summary_metrics):
            label, val = summary_metrics[i]
            c1 = ws.cell(row=row_num, column=1, value=label)
            c2 = ws.cell(row=row_num, column=2, value=val)
            c1.font = BOLD_10
            c2.font = REGULAR_10
            c2.number_format = PCT_FMT if "Rate" in label else INT_FMT
            c2.alignment = Alignment(horizontal="right")
            c1.border = CELL_BORDER
            c2.border = CELL_BORDER
        if i < len(tables):
            tbl, stats = tables[i]
            ws.cell(row=row_num, column=3, value=tbl).font = REGULAR_10
            ws.cell(row=row_num, column=4, value=stats["total"]).number_format = INT_FMT
            ws.cell(row=row_num, column=5, value=stats["passed"]).number_format = INT_FMT
            ws.cell(row=row_num, column=6, value=stats["quarantined"]).number_format = INT_FMT
            ws.cell(row=row_num, column=7, value=f"=IF(D{row_num}=0,1,E{row_num}/D{row_num})").number_format = PCT_FMT
            ws.cell(row=row_num, column=8, value=f'=IF(F{row_num}=0,"CLEAN","QUARANTINED")')
            for ci in range(3, 9):
                cell = ws.cell(row=row_num, column=ci)
                cell.border = CELL_BORDER
                if ci in (4, 5, 6, 7):
                    cell.alignment = Alignment(horizontal="right")
                elif ci == 8:
                    cell.alignment = Alignment(horizontal="center")

    issue_title_row = 5 + max_rows + 2
    ws.cell(row=issue_title_row, column=1, value="Detailed Data Quality Issue Log").font = NAVY_BOLD_11
    issue_hdr_row = issue_title_row + 1
    _style_header_row(
        ws,
        issue_hdr_row,
        ["TableName", "RowNumber", "RecordID", "FieldName", "Severity", "RuleCode", "Quarantined", "Message"],
    )

    if sc.issues:
        for idx, issue in enumerate(sc.issues):
            r_num = issue_hdr_row + 1 + idx
            vals = [
                issue.table_name,
                issue.row_number,
                issue.record_id,
                issue.field_name,
                issue.severity,
                issue.rule_code,
                "YES" if issue.quarantined else "NO",
                issue.message,
            ]
            for ci, val in enumerate(vals, start=1):
                cell = ws.cell(row=r_num, column=ci, value=val)
                cell.font = REGULAR_10
                cell.border = CELL_BORDER
                if ci in (2, 5, 7):
                    cell.alignment = Alignment(horizontal="center")
        last_issue_row = issue_hdr_row + len(sc.issues)
        ws.conditional_formatting.add(
            f"E{issue_hdr_row + 1}:E{last_issue_row}",
            CellIsRule(operator="equal", formula=['"ERROR"'], fill=RED_FILL, font=RED_FONT),
        )
        ws.conditional_formatting.add(
            f"E{issue_hdr_row + 1}:E{last_issue_row}",
            CellIsRule(operator="equal", formula=['"WARNING"'], fill=AMBER_FILL, font=AMBER_FONT),
        )
        ws.auto_filter.ref = f"A{issue_hdr_row}:H{last_issue_row}"
    else:
        ws.cell(row=issue_hdr_row + 1, column=1, value="No data quality issues detected.").font = REGULAR_10

    ws.freeze_panes = "A5"
    _autofit_columns(ws)


def _build_sql_views_sheet(wb: openpyxl.Workbook, result: PipelineResult, db_path: Path) -> None:
    ws = wb.create_sheet("SQL_Summary_Views")
    _apply_banner(
        ws,
        f"{result.company_name} - SQLite Analytical Close Views ({result.period})",
        "Directly queried from recon_ledger.db views: v_close_kpi_summary, v_exception_aging_by_owner, and v_vendor_variance_ranking.",
        10,
    )

    current_row = 4
    view_titles = [
        ("v_close_kpi_summary", "View 1: v_close_kpi_summary"),
        ("v_exception_aging_by_owner", "View 2: v_exception_aging_by_owner"),
        ("v_vendor_variance_ranking", "View 3: v_vendor_variance_ranking"),
    ]
    for view_name, title in view_titles:
        cols, rows = query_view(db_path, view_name)
        ws.cell(row=current_row, column=1, value=title).font = NAVY_BOLD_11
        current_row += 1
        _style_header_row(ws, current_row, cols)
        current_row += 1
        for r_idx, record in enumerate(rows):
            for c_idx, col_name in enumerate(cols, start=1):
                val = record[col_name]
                cell = ws.cell(row=current_row, column=c_idx, value=val)
                cell.font = REGULAR_10
                cell.border = CELL_BORDER
                if r_idx % 2 == 1:
                    cell.fill = ZEBRA_FILL
                if isinstance(val, int) and ("idr" in col_name or "count" in col_name or "rows" in col_name or "invoices" in col_name or "tickets" in col_name or "sla" in col_name):
                    cell.number_format = IDR_FMT
                    cell.alignment = Alignment(horizontal="right")
                elif isinstance(val, float):
                    cell.number_format = "0.00"
                    cell.alignment = Alignment(horizontal="right")
            current_row += 1
        current_row += 2

    ws.freeze_panes = "A5"
    _autofit_columns(ws)


def _build_executive_summary(
    wb: openpyxl.Workbook,
    result: PipelineResult,
    last_ap_row: int,
    last_bank_row: int,
    last_exc_row: int,
) -> None:
    ws = wb.create_sheet("Executive_Summary", index=0)
    accounts = result.proof_of_cash.accounts
    cons_col_idx = 2 + len(accounts)
    max_col = max(6, cons_col_idx)

    _apply_banner(
        ws,
        f"{result.company_name} - Month-End Close Reconciliation Pack ({result.period})",
        f"Run ID: {result.run_id} | All KPIs and Proof-of-Cash tie-outs below are live Excel formulas linked to detail sheets.",
        max_col,
    )

    # Section 1: AP 3-Way KPIs
    ws.cell(row=4, column=1, value="1. AP 3-Way Reconciliation Executive KPIs").font = NAVY_BOLD_11
    _style_header_row(ws, 5, ["KPI Metric", "Formula Value", "Control Basis"])
    kpi_rows = [
        ("Total Vendor Invoices Processed", f"=COUNTA(AP_3Way_Recon!B5:B{last_ap_row})", INT_FMT, "All DQ-validated invoices in period"),
        ("Matched Exact", f'=COUNTIF(AP_3Way_Recon!Z5:Z{last_ap_row},"MATCHED_EXACT")', INT_FMT, "Full and valid partial deliveries matched to 0 IDR"),
        ("Matched Within Tolerance", f'=COUNTIF(AP_3Way_Recon!Z5:Z{last_ap_row},"MATCHED_WITHIN_TOLERANCE")', INT_FMT, "Within max(0.5% or IDR 150,000) price tolerance"),
        ("AP Auto-Match Rate", "=IF(B6=0,0,(B7+B8)/B6)", PCT_FMT, "(Matched Exact + Within Tolerance) / Total"),
        ("AP Exception Invoices", "=B6-B7-B8", INT_FMT, "Routed to Exception_Action_Log"),
        ("Total Invoiced Net (IDR)", f"=SUM(AP_3Way_Recon!R5:R{last_ap_row})", IDR_FMT, "Invoice net converted at invoice-date FX"),
        ("Total Expected Prorated Net (IDR)", f"=SUM(AP_3Way_Recon!Q5:Q{last_ap_row})", IDR_FMT, "Invoiced qty * PO unit price at invoice-date FX"),
        ("Total Absolute Price Variance (IDR)", f"=SUM(AP_3Way_Recon!T5:T{last_ap_row})", IDR_FMT, "Sum of |InvoiceNetIDR - ExpectedNetIDR|"),
    ]
    for offset, (label, formula, num_fmt, basis) in enumerate(kpi_rows):
        r = 6 + offset
        c1 = ws.cell(row=r, column=1, value=label)
        c2 = ws.cell(row=r, column=2, value=formula)
        c3 = ws.cell(row=r, column=3, value=basis)
        c1.font = BOLD_10 if "Rate" in label or "Total" in label else REGULAR_10
        c2.font = BOLD_10
        c3.font = MUTED_9
        c2.number_format = num_fmt
        c2.alignment = Alignment(horizontal="right")
        for c in (c1, c2, c3):
            c.border = CELL_BORDER
            if offset % 2 == 1:
                c.fill = ZEBRA_FILL

    # AP Status Breakdown Table
    ws.cell(row=15, column=1, value="AP Match & Exception Breakdown").font = NAVY_BOLD_11
    _style_header_row(ws, 16, ["AP Match Status", "Invoice Count", "Invoiced Net (IDR)", "Share %"])
    for offset, st in enumerate(AP_STATUS_ORDER):
        r = 17 + offset
        ws.cell(row=r, column=1, value=st).font = REGULAR_10
        c_cnt = ws.cell(row=r, column=2, value=f'=COUNTIF(AP_3Way_Recon!$Z$5:$Z${last_ap_row},A{r})')
        c_val = ws.cell(row=r, column=3, value=f'=SUMIF(AP_3Way_Recon!$Z$5:$Z${last_ap_row},A{r},AP_3Way_Recon!$R$5:$R${last_ap_row})')
        c_pct = ws.cell(row=r, column=4, value=f"=IF($B$6=0,0,B{r}/$B$6)")
        c_cnt.number_format = INT_FMT
        c_val.number_format = IDR_FMT
        c_pct.number_format = PCT_FMT
        for ci in range(1, 5):
            cell = ws.cell(row=r, column=ci)
            cell.border = CELL_BORDER
            if ci > 1:
                cell.alignment = Alignment(horizontal="right")

    ws.cell(row=25, column=1, value="TOTAL").font = BOLD_10
    ws.cell(row=25, column=2, value="=SUM(B17:B24)").number_format = INT_FMT
    ws.cell(row=25, column=3, value="=SUM(C17:C24)").number_format = IDR_FMT
    ws.cell(row=25, column=4, value="=SUM(D17:D24)").number_format = PCT_FMT
    for ci in range(1, 5):
        cell = ws.cell(row=25, column=ci)
        cell.font = BOLD_10
        cell.fill = TOTAL_FILL
        cell.border = TOTAL_BORDER
        if ci > 1:
            cell.alignment = Alignment(horizontal="right")

    # Section 2: Proof of Cash Tie-Out (Consolidated IDR via Live Formulas)
    ws.cell(row=27, column=1, value="2. Bank-to-GL Proof of Cash Tie-Out (IDR at PSAK 221 Closing FX)").font = NAVY_BOLD_11
    poc_headers = ["Proof of Cash Component (IDR)"] + [a.account_code for a in accounts] + ["Consolidated IDR"]
    _style_header_row(ws, 28, poc_headers)

    poc_rows = [
        (29, "Opening Bank Balance (IDR)", False),
        (30, "Period Bank Movements (IDR)", False),
        (31, "Ending Bank Balance (IDR)", True),
        (32, "(+) Deposits in Transit (IDR)", False),
        (33, "(-) Outstanding Checks (IDR)", False),
        (34, "Adjusted Bank Balance (IDR)", True),
        (35, "Opening GL Balance (IDR)", False),
        (36, "Period GL Movements (IDR)", False),
        (37, "Ending GL Balance (IDR)", True),
        (38, "(+) Unrecorded Bank Credits (IDR)", False),
        (39, "(-) Unrecorded Bank Fees (IDR)", False),
        (40, "(+/-) GL Posting Error Corrections (IDR)", False),
        (41, "Adjusted GL Balance (IDR)", True),
        (42, "Unexplained Difference (IDR)", True),
        (43, "Tie-Out Status", True),
    ]

    for row_num, label, is_bold in poc_rows:
        lbl_cell = ws.cell(row=row_num, column=1, value=label)
        lbl_cell.font = BOLD_10 if is_bold else REGULAR_10
        lbl_cell.border = TOTAL_BORDER if row_num in (34, 41, 42, 43) else CELL_BORDER
        if row_num in (34, 41, 42):
            lbl_cell.fill = TOTAL_FILL
        elif row_num == 43:
            lbl_cell.fill = SECTION_FILL

    first_acct_col = get_column_letter(2)
    last_acct_col = get_column_letter(1 + len(accounts))

    for idx, acct in enumerate(accounts):
        col_idx = 2 + idx
        col_ltr = get_column_letter(col_idx)
        formulas: dict[int, object] = {
            29: int(round_idr(acct.bank_opening_idr)),
            30: f"=SUMIF(Bank_GL_Recon!$B$5:$B${last_bank_row},{col_ltr}$28,Bank_GL_Recon!$P$5:$P${last_bank_row})",
            31: f"={col_ltr}29+{col_ltr}30",
            32: f'=SUMIFS(Bank_GL_Recon!$Q$5:$Q${last_bank_row},Bank_GL_Recon!$B$5:$B${last_bank_row},{col_ltr}$28,Bank_GL_Recon!$S$5:$S${last_bank_row},"DEPOSIT_IN_TRANSIT")',
            33: f'=ABS(SUMIFS(Bank_GL_Recon!$Q$5:$Q${last_bank_row},Bank_GL_Recon!$B$5:$B${last_bank_row},{col_ltr}$28,Bank_GL_Recon!$S$5:$S${last_bank_row},"OUTSTANDING_CHECK"))',
            34: f"={col_ltr}31+{col_ltr}32-{col_ltr}33",
            35: int(round_idr(acct.gl_opening_idr)),
            36: f"=SUMIF(Bank_GL_Recon!$B$5:$B${last_bank_row},{col_ltr}$28,Bank_GL_Recon!$Q$5:$Q${last_bank_row})",
            37: f"={col_ltr}35+{col_ltr}36",
            38: f'=SUMIFS(Bank_GL_Recon!$P$5:$P${last_bank_row},Bank_GL_Recon!$B$5:$B${last_bank_row},{col_ltr}$28,Bank_GL_Recon!$S$5:$S${last_bank_row},"UNRECORDED_BANK_CREDIT")',
            39: f'=ABS(SUMIFS(Bank_GL_Recon!$P$5:$P${last_bank_row},Bank_GL_Recon!$B$5:$B${last_bank_row},{col_ltr}$28,Bank_GL_Recon!$S$5:$S${last_bank_row},"UNRECORDED_BANK_FEE"))',
            40: f'=SUMIFS(Bank_GL_Recon!$R$5:$R${last_bank_row},Bank_GL_Recon!$B$5:$B${last_bank_row},{col_ltr}$28,Bank_GL_Recon!$S$5:$S${last_bank_row},"GL_POSTING_ERROR")',
            41: f"={col_ltr}37+{col_ltr}38-{col_ltr}39+{col_ltr}40",
            42: f"={col_ltr}34-{col_ltr}41",
            43: f'=IF(ABS({col_ltr}42)<1,"TIED","BREAK")',
        }
        for row_num, _, is_bold in poc_rows:
            cell = ws.cell(row=row_num, column=col_idx, value=formulas[row_num])
            cell.font = BOLD_10 if is_bold else REGULAR_10
            cell.border = TOTAL_BORDER if row_num in (34, 41, 42, 43) else CELL_BORDER
            if row_num in (34, 41, 42):
                cell.fill = TOTAL_FILL
            if row_num == 43:
                cell.alignment = Alignment(horizontal="center")
            else:
                cell.number_format = IDR_FMT
                cell.alignment = Alignment(horizontal="right")

    # Consolidated IDR column
    cons_ltr = get_column_letter(cons_col_idx)
    for row_num, _, is_bold in poc_rows:
        if row_num == 43:
            val = f'=IF(ABS({cons_ltr}42)<1,"TIED","BREAK")'
        elif row_num == 42:
            val = f"={cons_ltr}34-{cons_ltr}41"
        else:
            val = f"=SUM({first_acct_col}{row_num}:{last_acct_col}{row_num})"
        cell = ws.cell(row=row_num, column=cons_col_idx, value=val)
        cell.font = BOLD_10
        cell.border = TOTAL_BORDER if row_num in (34, 41, 42, 43) else CELL_BORDER
        if row_num in (34, 41, 42):
            cell.fill = TOTAL_FILL
        if row_num == 43:
            cell.alignment = Alignment(horizontal="center")
        else:
            cell.number_format = IDR_FMT
            cell.alignment = Alignment(horizontal="right")

    tie_range = f"{first_acct_col}43:{cons_ltr}43"
    ws.conditional_formatting.add(tie_range, CellIsRule(operator="equal", formula=['"TIED"'], fill=GREEN_FILL, font=GREEN_FONT))
    ws.conditional_formatting.add(tie_range, CellIsRule(operator="equal", formula=['"BREAK"'], fill=RED_FILL, font=RED_FONT))

    # Section 3: Exception Summary & Data Quality
    ws.cell(row=45, column=1, value="3. Exception Action Queue & Data Quality Summary").font = NAVY_BOLD_11
    _style_header_row(ws, 46, ["Severity Tier", "Open Tickets", "Total Exposure (IDR)"])
    for offset, sev in enumerate(SEVERITY_ORDER):
        r = 47 + offset
        ws.cell(row=r, column=1, value=sev).font = BOLD_10
        c_cnt = ws.cell(row=r, column=2, value=f'=COUNTIF(Exception_Action_Log!$G$5:$G${last_exc_row},A{r})')
        c_exp = ws.cell(row=r, column=3, value=f'=SUMIF(Exception_Action_Log!$G$5:$G${last_exc_row},A{r},Exception_Action_Log!$J$5:$J${last_exc_row})')
        c_cnt.number_format = INT_FMT
        c_exp.number_format = IDR_FMT
        for ci in range(1, 4):
            cell = ws.cell(row=r, column=ci)
            cell.border = CELL_BORDER
            if ci > 1:
                cell.alignment = Alignment(horizontal="right")

    ws.cell(row=51, column=1, value="TOTAL OPEN EXCEPTIONS").font = BOLD_10
    ws.cell(row=51, column=2, value="=SUM(B47:B50)").number_format = INT_FMT
    ws.cell(row=51, column=3, value="=SUM(C47:C50)").number_format = IDR_FMT
    for ci in range(1, 4):
        cell = ws.cell(row=51, column=ci)
        cell.font = BOLD_10
        cell.fill = TOTAL_FILL
        cell.border = TOTAL_BORDER
        if ci > 1:
            cell.alignment = Alignment(horizontal="right")

    ws.cell(row=53, column=1, value="Data Quality Pass Rate").font = BOLD_10
    dq_cell = ws.cell(row=53, column=2, value="=Data_Quality_Report!B10")
    dq_cell.font = BOLD_10
    dq_cell.number_format = PCT_FMT
    dq_cell.alignment = Alignment(horizontal="right")
    ws.cell(row=53, column=3, value=f"Quarantined: {result.scorecard.quarantined_rows} | Warnings: {result.scorecard.warning_count}").font = MUTED_9
    for ci in range(1, 4):
        ws.cell(row=53, column=ci).border = CELL_BORDER

    ws.freeze_panes = "A4"
    _autofit_columns(ws, min_width=14, max_width=46)


def build_excel_pack(result: PipelineResult, db_path: Path, xlsx_path: Path) -> Path:
    """Generate the 6-sheet formula-driven Month-End Close Reconciliation Workbook."""
    xlsx_path = Path(xlsx_path)
    xlsx_path.parent.mkdir(parents=True, exist_ok=True)

    wb = openpyxl.Workbook()
    # Remove default sheet before creating named sheets
    default_sheet = wb.active
    if default_sheet is not None:
        wb.remove(default_sheet)

    last_ap_row = _build_ap_sheet(wb, result)
    last_bank_row = _build_bank_sheet(wb, result)
    last_exc_row = _build_exception_sheet(wb, result)
    _build_dq_sheet(wb, result)
    _build_sql_views_sheet(wb, result, db_path)
    _build_executive_summary(wb, result, last_ap_row, last_bank_row, last_exc_row)

    # Guarantee exact canonical sheet tab order
    wb._sheets = [wb[name] for name in REQUIRED_SHEETS]
    wb.save(str(xlsx_path))
    return xlsx_path


def verify_excel_pack(xlsx_path: Path) -> dict[str, object]:
    """Verify workbook integrity and live formula presence using data_only=False."""
    xlsx_path = Path(xlsx_path)
    if not xlsx_path.exists():
        raise FileNotFoundError(f"Excel close pack not found: {xlsx_path}")

    wb = openpyxl.load_workbook(str(xlsx_path), data_only=False)
    try:
        actual_sheets = list(wb.sheetnames)
        missing_sheets = [s for s in REQUIRED_SHEETS if s not in actual_sheets]
        if missing_sheets:
            raise ValueError(f"Missing required worksheets: {', '.join(missing_sheets)}")

        formula_counts: dict[str, int] = {}
        row_counts: dict[str, int] = {}
        exec_formulas: list[str] = []

        for name in REQUIRED_SHEETS:
            ws = wb[name]
            f_count = 0
            non_empty_rows = 0
            for row in ws.iter_rows(values_only=True):
                if any(v is not None and str(v).strip() != "" for v in row):
                    non_empty_rows += 1
                for val in row:
                    if isinstance(val, str) and val.startswith("="):
                        f_count += 1
                        if name == "Executive_Summary":
                            exec_formulas.append(val)
            formula_counts[name] = f_count
            row_counts[name] = non_empty_rows
            if non_empty_rows < 5:
                raise ValueError(f"Worksheet '{name}' appears empty ({non_empty_rows} populated rows)")

        total_formulas = sum(formula_counts.values())
        if total_formulas <= 20:
            raise ValueError(f"Expected > 20 live Excel formulas, found only {total_formulas}")

        exec_blob = "\n".join(exec_formulas).upper()
        for required_fn in ("SUM(", "SUMIF(", "COUNTIF(", "IF(ABS("):
            if required_fn not in exec_blob:
                raise ValueError(f"Executive_Summary missing expected live Excel formula pattern '{required_fn}'")

        return {
            "xlsx_path": str(xlsx_path),
            "sheets": actual_sheets,
            "total_live_formulas": total_formulas,
            "formulas_per_sheet": formula_counts,
            "populated_rows_per_sheet": row_counts,
            "verified": True,
        }
    finally:
        wb.close()
