"""3-Way Accounts Payable (PO / GR / Vendor Invoice) Reconciliation Engine."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from finclose.models import (
    APReconResult,
    ExceptionTicket,
    FxRate,
    GoodsReceipt,
    PurchaseOrder,
    RulesConfig,
    VendorInvoice,
    ZERO,
    fmt_idr,
    round_idr,
    round_money,
)


STATUS_PRECEDENCE: tuple[str, ...] = (
    "DUPLICATE_INVOICE",
    "MISSING_PO",
    "MISSING_GR",
    "QTY_VARIANCE",
    "PRICE_VARIANCE",
    "TAX_DISCREPANCY",
)


class FxLookup:
    """Deterministic FX lookup by exact date or latest prior date, plus closing rate."""

    def __init__(self, fx_rates: list[FxRate]) -> None:
        self._by_currency: dict[str, list[FxRate]] = defaultdict(list)
        self._closing: dict[str, Decimal] = {"IDR": Decimal("1")}
        for item in fx_rates:
            self._by_currency[item.currency.upper()].append(item)
            if item.is_period_end_closing:
                self._closing[item.currency.upper()] = item.rate_to_idr
        for cur in self._by_currency:
            self._by_currency[cur].sort(key=lambda r: r.rate_date)

    def rate_on(self, currency: str, tx_date: date) -> Decimal:
        cur = currency.upper()
        if cur == "IDR":
            return Decimal("1")
        rates = self._by_currency.get(cur, [])
        chosen: Decimal | None = None
        for entry in rates:
            if entry.rate_date <= tx_date:
                chosen = entry.rate_to_idr
            else:
                break
        if chosen is None:
            raise KeyError(f"No FX rate found for {cur} on or before {tx_date.isoformat()}")
        return chosen

    def closing_rate(self, currency: str) -> Decimal:
        cur = currency.upper()
        if cur == "IDR":
            return Decimal("1")
        if cur in self._closing:
            return self._closing[cur]
        rates = self._by_currency.get(cur, [])
        if not rates:
            raise KeyError(f"No closing FX rate found for {cur}")
        return rates[-1].rate_to_idr


def reconcile_ap_three_way(
    purchase_orders: list[PurchaseOrder],
    goods_receipts: list[GoodsReceipt],
    vendor_invoices: list[VendorInvoice],
    fx_rates: list[FxRate],
    rules: RulesConfig,
) -> tuple[list[APReconResult], list[ExceptionTicket]]:
    """Run deterministic 3-way AP matching, Indonesian tax verification, and split-PO detection."""
    fx = FxLookup(fx_rates)
    po_map: dict[str, PurchaseOrder] = {po.po_id: po for po in purchase_orders}

    gr_qty_by_po: dict[str, Decimal] = defaultdict(lambda: ZERO)
    gr_ids_by_po: dict[str, list[str]] = defaultdict(list)
    for gr in sorted(goods_receipts, key=lambda g: (g.gr_date, g.gr_id)):
        gr_qty_by_po[gr.po_id] += gr.received_qty
        gr_ids_by_po[gr.po_id].append(gr.gr_id)

    # Duplicate detection in deterministic input order
    seen_invoice_ids: dict[str, int] = {}
    seen_vendor_amount: dict[tuple[str, Decimal, str], list[tuple[date, str]]] = defaultdict(list)

    results: list[APReconResult] = []
    exceptions: list[ExceptionTicket] = []
    exc_seq = 0

    def next_ticket_id() -> str:
        nonlocal exc_seq
        exc_seq += 1
        return f"EXC-{rules.period}-AP-{exc_seq:03d}"

    for idx, inv in enumerate(vendor_invoices, start=1):
        recon_line_id = f"AP-{rules.period}-{idx:04d}"
        inv_fx = fx.rate_on(inv.currency, inv.invoice_date)
        invoice_net_idr = round_idr(inv.net_amount * inv_fx)
        actual_ppn_idr = round_idr(inv.ppn_amount * inv_fx)
        actual_pph23_idr = round_idr(inv.pph23_amount * inv_fx)
        actual_net_payable_idr = round_idr(inv.net_payable * inv_fx)

        defects: dict[str, str] = {}

        # 1. Duplicate Invoice check
        if inv.invoice_id in seen_invoice_ids:
            defects["DUPLICATE_INVOICE"] = (
                f"Exact duplicate invoice number '{inv.invoice_id}' "
                f"(first seen on source row {seen_invoice_ids[inv.invoice_id]})."
            )
        else:
            seen_invoice_ids[inv.invoice_id] = inv.row_number
            key = (inv.vendor_id, inv.net_amount, inv.currency)
            for prev_date, prev_id in seen_vendor_amount[key]:
                if abs((inv.invoice_date - prev_date).days) <= rules.duplicate_window_days:
                    defects["DUPLICATE_INVOICE"] = (
                        f"Potential duplicate invoice: same vendor ({inv.vendor_id}) and net amount "
                        f"({inv.currency} {inv.net_amount:,.2f}) within {rules.duplicate_window_days} days "
                        f"of '{prev_id}' ({prev_date.isoformat()})."
                    )
                    break
            seen_vendor_amount[key].append((inv.invoice_date, inv.invoice_id))

        # 2. PO lookup & expected prorated amount at invoice-date FX
        po = po_map.get(inv.po_id) if inv.po_id else None
        is_partial_delivery = False
        po_qty = ZERO
        gr_qty = ZERO
        gr_ids_str = ""
        po_net_idr = ZERO
        expected_net_idr = ZERO
        price_variance_idr = ZERO
        item_type = inv.item_type
        is_domestic_taxable = inv.is_domestic_taxable
        cost_center = inv.cost_center
        wbs_code = inv.wbs_code
        entity_id = inv.entity_id

        if po is None:
            po_label = inv.po_id if inv.po_id else "<blank>"
            defects["MISSING_PO"] = f"No approved Purchase Order found for po_id '{po_label}'."
            expected_net_idr = ZERO
            price_variance_idr = invoice_net_idr
        else:
            po_qty = po.po_qty
            item_type = po.item_type
            is_domestic_taxable = po.is_domestic_taxable
            cost_center = inv.cost_center or po.cost_center
            wbs_code = inv.wbs_code or po.wbs_code
            entity_id = inv.entity_id or po.entity_id

            po_fx_at_po_date = fx.rate_on(po.currency, po.po_date)
            po_net_idr = round_idr(po.po_net_amount * po_fx_at_po_date)

            # Prorated expected net at invoice posting-date FX rate to avoid spurious FX-timing price drift
            po_fx_at_inv_date = fx.rate_on(po.currency, inv.invoice_date)
            expected_net_native = round_money(inv.invoiced_qty * po.unit_price, po.currency)
            expected_net_idr = round_idr(expected_net_native * po_fx_at_inv_date)
            price_variance_idr = invoice_net_idr - expected_net_idr

            # 3. GR lookup & Quantity check
            gr_qty = gr_qty_by_po.get(po.po_id, ZERO)
            gr_ids_str = ", ".join(gr_ids_by_po.get(po.po_id, []))
            if gr_qty <= ZERO:
                defects["MISSING_GR"] = (
                    f"Purchase Order '{po.po_id}' exists, but zero Goods Receipt quantity has been posted."
                )
            elif inv.invoiced_qty != gr_qty:
                direction = "Over-billed" if inv.invoiced_qty > gr_qty else "Under-billed"
                defects["QTY_VARIANCE"] = (
                    f"{direction} quantity on PO '{po.po_id}': invoiced {inv.invoiced_qty} vs GR received {gr_qty} "
                    f"(PO total {po.po_qty})."
                )
            elif gr_qty < po.po_qty:
                is_partial_delivery = True

            # 4. Price Variance check (comparing invoiced net IDR vs prorated expected net IDR at invoice-date FX)
            price_tolerance_idr = max(
                round_idr(expected_net_idr * rules.price_tolerance_pct),
                rules.price_tolerance_idr,
            )
            if abs(price_variance_idr) > price_tolerance_idr:
                pct = (
                    (abs(price_variance_idr) * Decimal("100") / expected_net_idr)
                    if expected_net_idr > ZERO
                    else ZERO
                )
                defects["PRICE_VARIANCE"] = (
                    f"Invoice net {fmt_idr(invoice_net_idr)} vs expected prorated PO net {fmt_idr(expected_net_idr)} "
                    f"(variance {fmt_idr(price_variance_idr)}, {pct:.2f}% exceeds tolerance {fmt_idr(price_tolerance_idr)})."
                )

        # 5. Indonesian Tax & Net Payable Compliance Check (PPN 11% effective UU HPP/PMK 131/2024; PPh 23 2% domestic SERVICE)
        expected_ppn_idr = round_idr(invoice_net_idr * rules.ppn_rate) if is_domestic_taxable else ZERO
        expected_pph23_idr = (
            round_idr(invoice_net_idr * rules.pph23_service_rate)
            if (is_domestic_taxable and item_type == "SERVICE")
            else ZERO
        )
        ppn_diff = actual_ppn_idr - expected_ppn_idr
        pph23_diff = actual_pph23_idr - expected_pph23_idr
        arithmetic_expected_payable = invoice_net_idr + actual_ppn_idr - actual_pph23_idr
        payable_arith_diff = actual_net_payable_idr - arithmetic_expected_payable

        tax_reasons: list[str] = []
        if abs(ppn_diff) > rules.tax_tolerance_idr:
            tax_reasons.append(
                f"PPN mismatch (billed {fmt_idr(actual_ppn_idr)} vs expected 11% {fmt_idr(expected_ppn_idr)})"
            )
        if abs(pph23_diff) > rules.tax_tolerance_idr:
            expected_lbl = "2% domestic SERVICE" if (is_domestic_taxable and item_type == "SERVICE") else "0% exempt/GOODS"
            tax_reasons.append(
                f"PPh 23 mismatch (withheld {fmt_idr(actual_pph23_idr)} vs expected {expected_lbl} {fmt_idr(expected_pph23_idr)})"
            )
        if abs(payable_arith_diff) > rules.tax_tolerance_idr:
            tax_reasons.append(
                f"Net payable arithmetic error (stated {fmt_idr(actual_net_payable_idr)} vs net+PPN-PPh23 {fmt_idr(arithmetic_expected_payable)})"
            )
        if tax_reasons:
            defects["TAX_DISCREPANCY"] = "; ".join(tax_reasons) + "."

        # 6. Deterministic Primary-Status Precedence
        primary_status: str | None = None
        secondary_flags: list[str] = []
        for code in STATUS_PRECEDENCE:
            if code in defects:
                if primary_status is None:
                    primary_status = code
                else:
                    secondary_flags.append(code)

        if primary_status is None:
            if price_variance_idr == ZERO:
                primary_status = "MATCHED_EXACT"
                root_cause = (
                    f"Valid partial delivery matched exactly ({inv.invoiced_qty}/{po_qty} units; tax compliant)."
                    if is_partial_delivery
                    else "3-way PO/GR/Invoice quantity, prorated unit price, and Indonesian tax verified exactly."
                )
            else:
                primary_status = "MATCHED_WITHIN_TOLERANCE"
                root_cause = (
                    f"Quantity and tax verified; price variance {fmt_idr(price_variance_idr)} within "
                    f"tolerance (max 0.5% or {fmt_idr(rules.price_tolerance_idr)})."
                )
        else:
            root_cause = defects[primary_status]
            if secondary_flags:
                extra = "; ".join(f"{flag}: {defects[flag]}" for flag in secondary_flags)
                root_cause = f"{root_cause} [Secondary: {extra}]"

        ap_result = APReconResult(
            recon_line_id=recon_line_id,
            period=rules.period,
            invoice_id=inv.invoice_id,
            vendor_id=inv.vendor_id,
            vendor_name=inv.vendor_name,
            entity_id=entity_id,
            po_id=inv.po_id,
            gr_ids=gr_ids_str,
            cost_center=cost_center,
            wbs_code=wbs_code,
            item_type=item_type,
            currency=inv.currency,
            invoice_date=inv.invoice_date,
            po_qty=po_qty,
            gr_qty=gr_qty,
            invoiced_qty=inv.invoiced_qty,
            po_net_idr=po_net_idr,
            expected_net_idr=expected_net_idr,
            invoice_net_idr=invoice_net_idr,
            price_variance_idr=price_variance_idr,
            expected_ppn_idr=expected_ppn_idr,
            actual_ppn_idr=actual_ppn_idr,
            expected_pph23_idr=expected_pph23_idr,
            actual_pph23_idr=actual_pph23_idr,
            net_payable_idr=actual_net_payable_idr,
            status=primary_status,
            is_partial_delivery=is_partial_delivery,
            secondary_flags=secondary_flags,
            root_cause=root_cause,
        )
        results.append(ap_result)

        # Generate ExceptionTicket for every exception primary status
        if primary_status not in ("MATCHED_EXACT", "MATCHED_WITHIN_TOLERANCE"):
            rule = rules.rule_for(primary_status)
            if primary_status in ("DUPLICATE_INVOICE", "MISSING_PO", "MISSING_GR"):
                exposure = invoice_net_idr
            elif primary_status == "QTY_VARIANCE" and po is not None:
                po_fx_at_inv_date = fx.rate_on(po.currency, inv.invoice_date)
                gr_value_idr = round_idr(round_money(gr_qty * po.unit_price, po.currency) * po_fx_at_inv_date)
                exposure = max(abs(invoice_net_idr - gr_value_idr), abs(price_variance_idr))
            elif primary_status == "PRICE_VARIANCE":
                exposure = abs(price_variance_idr)
            elif primary_status == "TAX_DISCREPANCY":
                exposure = abs(ppn_diff) + abs(pph23_diff) + abs(payable_arith_diff)
            else:
                exposure = invoice_net_idr

            exceptions.append(
                ExceptionTicket(
                    ticket_id=next_ticket_id(),
                    period=rules.period,
                    source_module="AP_3WAY",
                    reference_id=inv.invoice_id,
                    entity_id=entity_id,
                    vendor_or_account=f"{inv.vendor_id} - {inv.vendor_name}",
                    exception_type=primary_status,
                    severity=rule.severity,
                    owner=rule.owner,
                    sla_days=rule.sla_days,
                    exposure_idr=exposure,
                    root_cause=root_cause,
                    recommended_action=rule.recommended_action,
                )
            )

    # Secondary Compliance Check: SPLIT_PO_ALERT
    # Non-duplicate invoices on same (vendor_id, cost_center, wbs_code) within 7 days where each < threshold and sum >= threshold
    grouped: dict[tuple[str, str, str], list[APReconResult]] = defaultdict(list)
    for res in results:
        if res.status != "DUPLICATE_INVOICE" and res.invoice_net_idr < rules.split_po_threshold_idr:
            grouped[(res.vendor_id, res.cost_center, res.wbs_code)].append(res)

    split_rule = rules.rule_for("SPLIT_PO_ALERT")
    for (vendor_id, cc, wbs), items in sorted(grouped.items()):
        if len(items) < 2:
            continue
        ordered = sorted(items, key=lambda r: (r.invoice_date, r.recon_line_id))
        visited_indices: set[int] = set()
        for start in range(len(ordered)):
            if start in visited_indices:
                continue
            window = [ordered[start]]
            window_indices = [start]
            for nxt in range(start + 1, len(ordered)):
                if (ordered[nxt].invoice_date - ordered[start].invoice_date).days <= rules.split_po_window_days:
                    window.append(ordered[nxt])
                    window_indices.append(nxt)
                else:
                    break
            combined_idr = sum((item.invoice_net_idr for item in window), ZERO)
            if len(window) >= 2 and combined_idr >= rules.split_po_threshold_idr:
                for idx_i in window_indices:
                    visited_indices.add(idx_i)
                inv_list = ", ".join(item.invoice_id for item in window)
                for item in window:
                    if "SPLIT_PO_ALERT" not in item.secondary_flags:
                        item.secondary_flags.append("SPLIT_PO_ALERT")
                exceptions.append(
                    ExceptionTicket(
                        ticket_id=next_ticket_id(),
                        period=rules.period,
                        source_module="AP_3WAY",
                        reference_id=inv_list,
                        entity_id=window[0].entity_id,
                        vendor_or_account=f"{vendor_id} - {window[0].vendor_name}",
                        exception_type="SPLIT_PO_ALERT",
                        severity=split_rule.severity,
                        owner=split_rule.owner,
                        sla_days=split_rule.sla_days,
                        exposure_idr=combined_idr,
                        root_cause=(
                            f"{len(window)} sub-threshold invoices ({inv_list}) for {window[0].vendor_name} on "
                            f"{cc}/{wbs} within {rules.split_po_window_days} days total {fmt_idr(combined_idr)}, "
                            f"exceeding split-PO DoA threshold {fmt_idr(rules.split_po_threshold_idr)}."
                        ),
                        recommended_action=split_rule.recommended_action,
                    )
                )

    return results, exceptions
