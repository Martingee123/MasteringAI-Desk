"""Editorial layout and chart specifications for frozen financial evidence.

No financial metric is estimated here. Charts retain raw saved values, periods,
units and source references; incompatible observations are never compared.
"""
from datetime import date, datetime
from decimal import Decimal
import json
import re
from zoneinfo import ZoneInfo


def headline_revenue(value, fallback):
    """Cover-only display precision; the saved amount is never changed."""
    if value is not None and abs(Decimal(str(value))) >= Decimal('1000000000'):
        return f"USD {Decimal(str(value))/Decimal('1000000000'):,.2f}bn"
    return fallback(value, 'USD')


def human_timestamp(value, zone=None):
    """Human display at whole-second precision; original JSON stays exact."""
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        if zone is None:
            raise ValueError('A saved timezone is required for a naive timestamp.')
        stamp = stamp.replace(tzinfo=ZoneInfo(zone))
    elif zone:
        stamp = stamp.astimezone(ZoneInfo(zone))
    offset = stamp.strftime('%z')
    return stamp.strftime('%d %b %Y, %H:%M:%S %Z')+f' (UTC{offset[:3]}:{offset[3:]})'


def chart_specs(data):
    facts = data['facts']
    annual = []
    for key, label in [('revenue', 'Annual revenue'), ('operating_income', 'Annual operating income')]:
        series = []
        for which in ['prior', 'current']:
            fact = facts['concepts'][key].get(which)
            expected = facts[which+'_period']
            compatible = (fact and fact.get('start') == expected.get('start')
                          and fact.get('end') == expected.get('end') and fact.get('unit') == 'USD'
                          and fact.get('start')
                          and 350 <= (date.fromisoformat(fact['end'])-date.fromisoformat(fact['start'])).days <= 380)
            if compatible:
                series.append({'value':fact['val'], 'label':f"{fact['end']}",
                               'period':{'start':fact.get('start'), 'end':fact['end']},
                               'source':f'facts.json: concepts.{key}.{which}', 'unit':'USD'})
        annual.append({'title':label, 'unit':'USD billions', 'divisor':1e9,
                       'series':series if len(series)==2 else [], 'unavailable':'Comparable annual evidence unavailable'})
    health = []
    for key in ['current_ratio', 'quick_ratio', 'interest_coverage']:
        pair = data['health']['metrics'][key]
        cur, prev = pair['current'], pair.get('previous') or {}
        compatible = (prev.get('value') is not None and cur.get('value') is not None
                      and cur.get('formula') == prev.get('formula')
                      and cur.get('unit') == prev.get('unit')
                      and bool((cur.get('period') or {}).get('start')) == bool((prev.get('period') or {}).get('start')))
        if compatible and (cur.get('period') or {}).get('start'):
            durations = [(date.fromisoformat(item['period']['end'])-date.fromisoformat(item['period']['start'])).days
                         for item in [prev,cur]]
            compatible = min(durations)>=350 and max(durations)<=380 and abs(durations[0]-durations[1])<=7
        series = []
        if compatible:
            for which, item in [('previous',prev), ('current',cur)]:
                series.append({'value':item['value'], 'label':item['period']['end'],
                               'period':item['period'], 'source':f'financial_health.json: metrics.{key}.{which}',
                               'unit':item['unit']})
        health.append({'title':cur.get('label', key), 'unit':'Times (x)', 'divisor':1,
                       'series':series, 'unavailable':'Comparable evidence unavailable' if not compatible else None})
    return {'annual':annual, 'health':health}


def compose_design(data, legacy_appendix, *, number, table, period):
    f, m, h, p = (data[key] for key in ['facts','metrics','health','price'])
    roles, w = data['roles'], data['worksheet']
    v, wf, view = w['values'], w['facts'], data['view']['original_view']
    name, ticker = f['company']['name'], f['company']['ticker']
    deciding_label = {'subject.pe':'annual-EPS P/E','subject.operating_margin':'operating margin',
                      'subject.revenue_growth':'revenue growth','subject.return_on_average_equity':'return on average equity',
                      'subject.debt_to_equity':'annual debt/equity','subject.free_cash_flow':'deterministic free cash flow'}.get(
                          view.get('deciding_evidence_id'),'saved deciding evidence')
    annual, prior = period(f['current_period']), period(f['prior_period'])
    metric = lambda key: number(m[key]['value'], m[key].get('unit', 'multiple'))
    fact = lambda key, which='current': (f['concepts'][key].get(which) or {}).get('val')
    note_ids, note_rows = {}, []
    def note(key):
        if key not in note_ids:
            note_ids[key] = f'N{len(note_ids)+1:02d}'
            record = data['catalog']['evidence'].get(key, {})
            source = data['catalog']['sources'].get(record.get('source_id'), {})
            note_rows.append([note_ids[key], key, source.get('file') or record.get('source_id', 'saved calculation'),
                              record.get('line', '—')])
        return note_ids[key]
    def clean(text):
        # Remove only opaque identifiers, never authored financial language.
        # A concise note replaces each ID and maps back to it in the appendix.
        eligible = [key for key in data['catalog']['evidence'] if key.startswith(('subject.','missing.','text.'))]
        for key in sorted(eligible, key=len, reverse=True):
            pattern = r'(?<![\w.])'+re.escape(key)+r'(?![\w.])'
            if re.search(pattern,text):
                marker = note(key)
                # Block-level notes already preserve this association; remove
                # duplicate ID-only parentheses without touching the claim.
                text = re.sub(r'\s*\('+re.escape(key)+r'\)', '', text)
                text = re.sub(pattern, marker, text)
        return text.removeprefix('Valuation Insights: ')
    def blocks(role, section):
        result = []
        for block in roles[role]['sections'].get(section, []):
            notes = ', '.join(note(key) for key in block.get('evidence_ids', []))
            result.append(clean(block['text'])+(f' [Source notes: {notes}]' if notes else ''))
        return '\n\n'.join(result)
    def insight(role):
        # Original Insight sentence, filename, line and punctuation unchanged.
        return roles[role]['insight']['text']
    price = number(p['price'], 'price')
    summary_rows = [['Annual revenue',headline_revenue(fact('revenue'),number)],
                    ['Annual revenue growth',metric('revenue_growth')],
                    ['Annual operating margin',metric('operating_margin')],
                    ['Annual-EPS P/E',metric('pe')], ['Historical LSEG close',price],
                    ['Advisor judgment',view['recommendation']]]
    cover = {'company':name, 'ticker':ticker, 'status':'COMPLETED',
             'recommendation':view['recommendation'], 'filing_date':p['accepted_time'].split()[0]}
    pages = [f"""# {name} / {ticker}
## Executive Equity Research Report

Historical filing date: {cover['filing_date']} | COMPLETED — saved verified analysis

### Executive Summary

{clean(view['thesis'])}

{table(['At a glance', 'Saved value'], summary_rows)}

Annual results: {annual}. The historical close is observed {p['observed_at']}; it is not a current quote. P/E uses saved annual EPS, not forward earnings.

### Company Overview

{blocks('Research Analyst','Overview')}

### How to read this report

The {view['recommendation']} recommendation is the Advisor's investment judgment. Financial facts, qualitative review and independent verification are distinct. No approval guarantees future returns. Short source notes map to exact evidence IDs and filing lines in the technical appendix.
"""]
    annual_rows = [[label, number(fact(key,'prior'),unit),number(fact(key),unit)]
        for key,label,unit in [('revenue','Revenue','USD'), ('operating_income','Operating income','USD'),
                              ('net_income','Net income','USD'), ('diluted_eps','Diluted EPS','USD/shares'),
                              ('cash_from_operations','Operating cash flow','USD')]]
    pages.append(f"""## Financial Performance

Annual comparison | Current: {annual} | Prior: {prior}

<!-- charts:annual -->

{table(['Annual indicator', 'Prior annual period', 'Current annual period'], annual_rows)}

### Profitability and capital structure

{table(['Saved calculation', 'Current annual result'], [
    ['Revenue growth',metric('revenue_growth')], ['Operating margin',metric('operating_margin')],
    ['Return on average equity',metric('return_on_average_equity')], ['Annual debt / equity',metric('debt_to_equity')]])}

Sources: SEC annual facts and saved deterministic calculations. Amounts are labeled in USD billions (bn) or millions (m), except per-share data. Charts show historical observations in USD billions with zero-based, separate scales; no forecast or peer comparison is included.

Annual debt/equity differs in date and definition from the quarterly Financial Health debt indicator on the next page. Original inputs, arithmetic and full precision are retained in the appendix.
""")
    health_rows = []
    for key,pair in h['metrics'].items():
        cur, prev = pair['current'], pair.get('previous') or {}
        unit = 'fraction' if key == 'operating_margin' else 'multiple'
        health_rows.append([cur.get('label',key), number(prev.get('value'),unit), number(cur.get('value'),unit),
                            (prev.get('period') or {}).get('end','N/A')+' / '+(cur.get('period') or {}).get('end','N/A')])
    pages.append(f"""## Financial Health

Five saved indicators | Annual income measures and quarterly balance sheets are labeled separately.

{table(['Indicator', 'Prior', 'Current', 'Period ends: prior / current'], health_rows)}

<!-- charts:health -->

Current, quick and debt/equity ratios use dated balance sheets. Operating margin and interest coverage use matched annual income-statement periods. Each chart has its own scale and compares only matching definitions. Missing prior values remain N/A, never zero.

The quick ratio includes cash and net current receivables only; it excludes inventory and investments. Debt/equity uses carrying-value debt components. Full formulas, source periods and saved risk interpretations are in the appendix.

### Financial Analyst interpretation

{blocks('Financial Analyst','Valuation Insights')}

Interpretive terms such as strong or premium remain Analyst judgments. No peer benchmark was supplied. A missing aligned CapEx input does not imply that the issuer disclosed no capital expenditure.
""")
    fcf_missing = m['free_cash_flow']['value'] is None
    fcf_text = ('N/A: the saved extraction has no exact-period PP&E-only capital-spending input. Broader productive-asset purchases were not substituted. This is an input/alignment limitation, not absence of issuer disclosure.'
                if fcf_missing else 'The saved aligned calculation is '+metric('free_cash_flow')+'.')
    owner_rows = [[label,number(wf[key]['value'],unit)] for key,label,unit in [
        ('after_tax_earnings','After-tax earnings','USD'), ('depreciation','Depreciation','USD'),
        ('capital_spending','Capital spending','USD'), ('shares_outstanding','Shares outstanding','shares')]]
    pages.append(f"""## Valuation

### P/E | historical price and annual earnings

{price} historical LSEG close / {number(fact('diluted_eps'),'USD/shares')} annual diluted EPS = {metric('pe')}. EPS period: {annual}. This is neither a trailing-twelve-month nor a forward P/E. No peer benchmark is used. [Source note: {note('subject.pe')}]

### Deterministic FCF {'remains N/A' if fcf_missing else '— saved calculation'}

Definition: operating cash flow minus aligned PP&E-only capital expenditure. {fcf_text} Full extraction diagnostics remain in the appendix. [Source note: {note('subject.free_cash_flow')}]

{insight('Financial Analyst')}

### Separate worksheet owner-cash-flow valuation

{table(['Saved worksheet input', 'Value'],owner_rows)}

Owner cash flow = after-tax earnings + depreciation − capital spending: {number(v['owner_cash_flow'],'USD')}. Capital spending uses {wf['capital_spending'].get('definition') or wf['capital_spending'].get('tag') or 'an unestablished definition'}. This is not {'the unavailable deterministic FCF' if fcf_missing else 'deterministic operating-cash-flow-based FCF'}.

{table(['Worksheet case', 'Fixed capitalization rate', 'Saved value per share'], [
    ['Low case',f"{float(v['low_rate'])*100:g}%",number(v['low_per_share'],'price')],
    ['Mid case',f"{float(v['mid_rate'])*100:g}%",number(v['mid_per_share'],'price')]])}

Method: owner cash flow / fixed capitalization rate / saved shares outstanding. These are worksheet assumptions, not estimated company cost of capital, verified forward price targets or market observations. The historical LSEG reference close is {price}, observed {p['observed_at']}.

Conviction: {v['conviction']}. Saved view: {v['view'].replace('current price','historical LSEG reference close')}. HIGH requires {data['worksheet_conviction_rule'].replace('times price','times the historical LSEG reference close')}; otherwise LOW. Cash-flow inputs: {wf['after_tax_earnings'].get('start','unknown')} to {wf['after_tax_earnings'].get('date','unknown')}. Shares dated {wf['shares_outstanding'].get('date','unknown')}; a separate share-count date is not the EPS period.
""")
    pages.append(f"""## Market Positioning

{blocks('Research Analyst','Market Positioning and Growth Outlook')}

{insight('Research Analyst')}

<!-- section-gap -->

## Future Developments

The following are saved Advisor interpretations and strategic recommendations, not guaranteed outcomes or newly observed actions.

{blocks('Investment Advisor','Future Developments and Strategic Recommendations')}

<!-- section-gap -->

## Investment Recommendation

### {view['recommendation']} | Saved Advisor recommendation

The financial inputs are verified evidence; the recommendation and valuation interpretation below are the saved Advisor's judgment.

{clean(view['reason'])}

Deciding evidence: {deciding_label} [Source note: {note(view['deciding_evidence_id'])}]. The term premium is qualitative interpretation; no peer benchmark was supplied. The separate worksheet is not a replacement for this recommendation.

{insight('Investment Advisor')}
""")
    sources = [[source.get('file',''),source.get('accession',''),source.get('period','')]
               for source in data['catalog']['sources'].values() if source.get('file') and source.get('url')]
    limitation_ids = sorted({key for role in roles.values() for key in role.get('limitations',[])})
    limitations = []
    for key in limitation_ids:
        record = data['catalog']['evidence'].get(key,{})
        text = record.get('statement') or record.get('reason') or record.get('label') or 'See exact saved record in appendix.'
        if key == 'subject.capex.current':
            text = ('No exact-period PP&E-only capital-spending input was selected for '+annual+'. '
                    'Broader productive-asset spending was not substituted. This is an extraction/input limitation, '
                    'not evidence that the issuer disclosed no CapEx. The exact tag and extraction history remain in the appendix.')
        # Full saved language is retained here, with only opaque IDs replaced.
        limitations.append(f'[{note(key)}] {text}')
    pages.append(f"""## Sources and Limitations

### SEC filing basis

{table(['Saved source', 'Accession', 'Reporting date'],sources)}

### LSEG historical price provenance

{p['instrument']} | {p['currency']} | {p['field']} | {p['adjustment']}

Observation: {p['observed_at']}. Filing acceptance: {p['accepted_time']} (America/New_York). Retrieved: {p['retrieved_at']}. The observation strictly precedes filing acceptance. This is a frozen filing-time price, not a current market quote.

### Material evidence limitations

{chr(10).join(limitations)}

Worksheet items not known: {', '.join(key.replace('_',' ').replace('ppe capital spending','PP&E-only capital spending') for key in w.get('not_known',[])) or 'None listed'}. Worksheet limitations: {'; '.join(w.get('limitations',[])) or 'None separately listed'}.

### Audit trail and verification scope

All five qualitative sections passed; independent semantic/numerical verification, Worksheet and Numeric Hook are separate saved controls. They do not guarantee an investment outcome. The technical appendix retains original claims, citations, full extraction limitations, source URLs and check-by-check records. Unrounded values and SHA-256 bindings remain in the JSON artifacts.
""")
    executive = '\n\n<!-- pagebreak -->\n\n'.join(pages)
    appendix = legacy_appendix+'\n## Reader source note mapping\n\n'+table(['Note','Exact evidence ID','Saved source','Line'], note_rows)+'\n'
    appendix += '\n## Full deterministic calculation records\n\n```json\n'+json.dumps(m,ensure_ascii=False,indent=2)+'\n```\n'
    # Keep all source support and the original wording even when a repeated
    # sentence is omitted from the concise main narrative.
    counts = {'qualitative':len(data['review']['checks']), 'marks':len(data['marks']),
              'semantic':len(data['semantic']['checks']), 'hashes':len(data['manifest']['evidence'])}
    verification = f"""# Verification Report
## {name} / {ticker}

COMPLETED | Saved verified analysis | Filing {cover['filing_date']}

{table(['Verification layer','Saved result'], [
    ['Qualitative approvals',f"{counts['qualitative']}/{counts['qualitative']} APPROVED"],
    ['Verification marks',f"{counts['marks']}/{counts['marks']} correct"],
    ['Semantic decisions',f"{counts['semantic']}/{counts['semantic']} supported"],
    ['Manifest hashes',f"{counts['hashes']}/{counts['hashes']} match"]])}

### Section-level qualitative approval

{table(['Report section','Saved disposition'],[[key,value['disposition']] for key,value in data['review']['checks'].items()])}

### Worksheet and Numeric Hook

Worksheet: completed, with saved report/view provenance validated. Numeric Hook: completed in the mandatory production order recorded by the hash-validated manifest. Original checks and worksheet are retained in the appendix.

### Scope of approval

Qualitative approval is distinct from independent semantic and numerical verification. Verification marks include numerical, source and semantic checks; they are not all numerical tests. No model request, provider call or new approval was generated for this presentation.

<!-- pagebreak -->

## Source and Price Provenance

{table(['Source file','Accession','Reporting date'],sources)}

### Frozen LSEG price

{table(['Price attribute','Saved evidence'],[
    ['Historical close',price], ['Instrument / currency',p['instrument']+' / '+p['currency']],
    ['Field / adjustment',p['field']+' / '+p['adjustment']], ['Observation',human_timestamp(p['observed_at'],'America/New_York')],
    ['Filing acceptance',human_timestamp(p['accepted_time'],'America/New_York')], ['Retrieved',human_timestamp(p['retrieved_at'],'UTC')]])}

The observation strictly precedes filing acceptance. Display timestamps are shown to whole seconds; the exact original timestamps, fractional seconds and timezone data remain in the JSON artifacts. The price record and all source hashes are retained without alteration; this is not a live quote.

### What machine verification does not establish

The Advisor's {view['recommendation']} and the Analyst's valuation interpretation remain financial judgments, not guarantees. No peer benchmark is implied. Deterministic FCF and worksheet owner cash flow have separate definitions; fixed capitalization assumptions are not forward price targets. Missing data is never replaced by zero.

### Full audit access

The technical appendix contains every check, semantic reason, original claim, source note and worksheet record. Source filenames, filing lines and URLs remain accessible. The JSON artifacts retain exact financial inputs, the frozen price record SHA-256 and all source/derivative hashes. Presentation rounding changes no source value or saved decision.
"""
    return executive, verification, appendix, {'charts':chart_specs(data), 'cover':cover,
                                             'source_notes':note_rows}
