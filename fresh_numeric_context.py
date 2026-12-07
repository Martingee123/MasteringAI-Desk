"""Versioned operational-count metadata; never semantic approval.

Frozen classifiers remain unchanged. New marked reports retain exact numeric
spans and source bindings, while distinguishing scaled populations from money.
"""
from contextvars import ContextVar
from decimal import Decimal
from functools import wraps
import hashlib
from pathlib import Path
import re
import threading

import semantic_target_meaning as meaning

ACTIVE = ContextVar('fresh_operational_counts', default=False)
MARKER = re.compile(r'<!-- fresh-numeric-context-v1 ([0-9a-f]{64}) -->')
LOCK = threading.RLock()
CURRENCY = re.compile(r'(?:[$\u20ac\u00a3]|\b(?:USD|EUR|GBP|CAD|AUD|JPY))\s*$', re.I)
COUNT = re.compile(
    r'\s+(?:(?P<scale>thousand|million|billion|trillion)s?\s+)?'
    r'(?:(?:monthly|daily|active|registered|paying|connected|installed|full-time|part-time)\s+){0,3}'
    r'(?P<entity>developers?|customers?|users?|employees?|devices?|commitments?|sites?|trials?|biopharmas?)\b', re.I)
QUALIFIER = re.compile(r'\b(no more than|not more than|no fewer than|not less than|more than|over|at least|'
                       r'less than|fewer than|under|at most|up to|exactly|about|approximately)\s+$|([<>]=?)\s*$', re.I)
RANK = re.compile(r'\b(?:top|bottom)[\s\u2010-\u2014-]+$', re.I)


def operational(statement, match):
    before, after = statement[:match.start()], statement[match.end():]
    count = COUNT.match(after)
    if not count or CURRENCY.search(before) or RANK.search(before):
        return None  # Explicit money/rates and ranking categories keep their meanings.
    qualifier = QUALIFIER.search(before)
    wording = qualifier[0].strip() if qualifier else ''
    start, end = qualifier.start() if qualifier else match.start(), match.end()+count.end()
    return {'category': 'operational_count', 'unit': count['entity'].casefold().rstrip('s'),
            'scale': count['scale'].casefold() if count['scale'] else None,
            'relation': meaning.RELATIONS[wording.casefold()] if qualifier else 'eq',
            'qualifier': wording, 'role': 'population_count_or_bound', 'value': match.group(),
            'phrase': {'text': statement[start:end], 'start': start, 'end': end}}


def contract_hash():
    root = Path(__file__).parent
    return hashlib.sha256(b''.join((root/name).read_bytes() for name in
        ('fresh_numeric_context.py', 'desk_verifier.py', 'semantic_target_meaning.py'))).hexdigest()


def marker():
    return '<!-- fresh-numeric-context-v1 '+contract_hash()+' -->\n'


def install():
    import desk_verifier as verifier
    with LOCK:
        if getattr(verifier.Verifier.run, '_fresh_numeric', False):
            return
        original_run = verifier.Verifier.run
        original_kind = verifier.numeric_target_kind
        original_describe = verifier.describe_target
        original_conflicts = verifier.target_meaning_conflicts

        def describe(statement, match):
            return (operational(statement, match) if ACTIVE.get() else None) or original_describe(statement, match)

        @wraps(original_kind)
        def kind(statement, match):
            if ACTIVE.get() and operational(statement, match):
                return 'operational_count'
            if ACTIVE.get() and RANK.search(statement[:match.start()]) and not CURRENCY.search(statement[:match.start()]):
                details = original_describe(statement, match)
                if details and details['category'] == 'ranking_category':
                    return 'operational_count'  # A top-N group, never top N%.
            return original_kind(statement, match)

        @wraps(original_conflicts)
        def conflicts(statement, match, quote, pattern):
            if ACTIVE.get():
                claim = describe(statement, match)
                candidates = [describe(quote, m) for m in pattern.finditer(quote)
                              if Decimal(m.group().replace(',', '')) == Decimal(match.group().replace(',', ''))]
                candidates = [c for c in candidates if c is not None]
                if claim and candidates and (claim['category'] == 'operational_count' or
                        any(c['category'] == 'operational_count' for c in candidates)):
                    fields = ('category', 'unit', 'scale', 'relation')
                    return not any(all(claim.get(k) == source.get(k) for k in fields) for source in candidates)
            return original_conflicts(statement, match, quote, pattern)

        @wraps(original_run)
        def run(self, sources, *args, **kwargs):
            report = sources['compiled_report']
            markers = MARKER.findall(report)
            if 'fresh-numeric-context-v1' in report and (len(markers) != 1 or markers[0] != contract_hash()):
                raise ValueError('Fresh numeric-context contract is missing, altered or stale.')
            token = ACTIVE.set(bool(markers))
            try:
                return original_run(self, sources, *args, **kwargs)
            finally:
                ACTIVE.reset(token)

        run._fresh_numeric = True
        verifier.numeric_target_kind = kind
        verifier.describe_target = describe
        verifier.target_meaning_conflicts = conflicts
        verifier.Verifier.run = run
