# Akio Devenish | B2B Data & AI Automation

Fixed-scope Python, n8n, and AI operations systems built on your own stack in 7 to 14 days. Full code ownership, clear fixed pricing, and zero vendor lock-in for e-commerce brands, paid-media agencies, and lean B2B teams.

**Live Workbench & Calculators:** [https://akio-data-ops.vercel.app/](https://akio-data-ops.vercel.app/)  
**Book Direct on Contra (0% Client Commission):** [https://contra.com/akio_devenish_qkislake](https://contra.com/akio_devenish_qkislake)

---

## Live Browser Calculators (100% Local, Zero Signup)

Every calculator runs locally inside your browser with zero tracking, zero account walls, and instant PNG statement export.

| Tool | Live URL | What It Calculates |
|---|---|---|
| **ROAS Reality Receipt** | [akio-data-ops.vercel.app/roas-receipt.html](https://akio-data-ops.vercel.app/roas-receipt.html) | Audits claimed Meta and Google ad ROAS against real bank profit after COGS, payment fees, refunds, shipping, and agency retainers |
| **3PL & Carrier Overcharge Estimator** | [akio-data-ops.vercel.app/3pl-checker.html?currency=eur](https://akio-data-ops.vercel.app/3pl-checker.html?currency=eur) | Estimates recoverable monthly and annual leakage across DHL, DPD, PostNL, and UPS dimensional weight, residential surcharges, and duplicate billing |
| **EU Multi-Gateway Fee Checker** | [akio-data-ops.vercel.app/gateway-fee-audit.html?currency=eur](https://akio-data-ops.vercel.app/gateway-fee-audit.html?currency=eur) | Quantifies hidden FX markups, non-refundable processing fees, and payout reconciliation gaps across Shopify, Stripe, Klarna, Mollie, and PayPal for Xero, Exact, and DATEV |

---

## AI Lead Triage Workbench (Production Guardrails)

Test the interactive lead operations simulator live at [akio-data-ops.vercel.app/#workbench-leads](https://akio-data-ops.vercel.app/#workbench-leads).

Built around three production guardrails that stop enrichment API bills from spiking and prevent high-value buyers from getting dropped:

1. **Domain Cache (14-Day TTL):** Reuses verified company firmographics when multiple people from the same domain submit forms, saving enrichment credits and merging alerts into one Slack thread.
2. **429 Circuit Breaker & Fallback:** Automatically falls back to cached scoring and deterministic rules when an upstream enrichment or LLM provider returns HTTP 429 rate limits, keeping Slack routing online.
3. **Stealth-Founder Intent Rescue Gate:** Catches high-intent founders writing from personal Gmail or iCloud addresses (for example, mentions of Shopify Plus, Klarna, or multi-entity reporting) so they are rescued from standard free-email filters and routed directly to Hot Slack alerts.

---

## Open Stdlib Python & n8n Templates

All templates live in [`templates/`](./templates) and use zero third-party Python dependencies so your team can run them locally in seconds.

| File | Type | Purpose |
|---|---|---|
| [`templates/python_etl_reporting_pipeline.py`](./templates/python_etl_reporting_pipeline.py) | Python (stdlib) | Reconciles raw orders, refunds, and ad spend into clean channel ROAS, MER, and net margin CSV outputs |
| [`templates/n8n_workflow_01_weekly_kpi_digest.json`](./templates/n8n_workflow_01_weekly_kpi_digest.json) | n8n JSON | Scheduled Monday 7 AM executive Slack and email KPI digest with margin threshold alerts |
| [`templates/n8n_workflow_02_ai_lead_enrichment_crm.json`](./templates/n8n_workflow_02_ai_lead_enrichment_crm.json) | n8n JSON | Webhook-triggered AI lead enrichment, 0 to 100 ICP scoring, custom opener generation, and duplicate-free CRM upsert |
| [`templates/sample_raw_orders.csv`](./templates/sample_raw_orders.csv) & [`templates/sample_raw_adspend.csv`](./templates/sample_raw_adspend.csv) | Sample CSV Fixtures | Ready-to-run order and ad spend test inputs for verifying the local Python ETL pipeline |

---

## Fixed-Scope Packages & Direct Contra Booking (0% Fee)

Book directly on Contra with zero client marketplace fees and milestone protection:

| Offer | Price | Timeline | Direct Contra Link |
|---|---|---|---|
| **Agency Monday P&L Kit (Self-Install)** | $199 one-time | Instant setup | [Book on Contra](https://contra.com/s/BlMFv7vg-agency-monday-pandl-kit-setup-guide) |
| **48-Hour Profit Leak Audit** | $490 | 48 hours | [Book on Contra](https://contra.com/s/72MbqXN6-48-hour-profit-leak-audit) |
| **7-Day Automated Monday P&L Pipeline** | $1,500 | 7 days | [Book on Contra](https://contra.com/s/olemFOmg-7-day-automated-monday-pandl-pipeline) |
| **3PL & Carrier Overcharge Checker** | $2,300 | 10 days | [Book on Contra](https://contra.com/s/ZqgNAFLO-3-pl-and-carrier-overcharge-checker) |
| **Custom Scope / AI Lead Ops / Complete Stack** | $2,000 to $3,500 | 7 to 14 days | [View Contra Profile](https://contra.com/akio_devenish_qkislake) |

---

## Repository Structure

- `index.html`: Main landing page, interactive ROAS Reality Receipt, CSV pipeline simulator, AI Lead Triage workbench, and package ledger.
- `roas-receipt.html`: Standalone ROAS Reality Receipt print studio with PNG export.
- `3pl-checker.html`: Standalone 3PL and Carrier Overcharge Estimator with EUR and USD support.
- `gateway-fee-audit.html`: Standalone EU Multi-Gateway Fee Checker for Stripe, Klarna, Mollie, and PayPal.
- `live_demo_dashboard.html`: Client-side 2-tab ETL and AI lead scoring sandbox.
- `templates/`: Open Python stdlib ETL script, n8n workflow JSON exports, and sample CSV datasets.

## Contact

- **Website:** [https://akio-data-ops.vercel.app/](https://akio-data-ops.vercel.app/)
- **Contra:** [https://contra.com/akio_devenish_qkislake](https://contra.com/akio_devenish_qkislake)
- **Email:** `akiodevenish1@gmail.com` (EST / UTC-4)
