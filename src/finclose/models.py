"""Domain models and exact Decimal monetary utilities for FinClose."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


ZERO = Decimal("0")
IDR_QUANT = Decimal("1")
FX_QUANT = Decimal("0.01")


def to_decimal(value: str | int | float | Decimal) -> Decimal:
    """Parse a value strictly into Decimal without binary float drift."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    text = str(value).strip().replace(",", "")
    if not text:
        raise InvalidOperation("Empty numeric string")
    return Decimal(text)


def round_idr(value: Decimal) -> Decimal:
    """Round IDR amount to nearest integer using ROUND_HALF_UP."""
    return value.quantize(IDR_QUANT, rounding=ROUND_HALF_UP)


def round_money(value: Decimal, currency: str) -> Decimal:
    """Round monetary amount using currency precision (IDR=1, foreign=0.01)."""
    quant = IDR_QUANT if currency.upper() == "IDR" else FX_QUANT
    return value.quantize(quant, rounding=ROUND_HALF_UP)


def fmt_idr(value: Decimal) -> str:
    """Format IDR Decimal as human-readable integer string with thousands separator."""
    rounded = int(round_idr(value))
    return f"IDR {rounded:,}"


def fmt_native(value: Decimal, currency: str) -> str:
    """Format native currency Decimal cleanly."""
    cur = currency.upper()
    if cur == "IDR":
        return f"IDR {int(round_idr(value)):,}"
    return f"{cur} {round_money(value, cur):,.2f}"


@dataclass(frozen=True)
class ExceptionRule:
    owner: str
    severity: str
    sla_days: int
    recommended_action: str


@dataclass(frozen=True)
class RulesConfig:
    period: str
    company_name: str
    base_currency: str
    valid_currencies: tuple[str, ...]
    price_tolerance_pct: Decimal
    price_tolerance_idr: Decimal
    tax_tolerance_idr: Decimal
    ppn_rate: Decimal
    pph23_service_rate: Decimal
    duplicate_window_days: int
    split_po_window_days: int
    split_po_threshold_idr: Decimal
    bank_batch_window_days: int
    bank_batch_min_lines: int
    bank_batch_max_lines: int
    cutoff_window_days: int
    exception_routing: dict[str, ExceptionRule]

    def rule_for(self, exception_type: str) -> ExceptionRule:
        return self.exception_routing.get(
            exception_type,
            ExceptionRule(
                owner="Finance Close Controller",
                severity="MEDIUM",
                sla_days=3,
                recommended_action="Investigate exception and document resolution prior to close sign-off.",
            ),
        )


@dataclass(frozen=True)
class PurchaseOrder:
    po_id: str
    entity_id: str
    vendor_id: str
    vendor_name: str
    po_date: date
    cost_center: str
    wbs_code: str
    item_type: str  # GOODS | SERVICE
    description: str
    currency: str
    po_qty: Decimal
    unit_price: Decimal
    po_net_amount: Decimal
    is_domestic_taxable: bool


@dataclass(frozen=True)
class GoodsReceipt:
    gr_id: str
    po_id: str
    gr_date: date
    received_qty: Decimal
    warehouse_code: str
    receiver_id: str


@dataclass(frozen=True)
class VendorInvoice:
    row_number: int
    invoice_id: str
    entity_id: str
    vendor_id: str
    vendor_name: str
    po_id: str
    invoice_date: date
    cost_center: str
    wbs_code: str
    item_type: str  # GOODS | SERVICE
    currency: str
    invoiced_qty: Decimal
    unit_price: Decimal
    net_amount: Decimal
    ppn_amount: Decimal
    pph23_amount: Decimal
    net_payable: Decimal
    is_domestic_taxable: bool


@dataclass(frozen=True)
class BankStatementLine:
    bank_tx_id: str
    account_code: str
    value_date: date
    reference: str
    counterparty: str
    tx_type: str
    currency: str
    amount: Decimal  # signed: + credit/inflow, - debit/outflow


@dataclass(frozen=True)
class GLCashLine:
    gl_id: str
    account_code: str
    posting_date: date
    reference: str
    counterparty: str
    doc_type: str
    currency: str
    amount: Decimal  # signed: + debit cash/inflow, - credit cash/outflow


@dataclass(frozen=True)
class BankAccountBalance:
    account_code: str
    bank_name: str
    account_number: str
    currency: str
    bank_opening_balance: Decimal
    gl_opening_balance: Decimal


@dataclass(frozen=True)
class FxRate:
    rate_date: date
    currency: str
    rate_to_idr: Decimal
    is_period_end_closing: bool


@dataclass(frozen=True)
class DQIssue:
    table_name: str
    row_number: int
    record_id: str
    field_name: str
    severity: str  # ERROR | WARNING
    rule_code: str
    message: str
    quarantined: bool


@dataclass
class DataQualityScorecard:
    total_rows_checked: int
    passed_rows: int
    quarantined_rows: int
    warning_count: int
    error_count: int
    pass_rate_pct: Decimal
    per_table_stats: dict[str, dict[str, int]] = field(default_factory=dict)
    issues: list[DQIssue] = field(default_factory=list)


@dataclass
class ValidatedDataset:
    rules: RulesConfig
    fx_rates: list[FxRate]
    purchase_orders: list[PurchaseOrder]
    goods_receipts: list[GoodsReceipt]
    vendor_invoices: list[VendorInvoice]
    bank_statements: list[BankStatementLine]
    gl_cash_ledger: list[GLCashLine]
    bank_account_balances: list[BankAccountBalance]
    scorecard: DataQualityScorecard
    dq_exceptions: list[ExceptionTicket] = field(default_factory=list)


@dataclass
class APReconResult:
    recon_line_id: str
    period: str
    invoice_id: str
    vendor_id: str
    vendor_name: str
    entity_id: str
    po_id: str
    gr_ids: str
    cost_center: str
    wbs_code: str
    item_type: str
    currency: str
    invoice_date: date
    po_qty: Decimal
    gr_qty: Decimal
    invoiced_qty: Decimal
    po_net_idr: Decimal
    expected_net_idr: Decimal
    invoice_net_idr: Decimal
    price_variance_idr: Decimal
    expected_ppn_idr: Decimal
    actual_ppn_idr: Decimal
    expected_pph23_idr: Decimal
    actual_pph23_idr: Decimal
    net_payable_idr: Decimal
    status: str
    is_partial_delivery: bool
    secondary_flags: list[str] = field(default_factory=list)
    root_cause: str = ""


@dataclass
class BankGLReconResult:
    recon_line_id: str
    period: str
    account_code: str
    currency: str
    match_group_id: str
    bank_tx_id: str
    gl_id: str
    gl_line_count: int
    tx_date: date
    reference: str
    counterparty: str
    bank_amount_native: Decimal
    gl_amount_native: Decimal
    difference_native: Decimal
    gl_posting_correction_native: Decimal
    closing_fx_rate: Decimal
    bank_amount_idr: Decimal
    gl_amount_idr: Decimal
    gl_posting_correction_idr: Decimal
    status: str
    notes: str = ""


@dataclass
class AccountProofOfCash:
    period: str
    account_code: str
    bank_name: str
    currency: str
    closing_fx_rate: Decimal
    bank_opening_native: Decimal
    bank_ending_native: Decimal
    deposits_in_transit_native: Decimal
    outstanding_checks_native: Decimal
    adjusted_bank_native: Decimal
    gl_opening_native: Decimal
    gl_ending_native: Decimal
    unrecorded_credits_native: Decimal
    unrecorded_fees_native: Decimal
    gl_posting_corrections_native: Decimal
    adjusted_gl_native: Decimal
    unexplained_difference_native: Decimal
    bank_opening_idr: Decimal
    bank_ending_idr: Decimal
    deposits_in_transit_idr: Decimal
    outstanding_checks_idr: Decimal
    adjusted_bank_idr: Decimal
    gl_opening_idr: Decimal
    gl_ending_idr: Decimal
    unrecorded_credits_idr: Decimal
    unrecorded_fees_idr: Decimal
    gl_posting_corrections_idr: Decimal
    adjusted_gl_idr: Decimal
    unexplained_difference_idr: Decimal
    status: str  # TIED | BREAK


@dataclass
class ConsolidatedProofOfCash:
    period: str
    accounts: list[AccountProofOfCash]
    bank_opening_idr: Decimal
    bank_ending_idr: Decimal
    deposits_in_transit_idr: Decimal
    outstanding_checks_idr: Decimal
    adjusted_bank_idr: Decimal
    gl_opening_idr: Decimal
    gl_ending_idr: Decimal
    unrecorded_credits_idr: Decimal
    unrecorded_fees_idr: Decimal
    gl_posting_corrections_idr: Decimal
    adjusted_gl_idr: Decimal
    unexplained_difference_idr: Decimal
    status: str  # TIED | BREAK


@dataclass
class ExceptionTicket:
    ticket_id: str
    period: str
    source_module: str  # DATA_QUALITY | AP_3WAY | BANK_GL
    reference_id: str
    entity_id: str
    vendor_or_account: str
    exception_type: str
    severity: str  # CRITICAL | HIGH | MEDIUM | LOW
    owner: str
    sla_days: int
    exposure_idr: Decimal
    root_cause: str
    recommended_action: str


@dataclass
class PipelineResult:
    run_id: str
    period: str
    executed_at: str
    company_name: str
    scorecard: DataQualityScorecard
    ap_results: list[APReconResult]
    bank_gl_results: list[BankGLReconResult]
    proof_of_cash: ConsolidatedProofOfCash
    exceptions: list[ExceptionTicket]
    db_path: str = ""
    xlsx_path: str = ""
    html_path: str = ""
    svg_path: str = ""
    brief_path: str = ""
    webhook_path: str = ""
    knime_csv_path: str = ""
    knime_json_path: str = ""
    webhook_delivery: dict[str, object] | None = None
