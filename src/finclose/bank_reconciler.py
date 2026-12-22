"""Bank-to-GL Multi-Pass Cash Reconciliation and Proof of Cash Engine."""

from __future__ import annotations

import calendar
import itertools
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from finclose.ap_reconciler import FxLookup
from finclose.models import (
    AccountProofOfCash,
    BankAccountBalance,
    BankGLReconResult,
    BankStatementLine,
    ConsolidatedProofOfCash,
    ExceptionTicket,
    FxRate,
    GLCashLine,
    RulesConfig,
    ZERO,
    fmt_idr,
    fmt_native,
    round_idr,
)


FEE_TX_TYPES = {"BANK_FEE", "FX_CHARGE", "SERVICE_CHARGE", "ADMIN_FEE"}
CREDIT_TX_TYPES = {"BANK_INTEREST", "DIRECT_CREDIT", "GIRO_INTEREST", "INTEREST_CREDIT"}


def _period_end_date(period: str) -> date:
    parts = period.split("-")
    year = int(parts[0])
    month = int(parts[1])
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, last_day)


def _norm_ref(ref: str) -> str:
    return ref.strip().upper()


def _to_minor_units(amount: Decimal, currency: str) -> int:
    scale = Decimal("1") if currency.upper() == "IDR" else Decimal("100")
    return int(round_idr(abs(amount) * scale))


def is_transposed_digits(amount_a: Decimal, amount_b: Decimal, currency: str) -> bool:
    """Detect digit transposition error where diff is divisible by 9 and digits are swapped."""
    a_minor = _to_minor_units(amount_a, currency)
    b_minor = _to_minor_units(amount_b, currency)
    if a_minor == b_minor:
        return False
    if abs(a_minor - b_minor) % 9 != 0:
        return False
    s1 = str(a_minor)
    s2 = str(b_minor)
    if len(s1) != len(s2):
        return False
    diffs = [i for i in range(len(s1)) if s1[i] != s2[i]]
    if len(diffs) != 2:
        return False
    i, j = diffs
    return s1[i] == s2[j] and s1[j] == s2[i]


def reconcile_bank_to_gl(
    bank_statements: list[BankStatementLine],
    gl_cash_ledger: list[GLCashLine],
    bank_account_balances: list[BankAccountBalance],
    fx_rates: list[FxRate],
    rules: RulesConfig,
) -> tuple[list[BankGLReconResult], ConsolidatedProofOfCash, list[ExceptionTicket]]:
    """Execute deterministic 4-pass Bank-to-GL cash clearing and PSAK 221 Proof of Cash."""
    fx = FxLookup(fx_rates)
    period_end = _period_end_date(rules.period)
    cutoff_start = period_end - timedelta(days=rules.cutoff_window_days)

    bank_by_acct: dict[str, list[BankStatementLine]] = defaultdict(list)
    gl_by_acct: dict[str, list[GLCashLine]] = defaultdict(list)

    for b in bank_statements:
        bank_by_acct[b.account_code].append(b)
    for g in gl_cash_ledger:
        gl_by_acct[g.account_code].append(g)

    all_results: list[BankGLReconResult] = []
    account_proofs: list[AccountProofOfCash] = []
    exceptions: list[ExceptionTicket] = []

    line_seq = 0
    group_seq = 0
    exc_seq = 0

    def next_line_id() -> str:
        nonlocal line_seq
        line_seq += 1
        return f"CASH-{rules.period}-{line_seq:04d}"

    def next_group_id(prefix: str) -> str:
        nonlocal group_seq
        group_seq += 1
        return f"{prefix}-{group_seq:03d}"

    def add_exception(
        exc_type: str,
        ref_id: str,
        acct_code: str,
        exposure_idr: Decimal,
        root_cause: str,
        override_action: str | None = None,
    ) -> None:
        nonlocal exc_seq
        exc_seq += 1
        rule = rules.rule_for(exc_type)
        exceptions.append(
            ExceptionTicket(
                ticket_id=f"EXC-{rules.period}-BK-{exc_seq:03d}",
                period=rules.period,
                source_module="BANK_GL",
                reference_id=ref_id,
                entity_id="ID01",
                vendor_or_account=acct_code,
                exception_type=exc_type,
                severity=rule.severity,
                owner=rule.owner,
                sla_days=rule.sla_days,
                exposure_idr=abs(round_idr(exposure_idr)),
                root_cause=root_cause,
                recommended_action=override_action or rule.recommended_action,
            )
        )

    for bal in sorted(bank_account_balances, key=lambda a: a.account_code):
        acct = bal.account_code
        cur = bal.currency.upper()
        close_fx = fx.closing_rate(cur)

        b_lines = sorted(bank_by_acct.get(acct, []), key=lambda x: (x.value_date, x.bank_tx_id))
        g_lines = sorted(gl_by_acct.get(acct, []), key=lambda x: (x.posting_date, x.gl_id))

        consumed_bank: set[str] = set()
        consumed_gl: set[str] = set()
        acct_results: list[BankGLReconResult] = []

        # Pass 1: Exact Reference + Signed Amount + Currency
        gl_by_exact_key: dict[tuple[str, Decimal, str], list[GLCashLine]] = defaultdict(list)
        for g in g_lines:
            gl_by_exact_key[(_norm_ref(g.reference), g.amount, g.currency.upper())].append(g)

        for b in b_lines:
            key = (_norm_ref(b.reference), b.amount, b.currency.upper())
            candidates = [g for g in gl_by_exact_key.get(key, []) if g.gl_id not in consumed_gl]
            if not candidates:
                continue
            g = candidates[0]
            consumed_bank.add(b.bank_tx_id)
            consumed_gl.add(g.gl_id)
            b_idr = round_idr(b.amount * close_fx)
            g_idr = round_idr(g.amount * close_fx)
            acct_results.append(
                BankGLReconResult(
                    recon_line_id=next_line_id(),
                    period=rules.period,
                    account_code=acct,
                    currency=cur,
                    match_group_id=next_group_id("EXACT"),
                    bank_tx_id=b.bank_tx_id,
                    gl_id=g.gl_id,
                    gl_line_count=1,
                    tx_date=b.value_date,
                    reference=b.reference,
                    counterparty=b.counterparty,
                    bank_amount_native=b.amount,
                    gl_amount_native=g.amount,
                    difference_native=ZERO,
                    gl_posting_correction_native=ZERO,
                    closing_fx_rate=close_fx,
                    bank_amount_idr=b_idr,
                    gl_amount_idr=g_idr,
                    gl_posting_correction_idr=ZERO,
                    status="CLEARED_EXACT",
                    notes="Exact 1-to-1 reference and signed amount match.",
                )
            )

        # Pass 2: Many-to-One Batch Clearing (1 bank wire clears 2..4 unconsumed GL lines within +/- window days)
        for b in b_lines:
            if b.bank_tx_id in consumed_bank:
                continue
            candidates = [
                g
                for g in g_lines
                if g.gl_id not in consumed_gl
                and g.currency.upper() == b.currency.upper()
                and (g.amount > ZERO) == (b.amount > ZERO)
                and abs(g.amount) < abs(b.amount)
                and abs((g.posting_date - b.value_date).days) <= rules.bank_batch_window_days
            ]
            if len(candidates) < rules.bank_batch_min_lines:
                continue

            matched_combo: tuple[GLCashLine, ...] | None = None
            max_k = min(rules.bank_batch_max_lines, len(candidates))
            for k in range(rules.bank_batch_min_lines, max_k + 1):
                for combo in itertools.combinations(candidates, k):
                    if sum((item.amount for item in combo), ZERO) == b.amount:
                        matched_combo = combo
                        break
                if matched_combo is not None:
                    break

            if matched_combo is not None:
                consumed_bank.add(b.bank_tx_id)
                for item in matched_combo:
                    consumed_gl.add(item.gl_id)
                gl_sum = sum((item.amount for item in matched_combo), ZERO)
                gl_ids_joined = ", ".join(item.gl_id for item in matched_combo)
                b_idr = round_idr(b.amount * close_fx)
                g_idr = round_idr(gl_sum * close_fx)
                acct_results.append(
                    BankGLReconResult(
                        recon_line_id=next_line_id(),
                        period=rules.period,
                        account_code=acct,
                        currency=cur,
                        match_group_id=next_group_id("BATCH"),
                        bank_tx_id=b.bank_tx_id,
                        gl_id=gl_ids_joined,
                        gl_line_count=len(matched_combo),
                        tx_date=b.value_date,
                        reference=b.reference,
                        counterparty=b.counterparty,
                        bank_amount_native=b.amount,
                        gl_amount_native=gl_sum,
                        difference_native=ZERO,
                        gl_posting_correction_native=ZERO,
                        closing_fx_rate=close_fx,
                        bank_amount_idr=b_idr,
                        gl_amount_idr=g_idr,
                        gl_posting_correction_idr=ZERO,
                        status="CLEARED_BATCH",
                        notes=f"Batch payment clearing: 1 bank wire matched {len(matched_combo)} GL entries ({gl_ids_joined}).",
                    )
                )

        # Pass 3: Transposed-Digit GL Posting Error Detection
        for b in b_lines:
            if b.bank_tx_id in consumed_bank:
                continue
            b_ref = _norm_ref(b.reference)
            candidates = [
                g
                for g in g_lines
                if g.gl_id not in consumed_gl
                and g.currency.upper() == b.currency.upper()
                and _norm_ref(g.reference) == b_ref
                and (g.amount > ZERO) == (b.amount > ZERO)
                and is_transposed_digits(b.amount, g.amount, cur)
            ]
            if not candidates:
                continue
            g = candidates[0]
            consumed_bank.add(b.bank_tx_id)
            consumed_gl.add(g.gl_id)

            correction_native = b.amount - g.amount
            b_idr = round_idr(b.amount * close_fx)
            g_idr = round_idr(g.amount * close_fx)
            corr_idr = b_idr - g_idr

            acct_results.append(
                BankGLReconResult(
                    recon_line_id=next_line_id(),
                    period=rules.period,
                    account_code=acct,
                    currency=cur,
                    match_group_id=next_group_id("ERR"),
                    bank_tx_id=b.bank_tx_id,
                    gl_id=g.gl_id,
                    gl_line_count=1,
                    tx_date=b.value_date,
                    reference=b.reference,
                    counterparty=b.counterparty,
                    bank_amount_native=b.amount,
                    gl_amount_native=g.amount,
                    difference_native=correction_native,
                    gl_posting_correction_native=correction_native,
                    closing_fx_rate=close_fx,
                    bank_amount_idr=b_idr,
                    gl_amount_idr=g_idr,
                    gl_posting_correction_idr=corr_idr,
                    status="GL_POSTING_ERROR",
                    notes=(
                        f"Transposed-digit GL posting error on ref '{b.reference}': bank {fmt_native(b.amount, cur)} "
                        f"vs GL {fmt_native(g.amount, cur)}; signed GL correction {fmt_native(correction_native, cur)}."
                    ),
                )
            )
            je_dir = "Dr Cash / Cr AP Clearing" if correction_native > ZERO else "Dr AP Clearing / Cr Cash"
            add_exception(
                exc_type="GL_POSTING_ERROR",
                ref_id=f"{b.bank_tx_id} / {g.gl_id}",
                acct_code=acct,
                exposure_idr=abs(corr_idr),
                root_cause=(
                    f"Transposed digits on {acct} ref '{b.reference}': Bank {fmt_native(b.amount, cur)} vs "
                    f"GL {fmt_native(g.amount, cur)} (diff {fmt_native(correction_native, cur)} / {fmt_idr(corr_idr)})."
                ),
                override_action=f"Post correcting journal entry ({je_dir}) for {fmt_native(abs(correction_native), cur)} on {acct}.",
            )

        # Pass 4a: Remaining Unmatched Bank Lines
        for b in b_lines:
            if b.bank_tx_id in consumed_bank:
                continue
            b_idr = round_idr(b.amount * close_fx)
            tx_type = b.tx_type.upper()

            if tx_type in FEE_TX_TYPES and b.amount < ZERO:
                status = "UNRECORDED_BANK_FEE"
                notes = f"Unrecorded bank fee/FX charge ({tx_type}) of {fmt_native(abs(b.amount), cur)}."
                add_exception(
                    exc_type="UNRECORDED_BANK_FEE",
                    ref_id=b.bank_tx_id,
                    acct_code=acct,
                    exposure_idr=abs(b_idr),
                    root_cause=f"Bank charge '{b.reference}' ({b.counterparty}) of {fmt_native(abs(b.amount), cur)} missing in GL.",
                    override_action=f"Post JE: Dr Bank Charges (641000) / Cr Cash ({acct}) for {fmt_native(abs(b.amount), cur)}.",
                )
            elif tx_type in CREDIT_TX_TYPES and b.amount > ZERO:
                status = "UNRECORDED_BANK_CREDIT"
                notes = f"Unrecorded bank credit ({tx_type}) of {fmt_native(b.amount, cur)}."
                add_exception(
                    exc_type="UNRECORDED_BANK_CREDIT",
                    ref_id=b.bank_tx_id,
                    acct_code=acct,
                    exposure_idr=abs(b_idr),
                    root_cause=f"Bank credit '{b.reference}' ({b.counterparty}) of {fmt_native(b.amount, cur)} missing in GL.",
                    override_action=f"Post JE: Dr Cash ({acct}) / Cr Interest Income or AR Clearing for {fmt_native(b.amount, cur)}.",
                )
            else:
                status = "UNIDENTIFIED_BANK_TX"
                notes = f"Unresolved bank transaction '{b.reference}' ({tx_type}); excluded from auto-adjustments."
                add_exception(
                    exc_type="UNIDENTIFIED_BANK_TX",
                    ref_id=b.bank_tx_id,
                    acct_code=acct,
                    exposure_idr=abs(b_idr),
                    root_cause=(
                        f"Unidentified bank movement on {acct} ({b.bank_tx_id}, ref '{b.reference}', "
                        f"{fmt_native(b.amount, cur)}) cannot be auto-reconciled."
                    ),
                )

            acct_results.append(
                BankGLReconResult(
                    recon_line_id=next_line_id(),
                    period=rules.period,
                    account_code=acct,
                    currency=cur,
                    match_group_id=next_group_id("BNK"),
                    bank_tx_id=b.bank_tx_id,
                    gl_id="",
                    gl_line_count=0,
                    tx_date=b.value_date,
                    reference=b.reference,
                    counterparty=b.counterparty,
                    bank_amount_native=b.amount,
                    gl_amount_native=ZERO,
                    difference_native=b.amount,
                    gl_posting_correction_native=ZERO,
                    closing_fx_rate=close_fx,
                    bank_amount_idr=b_idr,
                    gl_amount_idr=ZERO,
                    gl_posting_correction_idr=ZERO,
                    status=status,
                    notes=notes,
                )
            )

        # Pass 4b: Remaining Unmatched GL Lines
        for g in g_lines:
            if g.gl_id in consumed_gl:
                continue
            g_idr = round_idr(g.amount * close_fx)
            in_cutoff = cutoff_start <= g.posting_date <= period_end

            if in_cutoff and g.amount > ZERO:
                status = "DEPOSIT_IN_TRANSIT"
                notes = f"Period-end customer receipt posted {g.posting_date.isoformat()} in transit to bank."
            elif in_cutoff and g.amount < ZERO:
                status = "OUTSTANDING_CHECK"
                notes = f"Period-end AP payment posted {g.posting_date.isoformat()} pending bank debit."
            else:
                status = "UNMATCHED_GL_ENTRY"
                notes = (
                    f"Stale unmatched GL entry posted {g.posting_date.isoformat()} (outside cutoff >= "
                    f"{cutoff_start.isoformat()}); excluded from auto-adjustments."
                )
                add_exception(
                    exc_type="UNMATCHED_GL_ENTRY",
                    ref_id=g.gl_id,
                    acct_code=acct,
                    exposure_idr=abs(g_idr),
                    root_cause=(
                        f"Unmatched GL cash entry {g.gl_id} on {acct} posted {g.posting_date.isoformat()} "
                        f"({fmt_native(g.amount, cur)}) outside period cutoff window."
                    ),
                )

            acct_results.append(
                BankGLReconResult(
                    recon_line_id=next_line_id(),
                    period=rules.period,
                    account_code=acct,
                    currency=cur,
                    match_group_id=next_group_id("GL"),
                    bank_tx_id="",
                    gl_id=g.gl_id,
                    gl_line_count=1,
                    tx_date=g.posting_date,
                    reference=g.reference,
                    counterparty=g.counterparty,
                    bank_amount_native=ZERO,
                    gl_amount_native=g.amount,
                    difference_native=-g.amount,
                    gl_posting_correction_native=ZERO,
                    closing_fx_rate=close_fx,
                    bank_amount_idr=ZERO,
                    gl_amount_idr=g_idr,
                    gl_posting_correction_idr=ZERO,
                    status=status,
                    notes=notes,
                )
            )

        all_results.extend(acct_results)

        # Mathematical Proof of Cash (Native Currency First)
        bank_ending = bal.bank_opening_balance + sum((b.amount for b in b_lines), ZERO)
        gl_ending = bal.gl_opening_balance + sum((g.amount for g in g_lines), ZERO)

        deposits_in_transit = sum(
            (r.gl_amount_native for r in acct_results if r.status == "DEPOSIT_IN_TRANSIT"),
            ZERO,
        )
        outstanding_checks = sum(
            (abs(r.gl_amount_native) for r in acct_results if r.status == "OUTSTANDING_CHECK"),
            ZERO,
        )
        unrecorded_credits = sum(
            (r.bank_amount_native for r in acct_results if r.status == "UNRECORDED_BANK_CREDIT"),
            ZERO,
        )
        unrecorded_fees = sum(
            (abs(r.bank_amount_native) for r in acct_results if r.status == "UNRECORDED_BANK_FEE"),
            ZERO,
        )
        gl_posting_corrections = sum(
            (r.gl_posting_correction_native for r in acct_results if r.status == "GL_POSTING_ERROR"),
            ZERO,
        )

        adjusted_bank = bank_ending + deposits_in_transit - outstanding_checks
        adjusted_gl = gl_ending + unrecorded_credits - unrecorded_fees + gl_posting_corrections
        unexplained_diff = adjusted_bank - adjusted_gl
        acct_status = "TIED" if unexplained_diff == ZERO else "BREAK"

        # PSAK 221 / IAS 21 Closing FX Translation per Component (aligned 1:1 with Excel SUMIF/SUMIFS)
        bank_open_idr = round_idr(bal.bank_opening_balance * close_fx)
        bank_mov_idr = sum((r.bank_amount_idr for r in acct_results), ZERO)
        bank_end_idr = bank_open_idr + bank_mov_idr
        dit_idr = sum(
            (r.gl_amount_idr for r in acct_results if r.status == "DEPOSIT_IN_TRANSIT"),
            ZERO,
        )
        oc_idr = sum(
            (abs(r.gl_amount_idr) for r in acct_results if r.status == "OUTSTANDING_CHECK"),
            ZERO,
        )
        adj_bank_idr = bank_end_idr + dit_idr - oc_idr

        gl_open_idr = round_idr(bal.gl_opening_balance * close_fx)
        gl_mov_idr = sum((r.gl_amount_idr for r in acct_results), ZERO)
        gl_end_idr = gl_open_idr + gl_mov_idr
        credits_idr = sum(
            (r.bank_amount_idr for r in acct_results if r.status == "UNRECORDED_BANK_CREDIT"),
            ZERO,
        )
        fees_idr = sum(
            (abs(r.bank_amount_idr) for r in acct_results if r.status == "UNRECORDED_BANK_FEE"),
            ZERO,
        )
        corr_idr = sum(
            (r.gl_posting_correction_idr for r in acct_results if r.status == "GL_POSTING_ERROR"),
            ZERO,
        )
        adj_gl_idr = gl_end_idr + credits_idr - fees_idr + corr_idr

        unexplained_diff_idr = adj_bank_idr - adj_gl_idr
        if unexplained_diff_idr != ZERO:
            acct_status = "BREAK"

        if acct_status == "BREAK":
            add_exception(
                exc_type="PROOF_OF_CASH_BREAK",
                ref_id=acct,
                acct_code=acct,
                exposure_idr=abs(unexplained_diff_idr),
                root_cause=(
                    f"Proof of Cash BREAK on {acct}: Adjusted Bank {fmt_native(adjusted_bank, cur)} vs "
                    f"Adjusted GL {fmt_native(adjusted_gl, cur)} (Unexplained difference "
                    f"{fmt_native(unexplained_diff, cur)} / {fmt_idr(unexplained_diff_idr)})."
                ),
            )

        account_proofs.append(
            AccountProofOfCash(
                period=rules.period,
                account_code=acct,
                bank_name=bal.bank_name,
                currency=cur,
                closing_fx_rate=close_fx,
                bank_opening_native=bal.bank_opening_balance,
                bank_ending_native=bank_ending,
                deposits_in_transit_native=deposits_in_transit,
                outstanding_checks_native=outstanding_checks,
                adjusted_bank_native=adjusted_bank,
                gl_opening_native=bal.gl_opening_balance,
                gl_ending_native=gl_ending,
                unrecorded_credits_native=unrecorded_credits,
                unrecorded_fees_native=unrecorded_fees,
                gl_posting_corrections_native=gl_posting_corrections,
                adjusted_gl_native=adjusted_gl,
                unexplained_difference_native=unexplained_diff,
                bank_opening_idr=bank_open_idr,
                bank_ending_idr=bank_end_idr,
                deposits_in_transit_idr=dit_idr,
                outstanding_checks_idr=oc_idr,
                adjusted_bank_idr=adj_bank_idr,
                gl_opening_idr=gl_open_idr,
                gl_ending_idr=gl_end_idr,
                unrecorded_credits_idr=credits_idr,
                unrecorded_fees_idr=fees_idr,
                gl_posting_corrections_idr=corr_idr,
                adjusted_gl_idr=adj_gl_idr,
                unexplained_difference_idr=unexplained_diff_idr,
                status=acct_status,
            )
        )

    cons_bank_open = sum((a.bank_opening_idr for a in account_proofs), ZERO)
    cons_bank_end = sum((a.bank_ending_idr for a in account_proofs), ZERO)
    cons_dit = sum((a.deposits_in_transit_idr for a in account_proofs), ZERO)
    cons_oc = sum((a.outstanding_checks_idr for a in account_proofs), ZERO)
    cons_adj_bank = sum((a.adjusted_bank_idr for a in account_proofs), ZERO)
    cons_gl_open = sum((a.gl_opening_idr for a in account_proofs), ZERO)
    cons_gl_end = sum((a.gl_ending_idr for a in account_proofs), ZERO)
    cons_credits = sum((a.unrecorded_credits_idr for a in account_proofs), ZERO)
    cons_fees = sum((a.unrecorded_fees_idr for a in account_proofs), ZERO)
    cons_corr = sum((a.gl_posting_corrections_idr for a in account_proofs), ZERO)
    cons_adj_gl = sum((a.adjusted_gl_idr for a in account_proofs), ZERO)
    cons_diff = cons_adj_bank - cons_adj_gl
    cons_status = (
        "TIED"
        if cons_diff == ZERO and all(a.status == "TIED" for a in account_proofs)
        else "BREAK"
    )

    consolidated = ConsolidatedProofOfCash(
        period=rules.period,
        accounts=account_proofs,
        bank_opening_idr=cons_bank_open,
        bank_ending_idr=cons_bank_end,
        deposits_in_transit_idr=cons_dit,
        outstanding_checks_idr=cons_oc,
        adjusted_bank_idr=cons_adj_bank,
        gl_opening_idr=cons_gl_open,
        gl_ending_idr=cons_gl_end,
        unrecorded_credits_idr=cons_credits,
        unrecorded_fees_idr=cons_fees,
        gl_posting_corrections_idr=cons_corr,
        adjusted_gl_idr=cons_adj_gl,
        unexplained_difference_idr=cons_diff,
        status=cons_status,
    )

    return all_results, consolidated, exceptions
