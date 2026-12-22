"""Command-line interface for FinClose Reconciliation Engine."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

from finclose.ap_reconciler import reconcile_ap_three_way
from finclose.bank_reconciler import reconcile_bank_to_gl
from finclose.data_quality import validate_and_load_dataset
from finclose.excel_builder import build_excel_pack, verify_excel_pack
from finclose.ledger_db import ALLOWED_VIEWS, persist_pipeline_result, query_view
from finclose.models import PipelineResult, ZERO, fmt_idr
from finclose.workflow_exports import export_workflow_artifacts


def _configure_utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def run_reconciliation_pipeline(
    data_dir: Path,
    output_dir: Path,
    period: str | None = None,
    webhook_url: str | None = None,
) -> PipelineResult:
    """Execute full month-end reconciliation pipeline end-to-end."""
    data_dir = Path(data_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    dataset = validate_and_load_dataset(data_dir, period_override=period)
    rules = dataset.rules

    ap_results, ap_exceptions = reconcile_ap_three_way(
        purchase_orders=dataset.purchase_orders,
        goods_receipts=dataset.goods_receipts,
        vendor_invoices=dataset.vendor_invoices,
        fx_rates=dataset.fx_rates,
        rules=rules,
    )

    bank_results, proof_of_cash, bank_exceptions = reconcile_bank_to_gl(
        bank_statements=dataset.bank_statements,
        gl_cash_ledger=dataset.gl_cash_ledger,
        bank_account_balances=dataset.bank_account_balances,
        fx_rates=dataset.fx_rates,
        rules=rules,
    )

    all_exceptions = list(dataset.dq_exceptions) + list(ap_exceptions) + list(bank_exceptions)

    executed_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    result = PipelineResult(
        run_id="",
        period=rules.period,
        executed_at=executed_at,
        company_name=rules.company_name,
        scorecard=dataset.scorecard,
        ap_results=ap_results,
        bank_gl_results=bank_results,
        proof_of_cash=proof_of_cash,
        exceptions=all_exceptions,
    )

    db_path = output_dir / "recon_ledger.db"
    persist_pipeline_result(db_path, result, data_dir=str(data_dir))
    result.db_path = str(db_path)

    xlsx_path = output_dir / f"MonthEnd_Recon_Pack_{rules.period}.xlsx"
    build_excel_pack(result, db_path=db_path, xlsx_path=xlsx_path)
    result.xlsx_path = str(xlsx_path)

    export_workflow_artifacts(result, output_dir=output_dir, webhook_url=webhook_url)
    return result


def _format_table(columns: list[str], rows: list[dict[str, object]]) -> str:
    if not rows:
        return "(0 rows returned)"
    str_rows = [[str(r.get(c, "")) for c in columns] for r in rows]
    widths = [max(len(c), max(len(r[i]) for r in str_rows)) for i, c in enumerate(columns)]
    sep = "+-" + "-+-".join("-" * w for w in widths) + "-+"
    header = "| " + " | ".join(c.ljust(widths[i]) for i, c in enumerate(columns)) + " |"
    body = ["| " + " | ".join(r[i].ljust(widths[i]) for i in range(len(columns))) + " |" for r in str_rows]
    return "\n".join([sep, header, sep, *body, sep])


def _cmd_run(args: argparse.Namespace) -> int:
    result = run_reconciliation_pipeline(
        data_dir=Path(args.data_dir),
        output_dir=Path(args.output_dir),
        period=args.period,
        webhook_url=args.webhook_url,
    )
    matched = sum(1 for r in result.ap_results if r.status in ("MATCHED_EXACT", "MATCHED_WITHIN_TOLERANCE"))
    total_ap = len(result.ap_results)
    rate = (matched * 100.0 / total_ap) if total_ap else 0.0
    total_exp = sum((e.exposure_idr for e in result.exceptions), ZERO)

    print(f"FinClose Reconciliation Complete | {result.company_name} | Period {result.period} | {result.run_id}")
    print(f"  Data Quality      : {result.scorecard.passed_rows}/{result.scorecard.total_rows_checked} rows passed ({result.scorecard.pass_rate_pct:.2f}%), {result.scorecard.quarantined_rows} quarantined ({result.scorecard.error_count} error issues), {result.scorecard.warning_count} warnings")
    print(f"  AP 3-Way Match    : {matched}/{total_ap} matched ({rate:.1f}%), {total_ap - matched} exception invoices")
    print(f"  Proof of Cash     : {result.proof_of_cash.status} | Adj Bank {fmt_idr(result.proof_of_cash.adjusted_bank_idr)} vs Adj GL {fmt_idr(result.proof_of_cash.adjusted_gl_idr)} | Diff {fmt_idr(result.proof_of_cash.unexplained_difference_idr)}")
    print(f"  Exception Queue   : {len(result.exceptions)} tickets | Total Exposure {fmt_idr(total_exp)}")
    print(f"  SQLite Ledger     : {result.db_path}")
    print(f"  Excel Close Pack  : {result.xlsx_path}")
    print(f"  HTML Close Report : {result.html_path}")
    print(f"  SVG Chart Preview : {result.svg_path}")
    print(f"  Executive Brief   : {result.brief_path}")
    print(f"  Webhook Payload   : {result.webhook_path}")
    print(f"  KNIME Handoffs    : {result.knime_csv_path} | {result.knime_json_path}")
    if result.webhook_delivery is not None:
        status = "DELIVERED" if result.webhook_delivery.get("delivered") else "FAILED"
        print(f"  Webhook Delivery  : {status} (HTTP {result.webhook_delivery.get('status_code')}) -> {result.webhook_delivery.get('url')}")
    return 0


def _cmd_query(args: argparse.Namespace) -> int:
    columns, rows = query_view(Path(args.db), args.view)
    print(f"SQL View: {args.view} ({len(rows)} row(s))")
    print(_format_table(columns, rows))
    return 0


def _cmd_verify_pack(args: argparse.Namespace) -> int:
    summary = verify_excel_pack(Path(args.xlsx))
    print(f"Excel Close Pack VERIFIED: {summary['xlsx_path']}")
    print(f"  Sheets ({len(summary['sheets'])}): {', '.join(summary['sheets'])}")
    print(f"  Total Live Formulas (data_only=False): {summary['total_live_formulas']}")
    for sheet, count in summary["formulas_per_sheet"].items():
        rows = summary["populated_rows_per_sheet"][sheet]
        print(f"    - {sheet:22s}: {rows:4d} populated rows | {count:4d} live formulas")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="finclose",
        description="FinClose Month-End Financial Close Reconciliation Engine",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run full month-end reconciliation pipeline")
    p_run.add_argument("--data-dir", required=True, help="Input period CSV directory")
    p_run.add_argument("--output-dir", required=True, help="Output directory for ledger, Excel, HTML, and handoffs")
    p_run.add_argument("--period", required=False, default=None, help="Accounting period override (e.g. 2026-11)")
    p_run.add_argument("--webhook-url", required=False, default=None, help="Optional HTTP endpoint to POST exception_webhooks.json")
    p_run.set_defaults(func=_cmd_run)

    p_query = sub.add_parser("query", help="Query an analytical SQLite view from recon_ledger.db")
    p_query.add_argument("--db", required=True, help="Path to recon_ledger.db")
    p_query.add_argument("--view", required=True, choices=ALLOWED_VIEWS, help="Analytical SQL view name")
    p_query.set_defaults(func=_cmd_query)

    p_verify = sub.add_parser("verify-pack", help="Verify Excel close pack worksheets and live formulas (data_only=False)")
    p_verify.add_argument("--xlsx", required=True, help="Path to generated .xlsx close pack")
    p_verify.set_defaults(func=_cmd_verify_pack)

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
