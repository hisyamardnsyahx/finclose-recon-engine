"""Idempotent SQLite Close Ledger and analytical SQL views."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from finclose.models import PipelineResult, ZERO, round_idr


ALLOWED_VIEWS: tuple[str, ...] = (
    "v_close_kpi_summary",
    "v_exception_aging_by_owner",
    "v_vendor_variance_ranking",
)


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS recon_runs (
    run_id TEXT PRIMARY KEY,
    period TEXT NOT NULL,
    executed_at TEXT NOT NULL,
    data_dir TEXT NOT NULL,
    ap_invoice_count INTEGER NOT NULL,
    bank_gl_row_count INTEGER NOT NULL,
    exception_count INTEGER NOT NULL,
    dq_pass_rate_pct REAL NOT NULL,
    proof_of_cash_status TEXT NOT NULL,
    total_ap_exposure_idr INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS dq_issues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period TEXT NOT NULL,
    run_id TEXT NOT NULL,
    table_name TEXT NOT NULL,
    row_number INTEGER NOT NULL,
    record_id TEXT NOT NULL,
    field_name TEXT NOT NULL,
    severity TEXT NOT NULL,
    rule_code TEXT NOT NULL,
    message TEXT NOT NULL,
    quarantined INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ap_three_way_results (
    recon_line_id TEXT PRIMARY KEY,
    period TEXT NOT NULL,
    invoice_id TEXT NOT NULL,
    vendor_id TEXT NOT NULL,
    vendor_name TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    po_id TEXT NOT NULL,
    gr_ids TEXT NOT NULL,
    cost_center TEXT NOT NULL,
    wbs_code TEXT NOT NULL,
    item_type TEXT NOT NULL,
    currency TEXT NOT NULL,
    invoice_date TEXT NOT NULL,
    po_qty TEXT NOT NULL,
    gr_qty TEXT NOT NULL,
    invoiced_qty TEXT NOT NULL,
    po_net_idr INTEGER NOT NULL,
    expected_net_idr INTEGER NOT NULL,
    invoice_net_idr INTEGER NOT NULL,
    price_variance_idr INTEGER NOT NULL,
    expected_ppn_idr INTEGER NOT NULL,
    actual_ppn_idr INTEGER NOT NULL,
    expected_pph23_idr INTEGER NOT NULL,
    actual_pph23_idr INTEGER NOT NULL,
    net_payable_idr INTEGER NOT NULL,
    status TEXT NOT NULL,
    is_partial_delivery INTEGER NOT NULL,
    secondary_flags TEXT NOT NULL,
    root_cause TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bank_gl_results (
    recon_line_id TEXT PRIMARY KEY,
    period TEXT NOT NULL,
    account_code TEXT NOT NULL,
    currency TEXT NOT NULL,
    match_group_id TEXT NOT NULL,
    bank_tx_id TEXT NOT NULL,
    gl_id TEXT NOT NULL,
    gl_line_count INTEGER NOT NULL,
    tx_date TEXT NOT NULL,
    reference TEXT NOT NULL,
    counterparty TEXT NOT NULL,
    bank_amount_native TEXT NOT NULL,
    gl_amount_native TEXT NOT NULL,
    difference_native TEXT NOT NULL,
    gl_posting_correction_native TEXT NOT NULL,
    closing_fx_rate TEXT NOT NULL,
    bank_amount_idr INTEGER NOT NULL,
    gl_amount_idr INTEGER NOT NULL,
    gl_posting_correction_idr INTEGER NOT NULL,
    status TEXT NOT NULL,
    notes TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS proof_of_cash_summary (
    period TEXT NOT NULL,
    account_code TEXT NOT NULL,
    bank_name TEXT NOT NULL,
    currency TEXT NOT NULL,
    closing_fx_rate TEXT NOT NULL,
    bank_opening_native TEXT NOT NULL,
    bank_ending_native TEXT NOT NULL,
    deposits_in_transit_native TEXT NOT NULL,
    outstanding_checks_native TEXT NOT NULL,
    adjusted_bank_native TEXT NOT NULL,
    gl_opening_native TEXT NOT NULL,
    gl_ending_native TEXT NOT NULL,
    unrecorded_credits_native TEXT NOT NULL,
    unrecorded_fees_native TEXT NOT NULL,
    gl_posting_corrections_native TEXT NOT NULL,
    adjusted_gl_native TEXT NOT NULL,
    unexplained_difference_native TEXT NOT NULL,
    bank_opening_idr INTEGER NOT NULL,
    bank_ending_idr INTEGER NOT NULL,
    deposits_in_transit_idr INTEGER NOT NULL,
    outstanding_checks_idr INTEGER NOT NULL,
    adjusted_bank_idr INTEGER NOT NULL,
    gl_opening_idr INTEGER NOT NULL,
    gl_ending_idr INTEGER NOT NULL,
    unrecorded_credits_idr INTEGER NOT NULL,
    unrecorded_fees_idr INTEGER NOT NULL,
    gl_posting_corrections_idr INTEGER NOT NULL,
    adjusted_gl_idr INTEGER NOT NULL,
    unexplained_difference_idr INTEGER NOT NULL,
    status TEXT NOT NULL,
    PRIMARY KEY (period, account_code)
);

CREATE TABLE IF NOT EXISTS exceptions (
    ticket_id TEXT PRIMARY KEY,
    period TEXT NOT NULL,
    source_module TEXT NOT NULL,
    reference_id TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    vendor_or_account TEXT NOT NULL,
    exception_type TEXT NOT NULL,
    severity TEXT NOT NULL,
    owner TEXT NOT NULL,
    sla_days INTEGER NOT NULL,
    exposure_idr INTEGER NOT NULL,
    root_cause TEXT NOT NULL,
    recommended_action TEXT NOT NULL
);

DROP VIEW IF EXISTS v_close_kpi_summary;
CREATE VIEW v_close_kpi_summary AS
WITH ap_agg AS (
    SELECT
        period,
        COUNT(*) AS ap_total_invoices,
        SUM(CASE WHEN status IN ('MATCHED_EXACT', 'MATCHED_WITHIN_TOLERANCE') THEN 1 ELSE 0 END) AS ap_matched_invoices,
        SUM(CASE WHEN status NOT IN ('MATCHED_EXACT', 'MATCHED_WITHIN_TOLERANCE') THEN 1 ELSE 0 END) AS ap_exception_invoices,
        COALESCE(SUM(invoice_net_idr), 0) AS ap_total_invoiced_idr,
        COALESCE(SUM(ABS(price_variance_idr)), 0) AS ap_abs_price_variance_idr
    FROM ap_three_way_results
    GROUP BY period
),
bank_agg AS (
    SELECT
        period,
        COUNT(*) AS bank_recon_rows,
        SUM(CASE WHEN status IN ('CLEARED_EXACT', 'CLEARED_BATCH') THEN 1 ELSE 0 END) AS bank_cleared_rows
    FROM bank_gl_results
    GROUP BY period
),
poc_agg AS (
    SELECT
        period,
        COALESCE(SUM(adjusted_bank_idr), 0) AS consolidated_adjusted_bank_idr,
        COALESCE(SUM(adjusted_gl_idr), 0) AS consolidated_adjusted_gl_idr,
        COALESCE(SUM(unexplained_difference_idr), 0) AS proof_of_cash_diff_idr,
        CASE WHEN SUM(CASE WHEN status = 'BREAK' THEN 1 ELSE 0 END) > 0 THEN 'BREAK' ELSE 'TIED' END AS proof_of_cash_status
    FROM proof_of_cash_summary
    GROUP BY period
),
exc_agg AS (
    SELECT
        period,
        COUNT(*) AS total_exception_tickets,
        SUM(CASE WHEN severity = 'CRITICAL' THEN 1 ELSE 0 END) AS critical_tickets,
        COALESCE(SUM(exposure_idr), 0) AS total_exception_exposure_idr
    FROM exceptions
    GROUP BY period
),
dq_agg AS (
    SELECT
        period,
        COUNT(DISTINCT CASE WHEN quarantined = 1 THEN table_name || ':' || row_number END) AS dq_quarantined_rows,
        SUM(CASE WHEN severity = 'ERROR' THEN 1 ELSE 0 END) AS dq_errors,
        SUM(CASE WHEN severity = 'WARNING' THEN 1 ELSE 0 END) AS dq_warnings
    FROM dq_issues
    GROUP BY period
)
SELECT
    a.period,
    a.ap_total_invoices,
    a.ap_matched_invoices,
    ROUND(CASE WHEN a.ap_total_invoices = 0 THEN 0.0 ELSE (a.ap_matched_invoices * 100.0 / a.ap_total_invoices) END, 2) AS ap_auto_match_rate_pct,
    a.ap_exception_invoices,
    a.ap_total_invoiced_idr,
    a.ap_abs_price_variance_idr,
    COALESCE(b.bank_recon_rows, 0) AS bank_recon_rows,
    COALESCE(b.bank_cleared_rows, 0) AS bank_cleared_rows,
    COALESCE(p.consolidated_adjusted_bank_idr, 0) AS consolidated_adjusted_bank_idr,
    COALESCE(p.consolidated_adjusted_gl_idr, 0) AS consolidated_adjusted_gl_idr,
    COALESCE(p.proof_of_cash_diff_idr, 0) AS proof_of_cash_diff_idr,
    COALESCE(p.proof_of_cash_status, 'TIED') AS proof_of_cash_status,
    COALESCE(e.total_exception_tickets, 0) AS total_exception_tickets,
    COALESCE(e.critical_tickets, 0) AS critical_tickets,
    COALESCE(e.total_exception_exposure_idr, 0) AS total_exception_exposure_idr,
    COALESCE(d.dq_quarantined_rows, 0) AS dq_quarantined_rows,
    COALESCE(d.dq_errors, 0) AS dq_errors,
    COALESCE(d.dq_warnings, 0) AS dq_warnings
FROM ap_agg a
LEFT JOIN bank_agg b ON a.period = b.period
LEFT JOIN poc_agg p ON a.period = p.period
LEFT JOIN exc_agg e ON a.period = e.period
LEFT JOIN dq_agg d ON a.period = d.period;

DROP VIEW IF EXISTS v_exception_aging_by_owner;
CREATE VIEW v_exception_aging_by_owner AS
SELECT
    period,
    owner,
    severity,
    COUNT(*) AS ticket_count,
    COALESCE(SUM(exposure_idr), 0) AS total_exposure_idr,
    MIN(sla_days) AS min_sla_days,
    MAX(sla_days) AS max_sla_days
FROM exceptions
GROUP BY period, owner, severity
ORDER BY
    CASE severity WHEN 'CRITICAL' THEN 1 WHEN 'HIGH' THEN 2 WHEN 'MEDIUM' THEN 3 ELSE 4 END,
    total_exposure_idr DESC;

DROP VIEW IF EXISTS v_vendor_variance_ranking;
CREATE VIEW v_vendor_variance_ranking AS
SELECT
    period,
    vendor_id,
    vendor_name,
    COUNT(*) AS invoice_count,
    SUM(CASE WHEN status NOT IN ('MATCHED_EXACT', 'MATCHED_WITHIN_TOLERANCE') THEN 1 ELSE 0 END) AS exception_count,
    COALESCE(SUM(invoice_net_idr), 0) AS total_invoiced_idr,
    COALESCE(SUM(ABS(price_variance_idr)), 0) AS total_abs_price_variance_idr,
    COALESCE(SUM(CASE WHEN status NOT IN ('MATCHED_EXACT', 'MATCHED_WITHIN_TOLERANCE') THEN invoice_net_idr ELSE 0 END), 0) AS exception_invoice_value_idr
FROM ap_three_way_results
GROUP BY period, vendor_id, vendor_name
ORDER BY exception_invoice_value_idr DESC, total_abs_price_variance_idr DESC, vendor_id ASC;
"""


def persist_pipeline_result(db_path: Path, result: PipelineResult, data_dir: str) -> str:
    """Atomically replace period fact/exception rows and append an audit run record."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(SCHEMA_SQL)
        with conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM recon_runs WHERE period = ?",
                (result.period,),
            ).fetchone()
            next_seq = int(row[0]) + 1 if row else 1
            run_id = f"RUN-{result.period}-{next_seq:04d}"
            result.run_id = run_id

            # Idempotent atomic replacement for this period
            for table in (
                "dq_issues",
                "ap_three_way_results",
                "bank_gl_results",
                "proof_of_cash_summary",
                "exceptions",
            ):
                conn.execute(f"DELETE FROM {table} WHERE period = ?", (result.period,))

            conn.executemany(
                """
                INSERT INTO dq_issues (
                    period, run_id, table_name, row_number, record_id,
                    field_name, severity, rule_code, message, quarantined
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        result.period,
                        run_id,
                        issue.table_name,
                        issue.row_number,
                        issue.record_id,
                        issue.field_name,
                        issue.severity,
                        issue.rule_code,
                        issue.message,
                        1 if issue.quarantined else 0,
                    )
                    for issue in result.scorecard.issues
                ],
            )

            conn.executemany(
                """
                INSERT INTO ap_three_way_results (
                    recon_line_id, period, invoice_id, vendor_id, vendor_name, entity_id,
                    po_id, gr_ids, cost_center, wbs_code, item_type, currency, invoice_date,
                    po_qty, gr_qty, invoiced_qty, po_net_idr, expected_net_idr, invoice_net_idr,
                    price_variance_idr, expected_ppn_idr, actual_ppn_idr, expected_pph23_idr,
                    actual_pph23_idr, net_payable_idr, status, is_partial_delivery,
                    secondary_flags, root_cause
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r.recon_line_id,
                        r.period,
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
                        str(r.po_qty),
                        str(r.gr_qty),
                        str(r.invoiced_qty),
                        int(round_idr(r.po_net_idr)),
                        int(round_idr(r.expected_net_idr)),
                        int(round_idr(r.invoice_net_idr)),
                        int(round_idr(r.price_variance_idr)),
                        int(round_idr(r.expected_ppn_idr)),
                        int(round_idr(r.actual_ppn_idr)),
                        int(round_idr(r.expected_pph23_idr)),
                        int(round_idr(r.actual_pph23_idr)),
                        int(round_idr(r.net_payable_idr)),
                        r.status,
                        1 if r.is_partial_delivery else 0,
                        ",".join(r.secondary_flags),
                        r.root_cause,
                    )
                    for r in result.ap_results
                ],
            )

            conn.executemany(
                """
                INSERT INTO bank_gl_results (
                    recon_line_id, period, account_code, currency, match_group_id,
                    bank_tx_id, gl_id, gl_line_count, tx_date, reference, counterparty,
                    bank_amount_native, gl_amount_native, difference_native,
                    gl_posting_correction_native, closing_fx_rate, bank_amount_idr,
                    gl_amount_idr, gl_posting_correction_idr, status, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r.recon_line_id,
                        r.period,
                        r.account_code,
                        r.currency,
                        r.match_group_id,
                        r.bank_tx_id,
                        r.gl_id,
                        r.gl_line_count,
                        r.tx_date.isoformat(),
                        r.reference,
                        r.counterparty,
                        str(r.bank_amount_native),
                        str(r.gl_amount_native),
                        str(r.difference_native),
                        str(r.gl_posting_correction_native),
                        str(r.closing_fx_rate),
                        int(round_idr(r.bank_amount_idr)),
                        int(round_idr(r.gl_amount_idr)),
                        int(round_idr(r.gl_posting_correction_idr)),
                        r.status,
                        r.notes,
                    )
                    for r in result.bank_gl_results
                ],
            )

            conn.executemany(
                """
                INSERT INTO proof_of_cash_summary (
                    period, account_code, bank_name, currency, closing_fx_rate,
                    bank_opening_native, bank_ending_native, deposits_in_transit_native,
                    outstanding_checks_native, adjusted_bank_native, gl_opening_native,
                    gl_ending_native, unrecorded_credits_native, unrecorded_fees_native,
                    gl_posting_corrections_native, adjusted_gl_native, unexplained_difference_native,
                    bank_opening_idr, bank_ending_idr, deposits_in_transit_idr,
                    outstanding_checks_idr, adjusted_bank_idr, gl_opening_idr, gl_ending_idr,
                    unrecorded_credits_idr, unrecorded_fees_idr, gl_posting_corrections_idr,
                    adjusted_gl_idr, unexplained_difference_idr, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        a.period,
                        a.account_code,
                        a.bank_name,
                        a.currency,
                        str(a.closing_fx_rate),
                        str(a.bank_opening_native),
                        str(a.bank_ending_native),
                        str(a.deposits_in_transit_native),
                        str(a.outstanding_checks_native),
                        str(a.adjusted_bank_native),
                        str(a.gl_opening_native),
                        str(a.gl_ending_native),
                        str(a.unrecorded_credits_native),
                        str(a.unrecorded_fees_native),
                        str(a.gl_posting_corrections_native),
                        str(a.adjusted_gl_native),
                        str(a.unexplained_difference_native),
                        int(round_idr(a.bank_opening_idr)),
                        int(round_idr(a.bank_ending_idr)),
                        int(round_idr(a.deposits_in_transit_idr)),
                        int(round_idr(a.outstanding_checks_idr)),
                        int(round_idr(a.adjusted_bank_idr)),
                        int(round_idr(a.gl_opening_idr)),
                        int(round_idr(a.gl_ending_idr)),
                        int(round_idr(a.unrecorded_credits_idr)),
                        int(round_idr(a.unrecorded_fees_idr)),
                        int(round_idr(a.gl_posting_corrections_idr)),
                        int(round_idr(a.adjusted_gl_idr)),
                        int(round_idr(a.unexplained_difference_idr)),
                        a.status,
                    )
                    for a in result.proof_of_cash.accounts
                ],
            )

            conn.executemany(
                """
                INSERT INTO exceptions (
                    ticket_id, period, source_module, reference_id, entity_id,
                    vendor_or_account, exception_type, severity, owner, sla_days,
                    exposure_idr, root_cause, recommended_action
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        e.ticket_id,
                        e.period,
                        e.source_module,
                        e.reference_id,
                        e.entity_id,
                        e.vendor_or_account,
                        e.exception_type,
                        e.severity,
                        e.owner,
                        e.sla_days,
                        int(round_idr(e.exposure_idr)),
                        e.root_cause,
                        e.recommended_action,
                    )
                    for e in result.exceptions
                ],
            )

            ap_exposure = sum(
                (e.exposure_idr for e in result.exceptions if e.source_module == "AP_3WAY"),
                ZERO,
            )
            conn.execute(
                """
                INSERT INTO recon_runs (
                    run_id, period, executed_at, data_dir, ap_invoice_count,
                    bank_gl_row_count, exception_count, dq_pass_rate_pct,
                    proof_of_cash_status, total_ap_exposure_idr
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    result.period,
                    result.executed_at,
                    str(data_dir),
                    len(result.ap_results),
                    len(result.bank_gl_results),
                    len(result.exceptions),
                    float(result.scorecard.pass_rate_pct),
                    result.proof_of_cash.status,
                    int(round_idr(ap_exposure)),
                ),
            )
        return run_id
    finally:
        conn.close()


def query_view(db_path: Path, view_name: str) -> tuple[list[str], list[dict[str, object]]]:
    """Query an allowlisted analytical SQL view from the SQLite close ledger."""
    if view_name not in ALLOWED_VIEWS:
        raise ValueError(f"Unsupported SQL view '{view_name}'. Allowed views: {', '.join(ALLOWED_VIEWS)}")
    db_path = Path(db_path)
    if not db_path.exists():
        raise FileNotFoundError(f"SQLite ledger database not found: {db_path}")

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        cursor = conn.execute(f"SELECT * FROM {view_name}")
        columns = [desc[0] for desc in cursor.description]
        rows = [dict(row) for row in cursor.fetchall()]
        return columns, rows
    finally:
        conn.close()
