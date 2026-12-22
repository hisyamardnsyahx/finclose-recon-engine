"""Black-box acceptance & regression tests for Bank-to-GL Clearing & Proof of Cash (SPEC §4.3.4)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from conftest import DATA_DIR
from finclose.bank_reconciler import is_transposed_digits, reconcile_bank_to_gl
from finclose.data_quality import validate_and_load_dataset
from finclose.models import (
    BankAccountBalance,
    BankStatementLine,
    FxRate,
    GLCashLine,
    RulesConfig,
)


def _fx_rates() -> list[FxRate]:
    return [
        FxRate(date(2026, 11, 1), "IDR", Decimal("1"), False),
        FxRate(date(2026, 11, 30), "IDR", Decimal("1"), True),
        FxRate(date(2026, 11, 15), "USD", Decimal("15800"), False),
        FxRate(date(2026, 11, 30), "USD", Decimal("15900"), True),
    ]


@pytest.mark.parametrize(
    ("a", "b", "currency", "expected"),
    [
        (Decimal("-48250000"), Decimal("-42850000"), "IDR", True),  # 82 <-> 28
        (Decimal("1234.56"), Decimal("1243.56"), "USD", True),  # 34 <-> 43
        (Decimal("-1000000"), Decimal("-1000000"), "IDR", False),  # identical
        (Decimal("-1000000"), Decimal("-1000010"), "IDR", False),  # diff not divisible by 9
        (Decimal("-12345"), Decimal("-54321"), "IDR", False),  # >2 digits differ
    ],
)
def test_is_transposed_digits_detector(a: Decimal, b: Decimal, currency: str, expected: bool) -> None:
    assert is_transposed_digits(a, b, currency) is expected


def test_multipass_clearing_no_double_consumption_and_proof_of_cash_tieout(bundled_rules: RulesConfig) -> None:
    balances = [
        BankAccountBalance("101100-IDR", "Bank Mandiri", "124-1", "IDR", Decimal("500000000"), Decimal("500000000")),
        BankAccountBalance("101200-USD", "HSBC USD", "001-2", "USD", Decimal("10000.00"), Decimal("10000.00")),
    ]

    bank_lines = [
        # Pass 1: Exact match
        BankStatementLine("B-EXACT", "101100-IDR", date(2026, 11, 5), "REF-EX-1", "Vendor A", "WIRE_OUT", "IDR", Decimal("-25000000")),
        # Pass 2: Many-to-one batch clearing (1 wire clears 3 GL lines: -10M + -15M + -5M = -30M)
        BankStatementLine("B-BATCH-1", "101100-IDR", date(2026, 11, 10), "BATCH-WIRE-01", "Batch AP", "WIRE_OUT", "IDR", Decimal("-30000000")),
        # Second batch wire on same date (-12M + -8M = -20M) — must NOT reuse any GL line consumed by B-BATCH-1
        BankStatementLine("B-BATCH-2", "101100-IDR", date(2026, 11, 10), "BATCH-WIRE-02", "Batch AP 2", "WIRE_OUT", "IDR", Decimal("-20000000")),
        # Pass 3: Transposed-digit GL posting error (Bank -48,250,000 vs GL -42,850,000 -> correction = -5,400,000)
        BankStatementLine("B-ERR-NEG", "101100-IDR", date(2026, 11, 14), "PAY-TR-01", "Vendor Err", "WIRE_OUT", "IDR", Decimal("-48250000")),
        # Positive transposed-digit error on USD account (Bank +1243.50 vs GL +1234.50 -> correction = +9.00 USD)
        BankStatementLine("B-ERR-USD", "101200-USD", date(2026, 11, 16), "RCPT-TR-USD", "Client USD", "WIRE_IN", "USD", Decimal("1243.50")),
        # Pass 4a: Unrecorded bank fee & bank credit
        BankStatementLine("B-FEE", "101100-IDR", date(2026, 11, 25), "FEE-NOV", "Bank Mandiri", "BANK_FEE", "IDR", Decimal("-250000")),
        BankStatementLine("B-CRED", "101100-IDR", date(2026, 11, 28), "INT-NOV", "Bank Mandiri", "BANK_INTEREST", "IDR", Decimal("1500000")),
    ]

    gl_lines = [
        GLCashLine("G-EXACT", "101100-IDR", date(2026, 11, 5), "REF-EX-1", "Vendor A", "KZ", "IDR", Decimal("-25000000")),
        # 5 unconsumed GL payment lines on Nov 10: (-10M, -15M, -5M) and (-12M, -8M)
        GLCashLine("G-B1", "101100-IDR", date(2026, 11, 10), "AP-01", "V1", "KZ", "IDR", Decimal("-10000000")),
        GLCashLine("G-B2", "101100-IDR", date(2026, 11, 10), "AP-02", "V2", "KZ", "IDR", Decimal("-15000000")),
        GLCashLine("G-B3", "101100-IDR", date(2026, 11, 11), "AP-03", "V3", "KZ", "IDR", Decimal("-5000000")),
        GLCashLine("G-B4", "101100-IDR", date(2026, 11, 10), "AP-04", "V4", "KZ", "IDR", Decimal("-12000000")),
        GLCashLine("G-B5", "101100-IDR", date(2026, 11, 10), "AP-05", "V5", "KZ", "IDR", Decimal("-8000000")),
        # Transposed GL postings
        GLCashLine("G-ERR-NEG", "101100-IDR", date(2026, 11, 14), "PAY-TR-01", "Vendor Err", "KZ", "IDR", Decimal("-42850000")),
        GLCashLine("G-ERR-USD", "101200-USD", date(2026, 11, 16), "RCPT-TR-USD", "Client USD", "DZ", "USD", Decimal("1234.50")),
        # Pass 4b: Period-end cutoff items (within Nov 26..Nov 30 window)
        GLCashLine("G-DIT", "101100-IDR", date(2026, 11, 29), "CUST-99", "Customer X", "DZ", "IDR", Decimal("40000000")),
        GLCashLine("G-OC", "101100-IDR", date(2026, 11, 30), "CHK-77", "Vendor Y", "KZ", "IDR", Decimal("-18000000")),
        GLCashLine("G-OC-USD", "101200-USD", date(2026, 11, 29), "WIRE-USD-END", "Vendor Z", "KZ", "USD", Decimal("-500.00")),
    ]

    results, poc, exceptions = reconcile_bank_to_gl(bank_lines, gl_lines, balances, _fx_rates(), bundled_rules)
    statuses = {r.status for r in results}
    assert statuses == {
        "CLEARED_EXACT",
        "CLEARED_BATCH",
        "GL_POSTING_ERROR",
        "UNRECORDED_BANK_FEE",
        "UNRECORDED_BANK_CREDIT",
        "DEPOSIT_IN_TRANSIT",
        "OUTSTANDING_CHECK",
    }

    # Verify zero double-consumption of GL IDs across all recon rows
    consumed_gl_ids = [gid.strip() for r in results if r.gl_id for gid in r.gl_id.split(",")]
    assert len(consumed_gl_ids) == len(set(consumed_gl_ids)) == len(gl_lines)

    # Verify signed GL posting correction = bank_signed - gl_signed
    err_by_bank = {r.bank_tx_id: r for r in results if r.status == "GL_POSTING_ERROR"}
    assert err_by_bank["B-ERR-NEG"].gl_posting_correction_native == Decimal("-5400000")
    assert err_by_bank["B-ERR-USD"].gl_posting_correction_native == Decimal("9.00")
    assert err_by_bank["B-ERR-USD"].gl_posting_correction_idr == Decimal("9.00") * Decimal("15900")

    # Verify mathematical Proof-of-Cash invariant in native currency AND consolidated IDR (closing FX)
    assert poc.status == "TIED"
    assert poc.unexplained_difference_idr == Decimal("0")
    assert poc.adjusted_bank_idr == poc.adjusted_gl_idr
    for acct in poc.accounts:
        assert acct.status == "TIED"
        assert acct.unexplained_difference_native == Decimal("0")
        assert acct.unexplained_difference_idr == Decimal("0")
        assert acct.adjusted_bank_native == (
            acct.bank_ending_native + acct.deposits_in_transit_native - acct.outstanding_checks_native
        )
        assert acct.adjusted_gl_native == (
            acct.gl_ending_native
            + acct.unrecorded_credits_native
            - acct.unrecorded_fees_native
            + acct.gl_posting_corrections_native
        )

    assert not any(e.exception_type == "PROOF_OF_CASH_BREAK" for e in exceptions)


def test_bundled_dataset_all_three_accounts_tie_out_to_zero() -> None:
    ds = validate_and_load_dataset(DATA_DIR)
    results, poc, exceptions = reconcile_bank_to_gl(
        ds.bank_statements, ds.gl_cash_ledger, ds.bank_account_balances, ds.fx_rates, ds.rules
    )

    assert len(poc.accounts) == 3
    assert {a.account_code for a in poc.accounts} == {"101100-IDR", "101200-USD", "101300-EUR"}
    assert poc.status == "TIED"
    assert poc.unexplained_difference_idr == Decimal("0")

    for acct in poc.accounts:
        assert acct.status == "TIED"
        assert acct.unexplained_difference_native == Decimal("0")
        assert acct.unexplained_difference_idr == Decimal("0")

    # No double-consumed GL lines
    gl_ids = [gid.strip() for r in results if r.gl_id for gid in r.gl_id.split(",")]
    assert len(gl_ids) == len(set(gl_ids)) == len(ds.gl_cash_ledger)

    # Bundled dataset exercises all normal clearing/reconciling categories
    statuses = {r.status for r in results}
    assert {
        "CLEARED_EXACT",
        "CLEARED_BATCH",
        "GL_POSTING_ERROR",
        "UNRECORDED_BANK_FEE",
        "UNRECORDED_BANK_CREDIT",
        "DEPOSIT_IN_TRANSIT",
        "OUTSTANDING_CHECK",
    }.issubset(statuses)
    assert not any(e.exception_type == "PROOF_OF_CASH_BREAK" for e in exceptions)


def test_negative_break_unidentified_bank_tx_excluded_and_triggers_critical_break() -> None:
    ds = validate_and_load_dataset(DATA_DIR)
    rogue_bank_tx = BankStatementLine(
        bank_tx_id="BNK-ROGUE-999",
        account_code="101100-IDR",
        value_date=date(2026, 11, 19),
        reference="MYSTERY-WIRE-999",
        counterparty="Unknown Sender",
        tx_type="UNKNOWN_WIRE",
        currency="IDR",
        amount=Decimal("45000000"),
    )

    results, poc, exceptions = reconcile_bank_to_gl(
        [*ds.bank_statements, rogue_bank_tx],
        ds.gl_cash_ledger,
        ds.bank_account_balances,
        ds.fx_rates,
        ds.rules,
    )

    rogue_rows = [r for r in results if r.bank_tx_id == "BNK-ROGUE-999"]
    assert len(rogue_rows) == 1
    assert rogue_rows[0].status == "UNIDENTIFIED_BANK_TX"

    idr_acct = next(a for a in poc.accounts if a.account_code == "101100-IDR")
    assert idr_acct.status == "BREAK"
    assert idr_acct.unexplained_difference_native == Decimal("45000000")
    assert idr_acct.unexplained_difference_idr == Decimal("45000000")
    assert poc.status == "BREAK"
    assert poc.unexplained_difference_idr == Decimal("45000000")

    unid_tickets = [e for e in exceptions if e.exception_type == "UNIDENTIFIED_BANK_TX"]
    break_tickets = [e for e in exceptions if e.exception_type == "PROOF_OF_CASH_BREAK"]
    assert len(unid_tickets) == 1 and unid_tickets[0].severity == "CRITICAL"
    assert len(break_tickets) == 1 and break_tickets[0].severity == "CRITICAL"


def test_negative_break_unmatched_gl_entry_excluded_and_triggers_critical_break() -> None:
    ds = validate_and_load_dataset(DATA_DIR)
    stale_gl_entry = GLCashLine(
        gl_id="GL-STALE-999",
        account_code="101200-USD",
        posting_date=date(2026, 11, 10),  # outside period-end cutoff window (Nov 26..30)
        reference="STALE-JE-999",
        counterparty="Manual Adjustment",
        doc_type="SA",
        currency="USD",
        amount=Decimal("-1000.00"),
    )

    results, poc, exceptions = reconcile_bank_to_gl(
        ds.bank_statements,
        [*ds.gl_cash_ledger, stale_gl_entry],
        ds.bank_account_balances,
        ds.fx_rates,
        ds.rules,
    )

    stale_rows = [r for r in results if r.gl_id == "GL-STALE-999"]
    assert len(stale_rows) == 1
    assert stale_rows[0].status == "UNMATCHED_GL_ENTRY"

    usd_acct = next(a for a in poc.accounts if a.account_code == "101200-USD")
    assert usd_acct.status == "BREAK"
    assert usd_acct.unexplained_difference_native == Decimal("1000.00")
    assert usd_acct.unexplained_difference_idr == Decimal("1000.00") * usd_acct.closing_fx_rate
    assert poc.status == "BREAK"
    assert poc.unexplained_difference_idr == usd_acct.unexplained_difference_idr

    gl_tickets = [e for e in exceptions if e.exception_type == "UNMATCHED_GL_ENTRY"]
    break_tickets = [e for e in exceptions if e.exception_type == "PROOF_OF_CASH_BREAK"]
    assert len(gl_tickets) == 1 and gl_tickets[0].severity == "CRITICAL"
    assert len(break_tickets) == 1 and break_tickets[0].severity == "CRITICAL"
