"""Black-box acceptance & regression tests for the Data Quality Gate (SPEC §4.3.2)."""

from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path

import pytest

from conftest import DATA_DIR, append_csv_row, build_clean_period_dir
from finclose.data_quality import validate_and_load_dataset

# build_clean_period_dir writes 7 CSVs: 6 fx_rates + 2 rows each in bank_account_balances,
# purchase_orders, goods_receipts, vendor_invoices, bank_statements, gl_cash_ledger.
CLEAN_BASELINE_ROWS = 18


def test_clean_dataset_passes_with_zero_issues(tmp_path: Path) -> None:
    data_dir = build_clean_period_dir(tmp_path / "clean_period")
    ds = validate_and_load_dataset(data_dir)

    sc = ds.scorecard
    assert sc.total_rows_checked == CLEAN_BASELINE_ROWS
    assert sc.passed_rows == CLEAN_BASELINE_ROWS
    assert sc.quarantined_rows == 0
    assert sc.error_count == 0
    assert sc.warning_count == 0
    assert sc.pass_rate_pct == Decimal("100.00")
    assert sc.issues == []
    assert ds.dq_exceptions == []
    assert len(ds.purchase_orders) == 2
    assert len(ds.vendor_invoices) == 2
    assert len(ds.bank_statements) == 2
    assert len(ds.gl_cash_ledger) == 2


@pytest.mark.parametrize(
    ("csv_name", "bad_row", "expected_severity", "expected_rule", "expected_quarantined"),
    [
        (
            "purchase_orders.csv",
            [
                "PO-TEST-001",  # duplicate PO ID
                "ID01",
                "V-001",
                "PT Test Supply",
                "2026-11-06",
                "CC-1001",
                "WBS-JKT-01",
                "GOODS",
                "Duplicate PO",
                "IDR",
                "2",
                "1000000",
                "2000000",
                "true",
            ],
            "ERROR",
            "DQ_DUPLICATE_KEY",
            True,
        ),
        (
            "bank_statements.csv",
            ["BNK-T-001", "101100-IDR", "2026-11-21", "DUP-REF", "PT Dup", "WIRE_OUT", "IDR", "-500000"],
            "ERROR",
            "DQ_DUPLICATE_KEY",
            True,
        ),
        (
            "purchase_orders.csv",
            [
                "PO-NEG-001",
                "ID01",
                "V-001",
                "PT Test Supply",
                "2026-11-06",
                "CC-1001",
                "WBS-JKT-01",
                "GOODS",
                "Negative Unit Price",
                "IDR",
                "2",
                "-1000000",
                "2000000",
                "true",
            ],
            "ERROR",
            "DQ_NON_POSITIVE_AMOUNT",
            True,
        ),
        (
            "vendor_invoices.csv",
            [
                "INV-BAD-CUR",
                "ID01",
                "V-001",
                "PT Test Supply",
                "PO-TEST-001",
                "2026-11-16",
                "CC-1001",
                "WBS-JKT-01",
                "GOODS",
                "GBP",  # invalid currency
                "1",
                "1000",
                "1000",
                "0",
                "0",
                "1000",
                "false",
            ],
            "ERROR",
            "DQ_INVALID_CURRENCY",
            True,
        ),
        (
            "vendor_invoices.csv",
            [
                "INV-NO-FX",
                "ID01",
                "V-002",
                "Global Controls Inc",
                "PO-TEST-002",
                "2026-11-02",  # earlier than first USD FX rate (2026-11-10)
                "CC-1001",
                "WBS-JKT-01",
                "GOODS",
                "USD",
                "1",
                "500.00",
                "500.00",
                "0",
                "0",
                "500.00",
                "false",
            ],
            "ERROR",
            "DQ_MISSING_FX_RATE",
            True,
        ),
        (
            "vendor_invoices.csv",
            [
                "INV-BAD-DATE",
                "ID01",
                "V-001",
                "PT Test Supply",
                "PO-TEST-001",
                "2026/11/31",  # malformed non-ISO date
                "CC-1001",
                "WBS-JKT-01",
                "GOODS",
                "IDR",
                "1",
                "1000000",
                "1000000",
                "110000",
                "0",
                "1110000",
                "true",
            ],
            "ERROR",
            "DQ_INVALID_DATE",
            True,
        ),
        (
            "vendor_invoices.csv",
            [
                "INV-TEST-001",  # duplicate invoice_id -> WARNING advisory forwarded to AP control
                "ID01",
                "V-001",
                "PT Test Supply",
                "PO-TEST-001",
                "2026-11-16",
                "CC-1001",
                "WBS-JKT-01",
                "GOODS",
                "IDR",
                "10",
                "1000000",
                "10000000",
                "1100000",
                "0",
                "11100000",
                "true",
            ],
            "WARNING",
            "DQ_DUPLICATE_INVOICE_KEY",
            False,
        ),
        (
            "vendor_invoices.csv",
            [
                "INV-NO-PO",
                "ID01",
                "V-001",
                "PT Test Supply",
                "",  # blank PO reference -> WARNING advisory forwarded to AP control
                "2026-11-16",
                "CC-1001",
                "WBS-JKT-01",
                "GOODS",
                "IDR",
                "1",
                "1000000",
                "1000000",
                "110000",
                "0",
                "1110000",
                "true",
            ],
            "WARNING",
            "DQ_BLANK_PO_REFERENCE",
            False,
        ),
    ],
)
def test_dq_flags_defects_and_quarantines_without_crashing(
    tmp_path: Path,
    csv_name: str,
    bad_row: list[object],
    expected_severity: str,
    expected_rule: str,
    expected_quarantined: bool,
) -> None:
    data_dir = build_clean_period_dir(tmp_path / "defect_period")
    append_csv_row(data_dir / csv_name, bad_row)

    ds = validate_and_load_dataset(data_dir)
    matching = [i for i in ds.scorecard.issues if i.rule_code == expected_rule]

    assert len(matching) == 1
    issue = matching[0]
    assert issue.table_name == csv_name
    assert issue.severity == expected_severity
    assert issue.quarantined is expected_quarantined

    assert ds.scorecard.total_rows_checked == CLEAN_BASELINE_ROWS + 1
    if expected_quarantined:
        assert ds.scorecard.quarantined_rows == 1
        assert ds.scorecard.error_count >= 1
        assert ds.scorecard.passed_rows == CLEAN_BASELINE_ROWS
        assert len(ds.dq_exceptions) == 1
        assert ds.dq_exceptions[0].exception_type == "DQ_QUARANTINE"
    else:
        assert ds.scorecard.quarantined_rows == 0
        assert ds.scorecard.warning_count >= 1
        assert ds.scorecard.passed_rows == CLEAN_BASELINE_ROWS + 1
        assert ds.dq_exceptions == []


def test_dq_rejects_missing_required_schema_column(tmp_path: Path) -> None:
    data_dir = build_clean_period_dir(tmp_path / "missing_col")
    po_path = data_dir / "purchase_orders.csv"
    with po_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["po_id", "vendor_id"])
        writer.writerow(["PO-1", "V-1"])

    with pytest.raises(ValueError, match="missing required columns"):
        validate_and_load_dataset(data_dir)


def test_bundled_period_2026_11_scorecard() -> None:
    ds = validate_and_load_dataset(DATA_DIR)
    sc = ds.scorecard

    assert sc.total_rows_checked > 400
    assert sc.passed_rows + sc.quarantined_rows == sc.total_rows_checked
    assert sc.quarantined_rows >= 2
    assert sc.error_count >= sc.quarantined_rows
    assert sc.warning_count >= 1
    assert Decimal("95.00") <= sc.pass_rate_pct < Decimal("100.00")
    assert len(ds.dq_exceptions) == sc.quarantined_rows

    expected_tables = {
        "fx_rates.csv",
        "bank_account_balances.csv",
        "purchase_orders.csv",
        "goods_receipts.csv",
        "vendor_invoices.csv",
        "bank_statements.csv",
        "gl_cash_ledger.csv",
    }
    assert set(sc.per_table_stats.keys()) == expected_tables
    for stats in sc.per_table_stats.values():
        assert stats["passed"] + stats["quarantined"] == stats["total"]
