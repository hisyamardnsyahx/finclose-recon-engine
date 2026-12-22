"""Black-box acceptance tests for Excel Close Pack, VBA, Power Automate, and KNIME parity (SPEC §4.3.6-8)."""

from __future__ import annotations

import csv
import re
import xml.etree.ElementTree as ET
from collections import deque
from pathlib import Path

import openpyxl

from conftest import DATA_DIR, INTEGRATIONS_DIR, read_json
from finclose.cli import main as cli_main
from finclose.excel_builder import REQUIRED_SHEETS, verify_excel_pack
from finclose.workflow_exports import KNIME_CSV_HEADERS, KNIME_SUMMARY_KEYS


def _local_tag(elem: ET.Element) -> str:
    return elem.tag.split("}", 1)[-1]


def _child_configs(parent: ET.Element) -> list[ET.Element]:
    return [c for c in parent if _local_tag(c) == "config"]


def _child_entries(parent: ET.Element) -> dict[str, str]:
    out: dict[str, str] = {}
    for child in parent:
        if _local_tag(child) == "entry" and "key" in child.attrib:
            out[child.attrib["key"]] = child.attrib.get("value", "")
    return out


def _find_config_by_key(parent: ET.Element, key: str) -> ET.Element | None:
    for child in parent:
        if _local_tag(child) == "config" and child.attrib.get("key") == key:
            return child
    return None


def test_excel_pack_sheets_live_formulas_styling_and_verify_cli(
    bundled_pipeline_output: tuple[object, Path], tmp_path: Path
) -> None:
    _, out_dir = bundled_pipeline_output
    xlsx_path = out_dir / "MonthEnd_Recon_Pack_2026-11.xlsx"
    assert xlsx_path.exists()

    wb = openpyxl.load_workbook(str(xlsx_path), data_only=False)
    try:
        assert tuple(wb.sheetnames) == REQUIRED_SHEETS

        all_formulas: list[str] = []
        for sheet_name in REQUIRED_SHEETS:
            ws = wb[sheet_name]
            assert ws.freeze_panes is not None, f"{sheet_name} must freeze header panes"
            for row in ws.iter_rows(values_only=True):
                for val in row:
                    if isinstance(val, str) and val.startswith("="):
                        all_formulas.append(val.upper())

        assert len(all_formulas) > 20
        joined = "\n".join(all_formulas)
        assert "=SUM(" in joined
        assert "=SUMIF(" in joined
        assert "=SUMIFS(" in joined
        assert "=COUNTIF(" in joined
        assert "=IF(" in joined

        # Auto-filters present on core operational tables
        for table_sheet in ("AP_3Way_Recon", "Bank_GL_Recon", "Exception_Action_Log", "Data_Quality_Report"):
            assert wb[table_sheet].auto_filter.ref, f"{table_sheet} missing auto_filter"
    finally:
        wb.close()

    # verify-pack CLI passes (exit 0) on valid workbook
    assert cli_main(["verify-pack", "--xlsx", str(xlsx_path)]) == 0
    summary = verify_excel_pack(xlsx_path)
    assert summary["verified"] is True
    assert int(summary["total_live_formulas"]) > 20

    # Tampered workbook #1: missing required worksheet -> verify-pack must fail non-zero
    missing_sheet_path = tmp_path / "tampered_missing_sheet.xlsx"
    wb_bad = openpyxl.load_workbook(str(xlsx_path), data_only=False)
    try:
        wb_bad.remove(wb_bad["SQL_Summary_Views"])
        wb_bad.save(str(missing_sheet_path))
    finally:
        wb_bad.close()
    assert cli_main(["verify-pack", "--xlsx", str(missing_sheet_path)]) != 0

    # Tampered workbook #2: live formulas stripped to static values -> verify-pack must fail non-zero
    no_formula_path = tmp_path / "tampered_no_formulas.xlsx"
    wb_flat = openpyxl.load_workbook(str(xlsx_path), data_only=False)
    try:
        for ws in wb_flat.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        cell.value = 0
        wb_flat.save(str(no_formula_path))
    finally:
        wb_flat.close()
    assert cli_main(["verify-pack", "--xlsx", str(no_formula_path)]) != 0


def test_vba_macro_suite_parity_with_excel_workbook() -> None:
    bas_path = INTEGRATIONS_DIR / "vba" / "FinCloseReviewMacro.bas"
    assert bas_path.exists()
    content = bas_path.read_text(encoding="utf-8")

    assert 'Attribute VB_Name = "FinCloseReviewMacro"' in content
    assert "Option Explicit" in content

    required_macros = (
        "HighlightCriticalExceptions",
        "FilterExceptionsByOwner",
        "GenerateOwnerActionSheets",
        "VerifyProofOfCashTieOut",
        "ExportApprovedJournalCSV",
    )
    for macro in required_macros:
        assert re.search(rf"\bSub\s+{macro}\s*\(", content), f"Missing VBA macro Sub {macro}"

    # Exact worksheet name parity against excel_builder.REQUIRED_SHEETS
    for sheet_name in REQUIRED_SHEETS:
        assert f'"{sheet_name}"' in content, f"VBA module missing reference to sheet '{sheet_name}'"


def test_power_automate_flow_schema_parity_with_webhook_payload(
    bundled_pipeline_output: tuple[object, Path],
) -> None:
    _, out_dir = bundled_pipeline_output
    flow_path = INTEGRATIONS_DIR / "power_automate" / "exception_routing_flow.json"
    webhook_path = out_dir / "exception_webhooks.json"
    assert flow_path.exists()
    assert webhook_path.exists()

    flow = read_json(flow_path)
    payload = read_json(webhook_path)

    assert (
        flow.get("$schema")
        == "https://schema.management.azure.com/providers/Microsoft.Logic/schemas/2016-06-01/workflowdefinition.json#"
    )

    # HTTP Request trigger schema parity
    triggers = flow["triggers"]
    assert isinstance(triggers, dict) and len(triggers) >= 1
    http_trigger = next(iter(triggers.values()))
    assert http_trigger["type"] == "Request"
    assert http_trigger["kind"] == "Http"

    trigger_schema = http_trigger["inputs"]["schema"]
    assert set(trigger_schema["properties"].keys()) == set(payload.keys())
    assert set(trigger_schema["required"]) == set(payload.keys())

    # Nested summary & exceptions item schema parity
    summary_props = set(trigger_schema["properties"]["summary"]["properties"].keys())
    assert summary_props == set(payload["summary"].keys())

    exc_items = payload["exceptions"]
    assert isinstance(exc_items, list) and len(exc_items) > 0
    exc_props = set(trigger_schema["properties"]["exceptions"]["items"]["properties"].keys())
    exc_req = set(trigger_schema["properties"]["exceptions"]["items"]["required"])
    assert exc_props == set(exc_items[0].keys())
    assert exc_req == set(exc_items[0].keys())

    # Required actions: Parse_JSON, Apply_to_each, and Switch severity routing
    actions = flow["actions"]
    assert "Parse_JSON" in actions and actions["Parse_JSON"]["type"] == "ParseJson"
    assert "Apply_to_each" in actions and actions["Apply_to_each"]["type"] == "Foreach"

    loop_actions = actions["Apply_to_each"]["actions"]
    switch_action = next(
        (act for act in loop_actions.values() if isinstance(act, dict) and act.get("type") == "Switch"),
        None,
    )
    assert switch_action is not None, "Apply_to_each must contain a Switch action for severity routing"
    switch_cases = set(switch_action["cases"].keys())
    assert {"CRITICAL", "HIGH", "MEDIUM"}.issubset(switch_cases)


def test_knime_handoff_runtime_parity_against_spec(
    bundled_pipeline_output: tuple[object, Path],
) -> None:
    _, out_dir = bundled_pipeline_output
    spec_path = INTEGRATIONS_DIR / "knime" / "knime_workflow_spec.json"
    csv_path = out_dir / "knime_handoff_exceptions.csv"
    json_path = out_dir / "knime_handoff_summary.json"

    spec = read_json(spec_path)
    spec_cols = [col["name"] for col in spec["handoff_contracts"]["exceptions_csv"]["columns"]]
    spec_keys = list(spec["handoff_contracts"]["summary_json"]["top_level_keys"])

    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        actual_headers = next(reader)
        data_rows = list(reader)

    assert actual_headers == spec_cols == list(KNIME_CSV_HEADERS)
    assert len(data_rows) > 0

    actual_summary = read_json(json_path)
    assert list(actual_summary.keys()) == spec_keys == list(KNIME_SUMMARY_KEYS)
    assert actual_summary["proof_of_cash"]["status"] == "TIED"


def test_knime_xml_workflow_dag_and_settings_parity() -> None:
    spec_path = INTEGRATIONS_DIR / "knime" / "knime_workflow_spec.json"
    spec = read_json(spec_path)
    workflow_dir = INTEGRATIONS_DIR / "knime" / "FinClose_3Way_Recon_Workflow"
    workflow_file = workflow_dir / "workflow.knime"
    meta_file = workflow_dir / "workflowset.meta"

    assert workflow_dir.is_dir(), f"Missing KNIME workflow directory: {workflow_dir}"
    assert workflow_file.is_file(), f"Missing KNIME workflow.knime: {workflow_file}"
    assert meta_file.is_file(), f"Missing KNIME workflowset.meta: {meta_file}"

    # 1. XML-parse workflowset.meta and workflow.knime
    meta_root = ET.parse(meta_file).getroot()
    assert meta_root is not None
    wf_root = ET.parse(workflow_file).getroot()
    assert wf_root is not None

    # 2. Verify nodes & per-node settings.xml files match knime_workflow_spec.json
    nodes_cfg = _find_config_by_key(wf_root, "nodes")
    assert nodes_cfg is not None, "workflow.knime missing <config key='nodes'>"
    wf_node_ids: set[int] = set()
    settings_files: list[Path] = []
    for node_cfg in _child_configs(nodes_cfg):
        entries = _child_entries(node_cfg)
        assert "id" in entries and "node_settings_file" in entries
        wf_node_ids.add(int(entries["id"]))
        rel_settings = workflow_dir / entries["node_settings_file"]
        assert rel_settings.is_file(), f"Referenced KNIME node settings.xml missing: {rel_settings}"
        settings_files.append(rel_settings)

    spec_node_ids = {int(n["id"]) for n in spec["nodes"]}
    assert wf_node_ids == spec_node_ids

    # 3. Verify connections form the exact acyclic DAG declared in knime_workflow_spec.json
    conns_cfg = _find_config_by_key(wf_root, "connections")
    assert conns_cfg is not None, "workflow.knime missing <config key='connections'>"
    wf_edges: set[tuple[int, int]] = set()
    adj: dict[int, list[int]] = {nid: [] for nid in wf_node_ids}
    indegree: dict[int, int] = {nid: 0 for nid in wf_node_ids}

    for conn_cfg in _child_configs(conns_cfg):
        entries = _child_entries(conn_cfg)
        src = int(entries["sourceID"])
        dst = int(entries["destID"])
        assert src in wf_node_ids and dst in wf_node_ids
        wf_edges.add((src, dst))
        adj[src].append(dst)
        indegree[dst] += 1

    spec_edges = {(int(c["from"]), int(c["to"])) for c in spec["connections"]}
    assert wf_edges == spec_edges

    # Topological sort confirms DAG is strictly acyclic
    queue = deque(nid for nid, deg in indegree.items() if deg == 0)
    visited = 0
    while queue:
        cur = queue.popleft()
        visited += 1
        for nxt in adj[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    assert visited == len(wf_node_ids), "KNIME workflow graph contains a cycle"

    # 4. XML-parse every node settings.xml and verify factory + handoff column/key parity
    observed_factories: set[str] = set()
    settings_blobs: list[str] = []
    for settings_path in settings_files:
        root = ET.parse(settings_path).getroot()
        entries = _child_entries(root)
        if "factory" in entries:
            observed_factories.add(entries["factory"])
        settings_blobs.append(settings_path.read_text(encoding="utf-8"))

    spec_factories = {str(n["factory"]) for n in spec["nodes"]}
    assert spec_factories.issubset(observed_factories)

    combined_settings = "\n".join(settings_blobs)
    for expected_file in ("knime_handoff_exceptions.csv", "vendor_invoices.csv", "knime_handoff_summary.json"):
        assert expected_file in combined_settings, f"KNIME node settings missing handoff file '{expected_file}'"

    for col in KNIME_CSV_HEADERS:
        assert col in combined_settings, f"KNIME node settings missing CSV column '{col}'"

    for key in KNIME_SUMMARY_KEYS:
        assert key in combined_settings, f"KNIME node settings missing summary JSON key '{key}'"

    # Sanity check bundled vendor_invoices.csv exists for Node #2
    assert (DATA_DIR / "vendor_invoices.csv").is_file()
