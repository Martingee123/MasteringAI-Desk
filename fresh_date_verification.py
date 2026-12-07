"""Opt-in source-bound date checks; frozen Verifier files stay unchanged.

The report marker binds this additive rule to its exact implementation. Reports
without the marker use the original Verifier byte-for-byte. Substantive date
prose gets an independent semantic target, never an automatic approval.
"""
from contextvars import ContextVar
from functools import wraps
import hashlib
from pathlib import Path
import re
import threading

ACTIVE = ContextVar('fresh_source_dates', default=False)
MARKER = re.compile(r'<!-- fresh-date-context-v1 ([0-9a-f]{64}) -->')
LOCK = threading.RLock()


def listed_fiscal_years(text):
    """Exact spans in an explicit fiscal year-end list, never nearby amounts."""
    from datetime import date
    months = 'January February March April May June July August September October November December'.split()
    pattern = re.compile(r'\bfiscal years ended\s+('+'|'.join(months)+r')\s+(\d{1,2}),?\s+'
                         r'((?:19|20)\d{2}(?:,?\s+(?:and\s+)?(?:19|20)\d{2})+)(?!\d|\.\d|%)', re.I)
    result = []
    for match in pattern.finditer(text):
        if re.match(r'\s*(?:%|percent|million|billion|USD|dollars)\b', text[match.end():], re.I):
            continue
        for year in re.finditer(r'(?:19|20)\d{2}', match[3]):
            try:
                ending = date(int(year[0]), [m.lower() for m in months].index(match[1].lower())+1, int(match[2]))
            except ValueError:
                continue
            result.append({'start': match.start(3)+year.start(), 'end': match.start(3)+year.end(),
                           'year': year[0], 'period_end': ending.isoformat(), 'context': match[0]})
    return result


def contract_hash():
    root = Path(__file__).parent
    return hashlib.sha256((root/'fresh_date_verification.py').read_bytes()+
                          (root/'fresh_coordinator.py').read_bytes()).hexdigest()


def marker():
    return '<!-- fresh-date-context-v1 '+contract_hash()+' -->\n'


def install():
    import desk_verifier as verifier
    with LOCK:
        if getattr(verifier.Verifier.run, '_fresh_dates', False):
            return
        original_run = verifier.Verifier.run
        original_mask = verifier.mask_source_context_numbers
        original_legacy = verifier.Verifier.legacy_checks
        original_targets = verifier.Verifier.target_checks

        @wraps(original_targets)
        def targets(self, statement, source_context, valid, **kwargs):
            checks = original_targets(self, statement, source_context, valid, **kwargs)
            # Only exact copied, source-bound quotations qualify. Keep every
            # check, its numeric span and its verdict; change descriptive metadata.
            binding = kwargs.get('binding') or {}
            if ACTIVE.get() and statement == kwargs.get('quote') and binding.get('quotation'):
                spans = {(p['start'], p['end']): p for p in listed_fiscal_years(statement)}
                for row in checks:
                    target = row['source_binding']['target']
                    proof = spans.get((target['start'], target['end']))
                    if proof:
                        target['kind'] = 'reporting_period'
                        target['key'] = f"{row['id']}:reporting_period:{target['start']}:{target['end']}:{target['text']}"
                        target['meaning'] = {'kind': 'fiscal_year', 'year': proof['year'],
                            'period_end': proof['period_end'], 'source_context': proof['context'],
                            'offset_basis': target['offset_basis']}
            return checks

        @wraps(original_mask)
        def mask(text, records):
            if ACTIVE.get():
                from fresh_coordinator import date_proofs
                clean = list(text)
                for proof in date_proofs(text, records):
                    start, end = proof['span']
                    clean[start:end] = ' '*(end-start)
                text = ''.join(clean)
            return original_mask(text, records)

        @wraps(original_legacy)
        def legacy(self, report, sources, replacements, covered, semantic_blocks):
            original_legacy(self, report, sources, replacements, covered, semantic_blocks)
            if not ACTIVE.get():
                return
            from fresh_coordinator import date_proofs
            # This production helper independently rechecks each cited source
            # line against saved source text. A catalog ID alone is insufficient.
            for start, end, records in verifier.prose_evidence_contexts(report, sources):
                statement = report[start:end].strip()
                proofs = date_proofs(statement, records)
                for ref in dict.fromkeys(p['source_id'] for p in proofs):
                    row = records[ref]
                    filename = row['source_id'].rsplit(':', 1)[-1]
                    lines = sources['saved_filing_texts'].get(filename, '').splitlines()
                    line = row['line']
                    if type(line) is not int or not 0 < line <= len(lines) or verifier.normalized(lines[line-1]) != verifier.normalized(row['text']):
                        continue  # No exemption: the independent fallback fails it.
                    checks = self.target_checks(statement, row['text'], True,
                        file=filename, quote=row['text'], source=f'{filename}: line {line}',
                        period='Source-bound reporting date',
                        definition='Full authored claim and its exact cited reporting date; verify fiscal period and meaning.',
                        quoted_input=statement)
                    semantic_blocks.append((start, end, report[start:end], checks))

        @wraps(original_run)
        def run(self, sources, *args, **kwargs):
            report = sources['compiled_report']
            markers = MARKER.findall(report)
            enabled = bool(markers)
            if 'fresh-date-context-v1' in report and (len(markers) != 1 or markers[0] != contract_hash()):
                raise ValueError('Fresh source-date verification contract is missing, altered or stale.')
            token = ACTIVE.set(enabled)
            try:
                return original_run(self, sources, *args, **kwargs)
            finally:
                ACTIVE.reset(token)
        run._fresh_dates = True
        verifier.mask_source_context_numbers = mask
        verifier.Verifier.legacy_checks = legacy
        verifier.Verifier.target_checks = targets
        verifier.Verifier.run = run
