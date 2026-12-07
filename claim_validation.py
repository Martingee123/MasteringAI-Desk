"""Offline claim contracts: source identity, numeric provenance and risky language.

Python validates numerical records and source identity. The mandatory existing
Manager review judges qualitative support; lexical matching is not entailment.
"""

import ast
from datetime import date
import math
import operator
import re


def normalize(text):
    return re.sub(r'\s+', ' ', text).strip().rstrip('.')


def source_sentences(records):
    sentences = set()
    for row in records.values():
        if row['kind'] != 'text':
            continue
        text = row['text'].strip().lstrip('•■ ').strip()
        sentences.add(normalize(text))
        sentences.update(normalize(s) for s in re.split(r'(?<=[.!?])\s+(?=[A-Z])', text))
    return sentences


def _prose_form(text):
    """Comparison only; never rewrite an author's output or source record."""
    return normalize(re.sub('[\u2010\u2011\u2012\u2013\u2014\u2212]', '-', text)).casefold()


def mask_source_context_numbers(text, selected):
    """Mask cited dates/product IDs with spaces, never amounts or rates."""
    sources = [_prose_form(row['text']) for row in selected.values() if row.get('kind') == 'text']
    period = re.compile(
        r'\b(?:(?:first|second|third|fourth) quarter (?:of )?)?(?:fiscal(?: year)?\s+|FY\s*)\d{4}\b|'
        r'\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{4}\b', re.I)
    def period_key(value):
        value = re.sub(r'\bfy\s*(?=\d{4}\b)', 'fiscal ', _prose_form(value))
        value = value.replace('quarter of fiscal', 'quarter fiscal')
        # Canonicalize only equivalent typed fiscal-year labels.
        # Preserve the exact year and any quarter qualification; amounts and
        # other date/period forms never acquire this exception.
        return re.sub(r'\bfiscal year(?=\s+\d{4}\b)', 'fiscal', value)
    documented_periods = {period_key(m.group()) for source in sources for m in period.finditer(source)}
    # A selected source may name the fiscal period by its full ending date.
    # Recognize that typed period, not a bare calendar year or financial value.
    months = ('january february march april may june july august september '
              'october november december').split()
    fiscal_end = re.compile(
        r'\b(?P<quarter>(?:first|second|third|fourth) quarter (?:of (?:the )?)?)?'
        r'fiscal year (?:ending|ended) (?P<month>' + '|'.join(months) + r')\s+'
        r'(?P<day>\d{1,2}),?\s+(?P<year>\d{4})\b', re.I)
    for source in sources:
        named_years = {re.search(r'\d{4}', m.group())[0] for m in period.finditer(source)
                       if re.search(r'\bfiscal\b|\bfy\s*\d', m.group(), re.I)}
        for match in fiscal_end.finditer(source):
            if named_years - {match['year']}:
                continue  # An explicit different FY label makes this ambiguous.
            if not match['quarter'] and re.search(r'\b(?:quarter|q[1-4])(?: of)?(?: the)?\s*$', source[:match.start()]):
                continue  # Never drop an unrecognized quarter qualification.
            try:
                date(int(match['year']), months.index(match['month'].lower()) + 1, int(match['day']))
            except ValueError:
                continue
            quarter = re.sub(r' of (?:the )?$', ' ', match['quarter'] or '')
            documented_periods.add(period_key(quarter + 'fiscal ' + match['year']))
    def typed_period(match):
        # A date spelling cannot launder an amount, rate or multiple.
        unit = re.match(r'\s*(?:%|percent\b|basis points\b|dollars\b|USD\b|million\b|billion\b|times\b)',
                        text[match.end():], re.I)
        return ' ' * len(match.group()) if not unit and period_key(match.group()) in documented_periods else match.group()
    text = period.sub(typed_period, text)
    identifiers = []
    for match in re.finditer(r'(?<![\w$\u20ac\u00a3])\b[A-Z][A-Z0-9]*\d[A-Z0-9]*\b(?![%\w])', text):
        code = re.escape(match.group().casefold())
        typed = re.compile(r'\b(?P<before>' + code + r')\s+(?:products?|platforms?|chips?|processors?|gpus?)\b|'
                           r'\b(?:products?|platforms?|chips?|processors?|gpus?)(?: including)?\s+(?P<after>' + code + r')\b', re.I)
        if (any((m.span('before') == match.span() or m.span('after') == match.span())
                for m in typed.finditer(text)) and any(typed.search(source) for source in sources)):
            identifiers.append(match.span())
    for start, end in reversed(identifiers):
        text = text[:start] + ' ' * (end - start) + text[end:]
    return text


def financial_numeric_literals(text, supplied):
    """Exempt cited typed dates/identifiers, never bare quantities or metrics."""
    # Models commonly use a nonbreaking hyphen in form names (the saved run did).
    # Normalize metadata matching only; verbatim evidence matching stays exact.
    text = re.sub('[\u2010\u2011\u2012\u2013\u2212]', '-', text)
    text = mask_source_context_numbers(text, supplied)
    text = re.sub(r'https?://\S+', '', text)
    text = re.sub(r'\b(?:10-[KQ](?:/A)?|8-K(?:/A)?|20-F|40-F|6-K|EX-\d+(?:\.\d+)?)\b', '', text, flags=re.I)
    text = re.sub(r'\b\d{10}-\d{2}-\d{6}\b', '', text)
    text = re.sub(r'\bus-gaap:[A-Za-z][A-Za-z0-9]*\b', '', text)
    # Opaque evidence IDs and tags must actually have been supplied. Removing a
    # made-up identifier would otherwise hide fabricated financial digits.
    for key in sorted(supplied, key=len, reverse=True):
        text = re.sub(r'(?<![\w.])' + re.escape(key) + r'(?![\w.])', '', text)
    for row in supplied.values():
        for field in ('start', 'end', 'filed', 'supplied_at'):
            value = row.get(field)
            if value:
                text = text.replace(str(value), '')
        if row.get('line'):
            text = re.sub(r'\bline\s+' + str(row['line']) + r'\b', '', text, flags=re.I)
    years = {str(row.get('fy')) for row in supplied.values() if row.get('fy')}
    years.update(row['end'][:4] for row in supplied.values() if row.get('end'))
    for year in years:
        text = re.sub(r'\bFY\s*' + year + r'\b', '', text, flags=re.I)
    return bool(re.search(r'\d', text))


def numeric_record_errors(key, supplied, seen=None):
    seen = set() if seen is None else seen
    if key in seen:
        return []
    seen.add(key)
    if key not in supplied:
        return [f'Missing numerical input record: {key}.']
    row = supplied[key]
    kind = row['kind']
    errors = []
    if kind == 'xbrl_fact':
        required = ('val', 'unit', 'accn', 'tag', 'form', 'end', 'filing_url')
        if any(row.get(field) is None or row.get(field) == '' for field in required):
            errors.append(f'Incomplete filing/accession/tag/period provenance: {key}.')
        if not isinstance(row.get('val'), (int, float)) or not math.isfinite(row['val']):
            errors.append(f'Invalid numeric fact: {key}.')
    elif kind == 'user_input':
        if not all(row.get(field) is not None for field in ('val', 'unit', 'input_field', 'supplied_at')):
            errors.append(f'Incomplete user input provenance: {key}.')
    elif kind == 'calculation':
        refs = row.get('inputs', [])
        if not refs or row.get('references') != refs or not row.get('definition') or not row.get('arithmetic'):
            errors.append(f'Incomplete calculator evidence: {key}.')
        for ref in refs:
            errors.extend(numeric_record_errors(ref, supplied, seen))
        if row.get('value') is not None:
            try:
                if any(supplied[ref]['kind'] == 'missing_input' for ref in refs):
                    raise ValueError('missing operand')
                expression = re.sub(r'(?<=\d),(?=\d)', '', row['arithmetic'])
                tree = ast.parse(expression, mode='eval')
                if len(list(ast.walk(tree))) > 64:
                    raise ValueError('oversized expression')
                operations = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
                operands = [supplied[ref]['val'] for ref in refs]
                position = 0
                def literal(value):
                    nonlocal position
                    # Printed Step 5 arithmetic rounds each displayed input to
                    # four decimals; validate its identity, then recompute using
                    # the exact source value, including very small EPS amounts.
                    if position < len(operands) and math.isclose(value, operands[position], rel_tol=1e-12, abs_tol=0.000050001):
                        result = operands[position]
                        position += 1
                        return result
                    if value in (1, 2):
                        return value  # growth and average-equity formula constants
                    raise ValueError('arithmetic operand does not match source input')
                def compute(node):
                    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                        return literal(node.value)
                    if isinstance(node, ast.BinOp) and type(node.op) in operations:
                        return operations[type(node.op)](compute(node.left), compute(node.right))
                    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
                        if isinstance(node.operand, ast.Constant):
                            return literal((-1 if isinstance(node.op, ast.USub) else 1) * node.operand.value)
                        return (-1 if isinstance(node.op, ast.USub) else 1) * compute(node.operand)
                    raise ValueError('non-arithmetic expression')
                calculated = compute(tree.body)
                if position != len(operands) or not math.isfinite(row['value']) or not math.isclose(calculated, row['value'], rel_tol=1e-9, abs_tol=1e-10):
                    raise ValueError('arithmetic mismatch')
            except (ValueError, TypeError, SyntaxError, ZeroDivisionError, OverflowError, KeyError):
                errors.append(f'Calculator arithmetic does not reproduce the supplied value: {key}.')
        elif not row.get('reason'):
            errors.append(f'Missing explanation for unavailable calculation: {key}.')
    return errors


def claim_errors(text, refs, supplied, *, recommendation=None):
    """Deterministic evidence/numeric checks, not a lexical entailment judge.

    The existing mandatory Manager call reviews qualitative meaning against the
    cited records. Passing this function never grants qualitative approval.
    """
    selected = {key: supplied[key] for key in refs if key in supplied}
    canonical = {normalize(row['statement']) for row in selected.values() if 'statement' in row}
    exact = normalize(text) in canonical or normalize(text) in source_sentences(selected)
    errors = []
    if not text.strip():
        errors.append('Analysis must contain substantive prose.')
    if not refs:
        errors.append('Claim has no supplied evidence ID.')
    if any(key not in supplied for key in refs):
        errors.append('Claim selects an unknown or unsupplied evidence ID.')
    if financial_numeric_literals(text, selected) and not exact:
        errors.append('Financial numeric prose must be rendered from deterministic evidence, not authored by the model.')
    if re.search(r'[{}]', text):
        errors.append('Inline interpolation placeholders are not supported.')
    for accession in re.findall(r'\b\d{10}-\d{2}-\d{6}\b', text):
        if accession not in {row.get('accn') for row in supplied.values()} and not any(
                accession in row.get('source_id', '') for row in supplied.values()):
            errors.append('Accession identifier in prose was not supplied as source metadata.')
    for tag in re.findall(r'\bus-gaap:[A-Za-z][A-Za-z0-9]*\b', text):
        if tag not in {row.get('tag') for row in supplied.values()}:
            errors.append('XBRL tag in prose was not supplied as source metadata.')
    for key, row in selected.items():
        if row['kind'] in {'calculation', 'xbrl_fact', 'user_input'}:
            errors.extend(numeric_record_errors(key, supplied))
    return list(dict.fromkeys(errors))


REVIEW_CODES = ('unsupported_claim', 'contradiction', 'missing_analysis', 'definition_ambiguity',
                'invalid_provenance', 'presentation_note')

# Code-owned wording: a reviewer cannot relabel a financial finding as cosmetic.
PRESENTATION_NOTES = frozenset({
    'Consider shorter paragraphs.',
    'Consider less repetition.',
    'Consider simpler sentence structure.',
})


def review_policy(code, text):
    """Only explicit presentation notes are nonblocking; all other findings stay."""
    if code == 'presentation_note' and text in PRESENTATION_NOTES:
        return 'Presentation only; substantive approval and deterministic checks remain required.'
    return None
