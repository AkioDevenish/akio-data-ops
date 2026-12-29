"""
Automated Weekly Revenue, Margin & Marketing Efficiency ETL Pipeline (v1.1)
Author: Akio Devenish | Data & AI Automation (akiodevenish1@gmail.com)

Usage:
    uv run --no-project python python_etl_reporting_pipeline.py
    (or: python3 python_etl_reporting_pipeline.py)

Zero external dependencies (Python standard library only).
Supports comma/semicolon CSVs, US/EU money formats ($1,250.50 and 1.250,50 EUR),
Shopify Admin CSV headers (Name, Created at, Financial Status, Subtotal, Discount Amount),
voided/cancelled exclusion, and partial refunds.
Outputs written to ./output/:
    - clean_weekly_kpis.csv
    - anomalies_report.json
    - monday_executive_digest.md
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import re
from collections import defaultdict
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ORDERS_CSV = BASE_DIR / "sample_raw_orders.csv"
ADSPEND_CSV = BASE_DIR / "sample_raw_adspend.csv"
OUT_DIR = BASE_DIR / "output"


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


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        return []
    return list(csv.DictReader(text.splitlines(), delimiter=detect_delimiter(text)))


def parse_date(raw: str, date_order: str = "mdy") -> dt.date:
    s = (raw or "").strip()
    m_iso = re.match(r"^(\d{4})[/\-](\d{1,2})[/\-](\d{1,2})", s)
    if m_iso:
        return dt.date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
    m_sl = re.match(r"^(\d{1,2})[/\-](\d{1,2})[/\-](\d{4})", s)
    if m_sl:
        a, b, y = int(m_sl.group(1)), int(m_sl.group(2)), int(m_sl.group(3))
        candidates = [(y, a, b), (y, b, a)] if date_order == "mdy" else [(y, b, a), (y, a, b)]
        for yy, mm, dd in candidates:
            try:
                return dt.date(yy, mm, dd)
            except ValueError:
                continue
    raise ValueError(f"Unrecognized date format: {raw!r}")


def parse_money(raw: str | None) -> float:
    if raw is None:
        return 0.0
    s = str(raw).strip()
    if not s:
        return 0.0
    neg = s.startswith("(") and s.endswith(")")
    cleaned = re.sub(r"[^0-9,.\-]", "", s)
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


def pick(row: dict[str, str], exacts: list[str], excludes: list[str] | None = None, default: str = "") -> str:
    excl = [e.lower() for e in (excludes or [])]
    items = [(_norm_key(k), (v or "").strip()) for k, v in row.items() if k is not None]
    for target in [_norm_key(e) for e in exacts]:
        for nk, val in items:
            if nk == target and not any(ex in nk for ex in excl):
                return val
    return default


def week_monday(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def load_and_clean_orders(path: Path) -> tuple[list[dict], list[dict]]:
    seen_ids: set[str] = set()
    clean_rows: list[dict] = []
    anomalies: list[dict] = []

    for row_num, row in enumerate(read_csv_rows(path), start=2):
        oid = pick(row, ["order_id", "name", "order_number", "order", "id"])
        if not oid:
            anomalies.append({"type": "missing_order_id", "row": row_num, "detail": "Skipped row with blank order_id."})
            continue

        raw_gross = pick(row, ["gross_amount", "gross", "subtotal", "total", "revenue", "order_total"], ["discount", "refund"])
        raw_status = pick(row, ["status", "financial_status", "order_status"])
        if oid in seen_ids:
            if not raw_gross and not raw_status:
                continue
            anomalies.append({"type": "duplicate_order", "order_id": oid, "row": row_num, "detail": f"Removed duplicate order export row for {oid}."})
            continue
        seen_ids.add(oid)

        d = parse_date(pick(row, ["order_date", "created_at", "date", "paid_at"]))
        channel = pick(row, ["channel", "source", "utm_source"])
        if not channel:
            channel = "Unattributed"
            anomalies.append({"type": "missing_channel", "order_id": oid, "row": row_num, "detail": f"Blank channel assigned to 'Unattributed' for {oid}."})

        status = (raw_status or "paid").lower()
        gross = parse_money(raw_gross)
        cogs = parse_money(pick(row, ["cogs", "cost_of_goods", "landed_cogs"]))
        discount = parse_money(pick(row, ["discount_amount", "discount_amt", "discount"], ["code", "coupon", "promo"]))
        net = round(max(0.0, gross - discount), 2)

        if any(tok in status for tok in ("void", "cancel", "fail")):
            anomalies.append({"type": "voided_excluded", "order_id": oid, "row": row_num, "detail": f"Excluded {status} order {oid}."})
            continue

        if "refund" in status or "return" in status:
            anomalies.append({
                "type": "refund",
                "order_id": oid,
                "week": week_monday(d).isoformat(),
                "channel": channel,
                "amount": round(net, 2),
                "detail": f"Refunded ${net:,.2f} order ({channel}) excluded from net revenue.",
            })
            norm_status = "refunded"
        else:
            norm_status = "paid"

        clean_rows.append({
            "order_id": oid,
            "date": d,
            "week": week_monday(d).isoformat(),
            "channel": channel,
            "status": norm_status,
            "gross": gross,
            "discount": discount,
            "net_revenue": net if norm_status == "paid" else 0.0,
            "refund_amount": net if norm_status == "refunded" else 0.0,
            "cogs": cogs if norm_status == "paid" else 0.0,
        })

    return clean_rows, anomalies


def load_ad_spend(path: Path) -> dict[str, dict[str, float]]:
    spend_by_week: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for row in read_csv_rows(path):
        wk = week_monday(parse_date(pick(row, ["week_start", "week", "date", "day"]))).isoformat()
        ch = pick(row, ["channel", "source"], default="Unknown") or "Unknown"
        spend_by_week[wk][ch] += parse_money(pick(row, ["ad_spend", "amount_spent", "amount_spent_eur", "amount_spent_usd", "spend"]))
    return spend_by_week


def build_weekly_kpis(
    orders: list[dict],
    spend_by_week: dict[str, dict[str, float]],
    anomalies: list[dict],
) -> tuple[list[dict], list[dict]]:
    by_week: dict[str, dict] = defaultdict(lambda: {
        "paid_orders": 0,
        "refund_orders": 0,
        "net_revenue": 0.0,
        "refund_amount": 0.0,
        "cogs": 0.0,
        "channel_rev": defaultdict(float),
    })

    for o in orders:
        w = by_week[o["week"]]
        if o["status"] == "paid":
            w["paid_orders"] += 1
            w["net_revenue"] += o["net_revenue"]
            w["cogs"] += o["cogs"]
            w["channel_rev"][o["channel"]] += o["net_revenue"]
        elif o["status"] == "refunded":
            w["refund_orders"] += 1
            w["refund_amount"] += o["refund_amount"]

    all_weeks = sorted(set(by_week.keys()) | set(spend_by_week.keys()))
    summary_rows: list[dict] = []

    for wk in all_weeks:
        w = by_week[wk]
        ad_spend = round(sum(spend_by_week[wk].values()), 2)
        net_rev = round(w["net_revenue"], 2)
        cogs = round(w["cogs"], 2)
        gross_profit = round(net_rev - cogs, 2)
        margin_pct = round((gross_profit / net_rev) * 100, 1) if net_rev > 0 else 0.0
        mer = round(net_rev / ad_spend, 2) if ad_spend > 0 else 0.0
        refund_rate = (
            round((w["refund_amount"] / (net_rev + w["refund_amount"])) * 100, 1)
            if (net_rev + w["refund_amount"]) > 0
            else 0.0
        )

        meta_rev = w["channel_rev"].get("Meta Ads", 0.0)
        meta_spend = spend_by_week[wk].get("Meta Ads", 0.0)
        meta_roas = round(meta_rev / meta_spend, 2) if meta_spend > 0 else 0.0
        if meta_spend > 0 and meta_roas < 2.0:
            anomalies.append({
                "type": "low_channel_roas",
                "week": wk,
                "channel": "Meta Ads",
                "roas": meta_roas,
                "spend": round(meta_spend, 2),
                "detail": f"Meta Ads ROAS dropped to {meta_roas}x in week {wk} (spend ${meta_spend:,.2f}).",
            })

        if refund_rate >= 12.0:
            anomalies.append({
                "type": "refund_spike",
                "week": wk,
                "refund_rate_pct": refund_rate,
                "detail": f"Refund rate hit {refund_rate}% in week {wk} (${w['refund_amount']:,.2f}).",
            })

        top_channel = max(w["channel_rev"].items(), key=lambda kv: kv[1])[0] if w["channel_rev"] else "None"

        summary_rows.append({
            "week_start": wk,
            "paid_orders": w["paid_orders"],
            "refund_orders": w["refund_orders"],
            "net_revenue": net_rev,
            "refund_amount": round(w["refund_amount"], 2),
            "cogs": cogs,
            "gross_profit": gross_profit,
            "gross_margin_pct": margin_pct,
            "ad_spend": ad_spend,
            "blended_mer_roas": mer,
            "meta_roas": meta_roas,
            "refund_rate_pct": refund_rate,
            "top_channel": top_channel,
        })

    return summary_rows, anomalies


def write_outputs(rows: list[dict], anomalies: list[dict], raw_count: int, clean_count: int) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    kpi_path = OUT_DIR / "clean_weekly_kpis.csv"
    if rows:
        with kpi_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)

    anom_path = OUT_DIR / "anomalies_report.json"
    anom_payload = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "raw_order_rows": raw_count,
        "clean_unique_orders": clean_count,
        "total_anomalies": len(anomalies),
        "anomalies": anomalies,
    }
    anom_path.write_text(json.dumps(anom_payload, indent=2), encoding="utf-8")

    if not rows:
        return
    latest = rows[-1]
    prev = rows[-2] if len(rows) >= 2 else latest
    rev_delta = (((latest["net_revenue"] - prev["net_revenue"]) / prev["net_revenue"]) * 100) if prev["net_revenue"] > 0 else 0.0
    total_rev = sum(r["net_revenue"] for r in rows)
    total_spend = sum(r["ad_spend"] for r in rows)
    total_mer = round(total_rev / total_spend, 2) if total_spend > 0 else 0.0
    dupes = sum(1 for a in anomalies if a["type"] == "duplicate_order")
    missing_ch = sum(1 for a in anomalies if a["type"] == "missing_channel")
    alerts = [a for a in anomalies if a["type"] in ("low_channel_roas", "refund_spike")]

    lines = [
        f"# Monday Executive Digest (Week of {latest['week_start']})",
        "",
        "## Headline Numbers",
        f"- **Net Revenue:** ${latest['net_revenue']:,.2f} ({rev_delta:+.1f}% vs prior week)",
        f"- **Gross Profit:** ${latest['gross_profit']:,.2f} ({latest['gross_margin_pct']:.1f}% margin)",
        f"- **Ad Spend:** ${latest['ad_spend']:,.2f}",
        f"- **Blended MER / ROAS:** {latest['blended_mer_roas']:.2f}x",
        f"- **Paid Orders:** {latest['paid_orders']} ({latest['refund_orders']} refunded, {latest['refund_rate_pct']:.1f}% refund rate)",
        f"- **Top Channel:** {latest['top_channel']}",
        "",
        "## 6-Week Rolling Total",
        f"- Total Net Revenue: **${total_rev:,.2f}**",
        f"- Total Ad Spend: **${total_spend:,.2f}**",
        f"- Rolling MER: **{total_mer:.2f}x**",
        "",
        "## Data Hygiene Performed Automatically",
        f"- Raw order rows ingested: {raw_count}",
        f"- Unique clean orders kept: {clean_count}",
        f"- Duplicate order rows removed: {dupes}",
        f"- Blank channels flagged as Unattributed: {missing_ch}",
        "",
        "## Priority Alerts",
    ]
    if alerts:
        for a in alerts:
            lines.append(f"- [{a['type'].upper()}] {a['detail']}")
    else:
        lines.append("- No threshold alerts triggered this week.")

    digest_path = OUT_DIR / "monday_executive_digest.md"
    digest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    raw_count = len(read_csv_rows(ORDERS_CSV))
    clean_orders, anomalies = load_and_clean_orders(ORDERS_CSV)
    spend_by_week = load_ad_spend(ADSPEND_CSV)
    weekly_rows, anomalies = build_weekly_kpis(clean_orders, spend_by_week, anomalies)
    write_outputs(weekly_rows, anomalies, raw_count, len(clean_orders))

    print(f"ETL COMPLETE: {raw_count} raw rows -> {len(clean_orders)} clean orders | {len(weekly_rows)} weeks | {len(anomalies)} anomalies flagged")
    print(f"Outputs saved to: {OUT_DIR}")


if __name__ == "__main__":
    main()
