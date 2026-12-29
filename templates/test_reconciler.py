#!/usr/bin/env python3
"""
Automated self-test suite for EU Multi-Gateway & DATEV Reconciliation Engine (v2.1).
Zero external dependencies (Python 3.9+ stdlib unittest).

Run:
    python test_reconciler.py
"""

from __future__ import annotations

import csv
import pathlib
import tempfile
import unittest
from decimal import Decimal

from reconcile_eu_gateways import extract_vat, parse_decimal, reconcile_gateways


class TestEUGatewayDATEVReconciler(unittest.TestCase):
    def test_decimal_cent_exact_parsing(self) -> None:
        self.assertEqual(parse_decimal("0.10") + parse_decimal("0.20"), Decimal("0.30"))
        self.assertEqual(parse_decimal("1.250,50 €"), Decimal("1250.50"))
        self.assertEqual(parse_decimal("€1.250,50"), Decimal("1250.50"))
        self.assertEqual(parse_decimal("-45,25 €"), Decimal("-45.25"))
        self.assertEqual(parse_decimal("14,50-"), Decimal("-14.50"))
        self.assertEqual(parse_decimal("(120.00)"), Decimal("-120.00"))
        net, vat = extract_vat(Decimal("119.00"), Decimal("19"))
        self.assertEqual(net, Decimal("100.00"))
        self.assertEqual(vat, Decimal("19.00"))

    def test_standard_backward_compatibility_multi_row_and_suspense(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            orders = tdp / "orders.csv"
            orders.write_text(
                "order_id;order_date;gateway;order_total;status\n"
                "ORD-1;2026-11-09;Mollie;\"200,00 €\";paid\n"
                "ORD-2;2026-11-10;Klarna;\"150,00 €\";refunded\n",
                encoding="utf-8",
            )
            payouts = tdp / "payouts.csv"
            payouts.write_text(
                "order_id;settled_gross;gateway_fee;fx_slippage\n"
                "ORD-1;\"120,00 €\";\"2,00 €\";\"0,00 €\"\n"
                "ORD-1;\"80,00 €\";\"1,50 €\";\"0,00 €\"\n"
                "ORD-2;\"150,00 €\";\"4,50 €\";\"0,00 €\"\n",
                encoding="utf-8",
            )
            out = tdp / "out"
            s = reconcile_gateways(orders, payouts, "EUR", out)
            self.assertEqual(s["matched_clean"], 1)
            self.assertEqual(s["total_discrepancies"], 1)
            self.assertAlmostEqual(float(s["total_variance_flagged"]), 145.50, places=2)
            with (out / "xero_exact_datev_journal.csv").open("r", encoding="utf-8") as f:
                jrows = {row["reference"]: row for row in csv.DictReader(f)}
            self.assertEqual(jrows["ORD-1"]["gross_sales"], "200.00")
            self.assertEqual(jrows["ORD-1"]["account_code"], "4000-ECOM-SALES")
            self.assertEqual(jrows["ORD-2"]["account_code"], "2999-SUSPENSE-REVIEW")

    def test_v21_datev_close_controls_belegfeld1_leistungsdatum_and_adjustment_of(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            orders = tdp / "eu_orders.csv"
            orders.write_text(
                "order_id;order_date;gateway;order_total;status\n"
                "DE-1001;2026-12-30;Klarna;\"119,00 €\";paid\n"
                "DE-1002;2026-12-30;Mollie;\"238,02 €\";paid\n"
                "DE-1003;2026-12-30;Stripe;\"119,00 €\";refunded\n",
                encoding="utf-8",
            )
            # Dec 31 fee invoice settled Jan 2 -> fee_vat must post to 2026-12-31 (Leistungsdatum)!
            payouts = tdp / "eu_payouts.csv"
            payouts.write_text(
                "payout_id;transaction_id;type;settlement_date;provider_invoice_date;order_id;settled_gross;gateway_fee;fee_vat;fx_slippage\n"
                "PO-9001;TX-1;charge;2027-01-02;2026-12-31;DE-1001;\"119,00 €\";\"3,00 €\";\"0,57 €\";\"0,00 €\"\n"
                "PO-9001;TX-1;charge;2027-01-02;2026-12-31;DE-1001;\"119,00 €\";\"3,00 €\";\"0,57 €\";\"0,00 €\"\n"
                "PO-9001;TX-2;charge;2027-01-02;2026-12-31;DE-1002;\"238,00 €\";\"4,00 €\";\"0,76 €\";\"1,20 €\"\n"
                "PO-9001;TX-SUM;payout;2027-01-02;2026-12-31;;\"347,47 €\";\"0,00 €\";\"0,00 €\";\"0,00 €\"\n"
                "PO-9002;TX-3;refund;2027-01-03;2027-01-03;DE-1003;\"-119,00 €\";\"0,00 €\";\"0,00 €\";\"0,00 €\"\n"
                "PO-9002;TX-SUM2;payout;2027-01-03;2027-01-03;;\"-119,00 €\";\"0,00 €\";\"0,00 €\";\"0,00 €\"\n"
                ";TX-4;charge;2027-01-03;2027-01-03;DE-9999;\"50,00 €\";\"1,00 €\";\"0,00 €\";\"0,00 €\"\n",
                encoding="utf-8",
            )
            state_file = tdp / "state.json"
            out1 = tdp / "out_skr03"
            s1 = reconcile_gateways(orders, payouts, "EUR", out1, chart_of_accounts="skr03", vat_rate_pct=19.0, state_file=state_file)
            self.assertEqual(s1["version"], "2.1")
            self.assertEqual(s1["clearing_account"], "1460")
            self.assertEqual(s1["belegfeld_1_unique"], True)
            self.assertEqual(s1["matched_clean"], 3)
            self.assertEqual(s1["negative_clawbacks"], 1)
            self.assertEqual(s1["total_discrepancies"], 2)
            self.assertAlmostEqual(float(s1["total_vat_payable"]), 38.00, places=2)
            self.assertAlmostEqual(float(s1["total_reclaimable_fee_vat"]), 1.33, places=2)

            # Verify Belegfeld 1 <= 12 chars & provider_invoice_date on 1576 Vorsteuer line
            with (out1 / "datev_clearing_journal.csv").open("r", encoding="utf-8") as f:
                dlines = list(csv.DictReader(f))
            fee_vat_lines = [ln for ln in dlines if ln["contra_account"] == "1576"]
            self.assertEqual(len(fee_vat_lines), 2)
            for ln in fee_vat_lines:
                self.assertEqual(ln["buchungsdatum"], "2026-12-31")
                self.assertEqual(len(ln["belegfeld_1"]), 12)

            # Round-trip check: read written journal back and confirm exact net bank total
            with (out1 / "xero_exact_datev_journal.csv").open("r", encoding="utf-8") as f:
                rt_rows = list(csv.DictReader(f))
            rt_net = sum(parse_decimal(r["net_bank_deposit"]) for r in rt_rows)
            self.assertEqual(rt_net, Decimal(str(s1["total_net_settled"])).quantize(Decimal("0.01")))

            # Exact rerun skips 3/3
            out2 = tdp / "out_rerun"
            s2 = reconcile_gateways(orders, payouts, "EUR", out2, chart_of_accounts="skr03", vat_rate_pct=19.0, state_file=state_file)
            self.assertEqual(s2["skipped_idempotent"], 3)
            self.assertEqual(s2["adjustments_posted"], 0)

            # Retro fee adjustment on DE-1001 (same payout_id + tx_id, changed fee 3,00 -> 3,50) -> adjustment_of!
            payouts_adj = tdp / "eu_payouts_adj.csv"
            payouts_adj.write_text(
                "payout_id;transaction_id;type;settlement_date;provider_invoice_date;order_id;settled_gross;gateway_fee;fee_vat;fx_slippage\n"
                "PO-9001;TX-1;charge;2027-01-02;2026-12-31;DE-1001;\"119,00 €\";\"3,50 €\";\"0,67 €\";\"0,00 €\"\n",
                encoding="utf-8",
            )
            out3 = tdp / "out_adj"
            s3 = reconcile_gateways(orders, payouts_adj, "EUR", out3, chart_of_accounts="skr03", vat_rate_pct=19.0, state_file=state_file)
            self.assertEqual(s3["adjustments_posted"], 1)
            with (out3 / "xero_exact_datev_journal.csv").open("r", encoding="utf-8") as f:
                adj_rows = list(csv.DictReader(f))
            self.assertEqual(adj_rows[0]["adjustment_of"], "PO-9001:TX-1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
