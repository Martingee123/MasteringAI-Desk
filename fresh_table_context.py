"""Opt-in complete table headers; historical Verifier contracts stay unchanged.

Only comparison metadata is normalized. Saved source lines and claim text are
never rewritten, and every claim still requires independent semantic support.
"""
from contextvars import ContextVar
from datetime import date
from functools import wraps
import hashlib
from pathlib import Path
import re
import threading

ACTIVE = ContextVar('fresh_table_context', default=False)
MARKER = re.compile(r'<!-- fresh-table-context-v1 ([0-9a-f]{64}) -->')
LOCK = threading.RLock()
MONTHS = 'January February March April May June July August September October November December'.split()
FISCAL = re.compile(
    r'(?P<quarter>(?:first|second|third|fourth) quarter (?:of )?)?'
    r'fiscal years? (?:ended|ending) (?P<month>'+'|'.join(MONTHS)+r') (?P<day>\d{1,2}),?', re.I)


def contract_hash():
    root = Path(__file__).parent
    return hashlib.sha256(b''.join((root/name).read_bytes() for name in
        ('fresh_table_context.py', 'semantic_evidence.py', 'desk_verifier.py'))).hexdigest()


def marker():
    return '<!-- fresh-table-context-v1 '+contract_hash()+' -->\n'


def table_headers(selector, filename, anchor):
    """Same enclosing table boundary as the original selector, all header rows.

    A numeric body row above encountered headers belongs to the previous table;
    prose and section boundaries also stop the scan. Never search other tables.
    """
    import semantic_evidence as evidence
    lines = selector.filings[filename]
    if not 0 <= anchor < len(lines) or '|' not in lines[anchor]:
        return set()
    a, _ = next((a, b) for a, b in selector.sections[filename] if a <= anchor < b)
    start, reached_header = anchor, False
    while start > a:
        previous = lines[start-1]
        header = evidence._period_header(previous)
        if reached_header and '|' in previous and re.search(r'\d', previous) and not header:
            break
        if ('|' not in previous and previous.strip() and not evidence.UNIT.search(previous)
                and not evidence.ABBREVIATED_MILLIONS.search(previous)
                and not evidence.PERCENT_TABLE_CAPTION.search(previous) and not header
                and not evidence.TABLE_QUALIFIER.fullmatch(previous)):
            break
        reached_header = reached_header or header
        start -= 1
    return {i for i in range(start, anchor) if evidence._period_header(lines[i])
            or evidence.UNIT.search(lines[i]) or evidence.ABBREVIATED_MILLIONS.search(lines[i])}


def fiscal_comparisons(text):
    """Derived comparison labels from adjacent exact fiscal header/year cells.

    Do not infer fiscal years from calendar dates, arbitrary nearby digits,
    financial rows or three-month headings. Keep the source itself unmodified.
    """
    import semantic_evidence as evidence
    lines = text.splitlines()
    for index, raw in enumerate(lines):
        heading = re.sub(r'\s+', ' ', raw.replace('|', ' ')).strip()
        j = index+1
        # Keep split date/header rows, but never cross a financial body row.
        while j < len(lines) and not evidence._year_columns(lines[j]):
            part = re.sub(r'\s+', ' ', lines[j].replace('|', ' ')).strip()
            if re.fullmatch(r'[\s|:-]*', lines[j]):
                j += 1
                continue
            if not evidence._period_header(lines[j]):
                break
            heading += ' '+part
            j += 1
        match = FISCAL.fullmatch(heading)
        if not match or j == len(lines) or not evidence._year_columns(lines[j]):
            continue
        for year in re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)', lines[j]):
            try:
                date(int(year), [m.lower() for m in MONTHS].index(match['month'].lower())+1,
                     int(match['day']))
            except ValueError:
                continue
            yield ((match['quarter'] or '')+'fiscal year ended '+match['month']+' '+
                   match['day']+', '+year)


def install():
    import desk_verifier as verifier
    import semantic_evidence as evidence
    with LOCK:
        if getattr(verifier.Verifier.run, '_fresh_tables', False):
            return
        original_run = verifier.Verifier.run
        original_context = evidence.EvidenceSelector.source_context
        original_mask = verifier.mask_source_context_numbers

        @wraps(original_context)
        def source_context(self, check, filename, anchors):
            anchors = set(anchors)
            selected = original_context(self, check, filename, anchors)
            if ACTIVE.get():
                for anchor in anchors:
                    selected.update(table_headers(self, filename, anchor))
            return selected

        @wraps(original_mask)
        def mask(text, records):
            if ACTIVE.get():
                # Comparison-only records. They are never supplied as evidence,
                # serialized as SEC text, or inserted into agent selections.
                records = dict(records)
                for n, label in enumerate(label for row in list(records.values())
                        if row.get('kind') == 'text' for label in fiscal_comparisons(row['text'])):
                    records[('table_period_comparison', n)] = {'kind': 'text', 'text': label}
            return original_mask(text, records)

        @wraps(original_run)
        def run(self, sources, *args, **kwargs):
            report = sources['compiled_report']
            markers = MARKER.findall(report)
            if 'fresh-table-context-v1' in report and (len(markers) != 1 or markers[0] != contract_hash()):
                raise ValueError('Fresh table-context contract is missing, altered or stale.')
            token = ACTIVE.set(bool(markers))
            try:
                return original_run(self, sources, *args, **kwargs)
            finally:
                ACTIVE.reset(token)

        run._fresh_tables = True
        evidence.EvidenceSelector.source_context = source_context
        verifier.mask_source_context_numbers = mask
        verifier.Verifier.run = run
