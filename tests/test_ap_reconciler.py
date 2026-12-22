"""Black-box acceptance & regression tests for the 3-Way AP Matching Engine (SPEC §4.3.3)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from conftest import DATA_DIR
from finclose.ap_reconciler import reconcile_ap_three_way
from finclose.data_quality import validate_and_load_dataset
from finclose.models import (
    FxRate,
    GoodsReceipt,
    PurchaseOrder,
    RulesConfig,
    VendorInvoice,
    round_idr,
)


def _fx_table() -> list[FxRate]:
    return [
        FxRate(date(2026, 11, 1), "IDR", Decimal("1"), False),
        FxRate(date(2026, 11, 5), "USD", Decimal("15500"), False),
        FxRate(date(2026, 11, 15), "USD", Decimal("15873"), False),
        FxRate(date(2026, 11, 30), "USD", Decimal("15900"), True),
        FxRate(date(2026, 11, 10), "EUR", Decimal("17000"), False),
        FxRate(date(2026, 11, 30), "EUR", Decimal("17200"), True),
    ]


def _make_po(
    po_id: str = "PO-001",
    *,
    vendor_id: str = "V-001",
    item_type: str = "GOODS",
    currency: str = "IDR",
    po_qty: str = "10",
    unit_price: str = "10000000",
    is_domestic_taxable: bool = True,
    po_date: date = date(2026, 11, 5),
    cost_center: str = "CC-1001",
    wbs_code: str = "WBS-01",
) -> PurchaseOrder:
    qty = Decimal(po_qty)
    price = Decimal(unit_price)
    return PurchaseOrder(
        po_id=po_id,
        entity_id="ID01",
        vendor_id=vendor_id,
        vendor_name=f"Vendor {vendor_id}",
        po_date=po_date,
        cost_center=cost_center,
        wbs_code=wbs_code,
        item_type=item_type,
        description="Test Item",
        currency=currency,
        po_qty=qty,
        unit_price=price,
        po_net_amount=qty * price,
        is_domestic_taxable=is_domestic_taxable,
    )


def _make_gr(gr_id: str, po_id: str, qty: str, gr_date: date = date(2026, 11, 12)) -> GoodsReceipt:
    return GoodsReceipt(
        gr_id=gr_id,
        po_id=po_id,
        gr_date=gr_date,
        received_qty=Decimal(qty),
        warehouse_code="WH-JKT",
        receiver_id="RCV-1",
    )


def _make_inv(
    invoice_id: str = "INV-001",
    *,
    row_number: int = 2,
    po_id: str = "PO-001",
    vendor_id: str = "V-001",
    invoice_date: date = date(2026, 11, 15),
    item_type: str = "GOODS",
    currency: str = "IDR",
    invoiced_qty: str = "10",
    unit_price: str = "10000000",
    net_amount: str | None = None,
    ppn_amount: str | None = None,
    pph23_amount: str | None = None,
    net_payable: str | None = None,
    is_domestic_taxable: bool = True,
    cost_center: str = "CC-1001",
    wbs_code: str = "WBS-01",
) -> VendorInvoice:
    qty = Decimal(invoiced_qty)
    price = Decimal(unit_price)
    net = Decimal(net_amount) if net_amount is not None else qty * price
    ppn = Decimal(ppn_amount) if ppn_amount is not None else (net * Decimal("0.11") if is_domestic_taxable else Decimal("0"))
    pph = (
        Decimal(pph23_amount)
        if pph23_amount is not None
        else (net * Decimal("0.02") if (is_domestic_taxable and item_type == "SERVICE") else Decimal("0"))
    )
    payable = Decimal(net_payable) if net_payable is not None else (net + ppn - pph)
    return VendorInvoice(
        row_number=row_number,
        invoice_id=invoice_id,
        entity_id="ID01",
        vendor_id=vendor_id,
        vendor_name=f"Vendor {vendor_id}",
        po_id=po_id,
        invoice_date=invoice_date,
        cost_center=cost_center,
        wbs_code=wbs_code,
        item_type=item_type,
        currency=currency,
        invoiced_qty=qty,
        unit_price=price,
        net_amount=net,
        ppn_amount=ppn,
        pph23_amount=pph,
        net_payable=payable,
        is_domestic_taxable=is_domestic_taxable,
    )


def test_exact_decimal_precision_and_partial_delivery_at_invoice_date_fx(bundled_rules: RulesConfig) -> None:
    # PO ordered 10 USD units on Nov 5 (FX=15500); partial delivery of 3 units invoiced Nov 15 (FX=15873)
    # Unit price 1234.56 USD -> prorated 3 * 1234.56 = 3703.68 USD -> * 15873 = 58,788,512.64 -> ROUND_HALF_UP = 58,788,513 IDR
    po = _make_po("PO-FX-1", currency="USD", po_qty="10", unit_price="1234.56", is_domestic_taxable=False, po_date=date(2026, 11, 5))
    gr = _make_gr("GR-FX-1", "PO-FX-1", "3", gr_date=date(2026, 11, 14))
    inv = _make_inv(
        "INV-FX-1",
        po_id="PO-FX-1",
        currency="USD",
        invoice_date=date(2026, 11, 15),
        invoiced_qty="3",
        unit_price="1234.56",
        is_domestic_taxable=False,
    )

    results, exceptions = reconcile_ap_three_way([po], [gr], [inv], _fx_table(), bundled_rules)
    assert len(results) == 1
    assert exceptions == []

    res = results[0]
    assert res.status == "MATCHED_EXACT"
    assert res.is_partial_delivery is True
    assert isinstance(res.expected_net_idr, Decimal)
    assert isinstance(res.invoice_net_idr, Decimal)
    assert isinstance(res.price_variance_idr, Decimal)
    # PO reference at PO date FX (12345.60 * 15500 = 191,356,800) differs from invoice-date prorated expected net
    assert res.po_net_idr == Decimal("191356800")
    assert res.expected_net_idr == round_idr(Decimal("3703.68") * Decimal("15873"))
    assert res.invoice_net_idr == res.expected_net_idr
    assert res.price_variance_idr == Decimal("0")


@pytest.mark.parametrize(
    ("gr_qty", "inv_qty", "expected_direction"),
    [
        ("6", "8", "Over-billed"),
        ("8", "6", "Under-billed"),
    ],
)
def test_qty_variance_over_and_under_billing(
    bundled_rules: RulesConfig, gr_qty: str, inv_qty: str, expected_direction: str
) -> None:
    po = _make_po("PO-QTY", po_qty="10", unit_price="10000000")
    gr = _make_gr("GR-QTY", "PO-QTY", gr_qty)
    inv = _make_inv("INV-QTY", po_id="PO-QTY", invoiced_qty=inv_qty, unit_price="10000000")

    results, exceptions = reconcile_ap_three_way([po], [gr], [inv], _fx_table(), bundled_rules)
    assert results[0].status == "QTY_VARIANCE"
    assert expected_direction in results[0].root_cause
    assert len(exceptions) == 1
    assert exceptions[0].exception_type == "QTY_VARIANCE"
    assert exceptions[0].exposure_idr == Decimal("20000000")


@pytest.mark.parametrize(
    ("expected_net", "delta", "expected_status"),
    [
        # Floor branch: 0.5% of 10,000,000 = 50,000 < floor 150,000 -> tolerance = 150,000
        ("10000000", "150000", "MATCHED_WITHIN_TOLERANCE"),
        ("10000000", "-150000", "MATCHED_WITHIN_TOLERANCE"),
        ("10000000", "150001", "PRICE_VARIANCE"),
        ("10000000", "-150001", "PRICE_VARIANCE"),
        # Percentage branch: 0.5% of 100,000,000 = 500,000 > floor 150,000 -> tolerance = 500,000
        ("100000000", "500000", "MATCHED_WITHIN_TOLERANCE"),
        ("100000000", "-500000", "MATCHED_WITHIN_TOLERANCE"),
        ("100000000", "500001", "PRICE_VARIANCE"),
        ("100000000", "-500001", "PRICE_VARIANCE"),
    ],
)
def test_price_variance_vs_within_tolerance_boundaries(
    bundled_rules: RulesConfig, expected_net: str, delta: str, expected_status: str
) -> None:
    base = Decimal(expected_net)
    billed = base + Decimal(delta)
    po = _make_po("PO-PRC", po_qty="1", unit_price=str(base))
    gr = _make_gr("GR-PRC", "PO-PRC", "1")
    inv = _make_inv("INV-PRC", po_id="PO-PRC", invoiced_qty="1", unit_price=str(billed), net_amount=str(billed))

    results, exceptions = reconcile_ap_three_way([po], [gr], [inv], _fx_table(), bundled_rules)
    assert results[0].status == expected_status
    assert results[0].price_variance_idr == Decimal(delta)
    if expected_status == "PRICE_VARIANCE":
        assert len(exceptions) == 1
        assert exceptions[0].exception_type == "PRICE_VARIANCE"
        assert exceptions[0].exposure_idr == abs(Decimal(delta))
    else:
        assert exceptions == []


@pytest.mark.parametrize(
    ("item_type", "domestic", "ppn", "pph23", "payable", "expected_status"),
    [
        # Domestic GOODS: 11% PPN, 0% PPh23
        ("GOODS", True, "1100000", "0", "11100000", "MATCHED_EXACT"),
        ("GOODS", True, "1100500", "0", "11100500", "MATCHED_EXACT"),  # within +/-500 tax tolerance
        ("GOODS", True, "1200000", "0", "11200000", "TAX_DISCREPANCY"),  # wrong 12% PPN
        ("GOODS", True, "1100000", "200000", "10900000", "TAX_DISCREPANCY"),  # PPh23 wrongly applied to GOODS
        # Domestic SERVICE: 11% PPN, 2% PPh23
        ("SERVICE", True, "1100000", "200000", "10900000", "MATCHED_EXACT"),
        ("SERVICE", True, "1100000", "0", "11100000", "TAX_DISCREPANCY"),  # missing 2% PPh23
        ("SERVICE", True, "1100000", "200000", "11000000", "TAX_DISCREPANCY"),  # net_payable arithmetic wrong
        # Foreign / Exempt SERVICE: 0% PPN, 0% PPh23
        ("SERVICE", False, "0", "0", "10000000", "MATCHED_EXACT"),
        ("SERVICE", False, "1100000", "0", "11100000", "TAX_DISCREPANCY"),  # PPN billed on exempt foreign vendor
        ("SERVICE", False, "0", "200000", "9800000", "TAX_DISCREPANCY"),  # PPh23 withheld on foreign exempt line
    ],
)
def test_indonesian_ppn_and_pph23_tax_compliance(
    bundled_rules: RulesConfig,
    item_type: str,
    domestic: bool,
    ppn: str,
    pph23: str,
    payable: str,
    expected_status: str,
) -> None:
    po = _make_po("PO-TAX", item_type=item_type, po_qty="1", unit_price="10000000", is_domestic_taxable=domestic)
    gr = _make_gr("GR-TAX", "PO-TAX", "1")
    inv = _make_inv(
        "INV-TAX",
        po_id="PO-TAX",
        item_type=item_type,
        invoiced_qty="1",
        unit_price="10000000",
        net_amount="10000000",
        ppn_amount=ppn,
        pph23_amount=pph23,
        net_payable=payable,
        is_domestic_taxable=domestic,
    )

    results, exceptions = reconcile_ap_three_way([po], [gr], [inv], _fx_table(), bundled_rules)
    assert results[0].status == expected_status
    if expected_status == "TAX_DISCREPANCY":
        assert len(exceptions) == 1
        assert exceptions[0].exception_type == "TAX_DISCREPANCY"
    else:
        assert exceptions == []


def test_missing_po_and_missing_gr(bundled_rules: RulesConfig) -> None:
    po_no_gr = _make_po("PO-NO-GR", po_qty="5", unit_price="5000000")
    inv_missing_po = _make_inv("INV-NO-PO", row_number=2, po_id="PO-DOES-NOT-EXIST", invoiced_qty="1", unit_price="5000000")
    inv_missing_gr = _make_inv("INV-NO-GR", row_number=3, po_id="PO-NO-GR", invoiced_qty="5", unit_price="5000000")

    results, exceptions = reconcile_ap_three_way([po_no_gr], [], [inv_missing_po, inv_missing_gr], _fx_table(), bundled_rules)
    by_id = {r.invoice_id: r for r in results}
    assert by_id["INV-NO-PO"].status == "MISSING_PO"
    assert by_id["INV-NO-GR"].status == "MISSING_GR"
    assert {e.exception_type for e in exceptions} == {"MISSING_PO", "MISSING_GR"}


def test_duplicate_invoice_exact_id_and_vendor_amount_window(bundled_rules: RulesConfig) -> None:
    pos = [
        _make_po("PO-D1", vendor_id="V-DUP", po_qty="1", unit_price="20000000"),
        _make_po("PO-D2", vendor_id="V-DUP", po_qty="1", unit_price="20000000"),
        _make_po("PO-D3", vendor_id="V-DUP", po_qty="1", unit_price="20000000"),
    ]
    grs = [
        _make_gr("GR-D1", "PO-D1", "1"),
        _make_gr("GR-D2", "PO-D2", "1"),
        _make_gr("GR-D3", "PO-D3", "1"),
    ]
    invs = [
        _make_inv("INV-ORIG", row_number=2, po_id="PO-D1", vendor_id="V-DUP", invoice_date=date(2026, 11, 10), invoiced_qty="1", unit_price="20000000"),
        # Exact duplicate invoice ID
        _make_inv("INV-ORIG", row_number=3, po_id="PO-D1", vendor_id="V-DUP", invoice_date=date(2026, 11, 10), invoiced_qty="1", unit_price="20000000"),
        # Same vendor + same net amount + 3 days later (boundary <= 3 days)
        _make_inv("INV-REBILLED", row_number=4, po_id="PO-D2", vendor_id="V-DUP", invoice_date=date(2026, 11, 13), invoiced_qty="1", unit_price="20000000"),
        # Same vendor + same net amount + 4 days after INV-REBILLED (outside 3-day window -> clean!)
        _make_inv("INV-LEGIT-LATER", row_number=5, po_id="PO-D3", vendor_id="V-DUP", invoice_date=date(2026, 11, 17), invoiced_qty="1", unit_price="20000000"),
    ]

    results, exceptions = reconcile_ap_three_way(pos, grs, invs, _fx_table(), bundled_rules)
    assert [r.status for r in results] == [
        "MATCHED_EXACT",
        "DUPLICATE_INVOICE",
        "DUPLICATE_INVOICE",
        "MATCHED_EXACT",
    ]
    assert [e.exception_type for e in exceptions] == ["DUPLICATE_INVOICE", "DUPLICATE_INVOICE"]


def test_deterministic_primary_status_precedence_with_multiple_defects(bundled_rules: RulesConfig) -> None:
    # Isolate each precedence case by vendor_id so sub-threshold cases do not cluster into SPLIT_PO_ALERT
    po_no_gr = _make_po("PO-PREC-1", vendor_id="V-PREC-MGR", po_qty="10", unit_price="10000000")
    po_qty_gr = _make_po("PO-PREC-2", vendor_id="V-PREC-QTY", po_qty="10", unit_price="10000000")
    po_prc_gr = _make_po("PO-PREC-3", vendor_id="V-PREC-PRC", po_qty="10", unit_price="10000000")
    gr_qty = _make_gr("GR-PREC-2", "PO-PREC-2", "5")
    gr_prc = _make_gr("GR-PREC-3", "PO-PREC-3", "5")

    invs = [
        # Seed original for duplicate check
        _make_inv("INV-SEED", row_number=2, po_id="PO-MISSING", vendor_id="V-PREC-DUP", invoiced_qty="1", unit_price="10000000", ppn_amount="0", net_payable="10000000"),
        # 1) DUPLICATE_INVOICE > MISSING_PO > TAX_DISCREPANCY
        _make_inv("INV-SEED", row_number=3, po_id="PO-MISSING", vendor_id="V-PREC-DUP", invoiced_qty="1", unit_price="10000000", ppn_amount="0", net_payable="10000000"),
        # 2) MISSING_GR > PRICE_VARIANCE > TAX_DISCREPANCY
        _make_inv("INV-MGR-PRC-TAX", row_number=4, po_id="PO-PREC-1", vendor_id="V-PREC-MGR", invoiced_qty="10", unit_price="12000000", ppn_amount="0", net_payable="120000000"),
        # 3) QTY_VARIANCE > PRICE_VARIANCE > TAX_DISCREPANCY
        _make_inv("INV-QTY-PRC-TAX", row_number=5, po_id="PO-PREC-2", vendor_id="V-PREC-QTY", invoiced_qty="8", unit_price="12000000", ppn_amount="0", net_payable="96000000"),
        # 4) PRICE_VARIANCE > TAX_DISCREPANCY
        _make_inv("INV-PRC-TAX", row_number=6, po_id="PO-PREC-3", vendor_id="V-PREC-PRC", invoiced_qty="5", unit_price="12000000", ppn_amount="0", net_payable="60000000"),
    ]

    results, _ = reconcile_ap_three_way(
        [po_no_gr, po_qty_gr, po_prc_gr], [gr_qty, gr_prc], invs, _fx_table(), bundled_rules
    )
    assert results[0].status == "MISSING_PO"
    assert results[0].secondary_flags == ["TAX_DISCREPANCY"]

    assert results[1].status == "DUPLICATE_INVOICE"
    assert results[1].secondary_flags == ["MISSING_PO", "TAX_DISCREPANCY"]

    assert results[2].status == "MISSING_GR"
    assert results[2].secondary_flags == ["PRICE_VARIANCE", "TAX_DISCREPANCY"]

    assert results[3].status == "QTY_VARIANCE"
    assert results[3].secondary_flags == ["PRICE_VARIANCE", "TAX_DISCREPANCY"]

    assert results[4].status == "PRICE_VARIANCE"
    assert results[4].secondary_flags == ["TAX_DISCREPANCY"]


def test_split_po_alert_secondary_compliance_check(bundled_rules: RulesConfig) -> None:
    # 3 sub-threshold invoices (< 100M each) for same vendor/CC/WBS within 7 days summing to 114M
    pos = [
        _make_po("PO-S1", vendor_id="V-SPLIT", po_qty="1", unit_price="38000000", cost_center="CC-2001", wbs_code="WBS-SP"),
        _make_po("PO-S2", vendor_id="V-SPLIT", po_qty="1", unit_price="37000000", cost_center="CC-2001", wbs_code="WBS-SP"),
        _make_po("PO-S3", vendor_id="V-SPLIT", po_qty="1", unit_price="39000000", cost_center="CC-2001", wbs_code="WBS-SP"),
        # Separate vendor outside 7-day window -> must NOT trigger
        _make_po("PO-OK1", vendor_id="V-SAFE", po_qty="1", unit_price="60000000", cost_center="CC-2001", wbs_code="WBS-OK"),
        _make_po("PO-OK2", vendor_id="V-SAFE", po_qty="1", unit_price="60000000", cost_center="CC-2001", wbs_code="WBS-OK"),
    ]
    grs = [_make_gr(f"GR-{i}", po.po_id, "1") for i, po in enumerate(pos, start=1)]
    invs = [
        _make_inv("INV-S1", row_number=2, po_id="PO-S1", vendor_id="V-SPLIT", invoice_date=date(2026, 11, 2), invoiced_qty="1", unit_price="38000000", cost_center="CC-2001", wbs_code="WBS-SP"),
        _make_inv("INV-S2", row_number=3, po_id="PO-S2", vendor_id="V-SPLIT", invoice_date=date(2026, 11, 5), invoiced_qty="1", unit_price="37000000", cost_center="CC-2001", wbs_code="WBS-SP"),
        _make_inv("INV-S3", row_number=4, po_id="PO-S3", vendor_id="V-SPLIT", invoice_date=date(2026, 11, 9), invoiced_qty="1", unit_price="39000000", cost_center="CC-2001", wbs_code="WBS-SP"),
        _make_inv("INV-OK1", row_number=5, po_id="PO-OK1", vendor_id="V-SAFE", invoice_date=date(2026, 11, 1), invoiced_qty="1", unit_price="60000000", cost_center="CC-2001", wbs_code="WBS-OK"),
        _make_inv("INV-OK2", row_number=6, po_id="PO-OK2", vendor_id="V-SAFE", invoice_date=date(2026, 11, 20), invoiced_qty="1", unit_price="60000000", cost_center="CC-2001", wbs_code="WBS-OK"),
    ]

    results, exceptions = reconcile_ap_three_way(pos, grs, invs, _fx_table(), bundled_rules)
    assert all(r.status == "MATCHED_EXACT" for r in results)

    split_excs = [e for e in exceptions if e.exception_type == "SPLIT_PO_ALERT"]
    assert len(split_excs) == 1
    assert split_excs[0].severity == "CRITICAL"
    assert split_excs[0].exposure_idr == Decimal("114000000")
    for res in results[:3]:
        assert "SPLIT_PO_ALERT" in res.secondary_flags
    for res in results[3:]:
        assert "SPLIT_PO_ALERT" not in res.secondary_flags


def test_bundled_dataset_covers_all_ap_statuses_and_partial_deliveries() -> None:
    ds = validate_and_load_dataset(DATA_DIR)
    results, exceptions = reconcile_ap_three_way(
        ds.purchase_orders, ds.goods_receipts, ds.vendor_invoices, ds.fx_rates, ds.rules
    )

    assert len(results) == len(ds.vendor_invoices)
    statuses = {r.status for r in results}
    required_statuses = {
        "MATCHED_EXACT",
        "MATCHED_WITHIN_TOLERANCE",
        "DUPLICATE_INVOICE",
        "MISSING_PO",
        "MISSING_GR",
        "QTY_VARIANCE",
        "PRICE_VARIANCE",
        "TAX_DISCREPANCY",
    }
    assert required_statuses.issubset(statuses)

    partial_matches = [
        r for r in results if r.is_partial_delivery and r.status in ("MATCHED_EXACT", "MATCHED_WITHIN_TOLERANCE")
    ]
    assert len(partial_matches) >= 1
    assert any(e.exception_type == "SPLIT_PO_ALERT" for e in exceptions)
