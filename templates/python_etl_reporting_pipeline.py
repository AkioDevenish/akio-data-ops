"""
Automated Weekly Revenue, Margin & Marketing Efficiency ETL Pipeline
Author: Akio Devenish | Data & AI Automation (akiodevenish1@gmail.com)

Usage:
    uv run --no-project python python_etl_reporting_pipeline.py
    (or: python3 python_etl_reporting_pipeline.py)

Zero external dependencies (Python standard library only).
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


def parse_date(raw: str) -> dt.date:
    s = (raw or "").strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized date format: {raw!r}")


def parse_money(raw: str) -> float:
    cleaned = re.sub(r"[^0-9.\-]", "", (raw or "").strip())
    return float(cleaned) if cleaned else 0.0


def week_monday(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def load_and_clean_orders(path: Path) -> tuple[list[dict], list[dict]]:
    seen_ids: set[str] = set()
    clean_rows: list[dict] = []
    anomalies: list[dict] = []

    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row_num, row in enumerate(reader, start=2):
            oid = (row.get("order_id") or "").strip()
            if not oid:
                anomalies.append({
                    "type": "missing_order_id",
                    "row": row_num,
                    "detail": "Skipped row with blank order_id.",
                })
                continue

            if oid in seen_ids:
                anomalies.append({
                    "type": "duplicate_order",
                    "order_id": oid,
                    "row": row_num,
                    "detail": f"Removed duplicate order export row for {oid}.",
                })
                continue
            seen_ids.add(oid)

            d = parse_date(row.get("order_date", ""))
            channel = (row.get("channel") or "").strip()
            if not channel:
                channel = "Unattributed"
                anomalies.append({
                    "type": "missing_channel",
                    "order_id": oid,
                    "row": row_num,
                    "detail": f"Blank channel assigned to 'Unattributed' for {oid}.",
                })

            status = (row.get("status") or "").strip().lower()
            gross = parse_money(row.get("gross_amount", "0"))
            cogs = parse_money(row.get("cogs", "0"))
            discount = parse_money(row.get("discount", "0"))
            net = round(gross - discount, 2)

            if status == "refunded":
                anomalies.append({
                    "type": "refund",
                    "order_id": oid,
                    "week": week_monday(d).isoformat(),
                    "channel": channel,
                    "amount": round(net, 2),
                    "detail": f"Refunded ${net:,.2f} order ({channel}) excluded from net revenue.",
                })

            clean_rows.append({
                "order_id": oid,
                "date": d,
                "week": week_monday(d).isoformat(),
                "channel": channel,
                "status": status,
                "gross": gross,
                "discount": discount,
                "net_revenue": net if status == "paid" else 0.0,
                "refund_amount": net if status == "refunded" else 0.0,
                "cogs": cogs if status == "paid" else 0.0,
            })

    return clean_rows, anomalies


def load_ad_spend(path: Path) -> dict[str, dict[str, float]]:
    spend_by_week: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            wk = week_monday(parse_date(row.get("week_start", ""))).isoformat()
            ch = (row.get("channel") or "Unknown").strip()
            spend_by_week[wk][ch] += parse_money(row.get("ad_spend", "0"))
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

        # Channel-level ROAS check for paid channels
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

        top_channel = (
            max(w["channel_rev"].items(), key=lambda kv: kv[1])[0]
            if w["channel_rev"]
            else "None"
        )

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

    # 1. Clean weekly KPIs CSV
    kpi_path = OUT_DIR / "clean_weekly_kpis.csv"
    with kpi_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    # 2. Structured anomalies report JSON
    anom_path = OUT_DIR / "anomalies_report.json"
    anom_payload = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "raw_order_rows": raw_count,
        "clean_unique_orders": clean_count,
        "total_anomalies": len(anomalies),
        "anomalies": anomalies,
    }
    anom_path.write_text(json.dumps(anom_payload, indent=2), encoding="utf-8")

    # 3. Slack / Email Monday Executive Digest Markdown
    latest = rows[-1]
    prev = rows[-2] if len(rows) >= 2 else latest
    rev_delta = (
        ((latest["net_revenue"] - prev["net_revenue"]) / prev["net_revenue"]) * 100
        if prev["net_revenue"] > 0
        else 0.0
    )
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
    with ORDERS_CSV.open("r", encoding="utf-8-sig", newline="") as fh:
        raw_count = sum(1 for _ in csv.DictReader(fh))

    clean_orders, anomalies = load_and_clean_orders(ORDERS_CSV)
    spend_by_week = load_ad_spend(ADSPEND_CSV)
    weekly_rows, anomalies = build_weekly_kpis(clean_orders, spend_by_week, anomalies)
    write_outputs(weekly_rows, anomalies, raw_count, len(clean_orders))

    print(f"ETL COMPLETE: {raw_count} raw rows -> {len(clean_orders)} clean orders | {len(weekly_rows)} weeks | {len(anomalies)} anomalies flagged")
    print(f"Outputs saved to: {OUT_DIR}")


if __name__ == "__main__":
    main()
