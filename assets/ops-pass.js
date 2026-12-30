(function (root) {
  "use strict";

  // Single-source config: paste your live Whop €2.99/mo checkout link below to activate 1-click Whop checkout site-wide.
  var CONFIG = {
    whopCheckoutUrl: "https://whop.com/checkout/plan_7USjSTO7KZslH/",
    fallbackCheckoutUrl: "ops-pass.html#activate",
    priceEur: "€2.99/mo",
    priceUsd: "$3.29/mo",
    whopManageUrl: "https://whop.com/hub/",
    contactEmail: "akiodevenish1@gmail.com"
  };

  var STORAGE_KEYS = {
    key: "akio_ops_pass_key",
    brand: "akio_ops_pass_brand",
    url: "akio_ops_pass_url"
  };

  function safeStorageGet(k) {
    try {
      return typeof localStorage !== "undefined" ? (localStorage.getItem(k) || "") : "";
    } catch (e) {
      return "";
    }
  }

  function safeStorageSet(k, v) {
    try {
      if (typeof localStorage !== "undefined") {
        if (v) localStorage.setItem(k, v);
        else localStorage.removeItem(k);
      }
    } catch (e) {}
  }

  function isValidKey(rawKey) {
    var k = String(rawKey || "").trim();
    if (!k) return false;
    if (/^(WHOP|PASS|OPSPASS|AKIO-PRO)-[A-Z0-9-]{4,}$/i.test(k)) return true;
    if (/^(mem|lic)_[A-Za-z0-9_-]{6,}$/i.test(k)) return true;
    return false;
  }

  function getLicense() {
    var key = safeStorageGet(STORAGE_KEYS.key);
    var active = isValidKey(key);
    return {
      active: active,
      key: active ? key : "",
      brand: safeStorageGet(STORAGE_KEYS.brand),
      url: safeStorageGet(STORAGE_KEYS.url)
    };
  }

  function isActive() {
    return getLicense().active;
  }

  function activateKey(rawKey, agencyBrand, agencyUrl) {
    var k = String(rawKey || "").trim();
    if (!isValidKey(k)) {
      return { ok: false, error: "Enter a valid Whop pass key (example: OPSPASS-EU27 or mem_...)." };
    }
    var b = String(agencyBrand || "").trim().slice(0, 64);
    var u = String(agencyUrl || "").trim().slice(0, 80);
    safeStorageSet(STORAGE_KEYS.key, k);
    safeStorageSet(STORAGE_KEYS.brand, b);
    safeStorageSet(STORAGE_KEYS.url, u);
    return { ok: true, license: getLicense() };
  }

  function clearPass() {
    safeStorageSet(STORAGE_KEYS.key, "");
    safeStorageSet(STORAGE_KEYS.brand, "");
    safeStorageSet(STORAGE_KEYS.url, "");
  }

  function getCheckoutUrl(curr) {
    if (CONFIG.whopCheckoutUrl && /^https?:\/\//i.test(CONFIG.whopCheckoutUrl)) {
      return CONFIG.whopCheckoutUrl;
    }
    var c = (curr || "").toLowerCase() === "usd" ? "usd" : "eur";
    return "ops-pass.html?currency=" + c + "#activate";
  }

  function getPriceLabel(curr) {
    return String(curr || "EUR").toUpperCase() === "USD" ? CONFIG.priceUsd : CONFIG.priceEur;
  }

  function getExportFooter(defaultUrl) {
    var lic = getLicense();
    if (lic.active && (lic.brand || lic.url)) {
      return {
        brand: lic.brand || "Client Operations Audit",
        url: lic.url || "White-label agency report",
        whitelabel: true
      };
    }
    if (lic.active) {
      return {
        brand: "Client Operations Audit",
        url: "Prepared with Akio Ops Pass",
        whitelabel: true
      };
    }
    return {
      brand: "Akio Devenish",
      url: defaultUrl || "akio-data-ops.vercel.app",
      whitelabel: false
    };
  }

  function detectDelimiter(headerLine) {
    var commas = 0;
    var semis = 0;
    var inQ = false;
    for (var i = 0; i < headerLine.length; i++) {
      var ch = headerLine[i];
      if (ch === '"') inQ = !inQ;
      else if (!inQ) {
        if (ch === ",") commas++;
        else if (ch === ";") semis++;
      }
    }
    return semis > commas ? ";" : ",";
  }

  function parseCsvLine(line, delim) {
    var out = [];
    var cur = "";
    var inQ = false;
    for (var i = 0; i < line.length; i++) {
      var ch = line[i];
      if (inQ) {
        if (ch === '"') {
          if (line[i + 1] === '"') {
            cur += '"';
            i++;
          } else {
            inQ = false;
          }
        } else {
          cur += ch;
        }
      } else if (ch === '"') {
        inQ = true;
      } else if (ch === delim) {
        out.push(cur.trim());
        cur = "";
      } else {
        cur += ch;
      }
    }
    out.push(cur.trim());
    return out;
  }

  function parseCsv(text) {
    var clean = String(text || "").replace(/^\uFEFF/, "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    var rawLines = clean.split("\n").filter(function (l) { return l.trim().length > 0; });
    if (rawLines.length < 2) return { headers: [], rows: [] };
    var delim = detectDelimiter(rawLines[0]);
    var headers = parseCsvLine(rawLines[0], delim);
    var rows = [];
    for (var i = 1; i < rawLines.length; i++) {
      var vals = parseCsvLine(rawLines[i], delim);
      var obj = {};
      for (var c = 0; c < headers.length; c++) {
        obj[headers[c]] = vals[c] !== undefined ? vals[c] : "";
      }
      rows.push(obj);
    }
    return { headers: headers, rows: rows, delimiter: delim };
  }

  function parseMoney(raw) {
    if (raw === null || raw === undefined) return null;
    var s = String(raw).trim();
    if (!s) return null;
    var neg = false;
    if (s.endsWith("-")) {
      neg = true;
      s = s.slice(0, -1).trim();
    }
    if (s.startsWith("(") && s.endsWith(")")) {
      neg = true;
      s = s.slice(1, -1).trim();
    }
    if (s.startsWith("-")) {
      neg = true;
      s = s.slice(1).trim();
    }
    s = s.replace(/[€$£¥\sA-Za-z]/g, "");
    if (!s) return null;
    var hasDot = s.indexOf(".") !== -1;
    var hasComma = s.indexOf(",") !== -1;
    if (hasDot && hasComma) {
      if (s.lastIndexOf(",") > s.lastIndexOf(".")) {
        s = s.replace(/\./g, "").replace(",", ".");
      } else {
        s = s.replace(/,/g, "");
      }
    } else if (hasComma) {
      var parts = s.split(",");
      if (parts.length === 2 && parts[1].length <= 2) {
        s = parts[0] + "." + parts[1];
      } else {
        s = s.replace(/,/g, "");
      }
    } else if (hasDot) {
      var dparts = s.split(".");
      if (dparts.length > 2) {
        s = dparts.slice(0, -1).join("") + "." + dparts[dparts.length - 1];
      } else if (dparts.length === 2 && dparts[1].length === 3) {
        s = dparts[0] + dparts[1];
      }
    }
    var n = Number(s);
    if (!isFinite(n)) return null;
    return neg ? -n : n;
  }

  function pickField(row, patterns) {
    var keys = Object.keys(row);
    for (var p = 0; p < patterns.length; p++) {
      var rx = patterns[p];
      for (var k = 0; k < keys.length; k++) {
        if (rx.test(keys[k])) {
          var v = row[keys[k]];
          if (v !== undefined && String(v).trim() !== "") return String(v).trim();
        }
      }
    }
    return "";
  }

  function csvEsc(val) {
    var s = String(val === null || val === undefined ? "" : val);
    if (/[",\n\r]/.test(s)) return '"' + s.replace(/"/g, '""') + '"';
    return s;
  }

  function round2(n) {
    return Math.round((Number(n) || 0) * 100) / 100;
  }

  function audit3plCsv(csvText, currency) {
    var parsed = parseCsv(csvText);
    var curr = String(currency || "EUR").toUpperCase();
    var seen = {};
    var issues = [];
    var recoverableTotal = 0;
    var rowsParsed = 0;

    for (var i = 0; i < parsed.rows.length; i++) {
      var r = parsed.rows[i];
      var awb = pickField(r, [/tracking/i, /awb/i, /parcel/i, /shipment/i, /sendungsnummer/i]) || ("ROW-" + (i + 1));
      var carrier = pickField(r, [/carrier/i, /provider/i, /dienstleister/i]) || "Carrier";
      var inv = pickField(r, [/invoice/i, /rechnung/i]) || "INV";
      var code = pickField(r, [/charge_code/i, /surcharge_code/i, /code/i, /type/i]) || "BASE";
      var dedupeKey = [carrier, inv, awb, code].join("|").toLowerCase();
      var billed = parseMoney(pickField(r, [/billed/i, /invoice_amount/i, /charged/i, /betrag/i, /amount/i]));
      if (billed === null) continue;
      rowsParsed++;

      if (billed < 0) {
        // Credit note already issued
        continue;
      }
      if (seen[dedupeKey]) {
        issues.push({
          tracking: awb,
          carrier: carrier,
          issue: "Duplicate billed line (" + code + ")",
          expected: 0,
          billed: round2(billed),
          claim: round2(billed)
        });
        recoverableTotal += billed;
        continue;
      }
      seen[dedupeKey] = true;

      var expected = parseMoney(pickField(r, [/expected/i, /contract/i, /quoted/i, /tariff/i]));
      var actualKg = parseMoney(pickField(r, [/actual_kg/i, /actual_weight/i, /weight_kg/i, /gewicht/i]));
      var billedKg = parseMoney(pickField(r, [/billed_kg/i, /billed_weight/i, /vol_kg/i]));
      var lenCm = parseMoney(pickField(r, [/length/i, /len_cm/i, /l_cm/i]));
      var widCm = parseMoney(pickField(r, [/width/i, /wid_cm/i, /w_cm/i]));
      var hgtCm = parseMoney(pickField(r, [/height/i, /hgt_cm/i, /h_cm/i]));
      var slaDays = parseMoney(pickField(r, [/transit_days/i, /days_late/i, /delay_days/i]));
      var status = pickField(r, [/status/i, /delivery/i, /sla/i]).toLowerCase();

      var claim = 0;
      var reason = "";
      var divisor = /dpd/i.test(carrier) ? 4000 : 5000;

      if (expected !== null && billed > expected + 0.01) {
        claim = billed - expected;
        reason = "Rate or surcharge above contract";
      } else if (actualKg !== null && billedKg !== null && billedKg > actualKg + 0.25) {
        var volKg = (lenCm && widCm && hgtCm) ? (lenCm * widCm * hgtCm) / divisor : actualKg;
        var fairKg = Math.max(actualKg, volKg);
        if (billedKg > fairKg + 0.25) {
          var overRatio = Math.min(0.65, (billedKg - fairKg) / billedKg);
          claim = billed * overRatio;
          reason = "Dim-weight overcharge (divisor " + divisor + ")";
        }
      }

      if (claim <= 0 && (/late|lost|damaged|breach/i.test(status) || (slaDays !== null && slaDays > 5))) {
        claim = /lost/i.test(status) ? billed : billed * 0.5;
        reason = /lost/i.test(status) ? "Carrier SLA breach (lost parcel)" : "Late delivery SLA claim";
      }

      if (claim > 0.01) {
        var capped = Math.min(billed, round2(claim));
        issues.push({
          tracking: awb,
          carrier: carrier,
          issue: reason,
          expected: expected !== null ? round2(expected) : round2(Math.max(0, billed - capped)),
          billed: round2(billed),
          claim: capped
        });
        recoverableTotal += capped;
      }
    }

    var lines = ["tracking_number,carrier,currency,issue,expected_cost,billed_cost,claim_amount"];
    for (var j = 0; j < issues.length; j++) {
      var it = issues[j];
      lines.push([
        csvEsc(it.tracking),
        csvEsc(it.carrier),
        csvEsc(curr),
        csvEsc(it.issue),
        it.expected.toFixed(2),
        it.billed.toFixed(2),
        it.claim.toFixed(2)
      ].join(","));
    }

    return {
      rowsParsed: rowsParsed,
      issueCount: issues.length,
      recoverableTotal: round2(recoverableTotal),
      issues: issues,
      disputeCsv: lines.join("\n") + "\n"
    };
  }

  function auditGatewayCsv(csvText, currency) {
    var parsed = parseCsv(csvText);
    var curr = String(currency || "EUR").toUpperCase();
    var payouts = {};
    var rowsParsed = 0;
    var grossTotal = 0;
    var feeTotal = 0;
    var netTotal = 0;
    var refundTotal = 0;
    var suspenseCount = 0;

    for (var i = 0; i < parsed.rows.length; i++) {
      var r = parsed.rows[i];
      var pid = pickField(r, [/payout_id/i, /settlement_id/i, /batch/i, /reference/i]) || ("PAYOUT-" + (i + 1));
      var gw = pickField(r, [/gateway/i, /provider/i, /source/i, /channel/i]) || "EU Gateway";
      var dt = pickField(r, [/invoice_date/i, /leistungsdatum/i, /payout_date/i, /date/i, /created/i]) || new Date().toISOString().slice(0, 10);
      var status = pickField(r, [/status/i, /type/i]).toLowerCase();

      var gross = parseMoney(pickField(r, [/gross/i, /order_amount/i, /subtotal/i, /sales/i, /brutto/i]));
      var fee = parseMoney(pickField(r, [/fee/i, /commission/i, /fx_fee/i, /gebuehr/i, /charges/i]));
      var refund = parseMoney(pickField(r, [/refund/i, /chargeback/i, /return/i]));
      var net = parseMoney(pickField(r, [/net/i, /payout_amount/i, /settled/i, /auszahlung/i, /amount/i]));

      if (gross === null && net === null && fee === null) continue;
      rowsParsed++;

      if (gross === null && net !== null) {
        gross = net + Math.abs(fee || 0);
      }
      var absFee = Math.abs(fee || 0);
      var refVal = refund !== null ? Math.abs(refund) : 0;
      if (/refund/i.test(status) && (gross || 0) > 0 && refVal === 0) {
        suspenseCount++;
      }
      if (net === null) {
        net = (gross || 0) - absFee - refVal;
      }

      var key = gw + "|" + pid;
      if (!payouts[key]) {
        payouts[key] = { date: dt.slice(0, 10), gateway: gw, payoutId: pid, gross: 0, fee: 0, refund: 0, net: 0 };
      }
      payouts[key].gross += (gross || 0);
      payouts[key].fee += absFee;
      payouts[key].refund += refVal;
      payouts[key].net += net;

      grossTotal += (gross || 0);
      feeTotal += absFee;
      refundTotal += refVal;
      netTotal += net;
    }

    var keys = Object.keys(payouts);
    var imbalanceCount = suspenseCount;
    var lines = ["date,gateway,payout_id,account_code,account_name,currency,debit,credit"];
    for (var k = 0; k < keys.length; k++) {
      var p = payouts[keys[k]];
      var g = round2(p.gross);
      var f = round2(p.fee);
      var rf = round2(p.refund);
      var n = round2(p.net);
      var diff = round2(g - f - rf - n);
      if (Math.abs(diff) > 0.02) imbalanceCount++;

      lines.push([csvEsc(p.date), csvEsc(p.gateway), csvEsc(p.payoutId), "1460", "Geldtransit Clearing", curr, n.toFixed(2), "0.00"].join(","));
      if (f > 0) {
        lines.push([csvEsc(p.date), csvEsc(p.gateway), csvEsc(p.payoutId), "4970", "Gateway and FX Fees", curr, f.toFixed(2), "0.00"].join(","));
      }
      if (rf > 0) {
        lines.push([csvEsc(p.date), csvEsc(p.gateway), csvEsc(p.payoutId), "4736", "Refunds and Chargebacks", curr, rf.toFixed(2), "0.00"].join(","));
      }
      if (Math.abs(diff) > 0.02) {
        lines.push([csvEsc(p.date), csvEsc(p.gateway), csvEsc(p.payoutId), "2999", "Suspense Review", curr, diff > 0 ? diff.toFixed(2) : "0.00", diff < 0 ? Math.abs(diff).toFixed(2) : "0.00"].join(","));
      }
      lines.push([csvEsc(p.date), csvEsc(p.gateway), csvEsc(p.payoutId), "4000", "Gross Order Revenue", curr, "0.00", g.toFixed(2)].join(","));
    }

    return {
      rowsParsed: rowsParsed,
      payoutCount: keys.length,
      grossTotal: round2(grossTotal),
      feeTotal: round2(feeTotal),
      refundTotal: round2(refundTotal),
      netTotal: round2(netTotal),
      imbalanceCount: imbalanceCount,
      journalCsv: lines.join("\n") + "\n"
    };
  }

  function auditRoasCsv(csvText, currency) {
    var parsed = parseCsv(csvText);
    var seenOrders = {};
    var uniqueOrders = 0;
    var grossSales = 0;
    var refundedTotal = 0;
    var netRevenue = 0;

    for (var i = 0; i < parsed.rows.length; i++) {
      var r = parsed.rows[i];
      var oid = pickField(r, [/^name$/i, /order_id/i, /order_number/i, /^id$/i]) || ("ORD-" + (i + 1));
      var fin = pickField(r, [/financial_status/i, /financial status/i, /status/i]).toLowerCase();
      if (/void|cancel/i.test(fin)) continue;

      if (seenOrders[oid]) continue;
      seenOrders[oid] = true;

      var sub = parseMoney(pickField(r, [/subtotal/i, /gross_sales/i, /total/i, /revenue/i, /amount/i]));
      var disc = parseMoney(pickField(r, [/discount_amount/i, /discount amount/i, /discounts/i])) || 0;
      var ref = parseMoney(pickField(r, [/refunded_amount/i, /refunded/i, /refund/i])) || 0;
      if (sub === null) continue;

      uniqueOrders++;
      var orderGross = Math.max(0, sub - Math.abs(disc));
      grossSales += orderGross;
      if (/refund/i.test(fin) && ref === 0) {
        ref = orderGross;
      }
      refundedTotal += Math.abs(ref);
      netRevenue += Math.max(0, orderGross - Math.abs(ref));
    }

    var refundRatePct = grossSales > 0 ? round2((refundedTotal / grossSales) * 100) : 0;
    return {
      currency: String(currency || "EUR").toUpperCase(),
      uniqueOrders: uniqueOrders,
      grossSales: round2(grossSales),
      refundedTotal: round2(refundedTotal),
      refundRatePct: refundRatePct,
      netRevenue: round2(netRevenue)
    };
  }

  var api = {
    config: CONFIG,
    isValidKey: isValidKey,
    getLicense: getLicense,
    isActive: isActive,
    activateKey: activateKey,
    clearPass: clearPass,
    getCheckoutUrl: getCheckoutUrl,
    getPriceLabel: getPriceLabel,
    getExportFooter: getExportFooter,
    parseCsv: parseCsv,
    parseMoney: parseMoney,
    audit3plCsv: audit3plCsv,
    auditGatewayCsv: auditGatewayCsv,
    auditRoasCsv: auditRoasCsv
  };

  root.AKIO_OPS_PASS = CONFIG;
  root.AkioOpsPass = api;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof window !== "undefined" ? window : globalThis);
