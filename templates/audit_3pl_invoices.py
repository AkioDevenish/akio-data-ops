#!/usr/bin/env python3
"""
3PL and Shipping Carrier Overcharge Auditor (v1.1)
Zero external dependencies (Python 3.9+ stdlib only).

Matches Shopify fulfillment records against DHL, DPD, PostNL, or UPS invoices
(comma or semicolon delimited, US or EU currency formats) to flag dimensional-weight
overcharges, duplicate tracking bills, unexpected surcharges, and lost/late parcel claims.
Guarantees per-parcel claims never exceed what the carrier actually billed.
"""

from __future__ import annotations

import argparse
import csv
import json
import pathlib
import re


def detect_delimiter(sample: str) -> str:
    first_line = sample.splitlines()[0] if sample.splitlines() else ""
    try:
        dialect = csv.Sniffer().sniff(sample[:4096], delimiters=",;\t")
        if dialect.delimiter in {",", ";", "\t"}:
            return dialect.delimiter
    except csv.Error:
        pass
    counts = {d: first_line.count(d) for d in (",", ";", "\t")}
    best = max(counts, key=lambda k: counts[k])
    return best if counts[best] > 0 else ","


def read_csv_rows(path: pathlib.Path) -> list[dict[str, str]]:
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        return []
    return list(csv.DictReader(text.splitlines(), delimiter=detect_delimiter(text)))


def num(val: str | None) -> float:
    if val is None:
        return 0.0
    raw = str(val).strip()
    if not raw:
        return 0.0
    neg = raw.startswith("(") and raw.endswith(")")
    cleaned = re.sub(r"[^0-9,.\-]", "", raw)
    if not cleaned or cleaned in {"-", ".", ","}:
        return 0.0
    if cleaned.startswith("-"):
        neg = True
        cleaned = cleaned[1:]
    cleaned = cleaned.replace("-", "")
    if not cleaned:
        return 0.0

    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts) == 2 and 1 <= len(parts[1]) <= 2:
            cleaned = parts[0] + "." + parts[1]
        else:
            cleaned = cleaned.replace(",", "")
    elif cleaned.count(".") > 1:
        parts = cleaned.split(".")
        if 1 <= len(parts[-1]) <= 2:
            cleaned = "".join(parts[:-1]) + "." + parts[-1]
        else:
            cleaned = "".join(parts)

    try:
        out = float(cleaned)
    except ValueError:
        return 0.0
    return -out if neg else out


def _norm_key(k: str) -> str:
    return re.sub(r"[\s_\-]+", "_", k.strip().lower()).strip("_")


def pick(row: dict[str, str], exacts: list[str], default: str = "") -> str:
    items = [(_norm_key(k), (v or "").strip()) for k, v in row.items() if k is not None]
    for target in [_norm_key(e) for e in exacts]:
        for nk, val in items:
            if nk == target:
                return val
    return default


def audit_3pl(shipments_path: pathlib.Path, bill_path: pathlib.Path, currency: str, out_dir: pathlib.Path) -> dict[str, object]:
    sym = "€" if currency.upper() == "EUR" else "$"
    shipments: dict[str, dict[str, str]] = {}
    for r in read_csv_rows(shipments_path):
        trk = pick(r, ["tracking_number", "tracking", "awb", "parcel_number", "shipment_id"]).upper()
        if trk:
            shipments[trk] = r

    seen_trk: set[str] = set()
    claims: list[dict[str, object]] = []
    total_billed = 0.0
    total_recoverable = 0.0

    for r in read_csv_rows(bill_path):
        trk = pick(r, ["tracking_number", "tracking", "awb", "parcel_number", "shipment_id"]).upper()
        if not trk:
            continue
        carrier = pick(r, ["carrier", "shipping_company", "provider"], "Carrier") or "Carrier"
        billed_wt = num(pick(r, ["billed_weight_kg", "billed_weight", "invoice_weight_kg", "weight_kg"]))
        billed_cost = num(pick(r, ["billed_cost", "invoice_amount", "base_charge", "freight_charge", "charge"]))
        surcharge = num(pick(r, ["extra_surcharge", "surcharge", "remote_fee", "additional_fee"]))
        delivery_status = pick(r, ["delivery_status", "status", "sla_status"], "delivered").lower()
        row_billed = billed_cost + surcharge
        total_billed += row_billed

        if trk in seen_trk:
            total_recoverable += row_billed
            claims.append({
                "tracking_number": trk, "carrier": carrier, "issue": "Duplicate tracking charge",
                "expected_cost": "0.00", "billed_cost": f"{row_billed:.2f}", "claim_amount": f"{row_billed:.2f}",
                "notes": "Tracking number billed more than once on invoice",
            })
            continue
        seen_trk.add(trk)

        sh = shipments.get(trk)
        if not sh:
            total_recoverable += row_billed
            claims.append({
                "tracking_number": trk, "carrier": carrier, "issue": "Unmatched shipment",
                "expected_cost": "0.00", "billed_cost": f"{row_billed:.2f}", "claim_amount": f"{row_billed:.2f}",
                "notes": "Tracking number not found in Shopify fulfillments",
            })
            continue

        # Full SLA refund supersedes partial dim-weight or surcharge claims so claim never exceeds billed total
        if delivery_status in {"lost", "late_guaranteed"}:
            total_recoverable += row_billed
            claims.append({
                "tracking_number": trk, "carrier": carrier, "issue": f"Carrier SLA breach ({delivery_status})",
                "expected_cost": "0.00", "billed_cost": f"{row_billed:.2f}", "claim_amount": f"{row_billed:.2f}",
                "notes": "Eligible for full carrier service refund claim",
            })
            continue

        parcel_claimed = 0.0
        actual_wt = num(pick(sh, ["actual_weight_kg", "actual_weight", "weight_kg"]))
        expected_cost = num(pick(sh, ["contract_rate", "expected_cost", "quoted_rate"]))
        if actual_wt > 0 and billed_wt > actual_wt * 1.15 and billed_cost > expected_cost:
            over = min(billed_cost - expected_cost, max(0.0, row_billed - parcel_claimed))
            if over > 0:
                parcel_claimed += over
                total_recoverable += over
                claims.append({
                    "tracking_number": trk, "carrier": carrier, "issue": "Dim-weight overcharge",
                    "expected_cost": f"{expected_cost:.2f}", "billed_cost": f"{billed_cost:.2f}", "claim_amount": f"{over:.2f}",
                    "notes": f"Billed {billed_wt:.2f}kg vs actual {actual_wt:.2f}kg",
                })

        if surcharge > 0 and pick(sh, ["is_remote_zone", "remote_zone"], "no").lower() != "yes":
            surcharge_claim = min(surcharge, max(0.0, row_billed - parcel_claimed))
            if surcharge_claim > 0:
                parcel_claimed += surcharge_claim
                total_recoverable += surcharge_claim
                claims.append({
                    "tracking_number": trk, "carrier": carrier, "issue": "Invalid remote/residential surcharge",
                    "expected_cost": "0.00", "billed_cost": f"{surcharge:.2f}", "claim_amount": f"{surcharge_claim:.2f}",
                    "notes": "Standard metro zone billed remote/residential fee",
                })

    out_dir.mkdir(parents=True, exist_ok=True)
    claim_csv = out_dir / "carrier_dispute_claim.csv"
    with claim_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["tracking_number", "carrier", "issue", "expected_cost", "billed_cost", "claim_amount", "notes"])
        w.writeheader()
        w.writerows(claims)

    summary = {
        "currency": currency.upper(),
        "currency_symbol": sym,
        "shipments_checked": len(seen_trk),
        "total_billed": round(total_billed, 2),
        "disputes_flagged": len(claims),
        "total_recoverable_claims": round(total_recoverable, 2),
        "overcharge_rate_pct": round((total_recoverable / total_billed * 100.0) if total_billed > 0 else 0.0, 1),
        "claim_csv": str(claim_csv),
    }
    (out_dir / "overcharge_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> None:
    p = argparse.ArgumentParser(description="Audit 3PL / carrier invoices against Shopify shipments.")
    p.add_argument("--shipments", required=True, type=pathlib.Path)
    p.add_argument("--carrier-bill", required=True, type=pathlib.Path)
    p.add_argument("--currency", default="EUR", choices=["EUR", "USD"])
    p.add_argument("--out-dir", required=True, type=pathlib.Path)
    args = p.parse_args()
    print(json.dumps(audit_3pl(args.shipments, args.carrier_bill, args.currency, args.out_dir), indent=2))


if __name__ == "__main__":
    main()
