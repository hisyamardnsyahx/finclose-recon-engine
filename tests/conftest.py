"""Shared black-box test fixtures and minimal synthetic dataset builders for FinClose."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from finclose.cli import run_reconciliation_pipeline
from finclose.data_quality import load_rules_config
from finclose.models import PipelineResult, RulesConfig

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data" / "period_2026_11"
INTEGRATIONS_DIR = REPO_ROOT / "integrations"


def _write_csv(path: Path, headers: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)


def build_clean_period_dir(target_dir: Path) -> Path:
    """Create a minimal, 100% clean synthetic period directory for isolated DQ/E2E tests."""
    target_dir.mkdir(parents=True, exist_ok=True)
    rules_src = (DATA_DIR / "rules_config.json").read_text(encoding="utf-8")
    (target_dir / "rules_config.json").write_text(rules_src, encoding="utf-8")

    _write_csv(
        target_dir / "fx_rates.csv",
        ["rate_date", "currency", "rate_to_idr", "is_period_end_closing"],
        [
            ["2026-11-01", "IDR", "1", "false"],
            ["2026-11-10", "USD", "15800", "false"],
            ["2026-11-10", "EUR", "17100", "false"],
            ["2026-11-30", "IDR", "1", "true"],
            ["2026-11-30", "USD", "15900", "true"],
            ["2026-11-30", "EUR", "17200", "true"],
        ],
    )
    _write_csv(
        target_dir / "bank_account_balances.csv",
        [
            "account_code",
            "bank_name",
            "account_number",
            "currency",
            "bank_opening_balance",
            "gl_opening_balance",
        ],
        [
            ["101100-IDR", "Bank Mandiri Test", "124-00-1", "IDR", "100000000", "100000000"],
            ["101200-USD", "HSBC USD Test", "001-00-2", "USD", "10000.00", "10000.00"],
        ],
    )
    _write_csv(
        target_dir / "purchase_orders.csv",
        [
            "po_id",
            "entity_id",
            "vendor_id",
            "vendor_name",
            "po_date",
            "cost_center",
            "wbs_code",
            "item_type",
            "description",
            "currency",
            "po_qty",
            "unit_price",
            "po_net_amount",
            "is_domestic_taxable",
        ],
        [
            [
                "PO-TEST-001",
                "ID01",
                "V-001",
                "PT Test Supply",
                "2026-11-05",
                "CC-1001",
                "WBS-JKT-01",
                "GOODS",
                "Switchgear Panel",
                "IDR",
                "10",
                "1000000",
                "10000000",
                "true",
            ],
            [
                "PO-TEST-002",
                "ID01",
                "V-002",
                "Global Controls Inc",
                "2026-11-10",
                "CC-1001",
                "WBS-JKT-01",
                "GOODS",
                "PLC Module",
                "USD",
                "5",
                "1000.00",
                "5000.00",
                "false",
            ],
        ],
    )
    _write_csv(
        target_dir / "goods_receipts.csv",
        ["gr_id", "po_id", "gr_date", "received_qty", "warehouse_code", "receiver_id"],
        [
            ["GR-TEST-001", "PO-TEST-001", "2026-11-12", "10", "WH-JKT", "USR-01"],
            ["GR-TEST-002", "PO-TEST-002", "2026-11-15", "5", "WH-JKT", "USR-01"],
        ],
    )
    _write_csv(
        target_dir / "vendor_invoices.csv",
        [
            "invoice_id",
            "entity_id",
            "vendor_id",
            "vendor_name",
            "po_id",
            "invoice_date",
            "cost_center",
            "wbs_code",
            "item_type",
            "currency",
            "invoiced_qty",
            "unit_price",
            "net_amount",
            "ppn_amount",
            "pph23_amount",
            "net_payable",
            "is_domestic_taxable",
        ],
        [
            [
                "INV-TEST-001",
                "ID01",
                "V-001",
                "PT Test Supply",
                "PO-TEST-001",
                "2026-11-15",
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
            [
                "INV-TEST-002",
                "ID01",
                "V-002",
                "Global Controls Inc",
                "PO-TEST-002",
                "2026-11-18",
                "CC-1001",
                "WBS-JKT-01",
                "GOODS",
                "USD",
                "5",
                "1000.00",
                "5000.00",
                "0",
                "0",
                "5000.00",
                "false",
            ],
        ],
    )
    _write_csv(
        target_dir / "bank_statements.csv",
        ["bank_tx_id", "account_code", "value_date", "reference", "counterparty", "tx_type", "currency", "amount"],
        [
            ["BNK-T-001", "101100-IDR", "2026-11-20", "PAY-T-001", "PT Test Supply", "WIRE_OUT", "IDR", "-11100000"],
            ["BNK-T-002", "101200-USD", "2026-11-22", "PAY-T-002", "Global Controls Inc", "WIRE_OUT", "USD", "-5000.00"],
        ],
    )
    _write_csv(
        target_dir / "gl_cash_ledger.csv",
        ["gl_id", "account_code", "posting_date", "reference", "counterparty", "doc_type", "currency", "amount"],
        [
            ["GL-T-001", "101100-IDR", "2026-11-20", "PAY-T-001", "PT Test Supply", "KZ", "IDR", "-11100000"],
            ["GL-T-002", "101200-USD", "2026-11-22", "PAY-T-002", "Global Controls Inc", "KZ", "USD", "-5000.00"],
        ],
    )
    return target_dir


def append_csv_row(csv_path: Path, row: list[object]) -> None:
    with csv_path.open("a", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerow(row)


def read_json(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def bundled_rules() -> RulesConfig:
    return load_rules_config(DATA_DIR / "rules_config.json")


@pytest.fixture(scope="session")
def bundled_pipeline_output(tmp_path_factory: pytest.TempPathFactory) -> tuple[PipelineResult, Path]:
    out_dir = tmp_path_factory.mktemp("finclose_bundled_out")
    result = run_reconciliation_pipeline(data_dir=DATA_DIR, output_dir=out_dir, period="2026-11")
    return result, out_dir
