#!/usr/bin/env python3
"""
Automated self-test suite for 3PL & Carrier Overcharge Auditor (v1.1).
Zero external dependencies (Python 3.9+ stdlib unittest).

Run:
    python test_3pl_auditor.py
"""

from __future__ import annotations

import csv
import pathlib
import tempfile
import unittest

from audit_3pl_invoices import audit_3pl, num


class Test3PLCarrierAuditor(unittest.TestCase):
    def test_eu_and_us_money_parsing(self) -> None:
        self.assertAlmostEqual(num("14,00 €"), 14.00)
        self.assertAlmostEqual(num("1.250,50 €"), 1250.50)
        self.assertAlmostEqual(num("$1,250.50"), 1250.50)
        self.assertAlmostEqual(num("(18.50)"), -18.50)
        self.assertAlmostEqual(num(""), 0.0)

    def test_dim_weight_duplicate_remote_unmatched_and_sla_cap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            ship = tdp / "ship.csv"
            ship.write_text(
                "tracking_number;actual_weight_kg;contract_rate;is_remote_zone\n"
                "DHL-001;1,0;\"8,50 €\";no\n"
                "DPD-002;0,8;\"5,20 €\";no\n"
                "PNL-003;1,5;\"6,90 €\";yes\n",
                encoding="utf-8",
            )
            bill = tdp / "bill.csv"
            bill.write_text(
                "tracking_number;carrier;billed_weight_kg;billed_cost;extra_surcharge;delivery_status\n"
                "DHL-001;DHL;3,5;\"14,00 €\";\"4,50 €\";lost\n"
                "DPD-002;DPD;2,2;\"9,20 €\";\"3,00 €\";delivered\n"
                "DPD-002;DPD;2,2;\"9,20 €\";\"0,00 €\";delivered\n"
                "PNL-003;PostNL;1,5;\"6,90 €\";\"3,50 €\";delivered\n"
                "GHOST-999;UPS;1,0;\"11,00 €\";\"0,00 €\";delivered\n"
                ";UPS;1,0;\"5,00 €\";\"0,00 €\";delivered\n",
                encoding="utf-8",
            )
            out = tdp / "out"
            s = audit_3pl(ship, bill, "EUR", out)
            # DHL-001: lost SLA breach -> capped at 18.50 (NOT double-counted!)
            # DPD-002 first row: dim-weight overcharge (9.20 - 5.20 = 4.00) + bogus remote surcharge (3.00) = 7.00
            # DPD-002 second row: duplicate tracking charge = 9.20
            # PNL-003: legitimate remote zone -> 0.00 claim
            # GHOST-999: unmatched shipment -> 11.00
            # Blank tracking row: ignored cleanly
            expected_billed = 18.50 + 12.20 + 9.20 + 10.40 + 11.00
            expected_claims = 18.50 + 4.00 + 3.00 + 9.20 + 11.00
            self.assertAlmostEqual(float(s["total_billed"]), expected_billed, places=2)
            self.assertAlmostEqual(float(s["total_recoverable_claims"]), expected_claims, places=2)
            self.assertEqual(s["disputes_flagged"], 5)

            with (out / "carrier_dispute_claim.csv").open("r", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            dhl_claims = [r for r in rows if r["tracking_number"] == "DHL-001"]
            self.assertEqual(len(dhl_claims), 1)
            self.assertEqual(dhl_claims[0]["claim_amount"], "18.50")


if __name__ == "__main__":
    unittest.main(verbosity=2)
