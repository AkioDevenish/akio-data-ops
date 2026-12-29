# Akio Data Ops | B2B Ecommerce Data & AI Automation

Zero-dependency Python 3.9+ reconciliation engines, n8n workflow blueprints, and free browser-based financial audit calculators built for European and North American Shopify Plus brands, agencies, and ecommerce bookkeepers.

Live site: https://akio-data-ops.vercel.app/

## Free Browser Calculators (Client-Side, Zero Uploads)

- **ROAS Reality Statement:** https://akio-data-ops.vercel.app/roas-receipt.html (compare claimed ad ROAS against net bank contribution after overlap, refunds, COGS, and gateway fees)
- **3PL & Carrier Overcharge Estimator:** https://akio-data-ops.vercel.app/3pl-checker.html (estimate DHL, DPD, PostNL, and UPS dim-weight overcharges and SLA refund claims)
- **EU Multi-Gateway & FX Fee Audit:** https://akio-data-ops.vercel.app/gateway-fee-audit.html (quantify hidden Klarna, Mollie, Stripe, and PayPal FX conversion drag and unreconciled payouts)
- **Live CSV Pipeline Simulator:** https://akio-data-ops.vercel.app/#workbench-etl (upload real US or European semicolon CSVs directly in the browser)

## Open Python & n8n Templates (`/templates`)

- `templates/python_etl_reporting_pipeline.py`: Weekly Shopify/ad spend ETL with comma and semicolon CSV auto-detection, EU/US currency parsing, duplicate removal, and refund alerts
- `templates/reconcile_eu_gateways.py` + `templates/test_reconciler.py`: `v2.0` EU Multi-Gateway & DATEV Reconciler using exact `Decimal` cent arithmetic, `Umsatzsteuer` and reclaimable `fee_vat` separation, `SKR03 1460` / `SKR04 1360` `Geldtransit` clearing, `Buchungsdatum` vs `Belegdatum`, negative clawback handling, and SHA-256 idempotent reruns
- `templates/audit_3pl_invoices.py` + `templates/test_3pl_auditor.py`: `v1.1` DHL/DPD/PostNL/UPS carrier invoice auditor with strict per-parcel claim caps (zero double-counting on lost SLA + dim-weight rows)
- `templates/n8n_workflow_01_weekly_kpi_digest.json`: Scheduled Monday 7 AM Google Sheets + Slack Incoming Webhook KPI digest
- `templates/n8n_workflow_02_ai_lead_enrichment_crm.json`: Inbound lead webhook with free-email filter, stealth-founder intent rescue gate, AI ICP scoring, and hot-lead Slack routing

## Technical Teardowns (Dev.to)

- [Reconciling Shopify, Klarna, and Mollie Payouts Into Xero and DATEV Using Stdlib Python](https://dev.to/akiodevenish/reconciling-shopify-klarna-and-mollie-payouts-into-xero-and-datev-using-stdlib-python-3cp9)
- [Auditing DHL, DPD, and PostNL Carrier Invoices Against Shopify Fulfillments in Stdlib Python](https://dev.to/akiodevenish/auditing-dhl-dpd-and-postnl-carrier-invoices-against-shopify-fulfillments-in-stdlib-python-30c7)

## Self-Install Agency Kits (`$199` One-Time, Unlimited Client Accounts)

- [Agency Monday P&L Kit v1.1](https://contra.com/products/OblnZAzc-agency-monday-pandl-kit-v10-python-n8n-self-install)
- [EU Gateway & DATEV Reconciliation Kit v2.0](https://contra.com/products/3asl8aYX-eu-gateway-and-datev-reconciliation-kit-v20-python-skr03skr04)
- [3PL & Carrier Overcharge Auditor Kit v1.1](https://contra.com/products/fzg6keUU-3-pl-and-carrier-overcharge-auditor-kit-v11-python-dhldpd)
