"""Workflow exports: Power Automate webhook JSON/POST, KNIME handoffs, Markdown brief, HTML & SVG close reports."""

from __future__ import annotations

import csv
import html
import json
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from finclose.excel_builder import AP_STATUS_ORDER
from finclose.models import PipelineResult, ZERO, fmt_idr, fmt_native, round_idr


KNIME_CSV_HEADERS: tuple[str, ...] = (
    "period",
    "ticket_id",
    "source_module",
    "reference_id",
    "entity_id",
    "vendor_or_account",
    "exception_type",
    "severity",
    "owner",
    "sla_days",
    "exposure_idr",
    "root_cause",
    "recommended_action",
)

KNIME_SUMMARY_KEYS: tuple[str, ...] = (
    "schema_version",
    "period",
    "company",
    "run_id",
    "ap_summary",
    "bank_summary",
    "proof_of_cash",
    "data_quality",
    "exceptions_by_owner",
    "exceptions_by_severity",
)


def _fmt_short_idr(value: Decimal) -> str:
    abs_val = abs(value)
    sign = "-" if value < ZERO else ""
    if abs_val >= Decimal("1000000000"):
        return f"{sign}IDR {abs_val / Decimal('1000000000'):.2f}B"
    if abs_val >= Decimal("1000000"):
        return f"{sign}IDR {abs_val / Decimal('1000000'):.1f}M"
    return f"{sign}IDR {int(round_idr(abs_val)):,}"


def build_webhook_payload(result: PipelineResult) -> dict[str, object]:
    """Build Power Automate HTTP trigger JSON payload matching companion flow schema."""
    sev_counts = Counter(e.severity for e in result.exceptions)
    total_ap = len(result.ap_results)
    matched_ap = sum(
        1 for r in result.ap_results if r.status in ("MATCHED_EXACT", "MATCHED_WITHIN_TOLERANCE")
    )
    match_rate = round((matched_ap * 100.0 / total_ap), 2) if total_ap > 0 else 0.0
    total_exposure = int(round_idr(sum((e.exposure_idr for e in result.exceptions), ZERO)))

    sev_rank = {"CRITICAL": 1, "HIGH": 2, "MEDIUM": 3, "LOW": 4}
    ordered_excs = sorted(
        result.exceptions,
        key=lambda e: (sev_rank.get(e.severity, 9), -int(round_idr(e.exposure_idr)), e.ticket_id),
    )

    return {
        "schema_version": "1.0",
        "event_type": "finclose.month_end.exceptions_ready",
        "company": result.company_name,
        "period": result.period,
        "run_id": result.run_id,
        "generated_at": result.executed_at,
        "proof_of_cash_status": result.proof_of_cash.status,
        "summary": {
            "total_exceptions": len(ordered_excs),
            "critical_count": sev_counts.get("CRITICAL", 0),
            "high_count": sev_counts.get("HIGH", 0),
            "medium_count": sev_counts.get("MEDIUM", 0),
            "low_count": sev_counts.get("LOW", 0),
            "total_exposure_idr": total_exposure,
            "ap_auto_match_rate_pct": match_rate,
            "dq_pass_rate_pct": float(result.scorecard.pass_rate_pct),
        },
        "exceptions": [
            {
                "ticket_id": e.ticket_id,
                "source_module": e.source_module,
                "reference_id": e.reference_id,
                "entity_id": e.entity_id,
                "vendor_or_account": e.vendor_or_account,
                "exception_type": e.exception_type,
                "severity": e.severity,
                "owner": e.owner,
                "sla_days": e.sla_days,
                "exposure_idr": int(round_idr(e.exposure_idr)),
                "root_cause": e.root_cause,
                "recommended_action": e.recommended_action,
            }
            for e in ordered_excs
        ],
    }


def deliver_webhook(webhook_url: str, payload: dict[str, object], timeout_seconds: float = 5.0) -> dict[str, object]:
    """POST exception_webhooks JSON payload to an HTTP endpoint with structured status."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "finclose-recon-engine/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            status_code = int(getattr(resp, "status", resp.getcode()))
            resp_body = resp.read(512).decode("utf-8", errors="replace")
            return {
                "delivered": 200 <= status_code < 300,
                "status_code": status_code,
                "url": webhook_url,
                "response_preview": resp_body,
                "error": None,
            }
    except urllib.error.HTTPError as exc:
        return {
            "delivered": False,
            "status_code": exc.code,
            "url": webhook_url,
            "response_preview": "",
            "error": f"HTTP {exc.code}: {exc.reason}",
        }
    except Exception as exc:  # pragma: no cover - network error fallback
        return {
            "delivered": False,
            "status_code": None,
            "url": webhook_url,
            "response_preview": "",
            "error": str(exc),
        }


def write_knime_handoffs(result: PipelineResult, output_dir: Path) -> tuple[Path, Path]:
    """Write KNIME handoff CSV and structured JSON summary."""
    csv_path = output_dir / "knime_handoff_exceptions.csv"
    json_path = output_dir / "knime_handoff_summary.json"

    sev_rank = {"CRITICAL": 1, "HIGH": 2, "MEDIUM": 3, "LOW": 4}
    ordered_excs = sorted(
        result.exceptions,
        key=lambda e: (sev_rank.get(e.severity, 9), -int(round_idr(e.exposure_idr)), e.ticket_id),
    )

    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(KNIME_CSV_HEADERS)
        for e in ordered_excs:
            writer.writerow(
                [
                    e.period,
                    e.ticket_id,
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
                ]
            )

    ap_counts = Counter(r.status for r in result.ap_results)
    bank_counts = Counter(r.status for r in result.bank_gl_results)
    matched_ap = ap_counts.get("MATCHED_EXACT", 0) + ap_counts.get("MATCHED_WITHIN_TOLERANCE", 0)
    total_ap = len(result.ap_results)

    by_owner: dict[str, dict[str, int]] = defaultdict(lambda: {"ticket_count": 0, "exposure_idr": 0})
    by_sev: dict[str, dict[str, int]] = defaultdict(lambda: {"ticket_count": 0, "exposure_idr": 0})
    for e in ordered_excs:
        exp = int(round_idr(e.exposure_idr))
        by_owner[e.owner]["ticket_count"] += 1
        by_owner[e.owner]["exposure_idr"] += exp
        by_sev[e.severity]["ticket_count"] += 1
        by_sev[e.severity]["exposure_idr"] += exp

    summary_payload = {
        "schema_version": "1.0",
        "period": result.period,
        "company": result.company_name,
        "run_id": result.run_id,
        "ap_summary": {
            "total_invoices": total_ap,
            "matched_invoices": matched_ap,
            "exception_invoices": total_ap - matched_ap,
            "auto_match_rate_pct": round((matched_ap * 100.0 / total_ap), 2) if total_ap else 0.0,
            "total_invoiced_net_idr": int(round_idr(sum((r.invoice_net_idr for r in result.ap_results), ZERO))),
            "total_abs_price_variance_idr": int(round_idr(sum((abs(r.price_variance_idr) for r in result.ap_results), ZERO))),
            "partial_deliveries_matched": sum(1 for r in result.ap_results if r.is_partial_delivery),
            "status_counts": {st: ap_counts.get(st, 0) for st in AP_STATUS_ORDER},
        },
        "bank_summary": {
            "total_recon_rows": len(result.bank_gl_results),
            "total_gl_lines_accounted": sum(r.gl_line_count for r in result.bank_gl_results),
            "status_counts": dict(sorted(bank_counts.items())),
        },
        "proof_of_cash": {
            "status": result.proof_of_cash.status,
            "consolidated_adjusted_bank_idr": int(round_idr(result.proof_of_cash.adjusted_bank_idr)),
            "consolidated_adjusted_gl_idr": int(round_idr(result.proof_of_cash.adjusted_gl_idr)),
            "consolidated_unexplained_difference_idr": int(round_idr(result.proof_of_cash.unexplained_difference_idr)),
            "accounts": [
                {
                    "account_code": a.account_code,
                    "currency": a.currency,
                    "closing_fx_rate": str(a.closing_fx_rate),
                    "adjusted_bank_native": str(a.adjusted_bank_native),
                    "adjusted_gl_native": str(a.adjusted_gl_native),
                    "unexplained_difference_native": str(a.unexplained_difference_native),
                    "adjusted_bank_idr": int(round_idr(a.adjusted_bank_idr)),
                    "adjusted_gl_idr": int(round_idr(a.adjusted_gl_idr)),
                    "unexplained_difference_idr": int(round_idr(a.unexplained_difference_idr)),
                    "status": a.status,
                }
                for a in result.proof_of_cash.accounts
            ],
        },
        "data_quality": {
            "total_rows_checked": result.scorecard.total_rows_checked,
            "passed_rows": result.scorecard.passed_rows,
            "quarantined_rows": result.scorecard.quarantined_rows,
            "error_count": result.scorecard.error_count,
            "warning_count": result.scorecard.warning_count,
            "pass_rate_pct": float(result.scorecard.pass_rate_pct),
        },
        "exceptions_by_owner": dict(sorted(by_owner.items())),
        "exceptions_by_severity": dict(sorted(by_sev.items())),
    }

    json_path.write_text(json.dumps(summary_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return csv_path, json_path


def build_summary_svg(result: PipelineResult) -> str:
    """Render deterministic 1200x640 corporate executive SVG dashboard preview."""
    ap_counts = Counter(r.status for r in result.ap_results)
    total_ap = len(result.ap_results)
    matched_ap = ap_counts.get("MATCHED_EXACT", 0) + ap_counts.get("MATCHED_WITHIN_TOLERANCE", 0)
    match_rate = (matched_ap * 100.0 / total_ap) if total_ap else 0.0
    total_invoiced = sum((r.invoice_net_idr for r in result.ap_results), ZERO)
    total_exc_exp = sum((e.exposure_idr for e in result.exceptions), ZERO)

    poc = result.proof_of_cash
    poc_badge_bg = "#059669" if poc.status == "TIED" else "#DC2626"
    poc_badge_txt = f"PROOF OF CASH: {poc.status} (DIFF {fmt_idr(poc.unexplained_difference_idr)})"

    # Left panel: AP status bar data
    status_colors = {
        "MATCHED_EXACT": "#059669",
        "MATCHED_WITHIN_TOLERANCE": "#0D9488",
        "DUPLICATE_INVOICE": "#DC2626",
        "MISSING_PO": "#B91C1C",
        "MISSING_GR": "#D97706",
        "QTY_VARIANCE": "#EA580C",
        "PRICE_VARIANCE": "#F59E0B",
        "TAX_DISCREPANCY": "#7C3AED",
    }
    max_ap_count = max((ap_counts.get(s, 0) for s in AP_STATUS_ORDER), default=1) or 1

    # Right panel: Exception exposure by category (top 8 by IDR exposure)
    exp_by_type: dict[str, Decimal] = defaultdict(lambda: ZERO)
    cnt_by_type: Counter[str] = Counter()
    for e in result.exceptions:
        exp_by_type[e.exception_type] += e.exposure_idr
        cnt_by_type[e.exception_type] += 1
    top_exp = sorted(exp_by_type.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
    max_exp_val = max((v for _, v in top_exp), default=Decimal("1"))
    if max_exp_val <= ZERO:
        max_exp_val = Decimal("1")

    font = "Segoe UI, -apple-system, BlinkMacSystemFont, Roboto, Helvetica, Arial, sans-serif"
    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 640" width="1200" height="640" role="img" aria-label="Month-End Financial Close Reconciliation Summary">',
        f'  <rect x="0" y="0" width="1200" height="640" fill="#F8FAFC"/>',
        '  <rect x="0" y="0" width="1200" height="66" fill="#0F2744"/>',
        f'  <text x="28" y="30" font-family="{font}" font-size="19" font-weight="700" fill="#FFFFFF">{html.escape(result.company_name)} — Month-End Close Reconciliation</text>',
        f'  <text x="28" y="51" font-family="{font}" font-size="12" fill="#CBD5E1">Period {html.escape(result.period)} | 3-Way AP Matching + Multi-Currency Bank-to-GL Proof of Cash (PSAK 221 Closing FX)</text>',
        f'  <rect x="858" y="17" width="314" height="32" rx="6" fill="{poc_badge_bg}"/>',
        f'  <text x="1015" y="38" text-anchor="middle" font-family="{font}" font-size="12" font-weight="700" fill="#FFFFFF">{html.escape(poc_badge_txt)}</text>',
    ]

    # 5 KPI Cards
    kpi_cards = [
        ("AP AUTO-MATCH RATE", f"{match_rate:.1f}%", f"{matched_ap} of {total_ap} invoices matched", "#0F766E"),
        ("TOTAL INVOICED NET", _fmt_short_idr(total_invoiced), f"{total_ap} validated AP invoices", "#0F2744"),
        ("EXCEPTION EXPOSURE", _fmt_short_idr(total_exc_exp), f"{len(result.exceptions)} routed tickets", "#B91C1C"),
        ("CONSOLIDATED ADJ. CASH", _fmt_short_idr(poc.adjusted_bank_idr), f"{len(poc.accounts)} accounts (IDR/USD/EUR)", "#1D4ED8"),
        ("DATA QUALITY PASS", f"{result.scorecard.pass_rate_pct:.2f}%", f"{result.scorecard.quarantined_rows} quarantined | {result.scorecard.warning_count} warnings", "#4338CA"),
    ]
    card_w = 218
    gap = 15
    start_x = 24
    for idx, (lbl, big, sub, accent) in enumerate(kpi_cards):
        cx = start_x + idx * (card_w + gap)
        parts.extend(
            [
                f'  <rect x="{cx}" y="82" width="{card_w}" height="82" rx="8" fill="#FFFFFF" stroke="#E2E8F0" stroke-width="1"/>',
                f'  <rect x="{cx}" y="82" width="{card_w}" height="4" rx="2" fill="{accent}"/>',
                f'  <text x="{cx + 14}" y="106" font-family="{font}" font-size="10.5" font-weight="700" fill="#64748B">{html.escape(lbl)}</text>',
                f'  <text x="{cx + 14}" y="135" font-family="{font}" font-size="22" font-weight="700" fill="#0F172A">{html.escape(big)}</text>',
                f'  <text x="{cx + 14}" y="154" font-family="{font}" font-size="11" fill="#475569">{html.escape(sub)}</text>',
            ]
        )

    # Left Card: AP Match Status Breakdown
    parts.extend(
        [
            '  <rect x="24" y="180" width="566" height="260" rx="8" fill="#FFFFFF" stroke="#E2E8F0" stroke-width="1"/>',
            f'  <text x="42" y="206" font-family="{font}" font-size="14" font-weight="700" fill="#0F172A">AP 3-Way Match Status Breakdown</text>',
            f'  <text x="42" y="222" font-family="{font}" font-size="11" fill="#64748B">Deterministic primary-status classification across {total_ap} validated vendor invoices</text>',
        ]
    )
    bar_x = 224
    bar_max_w = 270
    for idx, st in enumerate(AP_STATUS_ORDER):
        y = 240 + idx * 24
        cnt = ap_counts.get(st, 0)
        w = max(3, int(round(bar_max_w * (cnt / max_ap_count)))) if cnt > 0 else 0
        pct = (cnt * 100.0 / total_ap) if total_ap else 0.0
        color = status_colors.get(st, "#334155")
        parts.extend(
            [
                f'  <text x="42" y="{y + 12}" font-family="{font}" font-size="11" font-weight="600" fill="#334155">{html.escape(st)}</text>',
                f'  <rect x="{bar_x}" y="{y}" width="{bar_max_w}" height="15" rx="3" fill="#F1F5F9"/>',
                f'  <rect x="{bar_x}" y="{y}" width="{w}" height="15" rx="3" fill="{color}"/>',
                f'  <text x="{bar_x + bar_max_w + 10}" y="{y + 12}" font-family="{font}" font-size="11" font-weight="600" fill="#0F172A">{cnt} ({pct:.1f}%)</text>',
            ]
        )

    # Right Card: Exception Value by Category
    parts.extend(
        [
            '  <rect x="610" y="180" width="566" height="260" rx="8" fill="#FFFFFF" stroke="#E2E8F0" stroke-width="1"/>',
            f'  <text x="628" y="206" font-family="{font}" font-size="14" font-weight="700" fill="#0F172A">Exception Exposure by Category (IDR)</text>',
            f'  <text x="628" y="222" font-family="{font}" font-size="11" fill="#64748B">Top routed close exceptions ranked by monetary risk exposure</text>',
        ]
    )
    r_bar_x = 820
    r_bar_max_w = 232
    for idx, (etype, exp_val) in enumerate(top_exp):
        y = 240 + idx * 24
        ratio = float(exp_val / max_exp_val)
        w = max(3, int(round(r_bar_max_w * ratio))) if exp_val > ZERO else 0
        bar_color = "#DC2626" if etype in ("DUPLICATE_INVOICE", "MISSING_PO", "SPLIT_PO_ALERT", "PROOF_OF_CASH_BREAK") else "#D97706"
        parts.extend(
            [
                f'  <text x="628" y="{y + 12}" font-family="{font}" font-size="11" font-weight="600" fill="#334155">{html.escape(etype)}</text>',
                f'  <rect x="{r_bar_x}" y="{y}" width="{r_bar_max_w}" height="15" rx="3" fill="#F1F5F9"/>',
                f'  <rect x="{r_bar_x}" y="{y}" width="{w}" height="15" rx="3" fill="{bar_color}"/>',
                f'  <text x="{r_bar_x + r_bar_max_w + 10}" y="{y + 12}" font-family="{font}" font-size="10.5" font-weight="600" fill="#0F172A">{html.escape(_fmt_short_idr(exp_val))} ({cnt_by_type[etype]})</text>',
            ]
        )

    # Bottom Card: Proof of Cash Tie-Out Table
    parts.extend(
        [
            '  <rect x="24" y="456" width="1152" height="164" rx="8" fill="#FFFFFF" stroke="#E2E8F0" stroke-width="1"/>',
            f'  <text x="42" y="481" font-family="{font}" font-size="14" font-weight="700" fill="#0F172A">Bank-to-GL Proof of Cash Tie-Out (Per Account &amp; Consolidated IDR)</text>',
            '  <rect x="42" y="492" width="1116" height="24" rx="4" fill="#1E3A5F"/>',
            f'  <text x="54" y="508" font-family="{font}" font-size="11" font-weight="700" fill="#FFFFFF">Account Code</text>',
            f'  <text x="200" y="508" font-family="{font}" font-size="11" font-weight="700" fill="#FFFFFF">Bank / Description</text>',
            f'  <text x="465" y="508" text-anchor="end" font-family="{font}" font-size="11" font-weight="700" fill="#FFFFFF">Close FX</text>',
            f'  <text x="660" y="508" text-anchor="end" font-family="{font}" font-size="11" font-weight="700" fill="#FFFFFF">Adjusted Bank (IDR)</text>',
            f'  <text x="855" y="508" text-anchor="end" font-family="{font}" font-size="11" font-weight="700" fill="#FFFFFF">Adjusted GL (IDR)</text>',
            f'  <text x="1025" y="508" text-anchor="end" font-family="{font}" font-size="11" font-weight="700" fill="#FFFFFF">Unexplained Diff</text>',
            f'  <text x="1105" y="508" text-anchor="middle" font-family="{font}" font-size="11" font-weight="700" fill="#FFFFFF">Status</text>',
        ]
    )

    table_rows = [
        (
            a.account_code,
            a.bank_name,
            f"{a.closing_fx_rate:,.0f}",
            fmt_idr(a.adjusted_bank_idr),
            fmt_idr(a.adjusted_gl_idr),
            fmt_idr(a.unexplained_difference_idr),
            a.status,
            False,
        )
        for a in poc.accounts
    ]
    table_rows.append(
        (
            "CONSOLIDATED",
            "All Treasury & Operating Cash Accounts (PSAK 221)",
            "—",
            fmt_idr(poc.adjusted_bank_idr),
            fmt_idr(poc.adjusted_gl_idr),
            fmt_idr(poc.unexplained_difference_idr),
            poc.status,
            True,
        )
    )

    for idx, (code, desc, fx_str, adj_b, adj_g, diff_s, st, is_tot) in enumerate(table_rows):
        ry = 516 + idx * 24
        bg = "#EDF2F7" if is_tot else ("#F8FAFC" if idx % 2 == 1 else "#FFFFFF")
        fw = "700" if is_tot else "500"
        pill_bg = "#DCFCE7" if st == "TIED" else "#FEE2E2"
        pill_fg = "#166534" if st == "TIED" else "#991B1B"
        parts.extend(
            [
                f'  <rect x="42" y="{ry}" width="1116" height="24" fill="{bg}"/>',
                f'  <text x="54" y="{ry + 16}" font-family="{font}" font-size="11" font-weight="700" fill="#0F172A">{html.escape(code)}</text>',
                f'  <text x="200" y="{ry + 16}" font-family="{font}" font-size="11" font-weight="{fw}" fill="#334155">{html.escape(desc)}</text>',
                f'  <text x="465" y="{ry + 16}" text-anchor="end" font-family="{font}" font-size="11" font-weight="{fw}" fill="#334155">{html.escape(fx_str)}</text>',
                f'  <text x="660" y="{ry + 16}" text-anchor="end" font-family="{font}" font-size="11" font-weight="{fw}" fill="#0F172A">{html.escape(adj_b)}</text>',
                f'  <text x="855" y="{ry + 16}" text-anchor="end" font-family="{font}" font-size="11" font-weight="{fw}" fill="#0F172A">{html.escape(adj_g)}</text>',
                f'  <text x="1025" y="{ry + 16}" text-anchor="end" font-family="{font}" font-size="11" font-weight="700" fill="{pill_fg}">{html.escape(diff_s)}</text>',
                f'  <rect x="1075" y="{ry + 4}" width="60" height="16" rx="4" fill="{pill_bg}"/>',
                f'  <text x="1105" y="{ry + 15.5}" text-anchor="middle" font-family="{font}" font-size="10" font-weight="700" fill="{pill_fg}">{html.escape(st)}</text>',
            ]
        )

    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def build_close_brief_markdown(result: PipelineResult) -> str:
    """Render deterministic executive Markdown month-end close brief."""
    ap_counts = Counter(r.status for r in result.ap_results)
    total_ap = len(result.ap_results)
    matched_ap = ap_counts.get("MATCHED_EXACT", 0) + ap_counts.get("MATCHED_WITHIN_TOLERANCE", 0)
    match_rate = (matched_ap * 100.0 / total_ap) if total_ap else 0.0
    partial_ok = sum(1 for r in result.ap_results if r.is_partial_delivery)
    total_invoiced = sum((r.invoice_net_idr for r in result.ap_results), ZERO)
    total_expected = sum((r.expected_net_idr for r in result.ap_results), ZERO)
    total_abs_var = sum((abs(r.price_variance_idr) for r in result.ap_results), ZERO)

    bank_counts = Counter(r.status for r in result.bank_gl_results)
    poc = result.proof_of_cash
    sev_counts = Counter(e.severity for e in result.exceptions)
    total_exc_exp = sum((e.exposure_idr for e in result.exceptions), ZERO)

    lines = [
        f"# Month-End Financial Close Executive Brief — Period {result.period}",
        "",
        f"**Company:** {result.company_name}  ",
        f"**Accounting Period:** `{result.period}`  ",
        f"**Proof-of-Cash Status:** `{poc.status}` (Consolidated Unexplained Difference: `{fmt_idr(poc.unexplained_difference_idr)}`)",
        "",
        "## 1. Executive KPI Scorecard",
        "",
        "| Control Domain | Metric | Verified Output |",
        "|---|---|---|",
        f"| Data Quality Gate | Source Rows Checked / Passed / Quarantined | {result.scorecard.total_rows_checked} / {result.scorecard.passed_rows} / {result.scorecard.quarantined_rows} ({result.scorecard.pass_rate_pct:.2f}%) |",
        f"| AP 3-Way Matching | Validated Vendor Invoices Processed | {total_ap} ({partial_ok} valid partial deliveries matched) |",
        f"| AP 3-Way Matching | Auto-Match Rate (Exact + Tolerance) | {match_rate:.1f}% ({matched_ap} / {total_ap}) |",
        f"| AP 3-Way Matching | Total Invoiced Net (IDR) | {fmt_idr(total_invoiced)} |",
        f"| AP 3-Way Matching | Total Expected Prorated Net (IDR) | {fmt_idr(total_expected)} |",
        f"| AP 3-Way Matching | Total Absolute Price Variance (IDR) | {fmt_idr(total_abs_var)} |",
        f"| Bank-to-GL Clearing | Reconciled Cash Lines (Exact / Batch / Posting Error) | {bank_counts.get('CLEARED_EXACT', 0)} / {bank_counts.get('CLEARED_BATCH', 0)} / {bank_counts.get('GL_POSTING_ERROR', 0)} |",
        f"| Proof of Cash | Consolidated Adjusted Bank vs Adjusted GL (PSAK 221) | {fmt_idr(poc.adjusted_bank_idr)} vs {fmt_idr(poc.adjusted_gl_idr)} (Diff: {fmt_idr(poc.unexplained_difference_idr)}) |",
        f"| Exception Queue | Open Routed Tickets (Critical / High / Medium / Low) | {len(result.exceptions)} ({sev_counts.get('CRITICAL', 0)} / {sev_counts.get('HIGH', 0)} / {sev_counts.get('MEDIUM', 0)} / {sev_counts.get('LOW', 0)}) |",
        f"| Exception Queue | Total Monetary Exposure Routed | {fmt_idr(total_exc_exp)} |",
        "",
        "## 2. AP 3-Way Match Status Breakdown",
        "",
        "| Primary Match Status | Invoice Count | Invoiced Net (IDR) | Share |",
        "|---|---:|---:|---:|",
    ]
    for st in AP_STATUS_ORDER:
        cnt = ap_counts.get(st, 0)
        val = sum((r.invoice_net_idr for r in result.ap_results if r.status == st), ZERO)
        share = (cnt * 100.0 / total_ap) if total_ap else 0.0
        lines.append(f"| `{st}` | {cnt} | {fmt_idr(val)} | {share:.1f}% |")

    lines.extend(
        [
            "",
            "## 3. Bank-to-GL Proof of Cash Tie-Out (Native & PSAK 221 Closing FX IDR)",
            "",
            "| Account | Currency | Close FX | Adjusted Bank (Native) | Adjusted GL (Native) | Adjusted Bank (IDR) | Unexplained Diff (IDR) | Status |",
            "|---|---|---:|---:|---:|---:|---:|---|",
        ]
    )
    for a in poc.accounts:
        lines.append(
            f"| `{a.account_code}` | {a.currency} | {a.closing_fx_rate:,.0f} | "
            f"{fmt_native(a.adjusted_bank_native, a.currency)} | {fmt_native(a.adjusted_gl_native, a.currency)} | "
            f"{fmt_idr(a.adjusted_bank_idr)} | {fmt_idr(a.unexplained_difference_idr)} | `{a.status}` |"
        )
    lines.append(
        f"| **CONSOLIDATED** | **IDR** | — | — | — | **{fmt_idr(poc.adjusted_bank_idr)}** | "
        f"**{fmt_idr(poc.unexplained_difference_idr)}** | **`{poc.status}`** |"
    )

    lines.extend(
        [
            "",
            "## 4. Top Priority Close Exceptions Requiring Action",
            "",
            "| Ticket ID | Severity | Exception Type | Owner | SLA (Days) | Exposure (IDR) | Reference |",
            "|---|---|---|---|---:|---:|---|",
        ]
    )
    sev_rank = {"CRITICAL": 1, "HIGH": 2, "MEDIUM": 3, "LOW": 4}
    top_excs = sorted(
        result.exceptions,
        key=lambda e: (sev_rank.get(e.severity, 9), -int(round_idr(e.exposure_idr)), e.ticket_id),
    )[:12]
    for e in top_excs:
        lines.append(
            f"| `{e.ticket_id}` | `{e.severity}` | `{e.exception_type}` | {e.owner} | {e.sla_days} | {fmt_idr(e.exposure_idr)} | `{e.reference_id}` |"
        )

    lines.extend(
        [
            "",
            "---",
            "*Generated deterministically by `finclose-recon-engine` using simulated industrial ERP data for PT Nusantara Grid Solutions.*",
            "",
        ]
    )
    return "\n".join(lines)


def build_close_report_html(result: PipelineResult, svg_markup: str) -> str:
    """Build self-contained HTML5 month-end close report with zero external CDN dependencies."""
    sev_rank = {"CRITICAL": 1, "HIGH": 2, "MEDIUM": 3, "LOW": 4}
    ordered_excs = sorted(
        result.exceptions,
        key=lambda e: (sev_rank.get(e.severity, 9), -int(round_idr(e.exposure_idr)), e.ticket_id),
    )

    exc_rows_html = []
    for e in ordered_excs:
        badge_cls = f"sev-{e.severity.lower()}"
        exc_rows_html.append(
            "<tr>"
            f"<td><code>{html.escape(e.ticket_id)}</code></td>"
            f"<td><span class='badge {badge_cls}'>{html.escape(e.severity)}</span></td>"
            f"<td><code>{html.escape(e.exception_type)}</code></td>"
            f"<td>{html.escape(e.vendor_or_account)}</td>"
            f"<td>{html.escape(e.owner)}</td>"
            f"<td class='num'>{e.sla_days}d</td>"
            f"<td class='num'>{html.escape(fmt_idr(e.exposure_idr))}</td>"
            f"<td>{html.escape(e.root_cause)}</td>"
            "</tr>"
        )

    dq_rows_html = []
    for issue in result.scorecard.issues:
        badge_cls = "sev-critical" if issue.severity == "ERROR" else "sev-high"
        dq_rows_html.append(
            "<tr>"
            f"<td><code>{html.escape(issue.table_name)}</code></td>"
            f"<td class='num'>{issue.row_number}</td>"
            f"<td><code>{html.escape(issue.record_id)}</code></td>"
            f"<td><span class='badge {badge_cls}'>{html.escape(issue.severity)}</span></td>"
            f"<td><code>{html.escape(issue.rule_code)}</code></td>"
            f"<td>{'YES' if issue.quarantined else 'NO'}</td>"
            f"<td>{html.escape(issue.message)}</td>"
            "</tr>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(result.company_name)} — Month-End Close Report ({html.escape(result.period)})</title>
  <style>
    :root {{
      --navy: #0f2744;
      --slate: #1e3a5f;
      --bg: #f8fafc;
      --card: #ffffff;
      --border: #e2e8f0;
      --text: #0f172a;
      --muted: #475569;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 24px;
      background: var(--bg);
      color: var(--text);
      font-family: "Segoe UI", -apple-system, BlinkMacSystemFont, Roboto, Helvetica, Arial, sans-serif;
      line-height: 1.5;
    }}
    .container {{ max-width: 1240px; margin: 0 auto; }}
    .card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 20px;
      margin-bottom: 20px;
      box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
    }}
    .svg-wrap {{ overflow-x: auto; }}
    .svg-wrap svg {{ width: 100%; height: auto; display: block; }}
    h2 {{
      margin: 0 0 12px 0;
      font-size: 1.1rem;
      color: var(--navy);
      border-bottom: 2px solid var(--border);
      padding-bottom: 6px;
    }}
    table {{ width: 100%; border-collapse: collapse; font-size: 0.86rem; }}
    th, td {{ padding: 8px 10px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }}
    th {{ background: var(--slate); color: #ffffff; font-weight: 600; }}
    tr:nth-child(even) {{ background: #f8fafc; }}
    .num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
    code {{ background: #f1f5f9; padding: 1px 5px; border-radius: 4px; font-size: 0.82rem; }}
    .badge {{
      display: inline-block;
      padding: 2px 7px;
      border-radius: 4px;
      font-weight: 700;
      font-size: 0.74rem;
    }}
    .sev-critical {{ background: #fee2e2; color: #991b1b; }}
    .sev-high {{ background: #fef3c7; color: #92400e; }}
    .sev-medium {{ background: #dbeafe; color: #1e40af; }}
    .sev-low {{ background: #dcfce7; color: #166534; }}
    footer {{ color: var(--muted); font-size: 0.8rem; text-align: center; margin-top: 24px; }}
  </style>
</head>
<body>
  <div class="container">
    <div class="card svg-wrap">
      {svg_markup}
    </div>
    <div class="card">
      <h2>Owner-Routed Exception Action Log ({len(ordered_excs)} Open Tickets)</h2>
      <table>
        <thead>
          <tr>
            <th>Ticket ID</th>
            <th>Severity</th>
            <th>Exception Type</th>
            <th>Vendor / Account</th>
            <th>Owner</th>
            <th class="num">SLA</th>
            <th class="num">Exposure (IDR)</th>
            <th>Root Cause</th>
          </tr>
        </thead>
        <tbody>
          {"".join(exc_rows_html)}
        </tbody>
      </table>
    </div>
    <div class="card">
      <h2>Data Quality Gate Findings ({len(result.scorecard.issues)} Issues | Pass Rate {result.scorecard.pass_rate_pct:.2f}%)</h2>
      <table>
        <thead>
          <tr>
            <th>Table</th>
            <th class="num">Row</th>
            <th>Record ID</th>
            <th>Severity</th>
            <th>Rule Code</th>
            <th>Quarantined</th>
            <th>Message</th>
          </tr>
        </thead>
        <tbody>
          {"".join(dq_rows_html) if dq_rows_html else "<tr><td colspan='7'>No data quality issues detected.</td></tr>"}
        </tbody>
      </table>
    </div>
    <footer>
      {html.escape(result.company_name)} — Period {html.escape(result.period)} | Run {html.escape(result.run_id)} | Zero-CDN Self-Contained Close Report
    </footer>
  </div>
</body>
</html>
"""


def export_workflow_artifacts(
    result: PipelineResult,
    output_dir: Path,
    webhook_url: str | None = None,
) -> None:
    """Write Power Automate webhook JSON, KNIME handoffs, Markdown brief, SVG chart, and HTML report."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Power Automate webhook payload
    webhook_payload = build_webhook_payload(result)
    webhook_path = output_dir / "exception_webhooks.json"
    webhook_path.write_text(json.dumps(webhook_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    result.webhook_path = str(webhook_path)

    if webhook_url:
        delivery = deliver_webhook(webhook_url, webhook_payload)
        result.webhook_delivery = delivery
        delivery_log = output_dir / "webhook_delivery_log.json"
        delivery_log.write_text(json.dumps(delivery, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # 2. KNIME handoffs
    knime_csv, knime_json = write_knime_handoffs(result, output_dir)
    result.knime_csv_path = str(knime_csv)
    result.knime_json_path = str(knime_json)

    # 3. Deterministic SVG summary chart
    svg_markup = build_summary_svg(result)
    svg_path = output_dir / "recon_summary_chart.svg"
    svg_path.write_text(svg_markup, encoding="utf-8")
    result.svg_path = str(svg_path)

    # 4. Self-contained HTML5 report
    html_markup = build_close_report_html(result, svg_markup)
    html_path = output_dir / "close_report.html"
    html_path.write_text(html_markup, encoding="utf-8")
    result.html_path = str(html_path)

    # 5. Executive Markdown brief
    brief_md = build_close_brief_markdown(result)
    brief_path = output_dir / "close_brief.md"
    brief_path.write_text(brief_md, encoding="utf-8")
    result.brief_path = str(brief_path)
