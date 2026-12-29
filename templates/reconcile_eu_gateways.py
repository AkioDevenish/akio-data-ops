#!/usr/bin/env python3
"""
EU Multi-Gateway & DATEV Reconciliation Engine (v2.1)
Zero external dependencies (Python 3.9+ stdlib only).

Matches Shopify order ledgers against Stripe, Klarna, Mollie, Shopify Payments,
and PayPal payouts using exact Decimal cent arithmetic. Production EU FinOps
and German DATEV controls:
  1. Decimal cent-exact math + batch completeness assertions (payout_id, unique
     transaction_id, type-based payout exclusion, negative clawbacks, provider fee sum)
  2. Unified normalized schema across Shopify, Klarna, Mollie, Stripe, and PayPal
  3. EU VAT (Umsatzsteuer) & reclaimable fee_vat dated by provider_invoice_date (Leistungsdatum)
  4. DATEV Geldtransit clearing (SKR03 1460 / SKR04 1360), Buchungsdatum vs Belegdatum,
     12-char base32 Belegfeld 1 + uniqueness assertion, separate FX loss, optional --strict-rounding
  5. Row-fingerprint idempotency via --state-file (same key + same fingerprint = skip,
     same key + changed fingerprint = adjustment_of row)
"""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import pathlib
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

ZERO = Decimal("0.00")
QUANT = Decimal("0.01")
ROUNDING_TOL = Decimal("0.05")

CHARTS: dict[str, dict[str, str]] = {
    "standard": {
        "clearing": "1090-CLEARING",
        "sales": "4000-ECOM-SALES",
        "refunds": "4050-ECOM-REFUNDS",
        "suspense": "2999-SUSPENSE-REVIEW",
        "vat_payable": "2200-VAT-PAYABLE",
        "fee_expense": "6100-GATEWAY-FEES",
        "fee_input_vat": "1576-FEE-INPUT-VAT",
        "fx_loss": "6150-FX-LOSS",
        "rounding": "6199-ROUNDING",
    },
    "skr03": {
        "clearing": "1460",
        "sales": "8400",
        "refunds": "8400",
        "suspense": "1590",
        "vat_payable": "1776",
        "fee_expense": "4970",
        "fee_input_vat": "1576",
        "fx_loss": "2150",
        "rounding": "4989",
    },
    "skr04": {
        "clearing": "1360",
        "sales": "4400",
        "refunds": "4400",
        "suspense": "1370",
        "vat_payable": "3806",
        "fee_expense": "6855",
        "fee_input_vat": "1406",
        "fx_loss": "6880",
        "rounding": "6899",
    },
}

SUMMARY_TX_TYPES = {"payout", "settlement", "disbursement", "bank_transfer"}


def q2(val: Decimal) -> Decimal:
    return val.quantize(QUANT, rounding=ROUND_HALF_UP)


def make_belegfeld_1(full_id: str) -> str:
    digest = hashlib.sha256(full_id.encode("utf-8")).digest()
    return base64.b32encode(digest).decode("ascii")[:12]


def make_fingerprint(gross: Decimal, fee: Decimal, fee_vat: Decimal, fx: Decimal, currency: str) -> str:
    raw = f"{gross:.2f}|{fee:.2f}|{fee_vat:.2f}|{fx:.2f}|{currency.upper()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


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


def parse_decimal(val: str | None) -> Decimal:
    if val is None:
        return ZERO
    raw = str(val).strip()
    if not raw:
        return ZERO
    neg = (raw.startswith("(") and raw.endswith(")")) or raw.endswith("-")
    cleaned = re.sub(r"[^0-9,.\-]", "", raw)
    if not cleaned or cleaned in {"-", ".", ","}:
        return ZERO
    if cleaned.startswith("-"):
        neg = True
        cleaned = cleaned[1:]
    cleaned = cleaned.replace("-", "")
    if not cleaned:
        return ZERO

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
        out = Decimal(cleaned)
    except InvalidOperation:
        return ZERO
    return -out if neg else out


def _norm_key(k: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", k.strip().lower()).strip("_")


def pick(row: dict[str, str], exacts: list[str], default: str = "") -> str:
    items = [(_norm_key(k), (v or "").strip()) for k, v in row.items() if k is not None]
    for target in [_norm_key(e) for e in exacts]:
        for nk, val in items:
            if nk == target:
                return val
    return default


def file_sha256(paths: list[pathlib.Path]) -> str:
    h = hashlib.sha256()
    for p in paths:
        h.update(p.read_bytes())
    return h.hexdigest()


def extract_vat(gross: Decimal, vat_rate_pct: Decimal) -> tuple[Decimal, Decimal]:
    if vat_rate_pct <= ZERO or gross == ZERO:
        return q2(gross), ZERO
    divisor = Decimal("1") + (vat_rate_pct / Decimal("100"))
    net_ex_vat = q2(gross / divisor)
    vat_amt = q2(gross - net_ex_vat)
    return net_ex_vat, vat_amt


def reconcile_gateways(
    orders_path: pathlib.Path,
    payouts_path: pathlib.Path,
    currency: str,
    out_dir: pathlib.Path,
    chart_of_accounts: str = "standard",
    vat_rate_pct: float = 0.0,
    fee_vat_pct: float = 0.0,
    state_file: pathlib.Path | None = None,
    strict_rounding: bool = False,
) -> dict[str, object]:
    chart = CHARTS[chart_of_accounts.lower()]
    vat_rate = Decimal(str(vat_rate_pct))
    fee_vat_rate = Decimal(str(fee_vat_pct))
    src_hash = file_sha256([orders_path, payouts_path])

    posted_fingerprints: dict[str, str] = {}
    if state_file and state_file.exists():
        try:
            loaded = json.loads(state_file.read_text(encoding="utf-8"))
            if isinstance(loaded.get("posted_fingerprints"), dict):
                posted_fingerprints = {str(k): str(v) for k, v in loaded["posted_fingerprints"].items()}
            for k in loaded.get("posted_keys", []):
                posted_fingerprints.setdefault(str(k), "")
        except (ValueError, OSError):
            posted_fingerprints = {}

    payout_rows, payout_headers = read_csv_rows(payouts_path)
    norm_p_headers = {_norm_key(h) for h in payout_headers}
    has_payout_id_col = bool(norm_p_headers & {"payout_id", "settlement_id", "disbursement_id", "batch_id"})
    has_tx_id_col = bool(norm_p_headers & {"transaction_id", "tx_id", "balance_transaction_id"})

    payouts_by_order: dict[str, dict[str, object]] = {}
    payout_batch_summaries: dict[str, Decimal] = {}
    payout_reported_fees: dict[str, Decimal] = {}
    payout_batch_tx_sums: dict[str, Decimal] = {}
    payout_batch_fee_sums: dict[str, Decimal] = {}
    payout_batch_tx_counts: dict[str, int] = {}
    seen_tx_ids: set[str] = set()
    discrepancies: list[dict[str, str]] = []
    variance_total = ZERO

    for r in payout_rows:
        tx_type = pick(r, ["type", "tx_type", "transaction_type"], "charge").lower()
        payout_id = pick(r, ["payout_id", "settlement_id", "disbursement_id", "batch_id"])
        tx_id = pick(r, ["transaction_id", "tx_id", "balance_transaction_id"])
        oid = pick(r, ["order_id", "name", "order_number", "reference", "id"]).upper()
        settle_date = pick(r, ["settlement_date", "payout_date", "buchungsdatum", "date"])
        prov_inv_date = pick(r, ["provider_invoice_date", "fee_invoice_date", "leistungsdatum"])

        gross = q2(parse_decimal(pick(r, ["settled_gross", "gross", "amount", "payout_gross"])))
        fee = q2(parse_decimal(pick(r, ["gateway_fee", "fee", "processing_fee"])))
        fee_vat_raw = pick(r, ["fee_vat", "input_vat", "fee_tax"])
        if fee_vat_raw:
            fee_vat = q2(parse_decimal(fee_vat_raw))
        elif fee_vat_rate > ZERO and fee > ZERO:
            fee_net, fee_vat = extract_vat(fee, fee_vat_rate)
            fee = fee_net
        else:
            fee_vat = ZERO

        fx_raw = pick(r, ["fx_slippage", "fx_fee", "currency_fee", "fx_spread"])
        presentment_amt = parse_decimal(pick(r, ["presentment_amount"]))
        ecb_rate = parse_decimal(pick(r, ["ecb_rate"]))
        if fx_raw:
            fx_spread = q2(parse_decimal(fx_raw))
        elif presentment_amt > ZERO and ecb_rate > ZERO and gross > ZERO:
            ecb_expected = q2(presentment_amt / ecb_rate)
            fx_spread = q2(max(ZERO, ecb_expected - gross))
        else:
            fx_spread = ZERO

        net_raw = pick(r, ["net", "net_payout", "settled_net"])
        tx_net = q2(parse_decimal(net_raw)) if net_raw else q2(gross - fee - fee_vat - fx_spread)

        if tx_type in SUMMARY_TX_TYPES:
            if payout_id:
                payout_batch_summaries[payout_id] = payout_batch_summaries.get(payout_id, ZERO) + tx_net
                payout_batch_tx_counts.setdefault(payout_id, 0)
                rep_fee_raw = pick(r, ["reported_payout_fee", "total_payout_fee"])
                if rep_fee_raw:
                    payout_reported_fees[payout_id] = q2(parse_decimal(rep_fee_raw))
            continue

        if has_tx_id_col and tx_id:
            if tx_id in seen_tx_ids:
                discrepancies.append({
                    "order_id": oid or tx_id,
                    "gateway": pick(r, ["gateway", "provider"], "Gateway"),
                    "issue": "Duplicate transaction_id across payout files",
                    "order_total": "0.00",
                    "settled_gross": f"{gross:.2f}",
                    "variance": f"{abs(tx_net):.2f}",
                })
                variance_total += abs(tx_net)
                continue
            seen_tx_ids.add(tx_id)

        if has_payout_id_col and not payout_id:
            discrepancies.append({
                "order_id": oid or tx_id or "UNKNOWN",
                "gateway": pick(r, ["gateway", "provider"], "Gateway"),
                "issue": "Settled transaction missing payout_id",
                "order_total": "0.00",
                "settled_gross": f"{gross:.2f}",
                "variance": f"{abs(tx_net):.2f}",
            })
            variance_total += abs(tx_net)
            continue

        if payout_id:
            payout_batch_tx_sums[payout_id] = payout_batch_tx_sums.get(payout_id, ZERO) + tx_net
            payout_batch_fee_sums[payout_id] = payout_batch_fee_sums.get(payout_id, ZERO) + fee + fee_vat
            payout_batch_tx_counts[payout_id] = payout_batch_tx_counts.get(payout_id, 0) + 1

        if not oid:
            continue

        agg = payouts_by_order.setdefault(
            oid,
            {
                "settled_gross": ZERO,
                "gateway_fee": ZERO,
                "fee_vat": ZERO,
                "fx_slippage": ZERO,
                "net_payout": ZERO,
                "payout_id": payout_id,
                "tx_ids": [],
                "settlement_date": settle_date,
                "provider_invoice_date": prov_inv_date,
                "rows": 0,
            },
        )
        agg["settled_gross"] = q2(agg["settled_gross"] + gross)  # type: ignore[operator]
        agg["gateway_fee"] = q2(agg["gateway_fee"] + fee)  # type: ignore[operator]
        agg["fee_vat"] = q2(agg["fee_vat"] + fee_vat)  # type: ignore[operator]
        agg["fx_slippage"] = q2(agg["fx_slippage"] + fx_spread)  # type: ignore[operator]
        agg["net_payout"] = q2(agg["net_payout"] + tx_net)  # type: ignore[operator]
        if payout_id and not agg["payout_id"]:
            agg["payout_id"] = payout_id
        if settle_date and not agg["settlement_date"]:
            agg["settlement_date"] = settle_date
        if prov_inv_date and not agg["provider_invoice_date"]:
            agg["provider_invoice_date"] = prov_inv_date
        if tx_id:
            agg["tx_ids"].append(tx_id)  # type: ignore[union-attr]
        agg["rows"] = int(agg["rows"]) + 1  # type: ignore[arg-type]

    for pid, summary_amt in payout_batch_summaries.items():
        tx_cnt = payout_batch_tx_counts.get(pid, 0)
        tx_sum = q2(payout_batch_tx_sums.get(pid, ZERO))
        if tx_cnt == 0 and summary_amt != ZERO:
            discrepancies.append({
                "order_id": pid,
                "gateway": "BatchControl",
                "issue": "Zero-transaction payout header with non-zero amount",
                "order_total": "0.00",
                "settled_gross": f"{summary_amt:.2f}",
                "variance": f"{abs(summary_amt):.2f}",
            })
            variance_total += abs(summary_amt)
        elif abs(summary_amt - tx_sum) > ROUNDING_TOL:
            diff = q2(summary_amt - tx_sum)
            discrepancies.append({
                "order_id": pid,
                "gateway": "BatchControl",
                "issue": "Payout header vs transaction sum mismatch",
                "order_total": f"{tx_sum:.2f}",
                "settled_gross": f"{summary_amt:.2f}",
                "variance": f"{diff:.2f}",
            })
            variance_total += abs(diff)
        if pid in payout_reported_fees:
            fee_diff = q2(payout_reported_fees[pid] - q2(payout_batch_fee_sums.get(pid, ZERO)))
            if abs(fee_diff) > Decimal("0.01"):
                discrepancies.append({
                    "order_id": pid,
                    "gateway": "BatchControl",
                    "issue": "Payout fee sum mismatch vs reported fee",
                    "order_total": f"{q2(payout_batch_fee_sums.get(pid, ZERO)):.2f}",
                    "settled_gross": f"{payout_reported_fees[pid]:.2f}",
                    "variance": f"{fee_diff:.2f}",
                })
                variance_total += abs(fee_diff)

    order_rows, _ = read_csv_rows(orders_path)
    journal: list[dict[str, str]] = []
    datev_lines: list[dict[str, str]] = []
    seen_belegfeld_1: set[str] = set()
    matched = 0
    missing = 0
    skipped_idempotent = 0
    adjustments_posted = 0
    negative_clawbacks = 0
    total_net_settled = ZERO
    total_gross_sales_credited = ZERO
    total_vat_payable = ZERO
    total_fee_vat = ZERO
    total_rounding = ZERO
    new_fingerprints: dict[str, str] = {}

    for r in order_rows:
        oid = pick(r, ["order_id", "name", "order_number", "id"]).upper()
        if not oid:
            continue
        belegdatum = pick(r, ["order_date", "created_at", "belegdatum", "date", "paid_at"])
        gw = pick(r, ["gateway", "payment_method", "payment_gateway"], "Unknown") or "Unknown"
        gross_order = q2(parse_decimal(pick(r, ["order_total", "total", "gross", "subtotal", "amount"])))
        explicit_vat_raw = pick(r, ["vat_amount", "tax_amount", "umsatzsteuer"])
        status = pick(r, ["status", "financial_status", "order_status"], "paid").lower()

        pay = payouts_by_order.get(oid)
        if not pay:
            missing += 1
            variance_total += abs(gross_order)
            discrepancies.append({
                "order_id": oid,
                "gateway": gw,
                "issue": "Missing settlement payout",
                "order_total": f"{gross_order:.2f}",
                "settled_gross": "0.00",
                "variance": f"{gross_order:.2f}",
            })
            continue

        settled_gross: Decimal = pay["settled_gross"]  # type: ignore[assignment]
        gw_fee: Decimal = pay["gateway_fee"]  # type: ignore[assignment]
        fee_vat: Decimal = pay["fee_vat"]  # type: ignore[assignment]
        fx_fee: Decimal = pay["fx_slippage"]  # type: ignore[assignment]
        net_payout: Decimal = pay["net_payout"]  # type: ignore[assignment]
        payout_id = str(pay["payout_id"] or "")
        tx_ids: list[str] = pay["tx_ids"]  # type: ignore[assignment]
        buchungsdatum = str(pay["settlement_date"] or belegdatum)
        fee_vat_date = str(pay["provider_invoice_date"] or buchungsdatum)

        idem_key = f"{payout_id}:{'+'.join(sorted(tx_ids))}" if (payout_id and tx_ids) else f"{oid}:{buchungsdatum}:{src_hash[:10]}"
        row_fp = make_fingerprint(settled_gross, gw_fee, fee_vat, fx_fee, currency)
        adjustment_of = ""
        if idem_key in posted_fingerprints:
            prev_fp = posted_fingerprints[idem_key]
            if not prev_fp or prev_fp == row_fp:
                skipped_idempotent += 1
                continue
            adjustment_of = idem_key
            adjustments_posted += 1
        new_fingerprints[idem_key] = row_fp

        full_beleg_id = f"{payout_id}:{oid}:{adjustment_of or 'orig'}"
        belegfeld_1 = make_belegfeld_1(full_beleg_id)
        if belegfeld_1 in seen_belegfeld_1:
            raise ValueError(f"Belegfeld 1 hash collision detected for {full_beleg_id}")
        seen_belegfeld_1.add(belegfeld_1)
        belegfeld_2 = payout_id or oid

        diff = q2(gross_order - settled_gross)
        rounding_adj = ZERO

        if "refund" in status and net_payout > ZERO:
            variance_total += abs(net_payout)
            discrepancies.append({
                "order_id": oid,
                "gateway": gw,
                "issue": "Refunded in Shopify, payout still positive",
                "order_total": f"{gross_order:.2f}",
                "settled_gross": f"{settled_gross:.2f}",
                "variance": f"{net_payout:.2f}",
            })
            account_code = chart["suspense"]
        elif "refund" in status and net_payout <= ZERO:
            matched += 1
            if net_payout < ZERO:
                negative_clawbacks += 1
            account_code = chart["refunds"]
        elif abs(diff) > ROUNDING_TOL:
            if strict_rounding:
                raise ValueError(f"Strict rounding batch gate failed on {oid}: diff={diff:.2f} exceeds {ROUNDING_TOL:.2f}")
            variance_total += abs(diff)
            discrepancies.append({
                "order_id": oid,
                "gateway": gw,
                "issue": "Gross vs settlement mismatch",
                "order_total": f"{gross_order:.2f}",
                "settled_gross": f"{settled_gross:.2f}",
                "variance": f"{diff:.2f}",
            })
            account_code = chart["sales"]
        else:
            matched += 1
            if diff != ZERO:
                rounding_adj = diff
                total_rounding += rounding_adj
            account_code = chart["sales"]

        if explicit_vat_raw:
            vat_payable = q2(parse_decimal(explicit_vat_raw))
            if settled_gross < ZERO and vat_payable > ZERO:
                vat_payable = -vat_payable
            net_sales_ex_vat = q2(settled_gross - vat_payable)
        else:
            net_sales_ex_vat, vat_payable = extract_vat(settled_gross, vat_rate)

        total_net_settled += net_payout
        total_gross_sales_credited += settled_gross
        total_vat_payable += vat_payable
        total_fee_vat += fee_vat

        journal.append({
            "date": belegdatum,
            "reference": oid,
            "gateway": gw,
            "currency": currency.upper(),
            "gross_sales": f"{settled_gross:.2f}",
            "gateway_fee": f"{gw_fee:.2f}",
            "fx_fee": f"{fx_fee:.2f}",
            "net_bank_deposit": f"{net_payout:.2f}",
            "account_code": account_code,
            "belegdatum": belegdatum,
            "buchungsdatum": buchungsdatum,
            "provider_invoice_date": fee_vat_date,
            "belegfeld_1": belegfeld_1,
            "belegfeld_2": belegfeld_2,
            "clearing_account": chart["clearing"],
            "net_sales_ex_vat": f"{net_sales_ex_vat:.2f}",
            "vat_payable": f"{vat_payable:.2f}",
            "fee_vat": f"{fee_vat:.2f}",
            "rounding_adj": f"{rounding_adj:.2f}",
            "idempotency_key": idem_key,
            "adjustment_of": adjustment_of,
        })

        def add_line(contra: str, amt: Decimal, desc: str, booking_dt: str) -> None:
            if amt == ZERO:
                return
            debit = f"{amt:.2f}" if amt > ZERO else "0.00"
            credit = f"{abs(amt):.2f}" if amt < ZERO else "0.00"
            datev_lines.append({
                "buchungsdatum": booking_dt,
                "belegdatum": belegdatum,
                "belegfeld_1": belegfeld_1,
                "belegfeld_2": belegfeld_2,
                "reference": oid,
                "payout_id": payout_id,
                "clearing_account": chart["clearing"],
                "contra_account": contra,
                "debit": debit,
                "credit": credit,
                "currency": currency.upper(),
                "description": desc,
                "idempotency_key": idem_key,
                "adjustment_of": adjustment_of,
            })

        add_line(account_code, net_sales_ex_vat, f"{gw} net sales ex-VAT", buchungsdatum)
        add_line(chart["vat_payable"], vat_payable, f"{gw} EU VAT payable (Umsatzsteuer)", buchungsdatum)
        add_line(chart["fee_expense"], -gw_fee, f"{gw} payment processing fee", fee_vat_date)
        add_line(chart["fee_input_vat"], -fee_vat, f"{gw} reclaimable input VAT on fees (Leistungsdatum)", fee_vat_date)
        add_line(chart["fx_loss"], -fx_fee, f"{gw} FX conversion spread loss", buchungsdatum)
        add_line(chart["rounding"], rounding_adj, f"{gw} multi-currency rounding residue", buchungsdatum)

    out_dir.mkdir(parents=True, exist_ok=True)
    j_path = out_dir / "xero_exact_datev_journal.csv"
    with j_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "date", "reference", "gateway", "currency", "gross_sales", "gateway_fee", "fx_fee",
                "net_bank_deposit", "account_code", "belegdatum", "buchungsdatum", "provider_invoice_date",
                "belegfeld_1", "belegfeld_2", "clearing_account", "net_sales_ex_vat", "vat_payable",
                "fee_vat", "rounding_adj", "idempotency_key", "adjustment_of",
            ],
        )
        w.writeheader()
        w.writerows(journal)

    datev_path = out_dir / "datev_clearing_journal.csv"
    with datev_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "buchungsdatum", "belegdatum", "belegfeld_1", "belegfeld_2", "reference", "payout_id",
                "clearing_account", "contra_account", "debit", "credit", "currency", "description",
                "idempotency_key", "adjustment_of",
            ],
        )
        w.writeheader()
        w.writerows(datev_lines)

    d_path = out_dir / "gateway_discrepancies.csv"
    with d_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["order_id", "gateway", "issue", "order_total", "settled_gross", "variance"])
        w.writeheader()
        w.writerows(discrepancies)

    if state_file:
        state_file.parent.mkdir(parents=True, exist_ok=True)
        merged_fp = dict(posted_fingerprints)
        merged_fp.update(new_fingerprints)
        state_file.write_text(
            json.dumps({
                "source_file_hash": src_hash,
                "posted_keys": sorted(merged_fp.keys()),
                "posted_fingerprints": merged_fp,
            }, indent=2) + "\n",
            encoding="utf-8",
        )

    summary = {
        "version": "2.1",
        "currency": currency.upper(),
        "chart_of_accounts": chart_of_accounts.lower(),
        "clearing_account": chart["clearing"],
        "belegfeld_1_unique": True,
        "source_file_hash": src_hash,
        "matched_clean": matched,
        "missing_payouts": missing,
        "negative_clawbacks": negative_clawbacks,
        "skipped_idempotent": skipped_idempotent,
        "adjustments_posted": adjustments_posted,
        "total_discrepancies": len(discrepancies),
        "total_variance_flagged": float(q2(variance_total)),
        "total_net_settled": float(q2(total_net_settled)),
        "total_vat_payable": float(q2(total_vat_payable)),
        "total_reclaimable_fee_vat": float(q2(total_fee_vat)),
        "total_rounding_adj": float(q2(total_rounding)),
        "clearing_check": {
            "total_geldtransit_net": float(q2(total_net_settled)),
            "total_gross_sales_credited": float(q2(total_gross_sales_credited)),
        },
        "journal_csv": str(j_path),
        "datev_clearing_csv": str(datev_path),
        "discrepancies_csv": str(d_path),
    }
    (out_dir / "reconciliation_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> None:
    p = argparse.ArgumentParser(description="Reconcile Shopify orders against Stripe, Klarna, Mollie, and PayPal payouts.")
    p.add_argument("--orders", required=True, type=pathlib.Path)
    p.add_argument("--payouts", required=True, type=pathlib.Path)
    p.add_argument("--currency", default="EUR", choices=["EUR", "USD"])
    p.add_argument("--out-dir", required=True, type=pathlib.Path)
    p.add_argument("--chart-of-accounts", default="standard", choices=["standard", "skr03", "skr04"])
    p.add_argument("--vat-rate-pct", default=0.0, type=float, help="Default included B2C VAT rate percent (e.g. 19.0 for DE)")
    p.add_argument("--fee-vat-pct", default=0.0, type=float, help="Default reclaimable VAT percent inside gateway fees")
    p.add_argument("--state-file", default=None, type=pathlib.Path, help="Optional JSON state ledger for idempotent reruns")
    p.add_argument("--strict-rounding", action="store_true", help="Fail closed without writing files if any matched paid order diff > 0.05")
    args = p.parse_args()
    print(
        json.dumps(
            reconcile_gateways(
                args.orders,
                args.payouts,
                args.currency,
                args.out_dir,
                chart_of_accounts=args.chart_of_accounts,
                vat_rate_pct=args.vat_rate_pct,
                fee_vat_pct=args.fee_vat_pct,
                state_file=args.state_file,
                strict_rounding=args.strict_rounding,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
