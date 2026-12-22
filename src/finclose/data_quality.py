"""Data Quality Gate: schema, type, currency, FX, and uniqueness validation."""

from __future__ import annotations

import csv
import json
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from finclose.models import (
    BankAccountBalance,
    BankStatementLine,
    DQIssue,
    DataQualityScorecard,
    ExceptionRule,
    ExceptionTicket,
    FxRate,
    GLCashLine,
    GoodsReceipt,
    PurchaseOrder,
    RulesConfig,
    ValidatedDataset,
    VendorInvoice,
    ZERO,
    to_decimal,
)


REQUIRED_COLUMNS: dict[str, tuple[str, ...]] = {
    "fx_rates.csv": ("rate_date", "currency", "rate_to_idr", "is_period_end_closing"),
    "bank_account_balances.csv": (
        "account_code",
        "bank_name",
        "account_number",
        "currency",
        "bank_opening_balance",
        "gl_opening_balance",
    ),
    "purchase_orders.csv": (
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
    ),
    "goods_receipts.csv": (
        "gr_id",
        "po_id",
        "gr_date",
        "received_qty",
        "warehouse_code",
        "receiver_id",
    ),
    "vendor_invoices.csv": (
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
    ),
    "bank_statements.csv": (
        "bank_tx_id",
        "account_code",
        "value_date",
        "reference",
        "counterparty",
        "tx_type",
        "currency",
        "amount",
    ),
    "gl_cash_ledger.csv": (
        "gl_id",
        "account_code",
        "posting_date",
        "reference",
        "counterparty",
        "doc_type",
        "currency",
        "amount",
    ),
}


def load_rules_config(config_path: Path, period_override: str | None = None) -> RulesConfig:
    """Load rules_config.json with exact Decimal parsing."""
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    routing: dict[str, ExceptionRule] = {}
    for code, entry in raw.get("exception_routing", {}).items():
        routing[code] = ExceptionRule(
            owner=str(entry["owner"]),
            severity=str(entry["severity"]).upper(),
            sla_days=int(entry["sla_days"]),
            recommended_action=str(entry["recommended_action"]),
        )
    return RulesConfig(
        period=period_override or str(raw["period"]),
        company_name=str(raw.get("company_name", "PT Nusantara Grid Solutions")),
        base_currency=str(raw.get("base_currency", "IDR")).upper(),
        valid_currencies=tuple(c.upper() for c in raw.get("valid_currencies", ["IDR", "USD", "EUR"])),
        price_tolerance_pct=to_decimal(raw["price_tolerance_pct"]),
        price_tolerance_idr=to_decimal(raw["price_tolerance_idr"]),
        tax_tolerance_idr=to_decimal(raw["tax_tolerance_idr"]),
        ppn_rate=to_decimal(raw["ppn_rate"]),
        pph23_service_rate=to_decimal(raw["pph23_service_rate"]),
        duplicate_window_days=int(raw["duplicate_window_days"]),
        split_po_window_days=int(raw["split_po_window_days"]),
        split_po_threshold_idr=to_decimal(raw["split_po_threshold_idr"]),
        bank_batch_window_days=int(raw["bank_batch_window_days"]),
        bank_batch_min_lines=int(raw.get("bank_batch_min_lines", 2)),
        bank_batch_max_lines=int(raw.get("bank_batch_max_lines", 4)),
        cutoff_window_days=int(raw.get("cutoff_window_days", 4)),
        exception_routing=routing,
    )


def _parse_iso_date(value: str) -> date | None:
    text = (value or "").strip()
    if len(text) != 10:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _parse_bool(value: str) -> bool | None:
    text = (value or "").strip().lower()
    if text in ("true", "1", "yes"):
        return True
    if text in ("false", "0", "no"):
        return False
    return None


def _parse_decimal_safe(value: str) -> Decimal | None:
    try:
        val = to_decimal(value)
        return val if val.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def _read_csv_rows(path: Path, table_name: str, issues: list[DQIssue]) -> list[tuple[int, dict[str, str]]]:
    if not path.exists():
        raise FileNotFoundError(f"Required input file missing: {path}")
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        headers = tuple(reader.fieldnames or ())
        missing = [col for col in REQUIRED_COLUMNS[table_name] if col not in headers]
        if missing:
            issues.append(
                DQIssue(
                    table_name=table_name,
                    row_number=1,
                    record_id="SCHEMA",
                    field_name=",".join(missing),
                    severity="ERROR",
                    rule_code="DQ_MISSING_COLUMNS",
                    message=f"Missing required column(s): {', '.join(missing)}",
                    quarantined=True,
                )
            )
            raise ValueError(f"{table_name}: missing required columns: {', '.join(missing)}")
        return [(idx, {k: (v or "").strip() for k, v in row.items() if k is not None}) for idx, row in enumerate(reader, start=2)]


def _has_fx_rate(fx_by_currency: dict[str, list[date]], currency: str, tx_date: date) -> bool:
    if currency == "IDR":
        return True
    dates = fx_by_currency.get(currency)
    if not dates:
        return False
    return any(d <= tx_date for d in dates)


def validate_and_load_dataset(data_dir: Path, period_override: str | None = None) -> ValidatedDataset:
    """Validate all period CSV inputs, quarantine malformed rows, and build a DQ scorecard."""
    data_dir = Path(data_dir)
    rules = load_rules_config(data_dir / "rules_config.json", period_override=period_override)
    valid_currencies = set(rules.valid_currencies)
    issues: list[DQIssue] = []
    per_table_stats: dict[str, dict[str, int]] = {}
    dq_exceptions: list[ExceptionTicket] = []
    dq_ticket_seq = 0

    def record_table_stats(table: str, total: int, passed: int, quarantined: int) -> None:
        per_table_stats[table] = {
            "total": total,
            "passed": passed,
            "quarantined": quarantined,
        }

    def add_quarantine_ticket(table: str, row_num: int, record_id: str, reasons: list[str]) -> None:
        nonlocal dq_ticket_seq
        dq_ticket_seq += 1
        rule = rules.rule_for("DQ_QUARANTINE")
        dq_exceptions.append(
            ExceptionTicket(
                ticket_id=f"EXC-{rules.period}-DQ-{dq_ticket_seq:03d}",
                period=rules.period,
                source_module="DATA_QUALITY",
                reference_id=record_id or f"{table}:row-{row_num}",
                entity_id="ALL",
                vendor_or_account=table,
                exception_type="DQ_QUARANTINE",
                severity=rule.severity,
                owner=rule.owner,
                sla_days=rule.sla_days,
                exposure_idr=ZERO,
                root_cause=f"{table} row {row_num} quarantined: {'; '.join(reasons)}",
                recommended_action=rule.recommended_action,
            )
        )

    # 1. FX Rates
    fx_rows = _read_csv_rows(data_dir / "fx_rates.csv", "fx_rates.csv", issues)
    fx_rates: list[FxRate] = []
    fx_seen: set[tuple[date, str]] = set()
    fx_by_currency: dict[str, list[date]] = {}
    fx_quarantined = 0
    for row_num, row in fx_rows:
        row_errors: list[str] = []
        r_date = _parse_iso_date(row["rate_date"])
        cur = row["currency"].upper()
        rate = _parse_decimal_safe(row["rate_to_idr"])
        is_closing = _parse_bool(row["is_period_end_closing"])
        rec_id = f"{row['rate_date']}:{cur}"

        if r_date is None:
            row_errors.append("invalid rate_date")
            issues.append(DQIssue("fx_rates.csv", row_num, rec_id, "rate_date", "ERROR", "DQ_INVALID_DATE", f"Invalid ISO date '{row['rate_date']}'", True))
        if cur not in valid_currencies:
            row_errors.append(f"invalid currency '{cur}'")
            issues.append(DQIssue("fx_rates.csv", row_num, rec_id, "currency", "ERROR", "DQ_INVALID_CURRENCY", f"Unsupported currency '{cur}'", True))
        if rate is None or rate <= ZERO:
            row_errors.append("rate_to_idr must be positive")
            issues.append(DQIssue("fx_rates.csv", row_num, rec_id, "rate_to_idr", "ERROR", "DQ_NON_POSITIVE_AMOUNT", f"Invalid FX rate '{row['rate_to_idr']}'", True))
        if is_closing is None:
            row_errors.append("invalid is_period_end_closing boolean")
            issues.append(DQIssue("fx_rates.csv", row_num, rec_id, "is_period_end_closing", "ERROR", "DQ_INVALID_BOOLEAN", f"Invalid boolean '{row['is_period_end_closing']}'", True))
        if r_date is not None and (r_date, cur) in fx_seen:
            row_errors.append("duplicate (rate_date, currency)")
            issues.append(DQIssue("fx_rates.csv", row_num, rec_id, "rate_date", "ERROR", "DQ_DUPLICATE_KEY", f"Duplicate FX rate key {rec_id}", True))

        if row_errors:
            fx_quarantined += 1
            add_quarantine_ticket("fx_rates.csv", row_num, rec_id, row_errors)
            continue

        assert r_date is not None and rate is not None and is_closing is not None
        fx_seen.add((r_date, cur))
        fx_by_currency.setdefault(cur, []).append(r_date)
        fx_rates.append(FxRate(rate_date=r_date, currency=cur, rate_to_idr=rate, is_period_end_closing=is_closing))
    record_table_stats("fx_rates.csv", len(fx_rows), len(fx_rates), fx_quarantined)

    # 2. Bank Account Balances
    bal_rows = _read_csv_rows(data_dir / "bank_account_balances.csv", "bank_account_balances.csv", issues)
    bank_account_balances: list[BankAccountBalance] = []
    seen_accounts: set[str] = set()
    bal_quarantined = 0
    for row_num, row in bal_rows:
        row_errors = []
        acct = row["account_code"]
        cur = row["currency"].upper()
        bank_open = _parse_decimal_safe(row["bank_opening_balance"])
        gl_open = _parse_decimal_safe(row["gl_opening_balance"])
        if not acct:
            row_errors.append("missing account_code")
            issues.append(DQIssue("bank_account_balances.csv", row_num, "", "account_code", "ERROR", "DQ_NULL_PK", "Primary key account_code is empty", True))
        elif acct in seen_accounts:
            row_errors.append("duplicate account_code")
            issues.append(DQIssue("bank_account_balances.csv", row_num, acct, "account_code", "ERROR", "DQ_DUPLICATE_KEY", f"Duplicate account_code '{acct}'", True))
        if cur not in valid_currencies:
            row_errors.append(f"invalid currency '{cur}'")
            issues.append(DQIssue("bank_account_balances.csv", row_num, acct, "currency", "ERROR", "DQ_INVALID_CURRENCY", f"Unsupported currency '{cur}'", True))
        if bank_open is None or gl_open is None:
            row_errors.append("invalid opening balance")
            issues.append(DQIssue("bank_account_balances.csv", row_num, acct, "bank_opening_balance", "ERROR", "DQ_INVALID_DECIMAL", "Opening balance is not a valid decimal", True))
        if row_errors:
            bal_quarantined += 1
            add_quarantine_ticket("bank_account_balances.csv", row_num, acct, row_errors)
            continue
        assert bank_open is not None and gl_open is not None
        seen_accounts.add(acct)
        bank_account_balances.append(
            BankAccountBalance(
                account_code=acct,
                bank_name=row["bank_name"],
                account_number=row["account_number"],
                currency=cur,
                bank_opening_balance=bank_open,
                gl_opening_balance=gl_open,
            )
        )
    record_table_stats("bank_account_balances.csv", len(bal_rows), len(bank_account_balances), bal_quarantined)

    # 3. Purchase Orders
    po_rows = _read_csv_rows(data_dir / "purchase_orders.csv", "purchase_orders.csv", issues)
    purchase_orders: list[PurchaseOrder] = []
    seen_pos: set[str] = set()
    po_quarantined = 0
    for row_num, row in po_rows:
        row_errors = []
        po_id = row["po_id"]
        po_date = _parse_iso_date(row["po_date"])
        cur = row["currency"].upper()
        po_qty = _parse_decimal_safe(row["po_qty"])
        unit_price = _parse_decimal_safe(row["unit_price"])
        po_net = _parse_decimal_safe(row["po_net_amount"])
        is_taxable = _parse_bool(row["is_domestic_taxable"])
        item_type = row["item_type"].upper()

        if not po_id:
            row_errors.append("missing po_id")
            issues.append(DQIssue("purchase_orders.csv", row_num, "", "po_id", "ERROR", "DQ_NULL_PK", "Primary key po_id is empty", True))
        elif po_id in seen_pos:
            row_errors.append("duplicate po_id")
            issues.append(DQIssue("purchase_orders.csv", row_num, po_id, "po_id", "ERROR", "DQ_DUPLICATE_KEY", f"Duplicate po_id '{po_id}'", True))
        if not row["vendor_id"]:
            row_errors.append("missing vendor_id")
            issues.append(DQIssue("purchase_orders.csv", row_num, po_id, "vendor_id", "ERROR", "DQ_REQUIRED_FIELD", "Missing vendor_id", True))
        if po_date is None:
            row_errors.append("invalid po_date")
            issues.append(DQIssue("purchase_orders.csv", row_num, po_id, "po_date", "ERROR", "DQ_INVALID_DATE", f"Invalid PO date '{row['po_date']}'", True))
        if cur not in valid_currencies:
            row_errors.append(f"invalid currency '{cur}'")
            issues.append(DQIssue("purchase_orders.csv", row_num, po_id, "currency", "ERROR", "DQ_INVALID_CURRENCY", f"Unsupported currency '{cur}'", True))
        elif po_date is not None and not _has_fx_rate(fx_by_currency, cur, po_date):
            row_errors.append(f"missing FX rate for {cur} on {po_date}")
            issues.append(DQIssue("purchase_orders.csv", row_num, po_id, "currency", "ERROR", "DQ_MISSING_FX_RATE", f"No FX rate for {cur} on/before {po_date}", True))
        if po_qty is None or po_qty <= ZERO:
            row_errors.append("po_qty must be positive")
            issues.append(DQIssue("purchase_orders.csv", row_num, po_id, "po_qty", "ERROR", "DQ_NON_POSITIVE_QTY", f"Non-positive po_qty '{row['po_qty']}'", True))
        if unit_price is None or unit_price <= ZERO:
            row_errors.append("unit_price must be positive")
            issues.append(DQIssue("purchase_orders.csv", row_num, po_id, "unit_price", "ERROR", "DQ_NON_POSITIVE_AMOUNT", f"Non-positive unit_price '{row['unit_price']}'", True))
        if po_net is None or po_net <= ZERO:
            row_errors.append("po_net_amount must be positive")
            issues.append(DQIssue("purchase_orders.csv", row_num, po_id, "po_net_amount", "ERROR", "DQ_NON_POSITIVE_AMOUNT", f"Non-positive po_net_amount '{row['po_net_amount']}'", True))
        if item_type not in ("GOODS", "SERVICE"):
            row_errors.append(f"invalid item_type '{item_type}'")
            issues.append(DQIssue("purchase_orders.csv", row_num, po_id, "item_type", "ERROR", "DQ_INVALID_ENUM", f"item_type must be GOODS or SERVICE, got '{item_type}'", True))
        if is_taxable is None:
            row_errors.append("invalid is_domestic_taxable")
            issues.append(DQIssue("purchase_orders.csv", row_num, po_id, "is_domestic_taxable", "ERROR", "DQ_INVALID_BOOLEAN", f"Invalid boolean '{row['is_domestic_taxable']}'", True))

        if row_errors:
            po_quarantined += 1
            add_quarantine_ticket("purchase_orders.csv", row_num, po_id, row_errors)
            continue

        assert po_date is not None and po_qty is not None and unit_price is not None and po_net is not None and is_taxable is not None
        seen_pos.add(po_id)
        purchase_orders.append(
            PurchaseOrder(
                po_id=po_id,
                entity_id=row["entity_id"],
                vendor_id=row["vendor_id"],
                vendor_name=row["vendor_name"],
                po_date=po_date,
                cost_center=row["cost_center"],
                wbs_code=row["wbs_code"],
                item_type=item_type,
                description=row["description"],
                currency=cur,
                po_qty=po_qty,
                unit_price=unit_price,
                po_net_amount=po_net,
                is_domestic_taxable=is_taxable,
            )
        )
    record_table_stats("purchase_orders.csv", len(po_rows), len(purchase_orders), po_quarantined)

    # 4. Goods Receipts
    gr_rows = _read_csv_rows(data_dir / "goods_receipts.csv", "goods_receipts.csv", issues)
    goods_receipts: list[GoodsReceipt] = []
    seen_grs: set[str] = set()
    gr_quarantined = 0
    for row_num, row in gr_rows:
        row_errors = []
        gr_id = row["gr_id"]
        gr_date = _parse_iso_date(row["gr_date"])
        rec_qty = _parse_decimal_safe(row["received_qty"])
        if not gr_id:
            row_errors.append("missing gr_id")
            issues.append(DQIssue("goods_receipts.csv", row_num, "", "gr_id", "ERROR", "DQ_NULL_PK", "Primary key gr_id is empty", True))
        elif gr_id in seen_grs:
            row_errors.append("duplicate gr_id")
            issues.append(DQIssue("goods_receipts.csv", row_num, gr_id, "gr_id", "ERROR", "DQ_DUPLICATE_KEY", f"Duplicate gr_id '{gr_id}'", True))
        if not row["po_id"]:
            row_errors.append("missing po_id")
            issues.append(DQIssue("goods_receipts.csv", row_num, gr_id, "po_id", "ERROR", "DQ_REQUIRED_FIELD", "Missing po_id on goods receipt", True))
        if gr_date is None:
            row_errors.append("invalid gr_date")
            issues.append(DQIssue("goods_receipts.csv", row_num, gr_id, "gr_date", "ERROR", "DQ_INVALID_DATE", f"Invalid GR date '{row['gr_date']}'", True))
        if rec_qty is None or rec_qty <= ZERO:
            row_errors.append("received_qty must be positive")
            issues.append(DQIssue("goods_receipts.csv", row_num, gr_id, "received_qty", "ERROR", "DQ_NON_POSITIVE_QTY", f"Non-positive received_qty '{row['received_qty']}'", True))
        if row_errors:
            gr_quarantined += 1
            add_quarantine_ticket("goods_receipts.csv", row_num, gr_id, row_errors)
            continue
        assert gr_date is not None and rec_qty is not None
        seen_grs.add(gr_id)
        goods_receipts.append(
            GoodsReceipt(
                gr_id=gr_id,
                po_id=row["po_id"],
                gr_date=gr_date,
                received_qty=rec_qty,
                warehouse_code=row["warehouse_code"],
                receiver_id=row["receiver_id"],
            )
        )
    record_table_stats("goods_receipts.csv", len(gr_rows), len(goods_receipts), gr_quarantined)

    # 5. Vendor Invoices
    inv_rows = _read_csv_rows(data_dir / "vendor_invoices.csv", "vendor_invoices.csv", issues)
    vendor_invoices: list[VendorInvoice] = []
    seen_inv_ids: set[str] = set()
    inv_quarantined = 0
    for row_num, row in inv_rows:
        row_errors = []
        inv_id = row["invoice_id"]
        inv_date = _parse_iso_date(row["invoice_date"])
        cur = row["currency"].upper()
        inv_qty = _parse_decimal_safe(row["invoiced_qty"])
        unit_price = _parse_decimal_safe(row["unit_price"])
        net_amt = _parse_decimal_safe(row["net_amount"])
        ppn_amt = _parse_decimal_safe(row["ppn_amount"])
        pph23_amt = _parse_decimal_safe(row["pph23_amount"])
        net_pay = _parse_decimal_safe(row["net_payable"])
        is_taxable = _parse_bool(row["is_domestic_taxable"])
        item_type = row["item_type"].upper()

        if not inv_id:
            row_errors.append("missing invoice_id")
            issues.append(DQIssue("vendor_invoices.csv", row_num, "", "invoice_id", "ERROR", "DQ_NULL_PK", "Primary key invoice_id is empty", True))
        if not row["vendor_id"]:
            row_errors.append("missing vendor_id")
            issues.append(DQIssue("vendor_invoices.csv", row_num, inv_id, "vendor_id", "ERROR", "DQ_REQUIRED_FIELD", "Missing vendor_id on invoice", True))
        if inv_date is None:
            row_errors.append("invalid invoice_date")
            issues.append(DQIssue("vendor_invoices.csv", row_num, inv_id, "invoice_date", "ERROR", "DQ_INVALID_DATE", f"Invalid invoice_date '{row['invoice_date']}'", True))
        if cur not in valid_currencies:
            row_errors.append(f"invalid currency '{cur}'")
            issues.append(DQIssue("vendor_invoices.csv", row_num, inv_id, "currency", "ERROR", "DQ_INVALID_CURRENCY", f"Unsupported currency '{cur}'", True))
        elif inv_date is not None and not _has_fx_rate(fx_by_currency, cur, inv_date):
            row_errors.append(f"missing FX rate for {cur} on {inv_date}")
            issues.append(DQIssue("vendor_invoices.csv", row_num, inv_id, "currency", "ERROR", "DQ_MISSING_FX_RATE", f"No FX rate for {cur} on/before {inv_date}", True))
        if inv_qty is None or inv_qty <= ZERO:
            row_errors.append("invoiced_qty must be positive")
            issues.append(DQIssue("vendor_invoices.csv", row_num, inv_id, "invoiced_qty", "ERROR", "DQ_NON_POSITIVE_QTY", f"Non-positive invoiced_qty '{row['invoiced_qty']}'", True))
        if unit_price is None or unit_price <= ZERO:
            row_errors.append("unit_price must be positive")
            issues.append(DQIssue("vendor_invoices.csv", row_num, inv_id, "unit_price", "ERROR", "DQ_NON_POSITIVE_AMOUNT", f"Non-positive unit_price '{row['unit_price']}'", True))
        if net_amt is None or net_amt <= ZERO:
            row_errors.append("net_amount must be positive")
            issues.append(DQIssue("vendor_invoices.csv", row_num, inv_id, "net_amount", "ERROR", "DQ_NON_POSITIVE_AMOUNT", f"Non-positive net_amount '{row['net_amount']}'", True))
        if ppn_amt is None or ppn_amt < ZERO:
            row_errors.append("invalid ppn_amount")
            issues.append(DQIssue("vendor_invoices.csv", row_num, inv_id, "ppn_amount", "ERROR", "DQ_INVALID_DECIMAL", f"Invalid ppn_amount '{row['ppn_amount']}'", True))
        if pph23_amt is None or pph23_amt < ZERO:
            row_errors.append("invalid pph23_amount")
            issues.append(DQIssue("vendor_invoices.csv", row_num, inv_id, "pph23_amount", "ERROR", "DQ_INVALID_DECIMAL", f"Invalid pph23_amount '{row['pph23_amount']}'", True))
        if net_pay is None or net_pay <= ZERO:
            row_errors.append("net_payable must be positive")
            issues.append(DQIssue("vendor_invoices.csv", row_num, inv_id, "net_payable", "ERROR", "DQ_NON_POSITIVE_AMOUNT", f"Invalid net_payable '{row['net_payable']}'", True))
        if item_type not in ("GOODS", "SERVICE"):
            row_errors.append(f"invalid item_type '{item_type}'")
            issues.append(DQIssue("vendor_invoices.csv", row_num, inv_id, "item_type", "ERROR", "DQ_INVALID_ENUM", f"Invalid item_type '{item_type}'", True))
        if is_taxable is None:
            row_errors.append("invalid is_domestic_taxable")
            issues.append(DQIssue("vendor_invoices.csv", row_num, inv_id, "is_domestic_taxable", "ERROR", "DQ_INVALID_BOOLEAN", f"Invalid boolean '{row['is_domestic_taxable']}'", True))

        if row_errors:
            inv_quarantined += 1
            add_quarantine_ticket("vendor_invoices.csv", row_num, inv_id, row_errors)
            continue

        # Non-quarantining WARNING checks passed through for AP control classification
        if inv_id in seen_inv_ids:
            issues.append(
                DQIssue(
                    "vendor_invoices.csv",
                    row_num,
                    inv_id,
                    "invoice_id",
                    "WARNING",
                    "DQ_DUPLICATE_INVOICE_KEY",
                    f"Duplicate invoice_id '{inv_id}' detected in source extract; forwarded to AP duplicate control.",
                    False,
                )
            )
        seen_inv_ids.add(inv_id)

        if not row["po_id"]:
            issues.append(
                DQIssue(
                    "vendor_invoices.csv",
                    row_num,
                    inv_id,
                    "po_id",
                    "WARNING",
                    "DQ_BLANK_PO_REFERENCE",
                    f"Invoice '{inv_id}' has blank po_id; forwarded to AP Missing-PO control.",
                    False,
                )
            )

        assert (
            inv_date is not None
            and inv_qty is not None
            and unit_price is not None
            and net_amt is not None
            and ppn_amt is not None
            and pph23_amt is not None
            and net_pay is not None
            and is_taxable is not None
        )
        vendor_invoices.append(
            VendorInvoice(
                row_number=row_num,
                invoice_id=inv_id,
                entity_id=row["entity_id"],
                vendor_id=row["vendor_id"],
                vendor_name=row["vendor_name"],
                po_id=row["po_id"],
                invoice_date=inv_date,
                cost_center=row["cost_center"],
                wbs_code=row["wbs_code"],
                item_type=item_type,
                currency=cur,
                invoiced_qty=inv_qty,
                unit_price=unit_price,
                net_amount=net_amt,
                ppn_amount=ppn_amt,
                pph23_amount=pph23_amt,
                net_payable=net_pay,
                is_domestic_taxable=is_taxable,
            )
        )
    record_table_stats("vendor_invoices.csv", len(inv_rows), len(vendor_invoices), inv_quarantined)

    # 6. Bank Statements
    bank_rows = _read_csv_rows(data_dir / "bank_statements.csv", "bank_statements.csv", issues)
    bank_statements: list[BankStatementLine] = []
    seen_bank_ids: set[str] = set()
    bank_quarantined = 0
    for row_num, row in bank_rows:
        row_errors = []
        tx_id = row["bank_tx_id"]
        acct = row["account_code"]
        val_date = _parse_iso_date(row["value_date"])
        cur = row["currency"].upper()
        amt = _parse_decimal_safe(row["amount"])

        if not tx_id:
            row_errors.append("missing bank_tx_id")
            issues.append(DQIssue("bank_statements.csv", row_num, "", "bank_tx_id", "ERROR", "DQ_NULL_PK", "Primary key bank_tx_id is empty", True))
        elif tx_id in seen_bank_ids:
            row_errors.append("duplicate bank_tx_id")
            issues.append(DQIssue("bank_statements.csv", row_num, tx_id, "bank_tx_id", "ERROR", "DQ_DUPLICATE_KEY", f"Duplicate bank_tx_id '{tx_id}'", True))
        if acct not in seen_accounts:
            row_errors.append(f"unknown account_code '{acct}'")
            issues.append(DQIssue("bank_statements.csv", row_num, tx_id, "account_code", "ERROR", "DQ_UNKNOWN_ACCOUNT", f"Account '{acct}' not found in bank_account_balances.csv", True))
        if val_date is None:
            row_errors.append("invalid value_date")
            issues.append(DQIssue("bank_statements.csv", row_num, tx_id, "value_date", "ERROR", "DQ_INVALID_DATE", f"Invalid value_date '{row['value_date']}'", True))
        if cur not in valid_currencies:
            row_errors.append(f"invalid currency '{cur}'")
            issues.append(DQIssue("bank_statements.csv", row_num, tx_id, "currency", "ERROR", "DQ_INVALID_CURRENCY", f"Unsupported currency '{cur}'", True))
        elif val_date is not None and not _has_fx_rate(fx_by_currency, cur, val_date):
            row_errors.append(f"missing FX rate for {cur} on {val_date}")
            issues.append(DQIssue("bank_statements.csv", row_num, tx_id, "currency", "ERROR", "DQ_MISSING_FX_RATE", f"No FX rate for {cur} on/before {val_date}", True))
        if amt is None or amt == ZERO:
            row_errors.append("amount must be non-zero decimal")
            issues.append(DQIssue("bank_statements.csv", row_num, tx_id, "amount", "ERROR", "DQ_INVALID_DECIMAL", f"Invalid or zero bank amount '{row['amount']}'", True))

        if row_errors:
            bank_quarantined += 1
            add_quarantine_ticket("bank_statements.csv", row_num, tx_id, row_errors)
            continue

        assert val_date is not None and amt is not None
        seen_bank_ids.add(tx_id)
        bank_statements.append(
            BankStatementLine(
                bank_tx_id=tx_id,
                account_code=acct,
                value_date=val_date,
                reference=row["reference"],
                counterparty=row["counterparty"],
                tx_type=row["tx_type"].upper(),
                currency=cur,
                amount=amt,
            )
        )
    record_table_stats("bank_statements.csv", len(bank_rows), len(bank_statements), bank_quarantined)

    # 7. GL Cash Ledger
    gl_rows = _read_csv_rows(data_dir / "gl_cash_ledger.csv", "gl_cash_ledger.csv", issues)
    gl_cash_ledger: list[GLCashLine] = []
    seen_gl_ids: set[str] = set()
    gl_quarantined = 0
    for row_num, row in gl_rows:
        row_errors = []
        gl_id = row["gl_id"]
        acct = row["account_code"]
        post_date = _parse_iso_date(row["posting_date"])
        cur = row["currency"].upper()
        amt = _parse_decimal_safe(row["amount"])

        if not gl_id:
            row_errors.append("missing gl_id")
            issues.append(DQIssue("gl_cash_ledger.csv", row_num, "", "gl_id", "ERROR", "DQ_NULL_PK", "Primary key gl_id is empty", True))
        elif gl_id in seen_gl_ids:
            row_errors.append("duplicate gl_id")
            issues.append(DQIssue("gl_cash_ledger.csv", row_num, gl_id, "gl_id", "ERROR", "DQ_DUPLICATE_KEY", f"Duplicate gl_id '{gl_id}'", True))
        if acct not in seen_accounts:
            row_errors.append(f"unknown account_code '{acct}'")
            issues.append(DQIssue("gl_cash_ledger.csv", row_num, gl_id, "account_code", "ERROR", "DQ_UNKNOWN_ACCOUNT", f"Account '{acct}' not found in bank_account_balances.csv", True))
        if post_date is None:
            row_errors.append("invalid posting_date")
            issues.append(DQIssue("gl_cash_ledger.csv", row_num, gl_id, "posting_date", "ERROR", "DQ_INVALID_DATE", f"Invalid posting_date '{row['posting_date']}'", True))
        if cur not in valid_currencies:
            row_errors.append(f"invalid currency '{cur}'")
            issues.append(DQIssue("gl_cash_ledger.csv", row_num, gl_id, "currency", "ERROR", "DQ_INVALID_CURRENCY", f"Unsupported currency '{cur}'", True))
        elif post_date is not None and not _has_fx_rate(fx_by_currency, cur, post_date):
            row_errors.append(f"missing FX rate for {cur} on {post_date}")
            issues.append(DQIssue("gl_cash_ledger.csv", row_num, gl_id, "currency", "ERROR", "DQ_MISSING_FX_RATE", f"No FX rate for {cur} on/before {post_date}", True))
        if amt is None or amt == ZERO:
            row_errors.append("amount must be non-zero decimal")
            issues.append(DQIssue("gl_cash_ledger.csv", row_num, gl_id, "amount", "ERROR", "DQ_INVALID_DECIMAL", f"Invalid or zero GL amount '{row['amount']}'", True))

        if row_errors:
            gl_quarantined += 1
            add_quarantine_ticket("gl_cash_ledger.csv", row_num, gl_id, row_errors)
            continue

        assert post_date is not None and amt is not None
        seen_gl_ids.add(gl_id)
        gl_cash_ledger.append(
            GLCashLine(
                gl_id=gl_id,
                account_code=acct,
                posting_date=post_date,
                reference=row["reference"],
                counterparty=row["counterparty"],
                doc_type=row["doc_type"].upper(),
                currency=cur,
                amount=amt,
            )
        )
    record_table_stats("gl_cash_ledger.csv", len(gl_rows), len(gl_cash_ledger), gl_quarantined)

    total_checked = sum(s["total"] for s in per_table_stats.values())
    total_passed = sum(s["passed"] for s in per_table_stats.values())
    total_quarantined = sum(s["quarantined"] for s in per_table_stats.values())
    warning_count = sum(1 for i in issues if i.severity == "WARNING")
    error_count = sum(1 for i in issues if i.severity == "ERROR")
    pass_rate = (
        (Decimal(total_passed) * Decimal("100") / Decimal(total_checked)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if total_checked > 0
        else Decimal("100.00")
    )

    scorecard = DataQualityScorecard(
        total_rows_checked=total_checked,
        passed_rows=total_passed,
        quarantined_rows=total_quarantined,
        warning_count=warning_count,
        error_count=error_count,
        pass_rate_pct=pass_rate,
        per_table_stats=per_table_stats,
        issues=issues,
    )

    return ValidatedDataset(
        rules=rules,
        fx_rates=fx_rates,
        purchase_orders=purchase_orders,
        goods_receipts=goods_receipts,
        vendor_invoices=vendor_invoices,
        bank_statements=bank_statements,
        gl_cash_ledger=gl_cash_ledger,
        bank_account_balances=bank_account_balances,
        scorecard=scorecard,
        dq_exceptions=dq_exceptions,
    )
