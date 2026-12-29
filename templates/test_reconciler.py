#!/usr/bin/env python3
"""
Automated self-test suite for EU Multi-Gateway & DATEV Reconciliation Engine (v2.0).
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

    def test_datev_skr03_skr04_vat_fee_vat_clawback_assertions_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            orders = tdp / "eu_orders.csv"
            orders.write_text(
                "order_id;order_date;gateway;order_total;status\n"
                "DE-1001;2026-12-01;Klarna;\"119,00 €\";paid\n"
                "DE-1002;2026-12-02;Mollie;\"238,02 €\";paid\n"
                "DE-1003;2026-12-03;Stripe;\"119,00 €\";refunded\n",
                encoding="utf-8",
            )
            # Includes: payout summary row (excluded by type), 0.02 rounding tolerance on DE-1002,
            # negative clawback on DE-1003, duplicate tx_id, and missing payout_id assertion
            payouts = tdp / "eu_payouts.csv"
            payouts.write_text(
                "payout_id;transaction_id;type;settlement_date;order_id;settled_gross;gateway_fee;fee_vat;fx_slippage\n"
                "PO-9001;TX-1;charge;2026-12-05;DE-1001;\"119,00 €\";\"3,00 €\";\"0,57 €\";\"0,00 €\"\n"
                "PO-9001;TX-1;charge;2026-12-05;DE-1001;\"119,00 €\";\"3,00 €\";\"0,57 €\";\"0,00 €\"\n"
                "PO-9001;TX-2;charge;2026-12-05;DE-1002;\"238,00 €\";\"4,00 €\";\"0,76 €\";\"1,20 €\"\n"
                "PO-9001;TX-SUM;payout;2026-12-05;;\"347,47 €\";\"0,00 €\";\"0,00 €\";\"0,00 €\"\n"
                "PO-9002;TX-3;refund;2026-12-06;DE-1003;\"-119,00 €\";\"0,00 €\";\"0,00 €\";\"0,00 €\"\n"
                "PO-9002;TX-SUM2;payout;2026-12-06;;\"-119,00 €\";\"0,00 €\";\"0,00 €\";\"0,00 €\"\n"
                ";TX-4;charge;2026-12-06;DE-9999;\"50,00 €\";\"1,00 €\";\"0,00 €\";\"0,00 €\"\n",
                encoding="utf-8",
            )
            state_file = tdp / "state.json"
            out1 = tdp / "out_skr03"
            s1 = reconcile_gateways(
                orders,
                payouts,
                "EUR",
                out1,
                chart_of_accounts="skr03",
                vat_rate_pct=19.0,
                state_file=state_file,
            )
            self.assertEqual(s1["clearing_account"], "1460")
            self.assertEqual(s1["matched_clean"], 3)
            self.assertEqual(s1["negative_clawbacks"], 1)
            self.assertEqual(s1["skipped_idempotent"], 0)
            # Duplicate TX-1 + missing payout_id TX-4 caught as 2 discrepancies
            self.assertEqual(s1["total_discrepancies"], 2)
            # DE-1001 (+19 VAT) + DE-1002 (+38 VAT) + DE-1003 (-19 VAT) = +38.00 net VAT payable
            self.assertAlmostEqual(float(s1["total_vat_payable"]), 38.00, places=2)
            # Reclaimable fee_vat = 0.57 + 0.76 = 1.33
            self.assertAlmostEqual(float(s1["total_reclaimable_fee_vat"]), 1.33, places=2)
            # Rounding tolerance 0.02 captured on DE-1002
            self.assertAlmostEqual(float(s1["total_rounding_adj"]), 0.02, places=2)

            with (out1 / "xero_exact_datev_journal.csv").open("r", encoding="utf-8") as f:
                j1 = {row["reference"]: row for row in csv.DictReader(f)}
            self.assertEqual(j1["DE-1001"]["clearing_account"], "1460")
            self.assertEqual(j1["DE-1001"]["account_code"], "8400")
            self.assertEqual(j1["DE-1001"]["net_sales_ex_vat"], "100.00")
            self.assertEqual(j1["DE-1001"]["vat_payable"], "19.00")
            self.assertEqual(j1["DE-1001"]["fee_vat"], "0.57")
            self.assertEqual(j1["DE-1001"]["belegdatum"], "2026-12-01")
            self.assertEqual(j1["DE-1001"]["buchungsdatum"], "2026-12-05")

            # Verify SKR04 mapping (1360 Geldtransit / 4400 Sales)
            out_skr04 = tdp / "out_skr04"
            s_skr04 = reconcile_gateways(orders, payouts, "EUR", out_skr04, chart_of_accounts="skr04", vat_rate_pct=19.0)
            self.assertEqual(s_skr04["clearing_account"], "1360")

            # Verify idempotent rerun skips 100% of already-posted entries
            out2 = tdp / "out_rerun"
            s2 = reconcile_gateways(
                orders,
                payouts,
                "EUR",
                out2,
                chart_of_accounts="skr03",
                vat_rate_pct=19.0,
                state_file=state_file,
            )
            self.assertEqual(s2["skipped_idempotent"], 3)
            with (out2 / "xero_exact_datev_journal.csv").open("r", encoding="utf-8") as f:
                self.assertEqual(len(list(csv.DictReader(f))), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
