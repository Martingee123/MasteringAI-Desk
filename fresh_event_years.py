"""Opt-in historical event/year associations, not a general digit exemption.

Proofs bind event type, object, year and exact selected source record. Unknown
grammar remains subject to the original checks. Semantic support is mandatory.
"""
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import wraps
import hashlib
from pathlib import Path
import re
import threading

ACTIVE = ContextVar('fresh_event_years', default=False)
LOCK = threading.RLock()
MARKER = re.compile(r'<!-- fresh-event-years-v1 ([0-9a-f]{64}) -->')
FORMS = {
    'invented': 'invention', 'inventing': 'invention', 'invention': 'invention',
    'introduced': 'introduction', 'introducing': 'introduction', 'introduction': 'introduction',
    'launched': 'launch', 'launching': 'launch', 'launch': 'launch',
    'founded': 'founding', 'founding': 'founding',
    'established': 'establishment', 'establishing': 'establishment', 'establishment': 'establishment',
    'acquired': 'acquisition', 'acquiring': 'acquisition', 'acquisition': 'acquisition',
    'opened': 'opening', 'opening': 'opening',
    'released': 'release', 'releasing': 'release', 'release': 'release',
    'created': 'creation', 'creating': 'creation', 'creation': 'creation',
}
NOUNS = {'invention', 'introduction', 'launch', 'founding', 'establishment', 'acquisition', 'opening', 'release', 'creation'}
EVENT = r'\b(?P<event>'+'|'.join(sorted(FORMS, key=len, reverse=True))+r')\b'
OBJECT = r"(?P<object>[A-Za-z][\w'-]*(?:[ \t]+[A-Za-z][\w'-]*){0,9}?)"
YEAR = r'(?P<year>(?:19|20)\d{2})(?![\w%\u2010-\u2014-]|\.\d)'
ENDING = re.compile(EVENT+r'[ \t]+(?P<of>of[ \t]+)?'+OBJECT+r'[ \t]+in[ \t]+'+YEAR, re.I)
PREFIX = re.compile(r'\bIn[ \t]+'+YEAR+r',[ \t]+(?:[A-Za-z][\w\x27-]*[ \t]+){1,4}?'+
                    EVENT+r'[ \t]+'+OBJECT+r'(?=[,.;!?\n]|$)', re.I)
FORBIDDEN = re.compile(r'\b(?:not|never|may|might|could|would|will|expect\w*|plan\w*|forecast\w*|guidance|'
                       r'fiscal|quarter\w*|annual|revenue\w*|income|sales|profit\w*|earnings|USD|EUR|GBP|'
                       r'currency|dollars?|million|billion|percent|ratio)\b|[$\u20ac\u00a3%]', re.I)
UNIT_AFTER = re.compile(r'\s*(?:%|percent\b|thousands?\b|millions?\b|billions?\b|dollars?\b|USD\b|EUR\b|'
                        r'times\b|stores\b|countries\b|locations\b|units\b|devices\b|users\b|customers\b|employees\b)', re.I)
DROP = {'of', 'the', 'a', 'an', 'our', 'its', 'their', 'first', 'new'}


def events(text):
    """Conservative grammatical event keys; never match a bare source year."""
    for pattern in (ENDING, PREFIX):
        for match in pattern.finditer(text):
            form = match['event'].casefold()
            if pattern is ENDING and form in NOUNS and not match['of']:
                continue
            if pattern is PREFIX and form in NOUNS:
                continue
            start = max([0]+[m.end() for m in re.finditer(r'[.;!?\n]', text[:match.start()])])
            # Negation/uncertainty is never normalized into a historical fact.
            clause = text[start:match.end()]
            if FORBIDDEN.search(clause) or UNIT_AFTER.match(text[match.end('year'):]):
                continue
            if int(match['year']) > datetime.now(timezone.utc).year:
                continue
            words = tuple(w.casefold() for w in re.findall(r"[A-Za-z][\w'-]*", match['object']) if w.casefold() not in DROP)
            if not words or FORBIDDEN.search(match['object']):
                continue
            yield {'span': list(match.span('year')), 'year': match['year'],
                   'event': FORMS[form], 'object': words, 'phrase': match[0]}


def proofs(text, selected):
    result = []
    for claim in events(text):
        key = (claim['event'], claim['object'], claim['year'])
        for ref, row in selected.items():
            if row.get('kind') != 'text':
                continue
            source = next((s for s in events(row['text']) if (s['event'], s['object'], s['year']) == key), None)
            if source:
                result.append({**claim, 'source_id': ref,
                    'source_sha256': hashlib.sha256(row['text'].encode('utf-8')).hexdigest(),
                    'source_span': source['span'], 'source_phrase': source['phrase']})
                break
    return result


def masked(text, selected):
    clean = list(text)
    for proof in proofs(text, selected):
        start, end = proof['span']
        clean[start:end] = ' '*(end-start)
    return ''.join(clean)


def contract_hash():
    root = Path(__file__).parent
    return hashlib.sha256(b''.join((root/name).read_bytes() for name in
        ('fresh_event_years.py', 'claim_validation.py', 'desk_verifier.py'))).hexdigest()


def marker():
    return '<!-- fresh-event-years-v1 '+contract_hash()+' -->\n'


def install():
    import desk_verifier as verifier
    with LOCK:
        if getattr(verifier.Verifier.run, '_fresh_event_years', False):
            return
        original_run = verifier.Verifier.run
        original_contexts = verifier.context_spans
        original_mask = verifier.mask_source_context_numbers
        original_legacy = verifier.Verifier.legacy_checks

        @wraps(original_contexts)
        def contexts(statement, source):
            result = original_contexts(statement, source)
            if ACTIVE.get():
                bound = {tuple(p['span']): p for p in proofs(statement,
                    {'cited': {'kind': 'text', 'text': source}})}
                for event in events(statement):
                    start, end = event['span']
                    proof = bound.get((start, end))
                    context = {'kind': 'historical_event_year', 'start': start, 'end': end,
                        'text': statement[start:end], 'supported': proof is not None,
                        'event': event['event'], 'object': list(event['object'])}
                    if proof:
                        context.update(source_span=proof['source_span'], source_sha256=proof['source_sha256'])
                    result.append(context)
            return result

        @wraps(original_mask)
        def mask(text, selected):
            clean = original_mask(text, selected)
            if ACTIVE.get():
                # Find proofs in original text: masking must preserve offsets.
                chars = list(clean)
                for proof in proofs(text, selected):
                    a, b = proof['span']
                    chars[a:b] = ' '*(b-a)
                return ''.join(chars)
            return clean

        @wraps(original_legacy)
        def legacy(self, report, sources, replacements, covered, semantic_blocks):
            original_legacy(self, report, sources, replacements, covered, semantic_blocks)
            if not ACTIVE.get():
                return
            for start, end, records in verifier.prose_evidence_contexts(report, sources):
                statement = report[start:end].strip()
                found = proofs(statement, records)
                for ref in dict.fromkeys(p['source_id'] for p in found):
                    row = records[ref]
                    filename = row['source_id'].rsplit(':', 1)[-1]
                    lines = sources['saved_filing_texts'].get(filename, '').splitlines()
                    line = row['line']
                    if type(line) is not int or not 0 < line <= len(lines) or lines[line-1] != row['text']:
                        continue
                    checks = self.target_checks(statement, row['text'], True,
                        file=filename, quote=row['text'], source=f'{filename}, line {line}',
                        period='Source-bound historical events, not financial reporting periods',
                        definition='Verify full authored claim, event subjects, event/year associations, causality and qualifications.',
                        quoted_input=statement, binding={'quotation': {'file': filename, 'line': line,
                            'sha256': hashlib.sha256(row['text'].encode('utf-8')).hexdigest()}})
                    semantic_blocks.append((start, end, report[start:end], checks))

        @wraps(original_run)
        def run(self, sources, *args, **kwargs):
            report = sources['compiled_report']
            found = MARKER.findall(report)
            if 'fresh-event-years-v1' in report and (len(found) != 1 or found[0] != contract_hash()):
                raise ValueError('Fresh event-year contract is missing, altered or stale.')
            token = ACTIVE.set(bool(found))
            try:
                return original_run(self, sources, *args, **kwargs)
            finally:
                ACTIVE.reset(token)

        run._fresh_event_years = True
        verifier.context_spans = contexts
        verifier.mask_source_context_numbers = mask
        verifier.Verifier.legacy_checks = legacy
        verifier.Verifier.run = run
