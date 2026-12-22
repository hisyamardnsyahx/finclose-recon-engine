"""End-to-end CLI pipeline, zero-CDN HTML, SQLite idempotency, and local HTTP webhook tests (SPEC §4.3.5-8)."""

from __future__ import annotations

import http.server
import json
import re
import sqlite3
import threading
from pathlib import Path

from conftest import DATA_DIR, read_json
from finclose.cli import main as cli_main
from finclose.ledger_db import ALLOWED_VIEWS, query_view


EXPECTED_ARTIFACTS: tuple[str, ...] = (
    "recon_ledger.db",
    "MonthEnd_Recon_Pack_2026-11.xlsx",
    "close_report.html",
    "close_brief.md",
    "exception_webhooks.json",
    "knime_handoff_exceptions.csv",
    "knime_handoff_summary.json",
    "recon_summary_chart.svg",
)


def _table_row_counts(db_path: Path) -> dict[str, int]:
    conn = sqlite3.connect(str(db_path))
    try:
        tables = (
            "recon_runs",
            "dq_issues",
            "ap_three_way_results",
            "bank_gl_results",
            "proof_of_cash_summary",
            "exceptions",
        )
        return {tbl: int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]) for tbl in tables}
    finally:
        conn.close()


def test_full_cli_pipeline_artifacts_and_zero_cdn_html(tmp_path: Path) -> None:
    out_dir = tmp_path / "e2e_run"
    rc = cli_main(["run", "--data-dir", str(DATA_DIR), "--output-dir", str(out_dir), "--period", "2026-11"])
    assert rc == 0

    for filename in EXPECTED_ARTIFACTS:
        artifact = out_dir / filename
        assert artifact.is_file(), f"Missing expected pipeline artifact: {filename}"
        assert artifact.stat().st_size > 0, f"Artifact is empty: {filename}"

    html_text = (out_dir / "close_report.html").read_text(encoding="utf-8")
    assert "<svg" in html_text
    # Zero external CDN links in <script> or <link> tags
    external_tag_refs = re.findall(
        r"<(?:script|link)\b[^>]*(?:src|href)\s*=\s*['\"]\s*https?://",
        html_text,
        flags=re.IGNORECASE,
    )
    assert external_tag_refs == [], f"External CDN link found in close_report.html: {external_tag_refs}"


def test_cli_pipeline_idempotency_across_repeated_runs(tmp_path: Path) -> None:
    out_dir = tmp_path / "idempotent_run"
    db_path = out_dir / "recon_ledger.db"

    assert cli_main(["run", "--data-dir", str(DATA_DIR), "--output-dir", str(out_dir), "--period", "2026-11"]) == 0
    counts_run1 = _table_row_counts(db_path)
    _, kpi_run1 = query_view(db_path, "v_close_kpi_summary")
    assert counts_run1["recon_runs"] == 1
    assert len(kpi_run1) == 1

    # Second run for the same period into the same output directory
    assert cli_main(["run", "--data-dir", str(DATA_DIR), "--output-dir", str(out_dir), "--period", "2026-11"]) == 0
    counts_run2 = _table_row_counts(db_path)
    _, kpi_run2 = query_view(db_path, "v_close_kpi_summary")

    assert counts_run2["recon_runs"] == 2
    for table in ("dq_issues", "ap_three_way_results", "bank_gl_results", "proof_of_cash_summary", "exceptions"):
        assert counts_run2[table] == counts_run1[table], f"Duplicate or drifted rows in {table}"
    assert kpi_run2 == kpi_run1


def test_cli_webhook_http_post_delivery_against_local_server(tmp_path: Path) -> None:
    received: dict[str, object] = {}

    class _WebhookHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length)
            received["path"] = self.path
            received["content_type"] = self.headers.get("Content-Type", "")
            received["payload"] = json.loads(raw_body.decode("utf-8"))
            resp = json.dumps({"status": "ROUTED"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _WebhookHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    out_dir = tmp_path / "webhook_run"
    try:
        url = f"http://127.0.0.1:{port}/hook"
        rc = cli_main(
            [
                "run",
                "--data-dir",
                str(DATA_DIR),
                "--output-dir",
                str(out_dir),
                "--period",
                "2026-11",
                "--webhook-url",
                url,
            ]
        )
        assert rc == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    disk_payload = read_json(out_dir / "exception_webhooks.json")
    assert received["path"] == "/hook"
    assert "application/json" in str(received["content_type"])
    assert received["payload"] == disk_payload

    delivery_log = read_json(out_dir / "webhook_delivery_log.json")
    assert delivery_log["delivered"] is True
    assert delivery_log["status_code"] == 200
    assert delivery_log["error"] is None


def test_cli_query_views_exit_zero(bundled_pipeline_output: tuple[object, Path], capsys: object) -> None:
    _, out_dir = bundled_pipeline_output
    db_path = out_dir / "recon_ledger.db"

    for view_name in ALLOWED_VIEWS:
        rc = cli_main(["query", "--db", str(db_path), "--view", view_name])
        assert rc == 0
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert view_name in captured.out
        if view_name == "v_close_kpi_summary":
            assert "2026-11" in captured.out
            assert "TIED" in captured.out
