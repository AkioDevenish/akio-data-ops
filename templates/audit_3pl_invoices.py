#!/usr/bin/env python3
"""
3PL and Shipping Carrier Overcharge Auditor (v1.2)
Zero external dependencies (Python 3.9+ stdlib only).

Matches Shopify fulfillment records against DHL, DPD, PostNL, or UPS invoices
(comma or semicolon delimited, US or EU currency formats). Production controls:
  1. Cent-exact Decimal parsing returning None on blank cells (handles trailing
     minus 14,50-, parentheses (14,50), and EU thousands-only dots 1.234)
  2. Volumetric weight checks max(actual + tare, L*W*H/divisor) using carrier
     divisors (DHL/UPS/PostNL 5000, DPD 4000), falling back to 15% tolerance
  3. Line-level deduplication on (carrier, invoice_no, awb, charge_code) with
     credit-note netting before claiming (falls back to AWB dedupe on simple CSVs)
  4. Net-of-VAT claim export, currency column, carrier SLA claim_deadline clock,
     delivered-status exclusion guard, stateful --state-file idempotency, and
     explicit per-AWB claim-sum <= billed assertion
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import pathlib
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

ZERO = Decimal("0.00")
QUANT = Decimal("0.01")

CARRIER_DIVISORS: dict[str, Decimal] = {
    "dhl": Decimal("5000"),
    "ups": Decimal("5000"),
    "dpd": Decimal("4000"),
    "postnl": Decimal("5000"),
}


def q2(val: Decimal) -> Decimal:
    return val.quantize(QUANT, rounding=ROUND_HALF_UP)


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


def read_csv_rows(path: pathlib.Path) -> tuple[list[dict[str, str]], list[str]]:
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        return [], []
    reader = csv.DictReader(text.splitlines(), delimiter=detect_delimiter(text))
    headers = [h or "" for h in (reader.fieldnames or [])]
    return list(reader), headers


def parse_money(val: str | None) -> Decimal | None:
    if val is None:
        return None
    raw = str(val).strip()
    if not raw:
        return None
    neg = (raw.startswith("(") and raw.endswith(")")) or raw.endswith("-")
    cleaned = re.sub(r"[^0-9,.\-]", "", raw)
    if not cleaned or cleaned in {"-", ".", ","}:
        return None
    if cleaned.startswith("-"):
        neg = True
        cleaned = cleaned[1:]
    cleaned = cleaned.replace("-", "")
    if not cleaned:
        return None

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
    elif "." in cleaned:
        parts = cleaned.split(".")
        if len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) >= 1:
            # EU thousands-only money string e.g. 1.234 -> 1234
            cleaned = parts[0] + parts[1]
        elif len(parts) > 2:
            if 1 <= len(parts[-1]) <= 2:
                cleaned = "".join(parts[:-1]) + "." + parts[-1]
            else:
                cleaned = "".join(parts)

    try:
        out = Decimal(cleaned)
    except InvalidOperation:
        return None
    return -out if neg else out


def parse_weight(val: str | None) -> Decimal | None:
    if val is None:
        return None
    raw = str(val).strip()
    if not raw:
        return None
    cleaned = re.sub(r"[^0-9,.\-]", "", raw)
    if not cleaned or cleaned in {"-", ".", ","}:
        return None
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".") if cleaned.rfind(",") > cleaned.rfind(".") else cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def parse_date(raw: str | None) -> dt.date | None:
    s = (raw or "").strip()
    m = re.match(r"^(\d{4})[/\-](\d{1,2})[/\-](\d{1,2})", s)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def num(val: str | None) -> float:
    d = parse_money(val)
    return float(d) if d is not None else 0.0


def _norm_key(k: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", k.strip().lower()).strip("_")


def pick(row: dict[str, str], exacts: list[str], default: str = "") -> str:
    items = [(_norm_key(k), (v or "").strip()) for k, v in row.items() if k is not None]
    for target in [_norm_key(e) for e in exacts]:
        for nk, val in items:
            if nk == target:
                return val
    return default


def carrier_divisor(carrier: str) -> Decimal:
    cl = carrier.lower()
    for key, div in CARRIER_DIVISORS.items():
        if key in cl:
            return div
    return Decimal("5000")


def audit_3pl(
    shipments_path: pathlib.Path,
    bill_path: pathlib.Path,
    currency: str,
    out_dir: pathlib.Path,
    state_file: pathlib.Path | None = None,
) -> dict[str, object]:
    sym = "€" if currency.upper() == "EUR" else "$"
    curr = currency.upper()

    claimed_hashes: set[str] = set()
    if state_file and state_file.exists():
        try:
            claimed_hashes = set(json.loads(state_file.read_text(encoding="utf-8")).get("claimed_hashes", []))
        except (ValueError, OSError):
            claimed_hashes = set()

    ship_rows, _ = read_csv_rows(shipments_path)
    shipments: dict[str, dict[str, str]] = {}
    for r in ship_rows:
        trk = pick(r, ["tracking_number", "tracking", "awb", "parcel_number", "shipment_id"]).upper()
        if trk:
            shipments[trk] = r

    bill_rows, bill_headers = read_csv_rows(bill_path)
    norm_b_headers = {_norm_key(h) for h in bill_headers}
    has_charge_code = bool(norm_b_headers & {"charge_code", "line_type", "fee_code"})

    # Track delivered status across rows so late-delivered parcels are never claimed as lost
    delivered_awbs: set[str] = set()
    for r in bill_rows:
        trk = pick(r, ["tracking_number", "tracking", "awb", "parcel_number", "shipment_id"]).upper()
        st = pick(r, ["delivery_status", "status", "sla_status"], "delivered").lower()
        if trk and st == "delivered":
            delivered_awbs.add(trk)

    claims: list[dict[str, str]] = []
    total_billed = ZERO
    total_recoverable = ZERO
    skipped_idempotent = 0
    new_hashes: set[str] = set()
    billed_per_awb: dict[str, Decimal] = defaultdict(lambda: ZERO)
    claimed_per_awb: dict[str, Decimal] = defaultdict(lambda: ZERO)

    def register_claim(inv_no: str, trk: str, carrier: str, code: str, issue: str, exp: Decimal, bill_amt: Decimal, claim_amt: Decimal, notes: str, deadline: str = "") -> None:
        nonlocal total_recoverable, skipped_idempotent
        h = hashlib.sha256(f"{inv_no}|{trk}|{code}|{issue}|{claim_amt:.2f}".encode("utf-8")).hexdigest()[:16]
        if h in claimed_hashes:
            skipped_idempotent += 1
            return
        new_hashes.add(h)
        claimed_per_awb[trk] = q2(claimed_per_awb[trk] + claim_amt)
        total_recoverable = q2(total_recoverable + claim_amt)
        claims.append({
            "tracking_number": trk,
            "carrier": carrier,
            "currency": curr,
            "issue": issue,
            "expected_cost": f"{exp:.2f}",
            "billed_cost": f"{bill_amt:.2f}",
            "claim_amount": f"{claim_amt:.2f}",
            "claim_deadline": deadline,
            "notes": notes,
        })

    if has_charge_code:
        # Line-level deduplication + credit-note netting on (carrier, invoice_no, awb, charge_code)
        grouped: dict[tuple[str, str, str, str], list[dict[str, str]]] = defaultdict(list)
        for r in bill_rows:
            trk = pick(r, ["tracking_number", "tracking", "awb", "parcel_number", "shipment_id"]).upper()
            if not trk:
                continue
            carrier = pick(r, ["carrier", "shipping_company", "provider"], "Carrier") or "Carrier"
            inv_no = pick(r, ["invoice_no", "invoice_number", "statement_id"], "INV")
            code = pick(r, ["charge_code", "line_type", "fee_code"], "BASE").upper()
            grouped[(carrier, inv_no, trk, code)].append(r)

        awbs_seen: set[str] = set()
        for (carrier, inv_no, trk, code), rows in grouped.items():
            awbs_seen.add(trk)
            net_sum = ZERO
            pos_rows = 0
            for r in rows:
                amt = parse_money(pick(r, ["amount_net", "billed_net", "billed_cost", "invoice_amount", "charge"]))
                if amt is None:
                    continue
                net_sum = q2(net_sum + amt)
                if amt > ZERO:
                    pos_rows += 1
            if net_sum <= ZERO:
                # Netted out by carrier credit note -> nothing to claim
                continue
            total_billed = q2(total_billed + net_sum)
            billed_per_awb[trk] = q2(billed_per_awb[trk] + net_sum)

            # Duplicate positive charge lines for the exact same (carrier, inv, awb, charge_code) after netting
            if pos_rows > 1 and len(rows) == pos_rows:
                first_amt = parse_money(pick(rows[0], ["amount_net", "billed_net", "billed_cost", "invoice_amount", "charge"])) or ZERO
                dup_amt = q2(net_sum - first_amt)
                if dup_amt > ZERO:
                    register_claim(inv_no, trk, carrier, code, f"Duplicate {code} charge line", first_amt, net_sum, dup_amt, "Same charge_code billed multiple times without offsetting credit note")

            sh = shipments.get(trk)
            if not sh:
                register_claim(inv_no, trk, carrier, code, "Unmatched shipment", ZERO, net_sum, net_sum, "Tracking number not found in Shopify fulfillments")
                continue

            if code in {"REMOTE", "RESIDENTIAL"} and pick(sh, ["is_remote_zone", "remote_zone"], "no").lower() != "yes":
                register_claim(inv_no, trk, carrier, code, "Invalid remote/residential surcharge", ZERO, net_sum, net_sum, "Standard metro zone billed remote/residential fee")
        shipments_checked = len(awbs_seen)
    else:
        seen_trk: set[str] = set()
        for r in bill_rows:
            trk = pick(r, ["tracking_number", "tracking", "awb", "parcel_number", "shipment_id"]).upper()
            if not trk:
                continue
            inv_no = pick(r, ["invoice_no", "invoice_number", "statement_id"], "INV")
            carrier = pick(r, ["carrier", "shipping_company", "provider"], "Carrier") or "Carrier"
            billed_wt = parse_weight(pick(r, ["billed_weight_kg", "billed_weight", "invoice_weight_kg", "weight_kg"]))
            billed_cost = q2(parse_money(pick(r, ["billed_net", "amount_net", "billed_cost", "invoice_amount", "base_charge", "freight_charge", "charge"])) or ZERO)
            surcharge = q2(parse_money(pick(r, ["extra_surcharge", "surcharge", "remote_fee", "additional_fee"])) or ZERO)
            delivery_status = pick(r, ["delivery_status", "status", "sla_status"], "delivered").lower()
            ship_dt = parse_date(pick(r, ["ship_date", "attempt_date", "date"]))
            row_billed = q2(billed_cost + surcharge)
            total_billed = q2(total_billed + row_billed)
            billed_per_awb[trk] = q2(billed_per_awb[trk] + row_billed)

            if trk in seen_trk:
                register_claim(inv_no, trk, carrier, "DUP", "Duplicate tracking charge", ZERO, row_billed, row_billed, "Tracking number billed more than once on invoice")
                continue
            seen_trk.add(trk)

            sh = shipments.get(trk)
            if not sh:
                register_claim(inv_no, trk, carrier, "UNMATCHED", "Unmatched shipment", ZERO, row_billed, row_billed, "Tracking number not found in Shopify fulfillments")
                continue

            if delivery_status in {"lost", "late_guaranteed"}:
                if delivery_status == "lost" and trk in delivered_awbs:
                    continue
                win_days = 30 if delivery_status == "lost" else 14
                deadline = (ship_dt + dt.timedelta(days=win_days)).isoformat() if ship_dt else ""
                register_claim(inv_no, trk, carrier, "SLA", f"Carrier SLA breach ({delivery_status})", ZERO, row_billed, row_billed, "Eligible for full net-of-VAT carrier service refund claim", deadline)
                continue

            parcel_claimed = ZERO
            actual_wt = parse_weight(pick(sh, ["actual_weight_kg", "actual_weight", "weight_kg"]))
            tare_wt = parse_weight(pick(sh, ["tare_weight_kg", "packaging_weight_kg"])) or Decimal("0")
            l_cm = parse_weight(pick(sh, ["length_cm"]))
            w_cm = parse_weight(pick(sh, ["width_cm"]))
            h_cm = parse_weight(pick(sh, ["height_cm"]))
            expected_cost = q2(parse_money(pick(sh, ["contract_rate", "expected_cost", "quoted_rate"])) or ZERO)

            dim_overcharge = False
            dim_note = ""
            if billed_wt is not None and actual_wt is not None and actual_wt > Decimal("0") and billed_cost > expected_cost:
                if l_cm is not None and w_cm is not None and h_cm is not None:
                    vol_wt = (l_cm * w_cm * h_cm) / carrier_divisor(carrier)
                    exp_wt = max(actual_wt + tare_wt, vol_wt)
                    if billed_wt > exp_wt:
                        dim_overcharge = True
                        dim_note = f"Billed {billed_wt:.2f}kg vs expected volumetric/actual {exp_wt:.2f}kg"
                elif billed_wt > actual_wt * Decimal("1.15"):
                    dim_overcharge = True
                    dim_note = f"Billed {billed_wt:.2f}kg vs actual {actual_wt:.2f}kg"

            if dim_overcharge:
                over = q2(min(billed_cost - expected_cost, max(ZERO, row_billed - parcel_claimed)))
                if over > ZERO:
                    parcel_claimed = q2(parcel_claimed + over)
                    register_claim(inv_no, trk, carrier, "DIM", "Dim-weight overcharge", expected_cost, billed_cost, over, dim_note)

            if surcharge > ZERO and pick(sh, ["is_remote_zone", "remote_zone"], "no").lower() != "yes":
                surcharge_claim = q2(min(surcharge, max(ZERO, row_billed - parcel_claimed)))
                if surcharge_claim > ZERO:
                    parcel_claimed = q2(parcel_claimed + surcharge_claim)
                    register_claim(inv_no, trk, carrier, "REMOTE", "Invalid remote/residential surcharge", ZERO, surcharge, surcharge_claim, "Standard metro zone billed remote/residential fee")
        shipments_checked = len(seen_trk)

    # Explicit invariant assertion: per-AWB claimed total NEVER exceeds billed total
    for trk, c_amt in claimed_per_awb.items():
        if c_amt > billed_per_awb[trk] + QUANT:
            raise AssertionError(f"Per-AWB claim cap violated for {trk}: claimed {c_amt} > billed {billed_per_awb[trk]}")

    out_dir.mkdir(parents=True, exist_ok=True)
    claim_csv = out_dir / "carrier_dispute_claim.csv"
    with claim_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["tracking_number", "carrier", "currency", "issue", "expected_cost", "billed_cost", "claim_amount", "claim_deadline", "notes"])
        w.writeheader()
        w.writerows(claims)

    if state_file:
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({"claimed_hashes": sorted(claimed_hashes | new_hashes)}, indent=2) + "\n", encoding="utf-8")

    rate_pct = float(q2((total_recoverable / total_billed * Decimal("100")))) if total_billed > ZERO else 0.0
    summary = {
        "version": "1.2",
        "currency": curr,
        "currency_symbol": sym,
        "shipments_checked": shipments_checked,
        "total_billed": float(total_billed),
        "disputes_flagged": len(claims),
        "skipped_idempotent": skipped_idempotent,
        "total_recoverable_claims": float(total_recoverable),
        "overcharge_rate_pct": round(rate_pct, 1),
        "per_awb_cap_asserted": True,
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
    p.add_argument("--state-file", default=None, type=pathlib.Path)
    args = p.parse_args()
    print(json.dumps(audit_3pl(args.shipments, args.carrier_bill, args.currency, args.out_dir, state_file=args.state_file), indent=2))


if __name__ == "__main__":
    main()
