"""One fresh-run source/context contract. Proofs describe evidence, never approval.

Frozen validators and reports remain on their own path. This module owns the
future-run representation used by generation, deterministic audit and Verifier.
"""
from contextvars import ContextVar
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
import copy
import hashlib
import json
from pathlib import Path
import re

import desk_verifier as dv
import semantic_evidence as se
import semantic_target_meaning as meaning
from fresh_validation import period as legacy_period, figures
from fresh_numeric_context import operational, QUALIFIER
from fresh_event_years import events, proofs as event_proofs
from fresh_table_context import table_headers, fiscal_comparisons
from fresh_coordinator import date_proofs, DATES, MONTHS

VERSION = 'team9.source-context.v2'
ACTIVE_SCOPE = ContextVar('course_evidence_scope', default=None)
SOURCE_TEXTS = ContextVar('course_source_texts', default=None)
PACK_CAPTURE = ContextVar('course_evidence_pack_capture', default=None)
MARKER = re.compile(r'<!-- course-source-context-v2 (.*?) -->', re.S)
NUMBER = re.compile(r'(?<![\w.])-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?(?!\d|\.\d)')
SCALES = {None: Decimal(1), 'thousand': Decimal(1000), 'million': Decimal(10)**6,
          'billion': Decimal(10)**9, 'trillion': Decimal(10)**12, 'bn': Decimal(10)**9}
MEASURES = {
    'operating_margin': r'operating margin', 'operating_income': r'operating (?:income|profit)',
    'net_income': r'(?:GAAP )?net (?:income|earnings)(?! per)',
    'eps': r'(?:diluted )?(?:earnings|net income) per (?:diluted )?share|\bEPS\b',
    'revenue': r'(?:total |subscription |net )?(?:revenues?|sales)',
    'free_cash_flow': r'free cash flow|\bFCF\b',
    'return_on_average_equity': r'return on (?:average )?equity|\bROAE\b',
    'debt_to_equity': r'debt.to.equity', 'pe': r'\bP/E\b|price.to.earnings',
    'subscription_revenue': r'subscription revenues?', 'net_sales': r'net sales',
    'services_revenue': r'(?:professional )?services(?: and other)? revenues?',
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def implementation():
    root = Path(__file__).parent
    names = ('course_evidence.py', 'course_workflow.py', 'desk_verifier.py',
             'semantic_evidence.py', 'semantic_target_meaning.py', 'fresh_validation.py',
             'fresh_numeric_context.py', 'fresh_event_years.py', 'fresh_table_context.py',
             'fresh_coordinator.py')
    return {name: hashlib.sha256((root/name).read_bytes()).hexdigest() for name in names}


def measure(text, end=None):
    if end is not None:
        # A percentage can precede its metric. Do not borrow an earlier clause's
        # total-revenue label for "16% subscription revenue growth".
        metric = r'((?:subscription |total |net |(?:professional )?services(?: and other)? )?revenues?|operating income|(?:GAAP |non-GAAP )?net income|earnings per share)'
        change = r'(?:growth|increase|decline|decrease|reduction)'
        freq = r'(?:(?:year[\s\u2010-\u2014-]+over[\s\u2010-\u2014-]+year|yoy|annual|quarterly)\s+)?'
        following = (re.match(r'\s*(?:%|percent\b)\s+'+freq+change+r'\s+in\s+'+metric+r'\b', text[end:], re.I)
                     or re.match(r'\s*(?:%|percent\b)\s+'+freq+metric+r'\s+'+change+r'\b', text[end:], re.I))
        if following:
            return measure(following[1])
    text = text if end is None else text[:end]
    matches = [(m.start(), priority, key) for priority, (key, pattern) in enumerate(MEASURES.items())
               for m in re.finditer(pattern, text.replace('_', ' '), re.I)]
    return max(matches)[2] if matches else None


def comparison_text(text):
    """One character for one character; keep offsets and line boundaries exact."""
    return ''.join(' ' if c.isspace() and c not in '\r\n' else c for c in text)


def claim_spans(text):
    """Conservative sentence/semicolon boundaries, in original character offsets.

    Do not split commas, conjunctions, ranges, decimals or respectively vectors:
    their relationships must remain together for validation and semantic review.
    """
    start = 0
    result = []
    for boundary in re.finditer(r'[.!?;](?:\s+|$)|\n+', text):
        end = boundary.start() if boundary[0].startswith('\n') else boundary.start()+1
        # A decimal or an abbreviation such as "U.S." is not a claim boundary.
        if text[boundary.start():boundary.start()+1] == '.' and re.search(r'\b(?:[A-Za-z]\.){2,}$', text[start:end]):
            continue
        if text[start:end].strip():
            left = start+len(text[start:end])-len(text[start:end].lstrip())
            result.append((left, end))
        start = boundary.end()
    if text[start:].strip():
        result.append((start+len(text[start:])-len(text[start:].lstrip()), len(text)))
    return result


def ambiguous_periods(text):
    """Two distinct quarter assertions in an unsplit claim need clarification.

    Explicit comparison vectors ("respectively") remain supported by the
    existing ordered-year checks; never guess which of two quarters owns a value.
    """
    quarters = {int(m[1]) if m[1] else {'first': 1, 'second': 2, 'third': 3, 'fourth': 4}[m[2].lower()]
                for m in re.finditer(r'\bQ([1-4])\b|\b(first|second|third|fourth)[\s\u2010-\u2014-]+quarter\b', text, re.I)}
    return len(quarters) > 1


QUARTER_YEAR = re.compile(
    r'\b(?:fiscal\s+)?(?:Q([1-4])|((?:first|second|third|fourth))[\s\u2010-\u2014-]+quarter)\s+'
    r'(?:of\s+)?(?:FY\s*|fiscal(?: year)?\s+)?(20\d{2})\b', re.I)


def period(text):
    clean = comparison_text(text)
    result = legacy_period(clean)
    match = QUARTER_YEAR.search(clean)
    if match:
        quarter = int(match[1]) if match[1] else {'first': 1, 'second': 2, 'third': 3, 'fourth': 4}[match[2].lower()]
        return 'quarter', quarter, match[3]
    return result


def reporting_period(text):
    """A calendar quarter-end year is not an authored fiscal-year label.

    Date identity is checked separately against selected records. Explicit FY
    labels retain their exact year; no calendar-to-fiscal arithmetic is inferred.
    """
    result = period(text)
    explicit_fy = re.search(r'\b(?:FY\s*|fiscal(?: year)?\s+)(20\d{2})\b', text, re.I)
    if result[0] == 'quarter' and DATES.search(text) and not explicit_fy:
        return result[0], result[1], None
    return result


def period_end_dates(text):
    """Only explicitly ending/ended dates, not publication or other dates."""
    result = []
    for match in DATES.finditer(text):
        if not re.search(r'\b(?:ending|ended|ends)\s*$', text[:match.start()], re.I):
            continue
        try:
            value = date(int(match[3]), [m.lower() for m in MONTHS].index(match[1].lower())+1, int(match[2]))
        except ValueError:
            continue
        result.append((match.span(), value.isoformat()))
    return result


def governing_bindings(rows):
    """Guidance and results headings are context, never new selectable IDs."""
    from fresh_research_context import guidance_bindings
    result = {rows[v]['line']: rows[h]['line'] for v, h in guidance_bindings(rows).items() if h is not None}
    governing = None
    for index, row in enumerate(rows):
        if index and row['line'] != rows[index-1]['line']+1:
            governing = None
        text = row['text'].strip()
        if (re.search(r'\bresults?\s*:?$', text, re.I) and period(text)[0]
                and not re.search(r'[$%]|\b(?:million|billion)\b', text, re.I)):
            governing = row['line']
        elif (text == 'UNSUPPLIED SOURCE BOUNDARY' or
              (len(text) < 120 and text.endswith(':') and not re.search(r'[$%]', text))):
            governing = None
        if governing and row['line'] != governing:
            result.setdefault(row['line'], governing)
    return result


@lru_cache(maxsize=512)
def respective_values(text):
    """Bind explicit parallel date/value lists; preserve their original order.

    No inference from mere proximity: equal-length lists and an explicit
    'respectively' relation are required. Ambiguous or mixed-unit lists yield
    no proof. This is source metadata, not a semantic approval.
    """
    number = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
    vector = re.compile(rf'(?:\$\s*)?{number}(?:\s*,\s*(?:\$\s*)?{number})*\s*,?\s+and\s+(?:\$\s*)?{number}')
    dates = re.compile(r'\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+((?:19|20)\d{2}(?:\s*,\s*(?:19|20)\d{2})*\s*,?\s+and\s+(?:19|20)\d{2})', re.I)
    observed = {}
    for sentence in re.finditer(r'.+?(?:[.!?](?=\s|$)|$)', comparison_text(text), re.S):
        body = sentence[0]
        heading = dates.search(body)
        if not heading or 'respectively' not in body.lower():
            continue
        prefix = body[:heading.start()]
        if not re.search(r'\b(?:as of|fiscal years? (?:ended|ending))\s*$', prefix, re.I):
            continue
        years = re.findall(r'(?:19|20)\d{2}', heading[3])
        if len(years) != len(set(years)):
            continue
        for values in vector.finditer(body, heading.end()):
            tail = body[values.end():]
            unit = re.match(r'\s*(customers?|users?|developers?|employees?|devices?|sites?|trials?|million|billion|thousand)?\s*,?\s*respectively\b', tail, re.I)
            nums = list(NUMBER.finditer(values[0]))
            if not unit or len(nums) != len(years):
                continue
            label = (unit[1] or '').lower()
            count = label.rstrip('s') in {'customer', 'user', 'developer', 'employee', 'device', 'site', 'trial'}
            monetary = not count and all(re.search(r'\$\s*$', values[0][:n.start()]) for n in nums)
            if not count and not monetary:
                continue
            for year, n in zip(years, nums):
                start = sentence.start()+values.start()+n.start()
                d = {'category': 'operational_count' if count else 'monetary_amount',
                     'unit': label.rstrip('s') if count else 'USD', 'scale': None if count else label or None,
                     'relation': 'eq' if count else 'as_stated', 'ordered_year': year,
                     'as_of': f'{heading[1].lower()} {int(heading[2])}, {year}',
                     'measure': measure(body, values.start()),
                     'fiscal': bool(re.search(r'\bfiscal years?\b', prefix, re.I))}
                observed[(start, start+len(n[0]))] = d
    return observed


def _parse_date_match(match):
    try:
        return date(int(match[3]), [m.lower() for m in MONTHS].index(match[1].lower())+1, int(match[2])).isoformat()
    except ValueError:
        return None


def _dated_count_observation(text, match):
    """Bind a non-vector 'as of <date>' operational count to its calendar date."""
    clean = comparison_text(text)
    dates = [m for m in DATES.finditer(clean) if not re.search(r'\b(?:ending|ended|ends)\s*$', clean[:m.start()], re.I)]
    if not dates or not re.search(r'\bas of\b', clean, re.I):
        return None
    following = [d for d in dates if d.start() >= match.end()
                 and re.match(r'^[^.!?;]*?\bas of\s*$', clean[match.end():d.start()], re.I)
                 and not NUMBER.search(clean[match.end():d.start()])]
    if following:
        chosen = following[0]
    else:
        preceding = [d for d in dates if d.end() <= match.start()
                     and re.search(r'\bas of\s*$', clean[:d.start()], re.I)]
        if not preceding:
            return None
        chosen = preceding[-1]
    iso = _parse_date_match(chosen)
    if not iso:
        return None
    return {'as_of': f'{chosen[1].lower()} {int(chosen[2])}, {chosen[3]}', 'observed_date': iso}


@lru_cache(maxsize=8)
def source_index(source_id, full):
    """Bounded pure-content index. No approvals, files or mutable run state."""
    lines = full.splitlines()
    rows = {i: {'kind': 'text', 'source_id': source_id, 'line': i, 'text': text}
            for i, text in enumerate(lines, 1)}
    ordered = [{'line': i, 'text': text} for i, text in enumerate(lines, 1)]
    guidance = governing_bindings(ordered)
    return rows, lines, dv.blocks(lines, filing=True), guidance


def context_rows(ref, scope):
    """Governing context must already be in this role's scope; never global IDs."""
    row = scope[ref]
    if row.get('kind') != 'text':
        return []
    same = sorted((r for r in scope.values() if r.get('kind') == 'text'
                   and r.get('source_id') == row['source_id']), key=lambda r: r['line'])
    by_line = {r['line']: r for r in same}
    full = (SOURCE_TEXTS.get() or {}).get(row['source_id'].rsplit(':', 1)[-1])
    if full:
        # Anchor eligibility comes from role scope. Only governing metadata is
        # attached, never additional eligible claim IDs or unrelated body rows.
        by_line, lines, sections, guidance = source_index(row['source_id'], full)
    else:
        lines = [''] * max(by_line, default=0)
        for n, r in by_line.items():
            lines[n-1] = r['text']
        # A gap in supplied lines is a boundary, not permission to invent context.
        for i in range(len(lines)):
            if i+1 not in by_line:
                lines[i] = 'UNSUPPLIED SOURCE BOUNDARY'
        sections = dv.blocks(lines, filing=True)
        ordered = [{'line': r['line'], 'text': r['text']} for r in by_line.values()]
        guidance = governing_bindings(ordered)
    selector = type('Table', (), {'filings': {'source': lines},
        'sections': {'source': sections}})()
    indexes = table_headers(selector, 'source', row['line']-1)
    if '|' not in row['text']:
        # Financial guidance is governed by the nearest uninterrupted heading.
        if row['line'] in guidance:
            indexes.add(guidance[row['line']]-1)
    return [copy.deepcopy(by_line[n+1]) for n in sorted(indexes) if n+1 in by_line]


def bundle(ref, scope):
    row = copy.deepcopy(scope[ref])
    headers = context_rows(ref, scope)
    text = '\n'.join([r['text'] for r in headers] + [row.get('text', '')])
    periods = [list(period(text)), *[list(period(label)) for label in fiscal_comparisons(text)]]
    periods.extend(list(reporting_period(row['text'][start:end])) for start, end in claim_spans(row.get('text', ''))
                   if reporting_period(row['text'][start:end])[0])
    periods.extend(['annual', None, d['ordered_year']] for d in respective_values(row.get('text', '')).values() if d['fiscal'])
    if row.get('kind') in ('calculation', 'xbrl_fact'):
        definition = row.get('definition', '')
        if 'annual' in definition.lower():
            periods.append(['annual', None, None])
        if row.get('start') and row.get('end'):
            days = (date.fromisoformat(row['end'])-date.fromisoformat(row['start'])).days+1
            # XBRL fy is the filing focus, not automatically the prior operand's
            # year. Only current observations may use that explicit FY label.
            fy = str(row['fy']) if row.get('fy') and ref.endswith('.current') else None
            if 330 <= days <= 380:
                periods.append(['annual', None, fy])
            elif 70 <= days <= 105:
                q = re.fullmatch(r'Q([1-4])', row.get('fp', ''))
                periods.append(['quarter', int(q[1]) if q else None, fy])
    typed = []
    event_spans = {tuple(e['span']): e for e in events(row.get('text', ''))}
    for match in NUMBER.finditer(row.get('text', '')):
        d = descriptor(row['text'], match, '\n'.join(r['text'] for r in headers))
        kind = 'historical_event_year' if match.span() in event_spans else d['category']
        if se._year_columns(row['text']) or (se._period_header(row['text']) and re.fullmatch(r'(?:19|20)\d{2}', match.group())):
            kind = 'fiscal_period'
        typed.append({'span': list(match.span()), 'kind': kind, 'value': match.group(),
                      'unit': d.get('unit'), 'scale': d.get('scale'), 'relation': d.get('relation'),
                      'definition': d.get('measure')})
    return {'id': ref, 'record': row, 'record_sha256': digest(row),
        'context': headers, 'period': list(period(text)), 'periods': periods,
        'typed_source': typed,
        'definition': row.get('definition'), 'unit': row.get('unit'),
        'citation': {'file': row.get('source_id', '').rsplit(':', 1)[-1], 'line': row.get('line')},
        'context_sha256': digest(headers)}


def selected_bundles(selected, scope=None):
    scope = scope or selected
    if any(key not in scope or scope[key] != row for key, row in selected.items()):
        raise ValueError('Selected evidence differs from supplied role scope.')
    refs = list(selected)
    for ref in refs:
        for key in scope[ref].get('inputs', []):
            if key in scope and key not in refs:
                refs.append(key)
    return [bundle(key, scope) for key in refs]


def generation_index(scope):
    """Lossless index into the existing evidence map, not a second evidence copy."""
    contexts, anchors, kinds = {}, {}, {}
    for ref, row in scope.items():
        if row.get('kind') != 'text':
            continue
        headers = context_rows(ref, scope)
        if headers:
            key = digest(headers)
            contexts[key] = headers
            anchors[ref] = key
        tokens = []
        event_spans = {tuple(e['span']) for e in events(row['text'])}
        for match in NUMBER.finditer(row['text']):
            d = descriptor(row['text'], match)
            kind = 'historical_event_year' if match.span() in event_spans else d['category']
            if kind in ('historical_event_year', 'operational_count', 'ranking_category'):
                tokens.append([*match.span(), kind, d.get('unit'), d.get('scale'), d.get('relation')])
        if tokens:
            kinds[ref] = tokens
    return {'version': VERSION, 'scope_sha256': digest(scope), 'anchors': anchors, 'contexts': contexts,
        'typed_context': kinds, 'typed_context_columns': ['start', 'end', 'kind', 'unit', 'scale', 'relation'],
        'representation': 'Original records remain in the supplied evidence map. Anchors reference exact governing context; no new eligible claim IDs are added. The same bundle builder checks selected claims deterministically and independently.'}


def evidence_pack(scope, sources, role):
    """A lossless typed index of validated inputs, not a set of approved claims.

    Text remains in the existing scoped evidence map. Each observation retains
    its exact span and literal scale, with unknown associations left unknown.
    No new source IDs, calculations or semantic decisions are created.
    """
    from claim_validation import numeric_record_errors
    records = {}
    for ref, row in sorted(scope.items()):
        kind, source_id = row.get('kind'), row.get('source_id')
        if not source_id or source_id not in sources:
            raise ValueError(f'Evidence Pack record lacks a supplied source: {ref}.')
        source = sources[source_id]
        if kind == 'text':
            file, line = source_id.rsplit(':', 1)[-1], row.get('line')
            full = (SOURCE_TEXTS.get() or {}).get(file)
            lines = full.splitlines() if full is not None else []
            if (source.get('file') != file or type(line) is not int or
                    not 0 < line <= len(lines) or lines[line-1] != row.get('text')):
                raise ValueError(f'Evidence Pack source line differs from saved source: {ref}.')
        b = bundle(ref, scope)
        record = {'evidence_id': ref, 'kind': kind, 'source_id': source_id,
            'record_sha256': digest(row), 'definition': row.get('definition', row.get('label')),
            'period': b['period'], 'input_period': {k: row[k] for k in ('start', 'end', 'fy', 'fp') if k in row},
            'comparison_period': None, 'value': row.get('value', row.get('val')),
            'unit': row.get('unit'), 'currency': None, 'scale': None,
            'availability': 'unavailable' if kind in ('missing_input', 'limitation') or
                kind == 'calculation' and row.get('value') is None else 'available',
            'limitation': row.get('reason', row.get('statement')) if kind in ('missing_input', 'limitation') or row.get('value', 1) is None else None,
            'assertion_origin': 'issuer_source' if kind == 'text' else 'validated_input_record',
            'semantic_approval': False}
        if kind == 'text':
            observations = []
            context = '\n'.join(r['text'] for r in b['context'])
            for m in NUMBER.finditer(row['text']):
                d = descriptor(row['text'], m, context)
                if d['category'] not in ('monetary_amount', 'percentage', 'ratio', 'fraction', 'operational_count', 'ranking_category'):
                    continue
                observations.append({'span': list(m.span()), 'literal': m[0], 'value': m[0],
                    'kind': d['category'], 'definition': d.get('measure'),
                    'currency': d['unit'].split('/')[0] if d['category'] == 'monetary_amount' else None,
                    'unit': d.get('unit'), 'scale': d.get('scale'), 'qualifier': d.get('relation'),
                    'range': d.get('shared_range'), 'ordered_year': d.get('ordered_year'), 'as_of': d.get('as_of'),
                    'period_scope': 'Governing source context; multiple values/periods may occur in this line. Verify the specific association.'})
            record.update(source_line=line, citation=f'[{file}, line {line}]',
                source_text_sha256=hashlib.sha256(row['text'].encode('utf-8')).hexdigest(),
                governing_context=[{'line': r['line'], 'text': r['text'],
                    'sha256': hashlib.sha256(r['text'].encode('utf-8')).hexdigest()} for r in b['context']],
                observations=observations,
                assertion_origin='issuer_guidance' if re.search(r'\bguidance\b|\boutlook\b', context+'\n'+row['text'], re.I) else 'issuer_source',
                rendering='Select this exact ID; original compiler renders its source quotation and citation. The quotation is not an approved interpretation.')
        elif kind in ('calculation', 'xbrl_fact', 'user_input'):
            errors = numeric_record_errors(ref, scope)
            if errors:
                raise ValueError('Evidence Pack numeric provenance failed: '+'; '.join(errors))
            unit = row.get('unit', '')
            record['currency'] = unit.split('/')[0] if re.match(r'^(?:USD|EUR|GBP|CAD|AUD|JPY)(?:/|$)', unit) else None
            record['scale'] = 'base_units' if record['currency'] else None
            record['input_periods'] = {key: {k: scope[key][k] for k in ('start', 'end', 'fy', 'fp', 'unit') if k in scope[key]}
                for key in row.get('inputs', []) if key in scope}
            record['comparison_period'] = {k: v for k, v in record['input_periods'].items() if k.endswith('.prior')} or None
            record['provenance'] = {k: row[k] for k in ('accn', 'tag', 'form', 'filing_url', 'price_source',
                'instrument', 'date', 'observed_at', 'field', 'adjustment', 'market_price_sha256',
                'filing_accession', 'accepted_at', 'effective_filing_time') if k in row}
            record['rendering'] = 'Select this exact ID; the original compiler renders the saved value, definition, inputs and provenance. N/A is not zero.'
        records[ref] = record
    payload = {'version': VERSION, 'role': role, 'scope_sha256': digest(scope),
        'sources_sha256': digest({k: sources[k] for k in sorted({r['source_id'] for r in scope.values()})}),
        'records': records, 'semantic_approval': False}
    payload['sha256'] = digest(payload)
    return payload


def compact_pack(pack, max_characters=14000):
    """Bounded preview; omitted records stay eligible in the original scope.

    This prioritizes concise, explicit observations and deterministic metrics,
    never chooses a claim or adds an evidence ID to an agent response.
    """
    if digest({k: v for k, v in pack.items() if k != 'sha256'}) != pack['sha256']:
        raise ValueError('Evidence Pack integrity mismatch.')
    result = {'version': VERSION, 'role': pack['role'], 'pack_sha256': pack['sha256'],
        'scope_sha256': pack['scope_sha256'], 'total_records': len(pack['records']),
        'records': {}, 'omitted_preview_records': len(pack['records']), 'semantic_approval': False,
        'rule': 'Start from a supplied evidence ID and its exact metric, period, units and qualifier. Select that ID in the SAME authored block. Use existing deterministic calculations; prefer selecting IDs and letting Python render their numbers/citations. For Insight use one primary text ID and its exact citation. Source text and management commentary do not establish causal, comparative or forward-looking interpretations. Check those against selected evidence. This preview adds no permissions; all other originally supplied IDs remain eligible. Never infer missing values or replace N/A with zero.'}
    def priority(item):
        ref, r = item
        if r['kind'] != 'text':
            return 0, len(json.dumps(r)), ref
        observations = r.get('observations', [])
        if len(observations) <= 8 and any(o['kind'] in ('operational_count', 'ranking_category') for o in observations):
            return 1, len(json.dumps(r)), ref
        if observations:
            return 2, len(json.dumps(r)), ref
        return 3, len(json.dumps(r)), ref
    for ref, record in sorted(pack['records'].items(), key=priority):
        result['records'][ref] = record
        result['omitted_preview_records'] -= 1
        if len(json.dumps(result, ensure_ascii=True)) > max_characters:
            del result['records'][ref]
            result['omitted_preview_records'] += 1
    if len(json.dumps(result, ensure_ascii=True)) > max_characters:
        raise ValueError('Evidence Pack metadata cannot fit its input budget; no evidence was discarded.')
    return result


def shift_offsets(value, offset):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ('start', 'end') and isinstance(item, int):
                value[key] = item+offset
            else:
                shift_offsets(item, offset)
    elif isinstance(value, list):
        for item in value:
            shift_offsets(item, offset)


def descriptor(text, match, context=''):
    for start, end in claim_spans(text):
        if start <= match.start() < end:
            local = next(m for m in NUMBER.finditer(text[start:end]) if m.start() == match.start()-start)
            result = _descriptor(text[start:end], local, context)
            shift_offsets(result, start)
            return result
    return _descriptor(text, match, context)


def _descriptor(text, match, context=''):
    original = text
    text = comparison_text(text)
    details = operational(text, match) or meaning.describe(text, match)
    explicit_currency = re.search(r'([$\u20ac\u00a3]|\b(?:USD|EUR|GBP|CAD|AUD|JPY))\s*$', text[:match.start()])
    if explicit_currency and details is None:
        scale = re.match(r'\s+(thousand|million|billion|trillion)s?\b', text[match.end():], re.I)
        details = {'category': 'monetary_amount', 'unit': meaning.currency_unit(explicit_currency[1]),
                   'scale': scale[1].lower() if scale else None, 'value': match.group(), 'relation': 'as_stated',
                   'phrase': {'text': match.group(), 'start': match.start(), 'end': match.end()}}
    details = copy.deepcopy(details) if details else {'category': 'source_number', 'unit': None,
        'relation': 'eq', 'value': match.group(),
        'phrase': {'text': match.group(), 'start': match.start(), 'end': match.end()}}
    details['measure'] = measure(text, match.end())
    # Proper-name product modifiers do not turn a customer population into a
    # preceding revenue metric (e.g. "28 new Atlas CRM customers").
    modified_count = re.match(r'\s+(?:new\s+)?(?:[A-Z][A-Za-z0-9-]*\s+){0,3}(customers?|developers?|users?|employees?|devices?)\b', text[match.end():])
    if details['category'] == 'source_number' and modified_count:
        qualifier = QUALIFIER.search(text[:match.start()])
        wording = qualifier[0].strip() if qualifier else ''
        details.update(category='operational_count', unit=modified_count[1].lower().rstrip('s'),
                       relation=meaning.RELATIONS[wording.casefold()] if qualifier else 'eq',
                       qualifier=wording, scale=None)
    if details['category'] in ('operational_count', 'ranking_category'):
        details['measure'] = None
    details.update(respective_values(original).get(match.span(), {}))
    if details['category'] == 'operational_count' and not details.get('ordered_year'):
        obs = _dated_count_observation(original, match)
        if obs:
            details.update(obs)
    elif details.get('ordered_year') and not details.get('fiscal'):
        m = DATES.fullmatch(details.get('as_of', ''))
        iso = _parse_date_match(m) if m else None
        if iso:
            details['observed_date'] = iso
    if details.get('phrase'):
        p = details['phrase']
        p['text'] = original[p['start']:p['end']]
    if details.get('shared_range'):
        shared = details['shared_range']
        for p in [shared, shared['lower'], shared['upper'], shared['scale_source']]:
            p['text'] = original[p['start']:p['end']]
    short_million = (details['category'] == 'monetary_amount' and
                     re.match(r'M\b', text[match.end():]))
    if short_million:
        details['scale'] = 'million'
    if re.match(r'[A-Za-z]', text[match.end():]) and not re.match(r'x\b', text[match.end():], re.I) and not short_million:
        details['category'] = 'unclassified_number'
    prefix = text[:match.start()]
    basis = list(re.finditer(r'\bnon[\s\u2010-\u2014-]*GAAP\b|\badjusted\b|\bGAAP\b', prefix, re.I))
    details['basis'] = ('non_gaap' if re.search(r'non|adjusted', basis[-1][0], re.I) else 'gaap') if basis else None
    if details['category'] in ('monetary_amount', 'percentage', 'ratio', 'fraction'):
        prefix = re.sub(r'(?:[$\u20ac\u00a3]|\b(?:USD|EUR|GBP|CAD|AUD|JPY))\s*$', '', prefix)
        words = '|'.join(re.escape(w) for w in sorted(meaning.RELATIONS, key=len, reverse=True))
        qualifier = re.search(r'(?:\b('+words+r'))\s*$', prefix, re.I)
        if qualifier:
            details['relation'] = meaning.RELATIONS[qualifier[1].lower()]
    if details['category'] == 'source_number' and re.match(r'\s*(?:x\b|times\b)', text[match.end():], re.I):
        details.update(category='ratio', unit='multiple', scale=None)
    if details['category'] == 'source_number' and details['measure'] in ('pe', 'debt_to_equity'):
        details.update(category='ratio', unit='multiple', scale=None)
    if details['category'] == 'source_number' and details['measure'] in ('operating_margin', 'return_on_average_equity'):
        details.update(category='fraction', unit='fraction', scale=None)
    if details['category'] == 'monetary_amount' and details['measure'] == 'eps':
        details['unit'] += '/share'
    if details['category'] == 'ranking_category':
        entity = re.match(r'\s+([A-Za-z]+)', text[match.end():])
        details['entity'] = entity[1].casefold().rstrip('s') if entity else None
    # A row's own $ and governing table units, never an unrelated nearby number.
    if details['category'] == 'source_number' and '|' in text and '$' in text:
        details.update(category='monetary_amount', unit='USD', scale=None)
    if details['category'] == 'monetary_amount' and not details.get('scale'):
        scales = set(re.findall(r'\bin (thousands|millions|billions)\b', context, re.I))
        if len(scales) == 1:
            details['scale'] = next(iter(scales)).lower().rstrip('s')
    return details


def equivalent(claim, source):
    if claim['category'] == 'unclassified_number' or source['category'] == 'unclassified_number':
        return False
    for field in ('category', 'unit'):
        if claim.get(field) != source.get(field):
            return False
    if claim.get('measure') and claim['measure'] != source.get('measure'):
        return False
    if source.get('measure') == 'subscription_revenue' and claim.get('measure') != 'subscription_revenue':
        return False
    if claim.get('basis') and claim['basis'] != source.get('basis'):
        return False
    cr, sr = (r.get('relation') or 'as_stated' for r in (claim, source))
    cr, sr = ('as_stated' if r == 'eq' else r for r in (cr, sr))
    if claim['category'] in ('operational_count', 'ranking_category'):
        if claim.get('relation') != source.get('relation'):
            return False
        if claim.get('entity') != source.get('entity'):
            return False
    elif cr != sr:
        # Exact source values can be qualified approximately, but a lower bound
        # or an approximate source must never become an exact assertion.
        if not (cr == 'approx' and sr == 'as_stated'):
            return False
    value = Decimal(claim['value'].replace(',', ''))
    observed = Decimal(source['value'].replace(',', ''))
    cs, ss = SCALES.get(claim.get('scale')), SCALES.get(source.get('scale'))
    if cs is None or ss is None:
        return False
    # Rounding is on the displayed quantum, using the actual source value.
    normalized = observed * ss / cs
    if claim['category'] in ('operational_count', 'ranking_category', 'source_number'):
        return normalized == value
    return normalized.quantize(Decimal(1).scaleb(value.as_tuple().exponent), rounding=ROUND_HALF_UP) == value


def validate(text, bundles):
    """Bind each factual sentence to selected evidence without cross-claim leaks.

    The unchanged output schema selects IDs per block; each claim is matched
    only against that selection. No ID is added and no claim is approved here.
    """
    targets, errors, claims = [], [], []
    for start, end in claim_spans(text):
        statement = text[start:end]
        result = _validate_claim(statement, bundles)
        if ambiguous_periods(statement):
            result['errors'].append('Ambiguous claim contains multiple reporting quarters; separate and bind each period explicitly.')
        for target in result['targets']:
            target['start'] += start
            target['end'] += start
            if (target.get('proof') or {}).get('meaning'):
                shift_offsets(target['proof']['meaning'], start)
            targets.append(target)
        claims.append({'start': start, 'end': end, 'text': statement,
                       'sha256': digest(statement), 'eligible_evidence_ids': [b['id'] for b in bundles],
                       'matched_evidence_ids': sorted({t['proof']['source_id'] for t in result['targets'] if t.get('proof')}),
                       'period': list(reporting_period(statement)), 'errors': result['errors']})
        errors.extend(result['errors'])
    return {'contract': VERSION, 'targets': targets, 'claims': claims,
            'errors': list(dict.fromkeys(errors)), 'semantic_approval': False}


def _validate_claim(text, bundles):
    """Return typed targets with source proofs. Unknown digits fail closed."""
    selected = {b['id']: b['record'] for b in bundles}
    contexts = {b['id']: '\n'.join(r['text'] for r in b['context']) for b in bundles}
    texts = {ref: {'kind': 'text', 'text': contexts[ref]+'\n'+r['text']}
             for ref, r in selected.items() if r.get('kind') == 'text'}
    combined = '\n'.join(r['text'] for r in texts.values())
    cp = reporting_period(text)
    calendar_proofs = date_proofs(text, texts)
    authored_ends = dict(period_end_dates(text)) if cp[0] == 'quarter' else {}
    calendar_proofs = [proof for proof in calendar_proofs if tuple(proof['span']) not in authored_ends or
                       authored_ends[tuple(proof['span'])] in {value for _, value in period_end_dates(texts[proof['source_id']]['text'])}]
    date_bindings = [b for b in bundles if any(p['source_id'] == b['id'] for p in calendar_proofs)]
    def fiscal_labels(binding):
        source = '\n'.join([r['text'] for r in binding['context']] + [binding['record'].get('text', '')])
        return set(re.findall(r'\b(?:FY\s*|fiscal(?: year)?\s+)(20\d{2})\b', source, re.I))
    # Resolve through selected SEC context, never calendar-year arithmetic.
    mapped_years = {year for binding in date_bindings for year in fiscal_labels(binding)}
    if cp[0] == 'quarter' and cp[2] is None and len(mapped_years) == 1:
        cp = (*cp[:2], next(iter(mapped_years)))
    periods = [p for b in bundles for p in b['periods']]
    period_ok = not cp[0] or any(p[0] == cp[0] and all(
        w is None or w == a for w, a in zip(cp[1:], p[1:])) for p in periods)
    clean = list(text)
    typed = []
    invalid_citations = []
    def keep(start, end, kind, proof):
        clean[start:end] = ' '*(end-start)
        typed.append({'kind': kind, 'start': start, 'end': end, 'text': text[start:end], **proof})
    # Inline evidence IDs are routing references, not financial quantities.
    # Consume only an exact ID selected for this block; a mistyped or unsupplied
    # reference remains a blocking citation error.
    id_pattern = re.compile(r'(?<![\w.])(?:text|subject|missing)\.[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*(?:[\u2010-\u2014-]L\d+)?')
    for m in id_pattern.finditer(text):
        ref = m.group()
        expanded = [ref]
        line_range = re.fullmatch(r'(text\.[A-Za-z0-9]+\.L)(\d+)[\u2010-\u2014-]L(\d+)', ref)
        if line_range:
            first, last = int(line_range[2]), int(line_range[3])
            if first <= last and last-first < 50:
                expanded = [line_range[1]+str(line) for line in range(first, last+1)]
        supported = all(item in selected for item in expanded)
        keep(*m.span(), 'evidence_reference', {'source_id': ref,
            'source_ids': expanded if len(expanded) > 1 else [ref], 'supported': supported})
        if not supported:
            invalid_citations.append(ref)
    for p in event_proofs(text, selected):
        keep(*p['span'], 'historical_event_year', {'source_id': p['source_id']})
    for event in events(text):
        if not any(t['start'] == event['span'][0] for t in typed):
            keep(*event['span'], 'historical_event_year', {'supported': False})
    for p in calendar_proofs:
        keep(*p['span'], 'calendar_date', {'source_id': p['source_id']})
    for m in QUARTER_YEAR.finditer(comparison_text(text)):
        if period_ok and any(tuple(p) == period(m[0]) for p in periods):
            keep(*m.span(), 'fiscal_period', {'period': list(period(m[0]))})
    fiscal = re.compile(r'\b(?:FY\s*|fiscal(?: year)?\s+)(20\d{2})\b', re.I)
    for m in fiscal.finditer(text):
        # Known typed FY equivalence, plus split financial table headers.
        labels = combined+'\n'+'\n'.join(fiscal_comparisons(combined))
        supported = bool(re.search(r'\b(?:FY\s*|fiscal(?: year)?\s+)'+m[1]+r'\b', labels, re.I))
        supported = supported or any(p[2] == m[1] for p in periods)
        if supported and period_ok:
            keep(*m.span(), 'fiscal_period', {'year': m[1]})
    for m in re.finditer(r'\bQ[1-4]\b', text, re.I):
        if cp[0] == 'quarter' and period_ok:
            keep(*m.span(), 'fiscal_period', {'quarter': int(m[0][1])})
    for m in re.finditer(r'\b(?:10-[KQ]|8-K)\b', text, re.I):
        if any(r.get('source_id', '').upper().startswith(m[0].upper()+':') for r in selected.values()):
            keep(*m.span(), 'document_identifier', {})
    for m in re.finditer(r'\[([^\[\],\n]+\.txt),\s*line\s+(\d+)\]', text):
        if any(r.get('kind') == 'text' and r['line'] == int(m[2])
               and r['source_id'].rsplit(':', 1)[-1] == m[1] for r in selected.values()):
            keep(*m.span(), 'source_citation', {})
        else:
            invalid_citations.append(m[0])
    for m in re.finditer(r'(?<![\w.])(text\.[0-9a-f]+\.L(\d+))(?:[\u2010-\u2014-]L(\d+))?(?![\w.])', text):
        prefix = m[1].rsplit('.L', 1)[0]
        start_line, end_line = int(m[2]), int(m[3]) if m[3] else int(m[2])
        if start_line <= end_line and end_line - start_line <= 20 and all(
                f'{prefix}.L{n}' in selected for n in range(start_line, end_line + 1)):
            keep(*m.span(), 'source_citation', {})
        else:
            invalid_citations.append(m[0])
    # Source-bound product identifiers, never arbitrary digit-bearing words.
    for m in re.finditer(r'\b[A-Z][A-Z0-9]*\d[A-Z0-9]*\b', text):
        if fiscal.fullmatch(m.group()):
            continue
        if any(re.search(r'\b'+re.escape(m.group())+r'\b', r['text']) for r in texts.values()):
            keep(*m.span(), 'identifier', {})
    for match in NUMBER.finditer(''.join(clean)):
        target = descriptor(text, match)
        proof = None
        for ref, row in selected.items():
            binding = next(b for b in bundles if b['id'] == ref)
            eligible_periods = list(binding['periods'])
            if cp[0] == 'quarter' and date_bindings and row.get('kind') == 'text':
                # A real date from another document/period must not lend its
                # calendar context to an unrelated selected monetary value.
                linked = any(anchor['record']['source_id'] == row['source_id'] and (
                    anchor['record']['line'] == row['line'] or
                    anchor['record']['line'] in {r['line'] for r in binding['context']} or
                    len(fiscal_labels(anchor)) == 1 and fiscal_labels(anchor) == fiscal_labels(binding))
                    for anchor in date_bindings)
                if not linked:
                    continue
            if row.get('kind') == 'calculation' and any(p[0] == 'annual' for p in eligible_periods):
                years = {p[2] for b in bundles if b['id'] in row.get('inputs', []) and b['id'].endswith('.current')
                         for p in b['periods'] if p[0] == 'annual' and p[2] is not None}
                if len(years) == 1:
                    eligible_periods.append(['annual', None, next(iter(years))])
            if row.get('kind') != 'text' and cp[0] and not any(p[0] == cp[0] and all(w is None or w == a
                    for w, a in zip(cp[1:], p[1:])) for p in eligible_periods):
                continue
            if row.get('kind') == 'text':
                for candidate in NUMBER.finditer(row['text']):
                    local_period = next((reporting_period(row['text'][start:end]) for start, end in claim_spans(row['text'])
                                         if start <= candidate.start() < end), (None, None, None))
                    ordered = respective_values(row['text']).get(candidate.span())
                    if ordered and ordered['fiscal']:
                        local_period = ('annual', None, ordered['ordered_year'])
                    elif local_period[0] and local_period[2] is None:
                        years = {p[2] for p in eligible_periods if p[:2] == list(local_period[:2]) and p[2] is not None}
                        if len(years) == 1:
                            local_period = (*local_period[:2], next(iter(years)))
                    candidate_periods = [local_period] if local_period[0] else eligible_periods
                    if cp[0] and not any(p[0] == cp[0] and all(w is None or w == a
                            for w, a in zip(cp[1:], p[1:])) for p in candidate_periods):
                        continue
                    if cp[2] and '|' in row['text']:
                        columns = [r for r in binding['context'] if se._year_columns(r['text'])]
                        if columns:
                            years = re.findall(r'\b(?:19|20)\d{2}\b', columns[-1]['text'])
                            tokens = list(NUMBER.finditer(row['text']))
                            if len(tokens) != len(years) or years[next(i for i, m in enumerate(tokens)
                                    if m.span() == candidate.span())] != cp[2]:
                                continue
                    actual = descriptor(row['text'], candidate, contexts[ref])
                    if actual.get('ordered_year') and actual.get('fiscal'):
                        if cp[2] and cp[2] != actual['ordered_year']:
                            continue
                        if not cp[2] and actual['as_of'] not in comparison_text(text).casefold():
                            continue
                    else:
                        actual_date = actual.get('observed_date')
                        target_date = target.get('observed_date')
                        if actual_date:
                            # Observation dates bind to their specific calendar date,
                            # never a fiscal reporting period or a different date in the sentence.
                            proof_dates = {p['date'] for p in calendar_proofs}
                            if target_date:
                                if target_date != actual_date or target_date not in proof_dates:
                                    continue
                            elif actual_date not in proof_dates:
                                continue
                        elif target_date and target['category'] == 'operational_count':
                            continue
                    # An untyped year is not a quantity just because the same
                    # year occurs for a different event in the source paragraph.
                    if target['category'] == 'source_number' and re.fullmatch(r'(?:19|20)\d{2}', match.group()):
                        continue
                    if equivalent(target, actual):
                        proof = {'source_id': ref, 'source_span': list(candidate.span()), 'meaning': target}
                        break
            elif row.get('kind') in ('calculation', 'xbrl_fact', 'user_input'):
                value = row.get('value', row.get('val'))
                if value is None:
                    continue
                unit = row.get('unit', '')
                metric = next((key for key in MEASURES if key in ref.split('.')), None)
                if 'revenue_growth' in ref.split('.'):
                    metric = 'revenue'
                raw_fraction = unit == 'fraction' and target['category'] == 'fraction'
                actual = {'category': ('fraction' if raw_fraction else 'percentage') if unit == 'fraction' else 'monetary_amount' if unit.startswith('USD') else 'ratio' if unit == 'multiple' else 'source_number',
                    'unit': ('fraction' if raw_fraction else 'percent') if unit == 'fraction' else unit.replace('/shares', '/share'),
                    'value': str(Decimal(str(value))*(100 if unit == 'fraction' and not raw_fraction else 1)),
                    'scale': None, 'measure': metric or measure(row.get('definition', '')+' '+ref),
                    'basis': 'gaap' if row.get('kind') == 'xbrl_fact' else None}
                if equivalent(target, actual):
                    proof = {'source_id': ref, 'meaning': target}
            if proof:
                break
        typed.append({'kind': target['category'], 'start': match.start(), 'end': match.end(),
                      'text': match.group(), 'supported': proof is not None and period_ok,
                      'proof': proof})
    # Wrong known fiscal periods and invented identifiers must not disappear just
    # because NUMBER deliberately excludes alphanumeric identifier characters.
    unknown_identifiers = [m.group() for m in re.finditer(r'\b[A-Z][A-Z0-9]*\d[A-Z0-9]*\b', text)
                           if not any(t['start'] <= m.start() and m.end() <= t['end'] for t in typed)]
    errors = []
    uncovered_digits = [m.span() for m in re.finditer(r'\d+', text)
                        if not any(t['start'] <= m.start() and m.end() <= t['end'] for t in typed)]
    if any(t.get('supported') is False for t in typed) or unknown_identifiers or uncovered_digits or invalid_citations:
        errors.append('Numeric claim lacks matching selected source value, unit, definition, qualifier or reporting period.')
    if cp[0] and not period_ok:
        errors.append('Reporting period lacks matching selected source context.')
    return {'contract': VERSION, 'targets': typed, 'errors': errors, 'semantic_approval': False}


def numeric_literals(text, selected):
    scope = ACTIVE_SCOPE.get() or selected
    return bool(validate(text, selected_bundles(selected, scope))['errors'])


def validate_binding(b, sources):
    if b['record_sha256'] != digest(b['record']) or b['context_sha256'] != digest(b['context']):
        raise ValueError('Course evidence hash mismatch.')
    for row in [b['record'], *b['context']]:
        if row.get('kind') != 'text':
            continue
        filename = row['source_id'].rsplit(':', 1)[-1]
        lines = sources['saved_filing_texts'].get(filename, '').splitlines()
        line = row['line']
        if type(line) is not int or not 0 < line <= len(lines) or lines[line-1] != row['text']:
            raise ValueError('Course evidence differs from exact saved source line.')
    token = SOURCE_TEXTS.set(sources['saved_filing_texts'])
    try:
        expected = bundle(b['id'], {b['id']: b['record']})
    finally:
        SOURCE_TEXTS.reset(token)
    if b != expected:
        raise ValueError('Course period, unit or governing context metadata was altered.')


def claim_key(text, refs):
    return digest([text.strip(), sorted(refs)])


def marker(claims):
    payload = json.dumps({'version': VERSION, 'implementation': implementation(), 'claims': claims}, ensure_ascii=True)
    return '<!-- course-source-context-v2 '+payload.replace('<', '\\u003c').replace('>', '\\u003e')+' -->\n'


BaseVerifier = dv.Verifier


def semantic_task(task):
    note = ('For team9.source-context.v2, review the full authored claim and every typed value in '
        'source_binding.typed_targets against evidence_bundle and saved sources. Background quotation '
        'identity is not semantic approval. Check IDs are opaque routing keys validated by Python; '
        'do not infer identity errors from explanatory prose. No matching value or citation alone '
        'approves periods, definitions, causality or forecasts. ')
    return task if note in task else task.replace('Code checks: ', note+'Code checks: ')


class Verifier(BaseVerifier):
    """New marked reports only; legacy report processing remains inherited."""
    def run(self, sources, output, **kwargs):
        found = MARKER.findall(sources['compiled_report'])
        self.course = None
        if 'course-source-context-v2' in sources['compiled_report']:
            if len(found) != 1:
                raise ValueError('Missing or duplicate course evidence contract.')
            self.course = json.loads(found[0])
            if self.course['version'] != VERSION or self.course['implementation'] != implementation():
                raise ValueError('Stale course evidence implementation.')
            for claim in self.course['claims'].values():
                for b in claim['evidence']:
                    validate_binding(b, sources)
        if self.course:
            from unittest.mock import patch
            import semantic_batches
            with patch.object(semantic_batches, 'CLASSIFIED_TASK', semantic_task(semantic_batches.CLASSIFIED_TASK)):
                return super().run(sources, output, **kwargs)
        return super().run(sources, output, **kwargs)

    def check_record(self, payload, visible, sources):
        if not getattr(self, 'course', None) or payload.get('record', {}).get('kind') != 'text':
            return super().check_record(payload, visible, sources)
        row = payload['record']
        file = payload['source']['file']
        lines = sources['saved_filing_texts'].get(file, '').splitlines()
        n = row.get('line')
        displayed = '\n'.join(line[2:] for line in visible.splitlines() if line.startswith('> '))
        valid = (type(n) is int and 0 < n <= len(lines) and row['text'] == lines[n-1]
                 and dv.normalized(displayed) == dv.normalized(row['text']))
        check = self.add('Source quotation identity', 'correct' if valid else 'unsupported',
            'Background evidence identity only; authored claims are independently reviewed.', source=f'{file}, line {n}',
            check_kind='source_identity', semantic=False)
        return visible, [check]

    def authored_check(self, statement, entry, sources, key):
        bundles = entry['evidence']
        result = validate(statement, bundles)
        text_bundles = [b for b in bundles if b['record'].get('kind') == 'text']
        primary = text_bundles[0] if text_bundles else None
        references = '; '.join(f"{b['citation']['file']}, line {b['citation']['line']}" for b in text_bundles)
        operands = [{'source': {'fact': {'record': b['record']}}} for b in bundles if b['record'].get('kind') == 'xbrl_fact']
        row = self.add(statement, 'unsupported' if result['errors'] or not bundles else 'correct',
            '; '.join(result['errors']) or 'Typed source bindings validated; independent full-claim support pending.',
            source=references, file=primary['citation']['file'] if primary else '',
            quote=primary['record']['text'] if primary else json.dumps([b['record'] for b in bundles]),
            period='Exact reporting periods in evidence_bundle; no period inference permitted.',
            definition='Verify the entire authored claim, values, definitions, period, currency, causality, uncertainty and forecast attribution.',
            quoted_input=statement, semantic=True, check_kind='authored_claim',
            source_binding={'statement': statement, 'evidence_bundle': bundles,
                'operands': operands, 'typed_targets': result['targets'], 'claim_bindings': result['claims'],
                'contract': VERSION, 'claim_key': key})
        row['source_binding']['target'] = {'key': row['id']+':context_claim:0:'+str(len(statement))+':'+digest(statement),
            'kind': 'context_claim', 'text': statement, 'start': 0, 'end': len(statement),
            'offset_basis': 'statement', 'context': result['targets']}
        return [row]

    def legacy_checks(self, report, sources, replacements, covered, semantic_blocks):
        super().legacy_checks(report, sources, replacements, covered, semantic_blocks)
        if not getattr(self, 'course', None):
            return
        def add(statement, entry, key, start, end, visible):
            checks = self.authored_check(statement, entry, sources, key)
            # Keep the existing arithmetic/operand implementation active for
            # quoted calculations, even when their prose is now source-bound.
            self.check_quoted_calculation(visible, sources)
            covered.append((start, end))
            semantic_blocks.append((start, end, visible, checks))

        for match in dv.PROSE_EVIDENCE.finditer(report):
            refs = json.loads(match[1])
            statement = match[2].strip()
            key = claim_key(statement, refs)
            entry = self.course['claims'].get(key)
            if entry is None or entry['refs'] != refs:
                raise ValueError('Authored claim missing exact scoped evidence contract.')
            start, end = match.span(2)
            add(statement, entry, key, start, end, match[2])
        for match in dv.PROSE.finditer(report):
            paragraph = match[1].strip()
            parsed = dv.parse_insight(paragraph)
            if parsed is None:
                continue
            key = claim_key(paragraph, [])
            entry = self.course['claims'].get(key)
            if not entry or entry['evidence'][0]['citation'] != {'file': parsed['file'], 'line': int(parsed['line'])}:
                raise ValueError('Insight lacks exact authorized source binding.')
            start, end = match.span(1)
            add(parsed['claim'], entry, key, start, end, match[1])
        found = {c.get('source_binding', {}).get('claim_key') for c in self.checks if c.get('check_kind') == 'authored_claim'}
        if set(self.course['claims']) - found:
            raise ValueError('Required authored claim lacks independent semantic coverage.')

    def check_insight_paraphrase(self, insight, paragraph, actual, sources):
        if not getattr(self, 'course', None):
            return super().check_insight_paraphrase(insight, paragraph, actual, sources)
        entry = self.course['claims'].get(claim_key(paragraph, []))
        if entry is None:
            raise ValueError('Insight missing source contract.')
        primary = entry['evidence'][0]['citation'] if entry['evidence'] else {}
        if primary != {'file': insight['file'], 'line': int(insight['line'])}:
            raise ValueError('Insight citation differs from exact source binding.')
        return self.authored_check(insight['claim'], entry, sources, claim_key(paragraph, []))


BaseSelector = se.EvidenceSelector


class EvidenceSelector(BaseSelector):
    def __init__(self, sources, *args, **kwargs):
        super().__init__(sources, *args, **kwargs)
        self.course_contract = bool(MARKER.search(sources.get('compiled_report', '')))

    def report_lines(self, check):
        selected = super().report_lines(check)
        if self.course_contract or (check.get('source_binding') or {}).get('contract') == VERSION:
            selected = {i for i in selected if not self.report[i].startswith('<!-- course-source-context-v2 ')}
        return selected

    def source_context(self, check, filename, anchors):
        selected = super().source_context(check, filename, anchors)
        if self.course_contract or (check.get('source_binding') or {}).get('contract') == VERSION:
            for anchor in anchors:
                selected.update(table_headers(self, filename, anchor))
        return selected

    def unit(self, check):
        binding = check.get('source_binding') or {}
        if binding.get('contract') != VERSION:
            return super().unit(check)
        # Exact bundle anchors replace lexical searches for other occurrences of
        # a quotation. Existing context/note resolution and fact binding remain.
        anchors = {}
        for b in binding['evidence_bundle']:
            validate_binding(b, self.sources)
            for row in [b['record'], *b['context']]:
                if row.get('kind') == 'text':
                    file = row['source_id'].rsplit(':', 1)[-1]
                    anchors.setdefault(file, set()).add(row['line']-1)
        selected = {file: self.source_context(check, file, rows) for file, rows in anchors.items()}
        return check, self.report_lines(check), selected, self.facts(check)


def install_verifier():
    import agent_team
    import semantic_batches
    if getattr(dv.Verifier, '_course_contract', False):
        return
    Verifier._course_contract = True
    dv.Verifier = agent_team.Verifier = Verifier
    # Keep the canonical class identity for historical imports/installers. Only
    # the Verifier/planner dispatch aliases need the version-aware subclass.
    dv.EvidenceSelector = semantic_batches.EvidenceSelector = EvidenceSelector
