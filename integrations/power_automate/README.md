# Power Automate Companion Workflow (`exception_routing_flow.json`)

> **Integration Boundary:** The Python `finclose` CLI generates `output/exception_webhooks.json` and executes live HTTP POST webhook delivery when `--webhook-url <URL>` is supplied (verified offline in `tests/test_e2e_pipeline.py` against a local `ThreadingHTTPServer`). `exception_routing_flow.json` is an **importable Microsoft Power Automate / Azure Logic Apps workflow definition** ready to deploy inside a Microsoft 365 Finance tenant.

## Workflow Control Logic

```mermaid
flowchart LR
    A[HTTP Request Trigger<br/>POST exception_webhooks.json] --> B[Parse_JSON<br/>Validate Schema v1.0]
    B --> C{proof_of_cash_status<br/>== BREAK?}
    C -- Yes --> D[Outlook High-Importance Alert<br/>Finance Close Controller]
    C -- No --> E[Apply_to_each<br/>exceptions array]
    D --> E
    E --> F{Switch_By_Severity}
    F -- CRITICAL --> G[Teams Adaptive Card +<br/>Controller Outlook Escalation +<br/>SharePoint Tracker Log]
    F -- HIGH --> H[Teams Adaptive Card +<br/>SharePoint Tracker Log]
    F -- MEDIUM --> I[Owner Outlook Notice +<br/>SharePoint Tracker Log]
    F -- LOW / Default --> J[SharePoint Tracker Log]
    G --> K[Respond HTTP 200]
    H --> K
    I --> K
    J --> K
```

## Import & Live Trigger Instructions

1. In **Power Automate** (`make.powerautomate.com`) or **Azure Logic Apps**, create a new Automated Cloud Flow (or import via Solution / Logic Apps JSON Code View) using `integrations/power_automate/exception_routing_flow.json`.
2. Bind your Microsoft 365 connections (`shared_teams`, `shared_office365`, `shared_sharepointonline`) and update the flow parameters (`controllerEmail`, `teamsGroupId`, `teamsChannelId`, `sharePointSiteUrl`, `sharePointListName`).
3. Save the flow and copy the generated **HTTP POST URL** from the `manual` trigger card.
4. Trigger live delivery directly from the Python close engine:
   ```powershell
   uv run finclose run --data-dir data/period_2026_11 --output-dir output --period 2026-11 --webhook-url "<POWER_AUTOMATE_HTTP_TRIGGER_URL>"
   ```
5. Inspect `output/webhook_delivery_log.json` for delivery confirmation (`delivered: true`, HTTP `200`).

## Verified Schema Parity

`tests/test_excel_and_exports.py` programmatically verifies that every top-level key, `summary` property, and `exceptions[]` item field defined in `triggers.manual.inputs.schema` and `actions.Parse_JSON.inputs.schema` matches the actual keys emitted in `output/exception_webhooks.json`.
