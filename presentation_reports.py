"""Human-readable derivatives of completed One Desk evidence; never edits a run.

Usage: python -B presentation_reports.py --run runs/desk/TICKER_saved
Outputs are content-addressed under presentations/, outside frozen evidence.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil
import threading
import uuid

from presentation_pdf import export_pdf

VERSION = 9
LOCK = threading.RLock()
ARTIFACTS = {'executive_report.md', 'executive_report.pdf', 'verification_report.md',
             'verification_report.pdf', 'technical_appendix.md', 'presentation_data.json',
             'presentation_manifest.json'}


@contextmanager
def presentation_staging(root):
    """Stage beside the final output, inheriting its parent's normal ACL.

    Python 3.13 TemporaryDirectory uses Windows mode 0700: its protected DACL
    grants only owner/SYSTEM/admin access. Moving a bundle out of that private
    tree preserves the restricted ACL and locks out the interactive user when
    a sandbox account generated it. Normal mkdir preserves parent inheritance.
    """
    root = Path(root).resolve()
    staging = root/('.render-'+uuid.uuid4().hex)
    staging.mkdir()
    try:
        yield staging
    finally:
        if staging.exists():
            # Only our newly allocated staging directory may be removed.
            if staging.resolve().parent != root:
                raise ValueError('Presentation staging escaped the output directory.')
            shutil.rmtree(staging)


def read(folder, name):
    return json.loads((folder/name).read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory(folder):
    files = sorted(p for p in folder.rglob('*') if p.is_file())
    if any(not p.resolve().is_relative_to(folder.resolve()) for p in files):
        raise ValueError('Saved run contains an external file reference.')
    return {p.relative_to(folder).as_posix(): sha(p) for p in files}


def number(value, unit='multiple'):
    if value is None or str(value) in {'not known', 'not computable', 'not computed', 'not applicable'}:
        return 'N/A'
    try:
        value = float(value)
    except (ValueError, TypeError):
        return str(value)
    if unit == 'fraction':
        return f'{value*100:,.2f}%'
    if unit == 'USD':
        return f'USD {value/1e9:,.3f}bn' if abs(value) >= 1e9 else f'USD {value/1e6:,.2f}m'
    if unit in {'USD/shares', 'price'}:
        return f'USD {value:,.2f}'
    if unit == 'shares':
        return f'{value/1e9:,.2f}bn shares'
    return f'{value:,.2f}x'


def table(headers, rows):
    def cell(value):
        return str(value).replace('|', '\\|').replace('\n', ' ')
    return '\n'.join(['| '+' | '.join(map(cell, headers))+' |',
                      '| '+' | '.join('---' for _ in headers)+' |']+
                     ['| '+' | '.join(map(cell, row))+' |' for row in rows])


def period(value):
    if not value:
        return 'period unavailable'
    return f"{value['start']} to {value['end']}" if value.get('start') else f"as of {value.get('end', 'unknown')}"


def collect(folder):
    # Reuse read-only production integrity checks. Presentation never grants an
    # approval, repairs evidence, or substitutes for downstream verification.
    from agent_team_ui import validate_completed_run
    from desk_continuation import validate_verification, validate_saved_worksheet
    validate_completed_run(folder/'desk_report.md', folder.parent, read(folder, 'desk_manifest.json')['ticker'])
    validate_verification(folder)
    worksheet_path, _ = validate_saved_worksheet(folder)
    data = {key: read(folder, name) for key, name in {
        'facts':'facts.json', 'metrics':'metrics.json', 'health':'financial_health.json',
        'price':'market_price.json', 'review':'review_final.json', 'roles':'role_outputs.json',
        'catalog':'evidence_catalog.json', 'view':'view.json', 'marks':'verification_marks.json',
        'semantic':'verifier_semantic_results.json', 'manifest':'desk_manifest.json',
        'filing':'filing_time.json'}.items()}
    data['worksheet'] = read(folder, worksheet_path.with_suffix('.json').name)
    data['worksheet_name'] = worksheet_path.name
    data['worksheet_conviction_rule'] = next((line.split('| rule:', 1)[1].strip()
        for line in worksheet_path.read_text(encoding='utf-8').splitlines() if '| rule:' in line), 'See original worksheet.')
    if (not data['marks'] or any(m.get('mark') != 'correct' for m in data['marks'])
            or not data['semantic'].get('complete')
            or any(c.get('supported') is not True for c in data['semantic']['checks'].values())
            or len(data['review']['checks']) != 5
            or any(c.get('passed') is not True for c in data['review']['checks'].values())):
        raise ValueError('Only fully completed, approved saved evidence can have verified presentation reports.')
    return data


def render(data, run_name):
    f, m, h = data['facts'], data['metrics'], data['health']
    p, w, review = data['price'], data['worksheet'], data['review']
    roles, catalog = data['roles'], data['catalog']
    view = data['view']['original_view']
    name, ticker = f['company']['name'], f['company']['ticker']
    currency = f.get('currency', 'USD')
    if (currency != 'USD' or p.get('currency') != 'USD'
            or (w['values'].get('currency') != 'USD' and number(w['values']['owner_cash_flow'], 'USD') != 'N/A')):
        raise ValueError('This presentation template requires saved USD financial and worksheet inputs.')
    annual = period(f['current_period'])
    metric = lambda k: number(m[k]['value'], m[k].get('unit', 'multiple'))
    concept = lambda k, which='current': (f['concepts'].get(k, {}).get(which) or {}).get('val')
    source_refs = set()
    def references(ids):
        refs = []
        for key in ids:
            record = catalog['evidence'].get(key)
            if record is None:
                raise ValueError('Saved approved agent evidence is not in the saved catalog.')
            source_refs.add(key)
            source = catalog['sources'].get(record.get('source_id'), {})
            refs.append(f"{source.get('file', record.get('source_id', key))}, line {record['line']}"
                        if record.get('line') else key)
        return ' ['+'; '.join(dict.fromkeys(refs))+']' if refs else ''
    def blocks(role, section):
        return '\n\n'.join(block['text']+references(block.get('evidence_ids', []))
                            for block in roles[role]['sections'].get(section, []))
    def insight(role):
        value = roles[role]['insight']
        source_refs.update(value.get('evidence_ids', []))
        return value['text']
    health_rows, health_cards = [], []
    for key, pair in h['metrics'].items():
        cur, prev = pair['current'], pair.get('previous') or {}
        unit = 'fraction' if key == 'operating_margin' else 'multiple'
        value = number(cur.get('value'), unit)
        basis = ('Annual: ' if (cur.get('period') or {}).get('start') else 'Balance sheet: ')+period(cur.get('period'))
        health_rows.append([cur.get('label', key), value, number(prev.get('value'), unit), basis])
        health_cards.append({'label':cur.get('label', key), 'value':value, 'period':basis,
                             'previous':number(prev.get('value'), unit)})
    performance = table(['Annual indicator', f"FY {f['fiscal_year']}", 'Prior annual period'], [
        [label, number(concept(key), unit), number(concept(key, 'prior'), unit)]
        for key, label, unit in [('revenue','Revenue','USD'), ('operating_income','Operating income','USD'),
                                ('net_income','Net income','USD'), ('diluted_eps','Diluted EPS','USD/shares'),
                                ('cash_from_operations','Operating cash flow','USD')]])
    summary = table(['Saved indicator', 'Value', 'Basis'], [
        ['Recommendation', view['recommendation'], f"Advisor judgment; deciding evidence {view.get('deciding_evidence_id', 'not supplied')}"],
        ['Revenue', number(concept('revenue'), 'USD'), 'Annual '+annual],
        ['Revenue growth', metric('revenue_growth'), 'Annual versus prior annual'],
        ['Operating margin', metric('operating_margin'), 'Annual '+annual],
        ['P/E', metric('pe'), 'Saved pre-filing close / annual diluted EPS'],
        ['Reference close', number(p['price'], 'price'), p['observed_at']]])
    pages = [f"""# {name}
## Executive Equity Research Report

Team 9 One Desk | {ticker} | COMPLETED — verified saved analysis

Filing basis: {data['filing'].get('accession', 'see source metadata')} | Accepted {p['accepted_time']} (America/New_York)

### Executive Summary

{view['thesis']}

{summary}

The recommendation is the saved Advisor's investment judgment. Passing evidence and numerical checks does not establish future returns. This is a historical filing-time analysis, not a current quote or updated forecast.

### Company Overview

{blocks('Research Analyst', 'Overview')}

Research basis: annual period {annual}; latest quarterly balance-sheet indicators and their dates are shown separately. Original claims and full-precision inputs remain in the technical appendix and frozen run.
"""]
    definitions = '\n\n'.join(f"{pair['current'].get('label', key)}: {h['formulas'][key]}."
                              for key, pair in h['metrics'].items())
    health_limits = '\n\n'.join(dict.fromkeys(str(item.get('reason')) for pair in h['metrics'].values()
                                             for item in [pair['current'], pair.get('previous') or {}] if item.get('reason')))
    pages.append(f"""## Financial Performance

Current annual period: {annual}. Prior annual period: {period(f['prior_period'])}. Amounts are USD billions (bn), except diluted EPS.

{performance}

Revenue growth: {metric('revenue_growth')}. Return on average equity: {metric('return_on_average_equity')}. Annual debt/equity: {metric('debt_to_equity')}. These annual metrics differ in date and definition from the quarterly Financial Health debt ratio below. [facts.json; metrics.json]

## Financial Health

{table(['Indicator', 'Current', 'Prior', 'Current period'], health_rows)}

Prior balance-sheet comparatives refer to the comparable prior-year quarter; annual comparatives refer to the prior annual period. Exact dates, component values and saved risk interpretations are in the appendix. [financial_health.json]

{health_limits}
""")
    v, wf = w['values'], w['facts']
    fcf_missing = m['free_cash_flow']['value'] is None
    fcf_title = 'Deterministic FCF remains N/A' if fcf_missing else 'Deterministic free cash flow'
    fcf_explanation = ((m['free_cash_flow'].get('reason') or 'No saved unavailability reason.')+
        ' This is an extraction/alignment limitation, not an assertion that capital spending was undisclosed. '
        'A narrative capital-expenditure disclosure does not fill the missing exact-period calculation input.') if fcf_missing else (
        'The saved aligned calculation is '+metric('free_cash_flow')+'. Exact inputs and arithmetic remain in metrics.json.')
    fcf_distinction = 'the unavailable deterministic FCF' if fcf_missing else 'deterministic operating-cash-flow-based FCF'
    worksheet_basis = ('The worksheet uses historical annual cash flows and a separately dated share count; '
                       if v.get('statement_basis') == 'historical' else 'Worksheet source basis: '+str(v.get('statement_basis'))+'; ')
    owner_inputs = table(['Worksheet input', 'Saved value', 'Source period / definition'], [
        [label, number(wf[key]['value'], unit), f"{wf[key].get('start', '')} to {wf[key].get('date', '')}; {wf[key].get('definition') or wf[key].get('tag', '')}"]
        for key,label,unit in [('after_tax_earnings','After-tax earnings','USD'), ('depreciation','Depreciation','USD'),
                               ('capital_spending','Capital spending','USD'), ('shares_outstanding','Shares outstanding','shares')]])
    pages.append(f"""## Valuation

### P/E: annual earnings basis

The saved P/E is {metric('pe')}: the LSEG pre-filing close of {number(p['price'], 'price')} divided by diluted EPS of {number(concept('diluted_eps'), 'USD/shares')} for the annual period {annual}. This is neither a trailing-twelve-month nor a forward P/E. No peer benchmark was supplied. [subject.pe; facts.json; market_price.json]

### {fcf_title}

The deterministic definition is operating cash flow minus aligned PP&E-only capital expenditure. {fcf_explanation} [subject.free_cash_flow]

{insight('Financial Analyst')}

<!-- pagebreak -->

### Separate worksheet owner-cash-flow valuation

{owner_inputs}

The worksheet defines owner cash flow as after-tax earnings + depreciation − capital spending: {number(v['owner_cash_flow'], 'USD')}. Its selected capital-spending definition is {wf['capital_spending'].get('definition') or wf['capital_spending'].get('tag') or 'not established'}. Owner cash flow is not {fcf_distinction}. No input or formula has been substituted. [{data['worksheet_name']}]

The low case capitalizes this cash flow at {float(v['low_rate'])*100:g}% (owner cash flow / capitalization rate), then divides by saved shares outstanding: {number(v['low_per_share'], 'price')} per share. The worksheet's {float(v['mid_rate'])*100:g}% mid case is {number(v['mid_per_share'], 'price')} per share. These are worksheet assumptions, not market prices, forecasts or new price targets.

The capitalization rate is a fixed worksheet assumption, not an estimated company cost of capital. This capitalization calculation is separate from a growth forecast or discounted-cash-flow model.

Saved worksheet view: {v['view']}. Conviction: {v['conviction']}. Saved HIGH-conviction rule: {data.get('worksheet_conviction_rule', 'See original worksheet.')}; otherwise LOW. The reference LSEG close is {number(p['price'], 'price')} observed {p['observed_at']}. {worksheet_basis}it is distinct from the Advisor's recommendation.
""")
    pages.append(f"""## Market Positioning

{blocks('Research Analyst', 'Market Positioning and Growth Outlook')}

{insight('Research Analyst')}

## Future Developments

The following are the saved Advisor's strategic interpretations and recommendations, not independently observed actions or guaranteed outcomes.

{blocks('Investment Advisor', 'Future Developments and Strategic Recommendations')}
""")
    pages.append(f"""## Investment Recommendation

### {view['recommendation']} — saved Advisor conclusion

{view['thesis']}

{view['reason']}

Deciding evidence: {view.get('deciding_evidence_id', 'not supplied')}. The characterization of valuation as a premium is qualitative judgment; no peer comparison or target-price framework was supplied.

{blocks('Investment Advisor', 'Investment Recommendation')}

{insight('Investment Advisor')}

### Financial Analyst interpretation

{blocks('Financial Analyst', 'Valuation Insights')}

{('The original references to missing capital-expenditure data mean the aligned PP&E-only deterministic input is unavailable. The source narrative CapEx disclosure and the broader worksheet spending definition remain separate, as explained in Valuation.' if fcf_missing else 'Deterministic financial calculations and the separate worksheet definition are explained in Valuation.')}

### Approval scope

All five saved qualitative sections passed. Independent verification checks the saved evidence, financial definitions and claims in scope; the worksheet and Numeric Hook provide their separate checks. None of these approvals certifies the investment outcome or converts an agent interpretation into an observed fact.
""")
    limitation_ids = sorted({key for role in roles.values() for key in role.get('limitations', [])})
    limitation_text = []
    for key in limitation_ids:
        source_refs.add(key)
        record = catalog['evidence'].get(key, {})
        text = record.get('statement') or record.get('reason') or record.get('label') or 'See saved evidence record in appendix.'
        limitation_text.append(f"{key}: {text}")
    source_rows = [[item.get('file', ''), item.get('accession', ''), item.get('period', '')]
                   for key,item in catalog['sources'].items() if item.get('url') and item.get('file')]
    source_urls = '\n\n'.join(f"{item['file']}: {item['url']}" for item in catalog['sources'].values()
                              if item.get('url') and item.get('file'))
    pages.append(f"""## Sources and Limitations

Frozen source run: {run_name}. This presentation is a derivative, not a replacement for original Markdown, JSON or source hashes. Financial amounts are rounded for display only.

{table(['Source file', 'Accession', 'Period'], source_rows)}

LSEG: {p['instrument']} | {p['currency']} | {p['field']} | {p['adjustment']}. Observation: {p['observed_at']}; filing acceptance: {p['accepted_time']} (America/New_York). Retrieved: {p['retrieved_at']}. The saved close precedes filing acceptance; it is not a live or current price. [market_price.json]

{chr(10).join(limitation_text)}

Worksheet items not known: {', '.join(w.get('not_known', [])) or 'None listed'}. Worksheet limitations: {'; '.join(w.get('limitations', [])) or 'None separately listed'}.

Technical appendix: original verified report and worksheet, complete check records, original specialist claims, Financial Health definitions and evidence-ID lookup. Machine-readable inputs, full precision and source hashes are retained in presentation_data.json and presentation_manifest.json.
""")
    executive = '\n\n<!-- pagebreak -->\n\n'.join(pages)
    checks = review['checks']
    verification = f"""# Verification Report
## {name} | {ticker}

Overall saved outcome: COMPLETED. This summary presents existing approvals; no model, provider request or new verification verdict was generated for presentation.

{table(['Verification layer', 'Saved result', 'Scope'], [
    ['Qualitative review', f'{len(checks)}/{len(checks)} passed', 'Five section dispositions below'],
    ['Independent verification marks', f"{len(data['marks'])}/{len(data['marks'])} correct", 'Numerical, source and semantic marks; not all are numeric checks'],
    ['Independent semantic decisions', f"{len(data['semantic']['checks'])}/{len(data['semantic']['checks'])} supported", 'Complete, source-bound semantic checks; aliases retained in appendix'],
    ['Worksheet', 'Passed completed-run provenance validation', data['worksheet_name']],
    ['Numeric Hook', 'Completed', 'Mandatory stage recorded in hash-validated completed manifest'],
    ['Manifest evidence hashes', f"{len(data['manifest']['evidence'])}/{len(data['manifest']['evidence'])} match", 'Validated against original frozen evidence']])}

### Qualitative section approval

{table(['Report section', 'Disposition'], [[key,item.get('disposition', 'APPROVED' if item['passed'] else 'UNAPPROVED')] for key,item in checks.items()])}

Qualitative approval is distinct from independent semantic/numerical verification. Agent investment interpretations remain judgments, not guarantees.

<!-- pagebreak -->

## Source and price provenance

SEC source filenames, accessions and URLs appear in the Executive Report and complete appendix. Extracted financial facts retain their original period, currency, units and tags. Presentation rounding does not change source values.

LSEG instrument: {p['instrument']}. Historical close: {number(p['price'], 'price')}. Field: {p['field']} ({p['adjustment']}). Observation: {p['observed_at']}. Filing acceptance: {p['accepted_time']} (America/New_York). Frozen price record SHA-256: {p['record_sha256']}.

### Audit access and limitations

The separate technical appendix preserves the original verified report, worksheet, claim/evidence associations, full check-by-check marks and semantic reasons. presentation_data.json retains unrounded saved inputs. presentation_manifest.json binds every derivative and every source-run file by SHA-256.

These artifacts do not modify the completed manifest or its approvals. No raw provider responses, credentials or model request payloads are included. Original evidence remains in the frozen run. Report presentation does not establish new financial verification, update a market price or independently certify subjective investment judgments.
"""
    appendix = '# Technical Appendix\n\nOriginal verified content follows unchanged; it is separated from the main report for readability.\n\n'
    appendix += '## SEC source references\n\n'+source_urls+'\n\n'
    appendix += '## Financial Health definitions\n\n'+definitions+'\n\n'
    evidence_rows = []
    for key in sorted(source_refs):
        record = catalog['evidence'].get(key, {})
        src = catalog['sources'].get(record.get('source_id'), {})
        evidence_rows.append([key, src.get('file', record.get('source_id', 'unknown')), record.get('line', '—'),
                              record.get('text') or record.get('statement') or record.get('reason') or str(record)])
    appendix += '## Evidence-ID lookup\n\n'+table(['Evidence ID', 'Source', 'Line', 'Saved support'], evidence_rows)+'\n\n'
    for label, value in [('Original agent claims and evidence', roles), ('Qualitative review', review),
                         ('Verification marks', data['marks']), ('Semantic decisions', data['semantic']),
                         ('Financial Health full records', h)]:
        appendix += '## '+label+'\n\n```json\n'+json.dumps(value, ensure_ascii=False, indent=2)+'\n```\n\n'
    dashboard = {'company':name, 'ticker':ticker, 'status':'COMPLETED', 'annual_period':annual,
                 'filing':data['filing'], 'recommendation':view['recommendation'],
                 'deciding_evidence_id':view.get('deciding_evidence_id'),
                 'indicators':[{'label':label, 'value':value} for label,value in [
                     ('Annual revenue',number(concept('revenue'), 'USD')), ('Annual revenue growth',metric('revenue_growth')),
                     ('Annual operating margin',metric('operating_margin')), ('Annual-EPS P/E',metric('pe'))]],
                 'financial_health':health_cards, 'price':p,
                 'verification':f"{len(checks)}/5 qualitative sections · {len(data['marks'])} correct verification marks · {len(data['semantic']['checks'])} supported semantic decisions · Worksheet and Numeric Hook completed"}
    from presentation_design import compose_design
    executive, verification, appendix, design = compose_design(
        data, appendix, number=number, table=table, period=period)
    dashboard.update(design)
    return executive, verification, appendix, dashboard


def generate(run, output_root=None):
    folder = Path(run).resolve()
    root = Path(output_root).resolve() if output_root else Path(__file__).resolve().parent/'presentations'
    if root.is_relative_to(folder) or folder.is_relative_to(root):
        raise ValueError('Presentation output must be separate from the frozen run.')
    with LOCK:
        source_hashes = inventory(folder)
        data = collect(folder)
        identity = hashlib.sha256(json.dumps([VERSION, source_hashes], sort_keys=True).encode()).hexdigest()
        output = root/(folder.name+'_'+identity[:12])
        if output.exists():
            validate(output, folder)
            return output
        executive, verification, appendix, dashboard = render(data, folder.name)
        appendix += '\n## Original verified report\n\n'+(folder/'verified_report.md').read_text(encoding='utf-8')
        appendix += '\n## Original worksheet\n\n'+(folder/data['worksheet_name']).read_text(encoding='utf-8')
        # Check again before publishing a derivative of the initial snapshot.
        if inventory(folder) != source_hashes:
            raise ValueError('Source evidence changed during presentation rendering.')
        root.mkdir(parents=True, exist_ok=True)
        with presentation_staging(root) as staging:
            for name, content in [('executive_report.md', executive), ('verification_report.md', verification),
                                  ('technical_appendix.md', appendix),
                                  ('presentation_data.json', json.dumps({'saved':data, 'dashboard':dashboard}, ensure_ascii=False, indent=2))]:
                (staging/name).write_text(content, encoding='utf-8')
            pages = {}
            for name, content in [('executive_report', executive), ('verification_report', verification)]:
                pages[name] = export_pdf(content, staging/(name+'.pdf'), dashboard['company']+' — '+name.replace('_', ' ').title(),
                                         charts=dashboard['charts'], cover=dashboard['cover'] if name=='executive_report' else None)
            manifest = {'version':VERSION, 'status':'COMPLETED', 'source_run':folder.name,
                        'source_hashes':source_hashes, 'identity':identity, 'pdf_pages':pages,
                        'files':{name:sha(staging/name) for name in sorted(ARTIFACTS-{'presentation_manifest.json'})}}
            (staging/'presentation_manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
            if inventory(folder) != source_hashes:
                raise ValueError('Source evidence changed during PDF rendering.')
            staging.rename(output)
        validate(output, folder)
        return output


def validate(output, run):
    output, run = Path(output).resolve(), Path(run).resolve()
    manifest = read(output, 'presentation_manifest.json')
    if (manifest.get('version') != VERSION or manifest.get('status') != 'COMPLETED'
            or manifest.get('source_run') != run.name or inventory(run) != manifest.get('source_hashes')
            or set(manifest.get('files', {})) != ARTIFACTS-{'presentation_manifest.json'}):
        raise ValueError('Presentation source binding is missing or has changed.')
    for name, expected in manifest['files'].items():
        path = (output/name).resolve()
        if not path.is_relative_to(output) or not path.is_file() or sha(path) != expected:
            raise ValueError('Presentation artifact is missing or has changed.')
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', required=True, type=Path)
    parser.add_argument('--output-root', type=Path)
    args = parser.parse_args()
    print(generate(args.run, args.output_root))


if __name__ == '__main__':
    main()
