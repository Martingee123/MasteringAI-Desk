"""Versioned fresh-only comparison rules. Never converts a review verdict.

Original text, citations and selections are immutable. Comparison masks and
source-context proofs are derived metadata, not edits or semantic approvals.
"""
from contextlib import ExitStack
from decimal import Decimal
from functools import wraps
import hashlib
import json
from pathlib import Path
import re

import claim_validation as claims
import insight_contract as insights
import research_roles as roles
from quoted_calculations import DATE, NUM, SCALES
from semantic_target_meaning import shared_range, currency_unit

VERSION = 'team9.fresh-validation.v1'
_numeric = claims.financial_numeric_literals
_figures = insights.figures
_insight_errors = insights.insight_errors
NUMBER = re.compile(NUM)
FIGURE = re.compile(rf'(?<![\w.])(?P<currency>[$\u20ac\u00a3]|(?:USD|EUR|GBP|CAD|AUD|JPY)\s*)?\s*(?P<number>{NUM})\s*'
                    r'(?P<scale>thousand|million|billion|trillion|bn)?\s*(?P<percent>%|percent\b)?', re.I)
RANK = re.compile(r'\b(?P<direction>top|bottom)[\s\u2010-\u2014-]+(?P<number>[1-9]\d*)'
                  r'\s+(?P<entity>[A-Za-z]+)\b', re.I)
OPTIONAL = frozenset({'subject.free_cash_flow', 'subject.pe', 'missing.peer_data', 'missing.market_share'})


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def figures(text):
    """Reuse the source-bound range parser; retain legacy handling elsewhere."""
    clean = DATE.sub(' ', text)
    clean = re.sub(r'\b\d+[ -](?:weeks?|months?|years?)\b|\b(?:FY\s*)?(?:19|20)\d{2}\b', ' ', clean, flags=re.I)
    numbers = {m.span(): m for m in NUMBER.finditer(clean)}
    result = set()
    for match in FIGURE.finditer(clean):
        scale = SCALES.get((match['scale'] or '').lower(), Decimal(1))
        if match['currency'] and not match['scale'] and not match['percent']:
            number = numbers.get(match.span('number'))
            shared = shared_range(clean, number, currency_unit(match['currency'].strip())) if number else None
            if shared:
                scale = SCALES[shared['scale']]
        if match['percent']:
            unit = 'percent'
        elif match['currency']:
            unit = currency_unit(match['currency'].strip())
            if unit == 'USD':
                unit = 'amount'  # Preserve existing dollar headline comparisons.
        else:
            unit = 'amount' if match['scale'] else 'number'
        result.add((unit, Decimal(match['number'].replace(',', '')) * scale))
    return result


def ranking_proofs(text, selected):
    """Only exact source-bound category/threshold/entity matches can be masked."""
    def identity(match, original):
        entity = match['entity'].casefold()
        if (entity in {'percent', 'million', 'billion', 'dollars', 'usd', 'eur', 'times', 'margin', 'ratio'}
                or re.search(r'[$\u20ac\u00a3]\s*$', original[:match.start()])
                or re.search(r'\b(?:not|outside|more than|less than|at least|at most)\b(?:\W+\w+){0,3}\W*$', original[:match.start()], re.I)):
            return None
        entity = (entity[:-3] + 'y' if entity.endswith('ies') else
                  entity[:-1] if entity.endswith('s') and not entity.endswith(('ss', 'us')) else entity)
        return match['direction'].casefold(), int(match['number']), entity
    proofs = []
    for match in RANK.finditer(text):
        key = identity(match, text)
        if key is None:
            continue
        for ref, row in selected.items():
            if row.get('kind') != 'text':
                continue
            source = row['text']
            if any(identity(m, source) == key for m in RANK.finditer(source)):
                proofs.append({'kind': 'source_bound_ranking', 'span': list(match.span('number')),
                               'text': match[0], 'source_id': ref, 'source_sha256': digest(row)})
                break
    return proofs


def numeric_literals(text, selected):
    comparison = list(text)
    for proof in ranking_proofs(text, selected):
        start, end = proof['span']
        comparison[start:end] = ' ' * (end - start)
    return _numeric(''.join(comparison), selected)


def period(text):
    clean = re.sub('[\u2010-\u2014-]', ' ', text).casefold()
    quarter = re.search(r'\b(first|second|third|fourth)\s+quarter\b|\bq([1-4])\b', clean)
    year = re.search(r'\b(?:fy\s*|fiscal(?: year)?\s+)(20\d{2})\b', clean)
    ending = re.search(r'\b(?:ending|ended)\s+[a-z]+\s+\d{1,2},?\s+(20\d{2})\b', clean)
    kind = ('quarter' if quarter or re.search(r'\bquarter\b', clean) else
            'annual' if year or re.search(r'\bfiscal year\b|\bannual\b|\bfull year\b', clean) else None)
    q = (int(quarter[2]) if quarter and quarter[2] else
         {'first': 1, 'second': 2, 'third': 3, 'fourth': 4}[quarter[1]] if quarter else None)
    return kind, q, year[1] if year else ending[1] if ending else None


def insight_context(block, supplied):
    """One primary citation plus context already supplied to this role."""
    from fresh_research_context import guidance_pairs
    refs = block.get('evidence_ids', [])
    if len(refs) != 1 or refs[0] not in supplied:
        return []
    sources = {row['source_id']: {'file': row['source_id'].rsplit(':', 1)[-1]}
               for row in supplied.values() if row.get('kind') == 'text'}
    return [pair for pair in guidance_pairs(supplied, sources)
            if pair['value_evidence_id'] == refs[0] and pair['period_evidence_id'] != refs[0]]


def insight_errors(block, supplied):
    errors = _insight_errors(block, supplied)
    if errors:
        return errors
    parsed = insights.parse_insight(block['text'])
    expected = period(parsed['claim'])
    if expected[0] is None:
        return errors
    primary = supplied[block['evidence_ids'][0]]
    context = insight_context(block, supplied)
    # This additional gate covers guidance contexts. Other financial tables
    # retain their existing column/period validation in the independent Verifier.
    if not context and not re.search(r'\b(?:guidance|outlook|forecasts?|projects?)\b', parsed['claim'], re.I):
        return errors
    candidates = [primary] + [supplied[p['period_evidence_id']] for p in context]
    def matches(row):
        actual = period(row['text'])
        return actual[0] == expected[0] and all(want is None or want == got for want, got in zip(expected[1:], actual[1:]))
    if not any(matches(row) for row in candidates):
        errors.append('Insight reporting period lacks matching primary-source or separately validated supplied period context.')
    return errors


def classify(code, *, block=None, supplied=None, ref=None):
    """Severity is recomputed from canonical evidence, never model labels."""
    supplied = supplied or {}
    block = block or {}
    if not isinstance(block, dict) or not isinstance(supplied, dict):
        return 'BLOCKING'
    refs = block.get('evidence_ids', [])
    if not isinstance(refs, list) or any(not isinstance(key, str) for key in refs):
        return 'BLOCKING'
    selected = {key: supplied[key] for key in refs if key in supplied}
    if code == 'ranking_representation' and len(selected) == len(refs) and refs:
        text = block.get('text', '')
        if (isinstance(text, str) and ranking_proofs(text, selected)
                and _numeric(text, selected) and not numeric_literals(text, selected)):
            return 'WARNING'
    if (code == 'shared_range_representation' and isinstance(block.get('text'), str)
            and not insight_errors(block, supplied)):
        claim = insights.parse_insight(block['text'])['claim']
        source = selected[refs[0]]['text']
        if not _figures(claim).issubset(_figures(source)) and figures(claim).issubset(figures(source)):
            return 'WARNING'
    if (code == 'disclosed_optional_input' and ref in OPTIONAL and refs == [ref]
            and not block.get('text') and ref in selected):
        row = selected[ref]
        if (row.get('kind') in {'limitation', 'missing_input'} or
                row.get('kind') == 'calculation' and row.get('value') is None) and row.get('reason', row.get('statement')):
            return 'INFORMATIONAL'
    return 'BLOCKING'


def report_policy(manager, review):
    """Warnings describe narrow representation proofs, never whole-claim support."""
    findings, proofs = [], []
    for part, check in review['checks'].items():
        for text in check.get('issues', []):
            findings.append({'severity': 'BLOCKING', 'section': part, 'original_finding': text})
    for role, result in manager.results.items():
        supplied = manager.supplied[role]
        disclosed = set(result.get('limitations', []))
        for part, blocks in insights.role_sections(result).items():
            for index, block in enumerate(blocks):
                disclosed.update(block.get('evidence_ids', []))
                for code in ('ranking_representation', 'shared_range_representation'):
                    severity = classify(code, block=block, supplied=supplied)
                    if severity == 'WARNING':
                        selected = {ref: supplied[ref] for ref in block['evidence_ids']}
                        proofs.append({'severity': severity, 'code': code, 'role': role, 'section': part,
                            'logical_block': index, 'claim_sha256': digest(block),
                            'sources': {ref: digest(row) for ref, row in selected.items()},
                            'period_context': [{**p, 'period_record_sha256': digest(supplied[p['period_evidence_id']])}
                                               for p in insight_context(block, supplied)] if block['text'].startswith('Insight:') else [],
                            'scope': 'representation_only', 'semantic_approval': False})
        for ref in sorted(disclosed & OPTIONAL):
            if classify('disclosed_optional_input', block={'evidence_ids': [ref]}, supplied=supplied, ref=ref) == 'INFORMATIONAL':
                proofs.append({'severity': 'INFORMATIONAL', 'code': 'disclosed_optional_input',
                               'role': role, 'source_id': ref, 'source_sha256': digest(supplied[ref])})
    return {'contract': VERSION, 'implementation_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'original_review_sha256': digest(review),
            'findings': findings, 'representation_and_disclosure_records': proofs,
            'approval_override': False, 'independent_verification_required': True}


def preserve():
    """Test isolation for the fresh-only adapters."""
    import agent_team
    stack = ExitStack()
    from unittest.mock import patch
    for module, name in ((claims, 'financial_numeric_literals'), (roles, 'financial_numeric_literals'),
                         (insights, 'figures'), (insights, 'insight_errors'), (roles, 'insight_errors'),
                         (agent_team.TeamManager, 'review_context'), (agent_team.TeamManager, 'finish')):
        stack.enter_context(patch.object(module, name, getattr(module, name)))
    return stack


def install():
    import agent_team
    if claims.financial_numeric_literals is numeric_literals:
        return
    claims.financial_numeric_literals = roles.financial_numeric_literals = numeric_literals
    insights.figures = figures
    insights.insight_errors = roles.insight_errors = insight_errors
    old_context, old_finish = agent_team.TeamManager.review_context, agent_team.TeamManager.finish

    @wraps(old_context)
    def review_context(manager):
        result = old_context(manager)
        contexts = {}
        for role, output in manager.results.items():
            for blocks in insights.role_sections(output).values():
                for block in blocks:
                    if not block['text'].startswith('Insight:'):
                        continue
                    for pair in insight_context(block, manager.supplied[role]):
                        ref = pair['period_evidence_id']
                        contexts[ref] = {'supplied_to_role': role, 'primary_evidence_id': pair['value_evidence_id'],
                                         'record': manager.supplied[role][ref], 'sha256': digest(manager.supplied[role][ref])}
        result['validated_insight_period_context'] = contexts
        return result

    @wraps(old_finish)
    def finish(manager):
        try:
            return old_finish(manager)
        finally:
            path = manager.output/'review_final.json'
            if path.is_file():
                review = json.loads(path.read_text(encoding='utf-8'))
                roles.write_json(manager.output/'fresh_validation_policy.json', report_policy(manager, review))

    agent_team.TeamManager.review_context, agent_team.TeamManager.finish = review_context, finish
