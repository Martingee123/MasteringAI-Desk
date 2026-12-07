"""Offline diagnostic drafts; never a substitute for verified publication."""
import copy
import hashlib
import json
from pathlib import Path
import re
from datetime import date
from decimal import Decimal

from qualitative_review import REVIEW_UNRESOLVED_MARKER, review_approved, review_status

REPORT = 'review_required_report.md'
MANIFEST = 'review_required_manifest.json'
FINDINGS = 'review_required_findings.json'


def read(folder, name):
    return json.loads((folder / name).read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def literal(text):
    """Keep authored text inert, including Markdown/control-marker lookalikes."""
    text = str(text)
    fence = '`' * max(3, 1 + max((len(m[0]) for m in re.finditer(r'`+', text)), default=0))
    return [fence + 'text', text, fence, '']


def cell(value):
    return str(value).replace('|', '\\|').replace('\n', ' ').replace('<', '&lt;').replace('>', '&gt;')


def table(headers, rows):
    return ['| ' + ' | '.join(map(cell, headers)) + ' |',
            '|' + '|'.join('---' for _ in headers) + '|',
            *['| ' + ' | '.join(map(cell, row)) + ' |' for row in rows], '']


def display_value(value, unit):
    """Display rounding only; source values, formulas and checks stay untouched."""
    if value is None:
        return 'N/A'
    number = Decimal(str(value))
    if unit == 'fraction':
        return f'{number * 100:,.2f}%'
    if unit == 'multiple':
        return f'{number:,.2f}×'
    if unit.endswith('/shares'):
        return f'{unit.split("/")[0]} {number:,.2f} / share'
    for scale, label in ((Decimal('1e9'), 'billion'), (Decimal('1e6'), 'million')):
        if abs(number) >= scale:
            return f'{unit} {number / scale:,.2f} {label}'
    return f'{unit} {number:,.2f}'.strip()


def period_label(row):
    start, end = row.get('start'), row.get('end')
    if start and end:
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days
        label = 'Annual' if 330 <= days <= 380 else 'Quarterly' if 75 <= days <= 100 else 'Interim'
        return f'{label}: {start} to {end}'
    if end:
        filing = {'10-K': 'Annual filing; ', '10-Q': 'Quarterly filing; '}.get(row.get('form'), '')
        return filing + 'balance sheet as of ' + end
    return 'Period unknown; consult source references'


def finding_origins(folder, review):
    """Use saved provenance, never infer origin from the wording of a finding."""
    model = review.get('model_review', {})
    audits = []
    # Match the embedded final model review before using a saved request audit.
    for path in folder.glob('strategy_manager_*_output.json'):
        request = path.with_name(path.name.replace('_output.json', '_input.json'))
        try:
            saved = json.loads(path.read_text(encoding='utf-8'))
            if saved == model:
                audit = json.loads(request.read_text(encoding='utf-8')).get('context', {}).get('citation_audit', {})
                audits.append(audit if isinstance(audit, dict) else {})
        except (OSError, ValueError, AttributeError):
            # Missing origin records do not establish an origin. Source/price
            # validation is separate and continues to fail closed as before.
            audits.append({})
    origins = {}
    for part, check in review.get('checks', {}).items():
        model_check = model.get('checks', {}).get(part, {})
        model_texts = {i.get('text', '') if isinstance(i, dict) else i for i in model_check.get('issues', [])}
        for issue in check.get('issues', []):
            text = issue.get('text', '') if isinstance(issue, dict) else issue
            labels = []
            if text in model_texts:
                labels.append('Manager model (saved final model_review)')
            if audits and all(text in audit.get(part, []) for audit in audits):
                labels.append('Deterministic Python (saved citation_audit)')
            wrappers = {'Report part is missing its required Insight: line.': 'insight_present',
                        'Insight only repeats an opening earnings-release figure.': 'insight_not_headline_restatement'}
            if text in wrappers and model_check.get(wrappers[text]) is False:
                labels.append('Deterministic Python (review wrapper; saved Manager flag is false)')
            origins[part, text] = '; '.join(labels) or 'Unknown — origin not established by saved records'
    return origins


def review_findings(review, outputs, records, origins=None):
    from research_roles import PARTS, OWNERS
    findings = []
    for part, status in review_status(review).items():
        check = review.get('checks', {}).get(part, {})
        issues = check.get('issues', []) or ([] if status == 'passed' else ['Required review is incomplete or rejected.'])
        role = OWNERS[part]
        result = outputs.get(role, {})
        for issue in issues:
            text = issue.get('text', '') if isinstance(issue, dict) else str(issue)
            match = re.match(r'(sections\[[^\n]+?\]\[\d+\]\.\w+|thesis|reason|deciding_evidence_id|insight)\s*:', text)
            field = match[1] if match else 'Unknown — saved finding does not specify an exact field'
            refs = set()
            for block in result.get('sections', {}).get(part, []):
                refs.update(block.get('evidence_ids', []))
            if part == PARTS[-1]:
                refs.update(result.get('thesis_evidence_ids', []))
                refs.update(result.get('reason_evidence_ids', []))
                if result.get('deciding_evidence_id'):
                    refs.add(result['deciding_evidence_id'])
            if (result.get('insight') or {}).get('part') == part:
                refs.update(result['insight'].get('evidence_ids', []))
            scope = 'Section-level selected references; not claim-specific proof'
            if field in ('thesis', 'reason'):
                refs = set(result.get(field + '_evidence_ids', []))
                scope = 'Exact field selections; not proof of support'
            elif match and field.startswith('sections['):
                index = re.search(r'\]\[(\d+)\]', field)
                blocks = result.get('sections', {}).get(part, [])
                if index and int(index[1]) < len(blocks):
                    refs = set(blocks[int(index[1])].get('evidence_ids', []))
                    scope = 'Exact block selections; not proof of support'
            # This classification aids correction; it never changes acceptance.
            category = issue.get('code', 'qualitative_review') if isinstance(issue, dict) else 'qualitative_review'
            action = 'Review the original finding and selected source records; correct this field using supported evidence. Approval and downstream verification are still required.'
            if category == 'qualitative_review':
                lower = text.casefold()
                if 'numeric' in lower or 'financial number' in lower:
                    category = 'numeric_evidence_contract'
                    action = 'Select the supplied deterministic financial evidence IDs; remove unsupported authored numeric prose. Do not invent or rewrite a financial value.'
                elif 'insight' in lower:
                    category = 'mandatory_insight'
                    action = 'Correct the cited Insight using a supported non-headline claim and the required standalone Insight contract.'
                elif 'evidence' in lower or 'citation' in lower:
                    category = 'evidence_contract'
                elif 'recommendation' in lower:
                    category = 'recommendation_support'
            findings.append({'agent': role, 'section': part, 'field': field, 'category': category,
                             'origin': (origins or {}).get((part, text), 'Unknown — origin not established by saved records'),
                             'evidence_scope': scope,
                             'explanation': text, 'selected_evidence_ids': sorted(refs),
                             'missing_evidence_ids': sorted(refs - records.keys()),
                             'action': action})
    return findings


def render_diagnostic(folder, ticker):
    """Read saved contracts only. No model calls, repairs, or acceptance changes."""
    from desk_evidence import EvidenceCatalog
    from desk_verifier import Verifier, load_verifier_sources
    from research_roles import PARTS, OWNERS
    from qualitative_review import section_disposition
    folder = Path(folder)
    review, outputs = read(folder, 'review_final.json'), read(folder, 'role_outputs.json')
    if review_approved(review):
        raise ValueError('An approved review must use the existing verified-report path.')
    run = read(folder, 'run.json')
    if run['company']['ticker'] != ticker:
        raise ValueError('Diagnostic ticker differs from saved issuer.')
    sources = load_verifier_sources(folder)
    snapshot = read(folder, 'evidence_catalog.json')
    catalog = EvidenceCatalog.__new__(EvidenceCatalog)
    catalog.records, catalog.sources = snapshot['evidence'], snapshot['sources']
    findings = review_findings(review, outputs, catalog.records, finding_origins(folder, review))
    verified, unavailable, calculations = {}, [], []
    verifier = Verifier(None)
    for key, row in sorted(catalog.records.items()):
        if row['kind'] not in {'xbrl_fact', 'calculation', 'missing_input', 'limitation'}:
            continue
        shallow = copy.deepcopy(row)
        shallow['references'] = []
        payload = {'id': key, 'record': row, 'source': catalog.sources[row['source_id']],
                   'inputs': {ref: catalog.records[ref] for ref in row.get('references', [])}}
        catalog.records[key] = shallow
        try:
            visible = '\n'.join(catalog.render(key))
        finally:
            catalog.records[key] = row
        _, checks = verifier.check_record(payload, visible, sources)
        if checks and all(c['mark'] == 'correct' and not c.get('semantic') for c in checks):
            verified[key] = row
            if row['kind'] == 'calculation':
                calculations.append((key, row))
        elif row['kind'] in {'missing_input', 'limitation'} or (row['kind'] == 'calculation' and row.get('value') is None):
            unavailable.append((key, row.get('reason') or row.get('statement') or 'Input unavailable'))
        else:
            findings.append({'agent': 'Deterministic Python checks', 'section': 'Financial records', 'field': key,
                             'category': 'deterministic_evidence', 'origin': 'Deterministic Python (diagnostic source/arithmetic check)',
                             'evidence_scope': 'Exact deterministic record',
                             'explanation': '; '.join(c['reason'] for c in checks) or 'No validating check available.',
                             'selected_evidence_ids': [key], 'missing_evidence_ids': [],
                             'action': 'Inspect the saved source record; do not rely on this metric until validated.'})
    groups = {}
    for number, finding in enumerate(findings, 1):
        group = (finding['agent'], finding['section'], finding['category'])
        groups.setdefault(group, []).append(number)
    filing_time = read(folder, 'filing_time.json') if (folder/'filing_time.json').is_file() else {}
    filings = read(folder, 'filings.json') if (folder/'filings.json').is_file() else {}
    price = sources.get('market_price')
    lines = ['# ' + run['company'].get('name', ticker) + ' (' + ticker + ') — Diagnostic Review', '',
             '**Overall report status: REVIEW_REQUIRED**', '', REVIEW_UNRESOLVED_MARKER, '',
             'This diagnostic draft supports correction and human review. It is not an approved investment report and issues no verified recommendation.', '',
             '## Executive diagnostic summary', '',
             '**Company:** ' + run['company'].get('name', ticker) + ' (' + ticker + ').',
             '**Filing under review:** 8-K accession ' + filing_time.get('accession', 'unknown') +
             '; accepted ' + filing_time.get('accepted', 'unknown') + ' ' + filing_time.get('timezone', '(timezone unknown)') + '.',
             '**Distinct issue groups:** ' + str(len(groups)) + '; **original review findings:** ' + str(sum(len(c.get('issues', [])) for c in review['checks'].values())) + '.',
             'Related findings are grouped by responsible agent, section and category for correction. Groups do not replace the original findings or establish a separate semantic verdict.', '',
             '### Available financial indicators — deterministic Python checks passed', '',
             'Display values are rounded for readability. All source values, calculation formulas and approval decisions remain unchanged. Independent report verification is not complete.', '']
    def record_period(row):
        if row['kind'] == 'xbrl_fact':
            return period_label(row)
        inputs = [catalog.records[ref] for ref in row.get('inputs', []) if ref in catalog.records]
        chosen = next((r for r in inputs if r.get('start') and r.get('end')), None)
        chosen = chosen or next((r for r in inputs if r.get('end')), {})
        return period_label(chosen)
    summary_keys = ('subject.revenue.current', 'subject.net_income.current', 'subject.operating_margin',
                    'subject.revenue_growth', 'subject.return_on_average_equity', 'subject.debt_to_equity', 'subject.pe')
    summary_labels = {'subject.operating_margin': 'Operating margin', 'subject.revenue_growth': 'Revenue growth',
                      'subject.return_on_average_equity': 'Return on average equity',
                      'subject.debt_to_equity': 'Debt / equity', 'subject.pe': 'P/E (selected annual EPS)'}
    lines += table(['Indicator / evidence ID', 'Value', 'Financial period'],
                   [(r.get('label', summary_labels.get(key, key)) + ' (`' + key + '`)',
                     display_value(r.get('val', r.get('value')), r.get('unit', '')), record_period(r))
                    for key in summary_keys if (r := verified.get(key))])
    lines += ['### Missing inputs and valuation limitations', '']
    if unavailable:
        lines += table(['Evidence ID', 'Limitation / missing input'], unavailable)
    else:
        lines += ['No missing-input records were supplied. This is not a certification that every valuation input exists.', '']
    lines += ['P/E uses the saved pre-filing share price and selected annual EPS where available; it is not a forward P/E or a current investment conclusion.', '',
              '## Approval and verification status', '']
    lines += table(['Review layer', 'Status / scope'], [
        ('Overall report approval', 'REVIEW_REQUIRED — unapproved for investment publication'),
        ('Deterministic Python financial checks', 'Passed only for displayed checked records; see source references'),
        ('Independent numerical / semantic Verifier', 'Not completed for this diagnostic report; no independent approval implied'),
        ('Worksheet / Numeric Hook', 'No approval implied; diagnostic drafts cannot use the verified publication path')])
    lines += table(['Section', 'Responsible agent', 'Qualitative disposition', 'Independent verification'],
                   [(part, OWNERS[part], section_disposition(review.get('checks', {}).get(part)), 'Not completed') for part in PARTS])
    lines += ['Qualitative APPROVED means only that the section passed the saved qualitative review. It does not mean that the report or section passed independent numerical or semantic verification.', '',
              '## Filing and price provenance', '', '**Run timestamp:** ' + str(run.get('run_time', 'unknown')) + '.', '']
    lines += table(['Filing', 'Accession', 'Reporting period end', 'Filed', 'Source'],
                   [(kind, row.get('accessionNumber', row.get('accession', 'unknown')), row.get('reportDate', 'unknown'),
                     row.get('filingDate', 'unknown'), row.get('document_url', 'unknown'))
                    for kind, row in filings.items() if isinstance(row, dict)])
    if price is not None:
        lines += table(['Price / provenance field', 'Saved value'], [
            ('Price', display_value(price.get('price'), price.get('currency', ''))),
            ('Instrument', price.get('instrument')), ('Price date', price.get('date')),
            ('Observation timestamp', price.get('observed_at')), ('Source', price.get('source')),
            ('Field / adjustment', str(price.get('field')) + ' / ' + str(price.get('adjustment'))),
            ('Filing acceptance', str(price.get('accepted_time')) + ' ' + filing_time.get('timezone', '(timezone unknown)')),
            ('Effective filing cutoff', str(price.get('filing_time')) + ' ' + filing_time.get('timezone', '(timezone unknown)')),
            ('Filing accession', price.get('accession')), ('Original price-record SHA-256', price.get('record_sha256'))])
        lines += ['Price provenance was validated against the saved run, input facts and filing-time records. Price selection is unchanged.', '']
    else:
        lines += ['No sealed market-price provenance available; no price is invented.', '']
    lines += ['## Detailed checked financial records', '']
    lines += table(['Evidence ID / measure', 'Value', 'Period', 'Source accession'],
                   [(key + ' / ' + r.get('label', ''), display_value(r['val'], r['unit']), period_label(r), r.get('accn', 'unknown'))
                    for key, r in verified.items() if r['kind'] == 'xbrl_fact'])
    lines += ['### Calculation definitions and exact saved arithmetic', '',
              'Exact arithmetic below is retained for audit. Headline values above use rounded display units.', '']
    for key, row in calculations:
        lines += ['**' + key + '** — ' + display_value(row['value'], row['unit']) + '; ' + record_period(row) + '.',
                  'Definition: ' + row['definition'], ''] + literal(row['arithmetic'])
    if sources.get('financial_health') is not None:
        health = sources['financial_health']
        lines += ['## Financial health — periods shown separately', '',
                  'Balance-sheet indicators use their stated quarter-end; annual income-statement indicators retain their annual period. Differences from annual ratios above are not like-for-like changes.', '']
        rows = []
        for key, values in health['metrics'].items():
            for label, slot in (('Current', 'current'), ('Previous', 'previous')):
                row = values[slot] or {}
                period = row.get('period') or {}
                inputs = row.get('inputs') or {}
                form = next((r.get('form') for r in inputs.values() if r), None)
                rows.append((key.replace('_', ' ').title(), label, period_label({**period, 'form': form}),
                             display_value(row.get('value'), row.get('unit', '')),
                             row.get('reason') or ('Compatible saved inputs' if row else 'No saved observation available')))
        lines += table(['Indicator', 'Observation', 'Period', 'Value', 'Availability'], rows)
        lines += table(['Indicator', 'Unchanged financial definition'],
                       [(key.replace('_', ' ').title(), definition) for key, definition in health.get('formulas', {}).items()])
        lines += ['Definitions and source records: `financial_health.json`; values were recomputed from saved SEC inputs by the existing loader.', '']
    lines += ['## Errors & Limitations', '',
              'Selected references identify the saved evidence available for correction, not proof that a disputed claim is supported.', '']
    lines += table(['Distinct issue group', 'Responsible agent', 'Affected section', 'Category', 'Original finding numbers'],
                   [(n, key[0], key[1], key[2], ', '.join(map(str, nums))) for n, (key, nums) in enumerate(groups.items(), 1)])
    for n, finding in enumerate(findings, 1):
        lines += ['### Finding ' + str(n), '']
        lines += table(['Attribution', 'Detail'], [
            ('Responsible agent', finding['agent']), ('Section', finding['section']), ('Exact field', finding['field']),
            ('Origin', finding['origin']), ('Category', finding['category']), ('Evidence scope', finding['evidence_scope']),
            ('Selected evidence IDs', ', '.join(finding['selected_evidence_ids']) or 'None recorded'),
            ('Missing referenced evidence IDs', ', '.join(finding['missing_evidence_ids']) or 'None identified in these selections'),
            ('Required correction / review action', finding['action'])])
        lines += ['**Original finding — unchanged:**', ''] + literal(finding['explanation'])
    lines += ['## Evidence ID to source lookup', '',
              'IDs retain their original spelling. Source locations and periods come from saved metadata; unknown details are not inferred.', '']
    referenced = set(verified) | {key for key, _ in unavailable}
    referenced.update(ref for finding in findings for ref in finding['selected_evidence_ids'])
    for result in outputs.values():
        for blocks in result.get('sections', {}).values():
            for block in blocks:
                referenced.update(block.get('evidence_ids', []))
        referenced.update(result.get('thesis_evidence_ids', []))
        referenced.update(result.get('reason_evidence_ids', []))
        referenced.update((result.get('insight') or {}).get('evidence_ids', []))
        if result.get('deciding_evidence_id'):
            referenced.add(result['deciding_evidence_id'])
    pending = list(referenced)
    while pending:
        for ref in catalog.records.get(pending.pop(), {}).get('references', []):
            if ref not in referenced:
                referenced.add(ref)
                pending.append(ref)
    lookup = []
    for key in sorted(referenced):
        row = catalog.records.get(key)
        if row is None:
            lookup.append((key, 'Unknown', 'Missing from saved evidence catalog', 'Unknown'))
            continue
        source = catalog.sources.get(row.get('source_id'), {})
        location = source.get('file') or row.get('filing_url') or source.get('url') or row.get('source_id', 'Unknown')
        if row.get('line') is not None:
            location += ', line ' + str(row['line'])
        accession = row.get('accn') or source.get('accession')
        if accession:
            location += '; accession ' + accession
        refs = ', '.join(row.get('references', []))
        detail = row.get('tag') or row.get('definition') or row.get('label') or row.get('statement') or 'Source text'
        if refs:
            detail += '; input IDs: ' + refs
        lookup.append((key, row['kind'], location, detail))
    lines += table(['Evidence ID', 'Kind', 'Saved source / location', 'Definition / dependencies'], lookup)
    lines += ['Source hashes remain in the original `evidence_catalog.json` and the diagnostic source manifest; this report does not rewrite them.', '',
              '## Agent drafts — UNAPPROVED', '',
              'Publication status for all text below: UNAPPROVED. Saved qualitative dispositions are reported separately above; even a qualitatively approved section has not passed independent verification.', '']
    for part in PARTS:
        role, result = OWNERS[part], outputs[OWNERS[part]]
        lines += ['### Draft text: ' + part, '', 'Responsible agent: ' + role,
                  'Publication approval: UNAPPROVED; independent numerical / semantic verification: not completed.', '']
        for index, block in enumerate(result.get('sections', {}).get(part, [])):
            lines += ['Field: sections[' + json.dumps(part) + '][' + str(index) + '].text; selected evidence IDs: ' + ', '.join(block.get('evidence_ids', [])), '']
            lines += literal(block['text'])
        if part == PARTS[-1]:
            for field in ('recommendation', 'thesis', 'reason'):
                lines += ['UNAPPROVED field: ' + field, ''] + literal(result.get(field, '[missing]'))
        if (result.get('insight') or {}).get('part') == part:
            lines += ['UNAPPROVED field: insight.text', ''] + literal(result['insight']['text'])
    lines += ['Original agent claims, evidence IDs and review findings remain unchanged. The permitted revision is exhausted; correction requires explicit human review or a separately authorized process.', '']
    return '\n'.join(lines), findings


def publish_diagnostic(folder, ticker):
    folder = Path(folder)
    if any((folder / name).exists() for name in (REPORT, MANIFEST, FINDINGS, 'desk_manifest.json', 'verified_report.md')):
        raise FileExistsError('Refusing to overwrite or mix diagnostic and verified artifacts.')
    text, findings = render_diagnostic(folder, ticker)
    with (folder / REPORT).open('x', encoding='utf-8') as handle:
        handle.write(text)
    with (folder / FINDINGS).open('x', encoding='utf-8') as handle:
        json.dump(findings, handle, indent=2)
    inventory = {p.relative_to(folder).as_posix(): sha(p) for p in folder.rglob('*') if p.is_file()}
    manifest = {'status': 'REVIEW_REQUIRED', 'ticker': ticker, 'report': REPORT, 'evidence': inventory}
    with (folder / MANIFEST).open('x', encoding='utf-8') as handle:
        json.dump(manifest, handle, indent=2)
    return folder / REPORT


def validate_diagnostic(path, run_root, ticker):
    """Read-only artifact validation at each GUI read/download."""
    path, root = Path(path).resolve(), Path(run_root).resolve()
    if path.name != REPORT or not path.is_relative_to(root):
        raise ValueError('Diagnostic report is outside the selected run folder.')
    folder = path.parent
    if not (folder / MANIFEST).resolve().is_relative_to(folder):
        raise ValueError('Unsafe diagnostic manifest.')
    manifest = read(folder, MANIFEST)
    if manifest.get('status') != 'REVIEW_REQUIRED' or manifest.get('ticker') != ticker or manifest.get('report') != REPORT:
        raise ValueError('Invalid diagnostic disposition or identity.')
    evidence = manifest.get('evidence')
    required = {REPORT, FINDINGS, 'review_final.json', 'role_outputs.json', 'evidence_catalog.json', 'compiled_report.md'}
    if not isinstance(evidence, dict) or not required.issubset(evidence):
        raise ValueError('Diagnostic evidence inventory is incomplete.')
    inventory = {p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file() and p.name != MANIFEST}
    if inventory != set(evidence):
        raise ValueError('Diagnostic file inventory changed.')
    for name, expected in evidence.items():
        candidate = (folder / name).resolve()
        if not candidate.is_relative_to(folder) or not candidate.is_file() or sha(candidate) != expected:
            raise ValueError('Diagnostic evidence is missing or changed.')
    if review_approved(read(folder, 'review_final.json')):
        raise ValueError('Diagnostic review disposition changed.')
    expected_text, expected_findings = render_diagnostic(folder, ticker)
    if path.read_text(encoding='utf-8') != expected_text or read(folder, FINDINGS) != expected_findings:
        raise ValueError('Diagnostic report differs from saved evidence.')
    return {'status': 'REVIEW_REQUIRED', 'diagnostic_report': expected_text}
