"""Deterministic SEC Company Facts health indicators with explicit provenance.

This monitor is descriptive. It assigns no composite score, probability, or
investment recommendation. All Company Facts values are SEC-reported base
units; formulas and eligible tags are deliberately explicit below.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json


VERSION = 1
METRICS = (
    ("current_ratio", "Current Ratio"),
    ("quick_ratio", "Quick Ratio"),
    ("operating_margin", "Operating Margin"),
    ("total_debt_equity", "Total Debt / Equity"),
    ("interest_coverage", "Interest Coverage"),
)
ANNUAL_FORMS = {"10-K", "10-K/A"}
INSTANT_FORMS = ANNUAL_FORMS | {"10-Q", "10-Q/A"}

# Ordered aliases are alternatives, never additive. Debt components are
# carrying-value balances only. Broad totals corroborate their sum; they are
# never added to the selected components.
TAGS = {
    "current_assets": ("AssetsCurrent",),
    "current_liabilities": ("LiabilitiesCurrent",),
    "cash": ("CashAndCashEquivalentsAtCarryingValue",),
    "receivables": ("AccountsReceivableNetCurrent",),
    "operating_income": ("OperatingIncomeLoss",),
    "revenue": ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"),
    "noncurrent_debt": ("LongTermDebtNoncurrent", "ConvertibleDebtNoncurrent"),
    "current_debt": ("LongTermDebtCurrent", "ConvertibleDebtCurrent"),
    "reported_debt_total": ("LongTermDebt", "DebtLongtermAndShorttermCombinedAmount"),
    "equity": ("StockholdersEquity",),
    "interest_expense": ("InterestExpenseNonoperating", "InterestExpense", "InterestAndDebtExpense"),
}

FORMULAS = {
    "current_ratio": "current assets / current liabilities",
    "quick_ratio": "(cash and cash equivalents + net current receivables) / current liabilities; excludes inventory and investments",
    "operating_margin": "operating income / revenue for the same annual period",
    "total_debt_equity": "(current and noncurrent carrying-value long-term and convertible debt components) / stockholders' equity; an available same-filing broad debt total must reconcile to the component sum; excludes fair-value debt, leases, maturity schedules, debt securities, and other short-term borrowings",
    "interest_coverage": "operating income / interest expense for the same annual period",
}


def _sha(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    return hashlib.sha256(data).hexdigest()


def _date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _number(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _history_map(history):
    return {r.get("accessionNumber"): r for r in history if r.get("accessionNumber")}


def _all_facts(raw, history, cik, ticker, currency):
    rows = {}
    history_by_accn = _history_map(history)
    taxonomy = raw.get("facts", {}).get("us-gaap", {})
    for name, concept in taxonomy.items():
        tag = "us-gaap:" + name
        for unit, observations in concept.get("units", {}).items():
            for row in observations:
                accn = row.get("accn")
                filing = history_by_accn.get(accn, {})
                form = row.get("form") or filing.get("form")
                if (unit != currency or form not in INSTANT_FORMS or not accn
                        or not row.get("end") or accn != filing.get("accessionNumber")
                        or form != filing.get("form")
                        or (row.get("filed") and filing.get("filingDate")
                            and row["filed"] != filing["filingDate"])):
                    continue
                value = _number(row.get("val"))
                if value is None:
                    continue
                url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/{accn}-index.html"
                detail = {"ticker": ticker, "issuer_cik": str(cik).zfill(10), "tag": tag,
                          "val": int(value) if value == value.to_integral_value() else float(value),
                          "source_value": row["val"], "unit": unit, "currency": currency,
                          "form": form, "accn": accn, "filed": row.get("filed") or filing.get("filingDate"),
                          "start": row.get("start"), "end": row["end"], "filing_url": url,
                          "scale": 0, "source": "SEC Company Facts (base units)"}
                rows.setdefault(name, {}).setdefault(unit, []).append(detail)
    return rows


def _choose(rows, aliases, target_end, currency, *, duration=None, forms=None, ambiguous_aliases=False):
    """Pick one alias deterministically; report same-date filing conflicts."""
    if ambiguous_aliases:
        candidates = []
        for alias in aliases:
            candidates.extend(r for r in rows.get(alias, {}).get(currency, [])
                              if r.get("end") == target_end and (forms is None or r.get("form") in forms)
                              and ((duration is None and not r.get("start")) or
                                   (duration is not None and r.get("start") == duration[0]
                                    and r.get("end") == duration[1])))
        if candidates:
            latest_filed = max(r.get("filed") or "" for r in candidates)
            latest = [r for r in candidates if (r.get("filed") or "") == latest_filed]
            if len({str(r["val"]) for r in latest}) > 1:
                details = "; ".join(f"{r['tag']}={r['source_value']} {r['unit']} ({r['form']} {r['accn']}, filed {r.get('filed')}, end {r['end']})"
                                     for r in sorted(latest, key=lambda item: (item['tag'], item['accn'])))
                return None, "conflicting alias definitions in same-period facts: " + details
            latest_tag = next((tag for tag in aliases if any(r["tag"].endswith(":" + tag) for r in latest)), None)
            if latest_tag:
                latest = [r for r in latest if r["tag"].endswith(":" + latest_tag)]
                if len({r["accn"] for r in latest}) != 1:
                    return None, "conflicting accessions for the selected debt fact"
                return latest[0], None
            return latest[0], None
        return None, "no compatible verified fact was available"
    for alias in aliases:
        candidates = [r for r in rows.get(alias, {}).get(currency, [])
                      if r.get("end") == target_end and (forms is None or r.get("form") in forms)
                      and ((duration is None and not r.get("start")) or
                           (duration is not None and r.get("start") == duration[0]
                            and r.get("end") == duration[1]))]
        if not candidates:
            continue
        latest_filed = max(r.get("filed") or "" for r in candidates)
        latest = [r for r in candidates if (r.get("filed") or "") == latest_filed]
        identities = {(r["accn"], str(r["val"])) for r in latest}
        values = {str(r["val"]) for r in latest}
        if len(values) != 1 or len(identities) != 1:
            details = "; ".join(f"{r['tag']}={r['source_value']} {r['unit']} ({r['form']} {r['accn']}, filed {r.get('filed')}, end {r['end']})"
                                 for r in sorted(latest, key=lambda item: (item['accn'], str(item['val']))))
            return None, "conflicting facts for the same tag, period, unit, and latest filing date: " + details
        return latest[0], None
    return None, "no compatible verified fact was available"


def _debt_inputs(rows, target_end, currency, forms):
    """Select carrying-value components from one filing and reconcile its total."""
    chosen = {"noncurrent_debt": None, "current_debt": None, "reported_total": None}
    component_names = (*TAGS["noncurrent_debt"], *TAGS["current_debt"])
    candidates = [fact for name in component_names for fact in rows.get(name, {}).get(currency, [])
                  if fact.get("end") == target_end and not fact.get("start") and fact.get("form") in forms]
    if not candidates:
        reason = "no compatible verified carrying-value debt components were available"
        return chosen, reason
    latest_filed = max(fact.get("filed") or "" for fact in candidates)
    latest = [fact for fact in candidates if (fact.get("filed") or "") == latest_filed]
    accessions = {fact.get("accn") for fact in latest}
    if len(accessions) != 1:
        return chosen, "debt components have conflicting latest accessions"
    accession = next(iter(accessions))
    same_filing = [fact for fact in latest if fact.get("accn") == accession]
    provenance = {(fact.get("ticker"), fact.get("issuer_cik"), fact.get("accn"), fact.get("form"),
                   fact.get("filed"), fact.get("end"), fact.get("currency"), fact.get("unit"))
                  for fact in same_filing}
    if len(provenance) != 1:
        return chosen, "debt components have incompatible issuer, accession, form, date, currency, or units"

    for key in ("noncurrent_debt", "current_debt"):
        aliases = TAGS[key]
        matches = [fact for fact in same_filing if fact.get("tag", "").split(":", 1)[-1] in aliases]
        if not matches:
            continue
        # Multiple tag families in the same carrying-value class may overlap.
        # Identical duplicate rows of the same tag are harmless; aliases are
        # never summed or selected by magnitude.
        tags = {fact["tag"] for fact in matches}
        values = {str(fact["val"]) for fact in matches}
        if len(tags) != 1 or len(values) != 1:
            return chosen, f"ambiguous or overlapping {key.replace('_', ' ')} carrying-value components"
        chosen[key] = matches[0]

    if not chosen["noncurrent_debt"] or not chosen["current_debt"]:
        missing = [name for name in ("noncurrent_debt", "current_debt") if not chosen[name]]
        return chosen, "required carrying-value debt component(s) missing: " + ", ".join(missing)

    totals = [fact for name in TAGS["reported_debt_total"] for fact in rows.get(name, {}).get(currency, [])
              if fact.get("end") == target_end and not fact.get("start") and fact.get("form") in forms
              and fact.get("accn") == accession]
    if totals:
        chosen["reported_total"] = totals[0]
        total_provenance = {(fact.get("ticker"), fact.get("issuer_cik"), fact.get("accn"), fact.get("form"),
                             fact.get("filed"), fact.get("end"), fact.get("currency"), fact.get("unit"))
                            for fact in totals}
        if len(total_provenance) != 1 or total_provenance != provenance:
            return chosen, "reported debt total has incompatible component provenance"
        if len({str(fact["val"]) for fact in totals}) != 1:
            return chosen, "conflicting broad debt totals in the same filing"
        reported_total = totals[0]
        component_sum = (_number(chosen["noncurrent_debt"]["val"])
                         + _number(chosen["current_debt"]["val"]))
        if _number(reported_total["val"]) != component_sum:
            return chosen, "reported broad debt total does not reconcile with carrying-value components"
        chosen["reported_total"] = reported_total
    return chosen, None


def _annual_period(facts):
    period = facts.get("current_period") or {}
    start, end = period.get("start"), period.get("end")
    if not start or not end or not 330 <= (_date(end) - _date(start)).days <= 400:
        return None
    return start, end


def _fact_inputs(rows, target_end, currency, *, duration=None, annual=False):
    chosen, reasons = {}, {}
    forms = ANNUAL_FORMS if annual else INSTANT_FORMS
    for key, aliases in TAGS.items():
        if key in {"noncurrent_debt", "current_debt", "reported_debt_total"}:
            continue
        # Annual operating inputs must be full-year durations. Balance-sheet
        # inputs are exact-date instants even when selected from a 10-K.
        use_duration = duration if annual and key in {"operating_income", "revenue", "interest_expense"} else None
        record, reason = _choose(rows, aliases, target_end, currency, duration=use_duration, forms=forms,
                                 ambiguous_aliases=key == "interest_expense")
        chosen[key], reasons[key] = record, reason
    debt, debt_reason = _debt_inputs(rows, target_end, currency, forms) if target_end else (
        {"noncurrent_debt": None, "current_debt": None, "reported_total": None},
        "no compatible reporting date was available")
    chosen.update(debt)
    reasons["debt_reconciliation"] = debt_reason
    return chosen, reasons


def _metric(key, inputs, formula, period, previous=None, reason=None):
    required = {
        "current_ratio": ("current_assets", "current_liabilities"),
        "quick_ratio": ("cash", "receivables", "current_liabilities"),
        "operating_margin": ("operating_income", "revenue"),
        "total_debt_equity": ("noncurrent_debt", "current_debt", "equity"),
        "interest_coverage": ("operating_income", "interest_expense"),
    }[key]
    missing = [name for name in required if not inputs.get(name)]
    value, why = None, reason
    if why is None and missing:
        why = "; ".join(
            f"{name}: {inputs.get('_reasons', {}).get(name, inputs.get('_reasons', {}).get('debt_reconciliation', 'required input missing'))}"
            for name in missing)
    if (why is None and key == "total_debt_equity"
            and inputs.get("_reasons", {}).get("debt_reconciliation")):
        why = inputs["_reasons"]["debt_reconciliation"]
    if why is None and key in {"current_ratio", "quick_ratio"}:
        denominator = _number(inputs["current_liabilities"]["val"])
        numerator = (_number(inputs["current_assets"]["val"]) if key == "current_ratio" else
                     _number(inputs["cash"]["val"]) + _number(inputs["receivables"]["val"]))
        if denominator == 0:
            why = "current liabilities denominator is zero"
        elif denominator < 0:
            why = "current liabilities denominator is negative"
        elif numerator < 0:
            why = "reported liquidity numerator is negative"
        else:
            value = numerator / denominator
    elif why is None and key == "operating_margin":
        denom = _number(inputs["revenue"]["val"])
        if denom == 0:
            why = "revenue denominator is zero"
        elif denom < 0:
            why = "reported revenue denominator is negative"
        else:
            value = _number(inputs["operating_income"]["val"]) / denom
    elif why is None and key == "total_debt_equity":
        denom = _number(inputs["equity"]["val"])
        debt_values = (_number(inputs["noncurrent_debt"]["val"]), _number(inputs["current_debt"]["val"]))
        if denom == 0:
            why = "stockholders' equity denominator is zero"
        elif denom < 0:
            why = "stockholders' equity is negative; debt/equity is not a reliable leverage ratio"
        elif any(value < 0 for value in debt_values):
            why = "a reported debt input is negative; debt scope or sign convention is ambiguous"
        else:
            value = sum(debt_values) / denom
    elif why is None and key == "interest_coverage":
        denom = _number(inputs["interest_expense"]["val"])
        if denom == 0:
            why = "reported interest expense denominator is zero"
        elif denom < 0:
            why = "reported interest expense is negative; sign convention is ambiguous"
        else:
            value = _number(inputs["operating_income"]["val"]) / denom
    if value is not None and not value.is_finite():
        value, why = None, "calculation produced a non-finite value"
    direction = ("not available (current metric unavailable)" if value is None else
                 "not available (no compatible previous period)" if previous is None else
                 "not available (previous metric unavailable)" if previous.get("value") is None else (
        "increased" if value > Decimal(str(previous["value"])) else
        "decreased" if value < Decimal(str(previous["value"])) else "unchanged"))
    return {"key": key, "label": dict(METRICS)[key], "value": float(value) if value is not None else None,
            "unit": "fraction" if key == "operating_margin" else "multiple",
            "formula": FORMULAS[key], "period": period,
            "inputs": ({**{n: inputs.get(n) for n in required},
                        "reported_total": inputs.get("reported_total")}
                       if key == "total_debt_equity" else {n: inputs.get(n) for n in required}),
            "reason": why, "previous": previous, "direction": direction}


def _risk(metric):
    value = metric["value"]
    if value is None:
        return "Unavailable; " + metric["reason"] + "."
    key = metric["key"]
    if key in {"current_ratio", "quick_ratio"}:
        return ("Reported numerator is below current liabilities." if value < 1 else
                "Reported numerator is at least current liabilities; this is a balance-sheet comparison, not a solvency forecast.")
    if key == "operating_margin":
        return "Operating loss is reported." if value < 0 else "Operating income is positive relative to revenue; no universal distress cutoff is applied."
    if key == "total_debt_equity":
        return "Debt is expressed relative to positive reported equity; no universal distress cutoff is applied."
    return ("Operating income is below reported interest expense." if value < 1 else
            "Operating income is at least reported interest expense; this is not a debt-service forecast.")


def _period_label(period):
    if not period:
        return "not available"
    if "start" in period:
        return f"{period['start']} through {period['end']}"
    return f"as of {period.get('end', 'not available')}"


def _display_value(metric):
    if metric["value"] is None:
        return "N/A (" + metric["reason"] + ")"
    if metric["key"] == "operating_margin":
        return f"{metric['value'] * 100:.10g}%"
    # Keep the source file ASCII-safe; generated Markdown remains UTF-8 and
    # contains the actual multiplication sign.
    return f"{metric['value']:.10g}\u00D7"


def _sentence(value):
    """Render one terminal period without duplicating existing punctuation."""
    return str(value).rstrip().rstrip(".") + "."


def calculate(raw, facts, history, submissions, company):
    """Build current/prior indicators from one issuer's exact-period SEC facts."""
    cik = str(company["cik"]).zfill(10)
    ticker, currency = company["ticker"], facts.get("currency")
    saved_company = facts.get("company", {})
    if (not currency or str(raw.get("cik", cik)).zfill(10) != cik
            or str(saved_company.get("cik", cik)).zfill(10) != cik
            or saved_company.get("ticker", ticker).upper() != ticker.upper()):
        raise ValueError("Company Facts issuer identity or currency does not match the run.")
    rows = _all_facts(raw, history, cik, ticker, currency)
    sic = submissions.get("sic")
    try:
        financial_sector = 6000 <= int(sic) <= 6799
        sector_known = True
    except (TypeError, ValueError):
        financial_sector = False
        sector_known = False
    source_periods = {}
    latest_assets = [r for tag in TAGS["current_assets"] for r in rows.get(tag, {}).get(currency, [])
                     if r.get("form") in INSTANT_FORMS and not r.get("start")]
    current_end = max((r["end"] for r in latest_assets), default=None)
    current_inputs, current_reasons = _fact_inputs(rows, current_end, currency) if current_end else ({}, {})
    current_inputs["_reasons"] = current_reasons
    current_period = {"end": current_end} if current_end else None

    prior_end = None
    if current_end:
        dates = sorted({r["end"] for tag in TAGS["current_assets"] for r in rows.get(tag, {}).get(currency, [])
                        if not r.get("start") and r["end"] < current_end
                        and 330 <= (_date(current_end)-_date(r["end"])).days <= 400}, reverse=True)
        prior_end = dates[0] if dates else None
    prior_inputs, prior_reasons = _fact_inputs(rows, prior_end, currency) if prior_end else ({}, {})
    prior_inputs["_reasons"] = prior_reasons
    prior_period = {"end": prior_end} if prior_end else None

    annual = _annual_period(facts)
    annual_inputs, annual_reasons = _fact_inputs(rows, annual[1], currency, duration=annual, annual=True) if annual else ({}, {})
    annual_inputs["_reasons"] = annual_reasons
    def aligned_step4_fact(concept_name, slot, period):
        concept = facts.get("concepts", {}).get(concept_name, {})
        original = concept.get(slot)
        if not original:
            return None, "no aligned Step 4 fact was available"
        if (not period or original.get("start") != period[0] or original.get("end") != period[1]
                or original.get("unit") != currency):
            return None, "Step 4 fact does not match the monitor's exact annual period and currency"
        tag_name = original.get("tag", "").split(":", 1)[-1]
        raw_record, issue = _choose(rows, (tag_name,), period[1], currency,
                                    duration=period, forms=ANNUAL_FORMS)
        if (issue or not raw_record or raw_record.get("accn") != original.get("accn")
                or str(raw_record.get("val")) != str(original.get("val"))):
            return None, issue or "Step 4 fact does not match its saved SEC Company Facts accession/value"
        return raw_record, None
    # Keep the monitor's revenue definition identical to the already selected
    # Step 4 revenue fact; never switch silently between total revenue/net sales.
    if annual:
        for name in ("revenue", "operating_income"):
            annual_inputs[name], annual_reasons[name] = aligned_step4_fact(name, "current", annual)
        annual_inputs["_reasons"] = annual_reasons
    prior_period_data = facts.get("prior_period") or {}
    prior_annual = tuple(prior_period_data.get(k) for k in ("start", "end"))
    if (not all(prior_annual) or not 330 <= (_date(annual[1]) - _date(prior_annual[1])).days <= 400):
        prior_annual = None
    prior_annual_inputs, prior_annual_reasons = _fact_inputs(rows, prior_annual[1], currency,
        duration=prior_annual, annual=True) if prior_annual else ({}, {})
    prior_annual_inputs["_reasons"] = prior_annual_reasons
    if prior_annual:
        for name in ("revenue", "operating_income"):
            prior_annual_inputs[name], prior_annual_reasons[name] = aligned_step4_fact(name, "prior", prior_annual)
        prior_annual_inputs["_reasons"] = prior_annual_reasons

    metrics = {}
    for key, _ in METRICS:
        if financial_sector or not sector_known:
            exclusion = (f"SEC SIC {sic} identifies a financial-sector issuer; generic corporate distress ratios are not comparable"
                         if financial_sector else "SEC SIC is unavailable; financial-sector comparability cannot be established")
            current = _metric(key, {}, FORMULAS[key], None,
                              reason=exclusion)
            prior = None
        elif key in {"current_ratio", "quick_ratio", "total_debt_equity"}:
            period = current_period
            prev = (_metric(key, prior_inputs, FORMULAS[key], prior_period) if prior_period else None)
            current = _metric(key, current_inputs, FORMULAS[key], period, previous=prev)
            prior = prev
        elif key == "operating_margin":
            p = {"start": annual[0], "end": annual[1]} if annual else None
            prev_p = {"start": prior_annual[0], "end": prior_annual[1]} if prior_annual else None
            prev = _metric(key, prior_annual_inputs, FORMULAS[key], prev_p) if prev_p else None
            current = _metric(key, annual_inputs, FORMULAS[key], p, previous=prev)
            prior = prev
        else:
            p = {"start": annual[0], "end": annual[1]} if annual else None
            prev_p = {"start": prior_annual[0], "end": prior_annual[1]} if prior_annual else None
            prev = _metric(key, prior_annual_inputs, FORMULAS[key], prev_p) if prev_p else None
            current = _metric(key, annual_inputs, FORMULAS[key], p, previous=prev)
            prior = prev
        current["risk_interpretation"] = _risk(current)
        if prior:
            prior["risk_interpretation"] = _risk(prior)
        metrics[key] = {"current": current, "previous": prior}
    return {"version": VERSION, "ticker": ticker, "issuer_cik": cik, "currency": currency,
            "financial_sector": financial_sector, "sector_classification_available": sector_known,
            "sic": sic, "formulas": FORMULAS,
            "metrics": metrics, "companyfacts_sha256": _sha(raw), "filing_history_sha256": _sha(history)}


def render_section(scorecard):
    lines = ["## Financial Health & Distress", "",
             "Deterministic SEC XBRL indicators; no composite score or investment recommendation. "
             "Amounts use the reported currency in base units. YoY comparisons appear only for compatible periods.", "",
             "| Metric | Current | Previous | Direction | Interpretation |",
             "|---|---:|---:|---|---|"]
    for key, label in METRICS:
        metric = scorecard["metrics"][key]["current"]
        previous = scorecard["metrics"][key]["previous"]
        current_value = _display_value(metric)
        previous_value = ("N/A (no compatible previous period)" if not previous else
                          _display_value(previous))
        cells = (label, current_value, previous_value, metric["direction"], metric["risk_interpretation"])
        lines.append("| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in cells) + " |")
    lines += ["", "### Detailed evidence", ""]
    for key, label in METRICS:
        lines += [f"#### {label}", "", f"Formula: {FORMULAS[key]}.", ""]
        for period_name, metric in (("Current", scorecard["metrics"][key]["current"]),
                                    ("Previous comparable", scorecard["metrics"][key]["previous"])):
            if metric is None:
                continue
            lines += [f"{period_name} period: {_period_label(metric['period'])}.",
                      f"Value: {_display_value(metric)}.",
                      *([f"Direction: {metric['direction']}."] if period_name == "Current" else []),
                      f"Interpretation: {_sentence(metric['risk_interpretation'])}",
                      f"Availability: {metric['reason'] or 'calculated from compatible verified inputs'}.",
                      "Inputs:"]
            facts = [(name, fact) for name, fact in metric["inputs"].items() if fact]
            if not facts:
                lines.append("- No compatible source facts.")
            for name, fact in facts:
                fact_period = _period_label({"start": fact.get("start"), "end": fact["end"]}
                                            if fact.get("start") else {"end": fact["end"]})
                lines.append(
                    f"- {name}: {fact['tag']} = {fact.get('source_value', fact['val'])} "
                    f"{fact['unit']} ({fact.get('currency', fact['unit'])}; issuer {fact.get('ticker')} "
                    f"CIK {fact.get('issuer_cik')}; scale {fact.get('scale', 'not stated')}); "
                    f"{fact_period}; {fact['form']} filed {fact.get('filed', 'not stated')}; "
                    f"accession {fact['accn']}; [{fact['form']} filing]({fact['filing_url']}).")
        lines.append("")
    lines += ["Definitions: " + "; ".join(f"{label}: {FORMULAS[key]}" for key, label in METRICS) + ".", ""]
    return "\n".join(lines).rstrip("\n")


def render_report_record(scorecard):
    """Embed the deterministic section as one verifier-readable evidence record."""
    payload = {"id": "financial_health",
               "record": {"kind": "financial_health", "scorecard": scorecard},
               "source": {"file": "financial_health.json"}}
    return ("<!-- desk-record " + json.dumps(payload, ensure_ascii=True, separators=(",", ":")) + " -->\n"
            + render_section(scorecard) + "\n<!-- /desk-record -->")


def validate_scorecard(scorecard, raw, facts, history, submissions, company):
    expected = calculate(raw, facts, history, submissions, company)
    if scorecard != expected:
        raise ValueError("Financial health scorecard differs from its saved SEC facts or provenance.")
    return expected
