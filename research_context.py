"""Deterministic Research briefs from persona-permitted desk outputs only.

The catalog remains complete on disk. Selection changes the role's allowlist,
not source text, financial values, or verification policy.
"""

import json
import re
from itertools import zip_longest

from semantic_evidence import UNIT, FOOTNOTE, NOTE, TABLE_QUALIFIER, _period_header


TOPICS = re.compile(r'growth|competit|segment|customers?|demand|subscriptions?|'
                    r'market|revenue|net sales|operating|products?|services?', re.I)
CORE_ROW = re.compile(r'^\s*(?:total\s+)?revenues?\b|^\s*net sales\b|diluted', re.I)
# Leave room for both schema copies, personas, peer records and bounded revisions.
TEXT_BRIEF_LIMIT = 65_000

# Preserve literal captions; recognize context without expanding or inferring
# dates, units, or amounts. The semantic verifier keeps its own validation path.
TABLE_UNIT = re.compile(UNIT.pattern + r'|\(\s*\$M\s*\)|\(\s*millions\b', re.I)
PERCENT_TABLE_CAPTION = re.compile(
    r'\b(?:expressed|shown|presented) as (?:a )?percentage(?:s)? of revenue\b|'
    r'\b(?:expresses|shows|presents?)\b.{0,100}\bpercentage(?:s)? of revenue\b|'
    r'\b(?:all amounts|items) (?:are )?percentages? of revenue\b|'
    r'(?:^|\s)%\s*of\s*(?:total|revenue)\b', re.I)


def _wrapped_period_continuation(previous, current):
    """Recognize a filing period date split after its month name."""
    month = (r'(?:January|February|March|April|May|June|July|August|September|'
             r'October|November|December)')
    return bool(re.search(r'\b(?:ended|ending)\b.*\b' + month + r'\s*$', previous, re.I)
                and re.fullmatch(r'\s*\d{1,2},?\s+(?:19|20)\d{2}\s*', current))


def _table_period_header(text):
    if _period_header(text):
        return True
    cells = [cell.strip() for cell in text.split('|') if cell.strip()]
    # EDGAR may split "Percentage / Change" over the month and year rows.
    month_day = (r'(?:January|February|March|April|May|June|July|August|September|'
                 r'October|November|December)\s+\d{1,2},?')
    if (sum(bool(re.fullmatch(month_day, cell, re.I)) for cell in cells) >= 2
            and all(re.fullmatch(month_day + r'|Percentage|Percent|%', cell, re.I)
                    for cell in cells)):
        return True
    quarter = r"Q[1-4](?:\s*'\s*\d{2}|\s+(?:19|20)\d{2})"
    comparison = r'Y/Y|YoY|Q/Q|QoQ|(?:%\s*)?change|[$%]'
    return bool(cells and any(re.fullmatch(quarter, cell, re.I) for cell in cells) and
                all(re.fullmatch(quarter + '|' + comparison, cell, re.I) for cell in cells))


def _heading(text):
    if re.fullmatch(r'\s*(?:item\s+\d+[A-Za-z]?|part\s+[IVX]+)\s*', text, re.I):
        return False  # Page running labels are not subsection titles.
    words = re.findall(r'[A-Za-z]+', text)
    return bool(words and len(text) < 150 and '|' not in text and
                not re.search(r'[.!?;]$', text) and
                (text.isupper() or sum(w[0].isupper() for w in words) / len(words) > .65) and
                not TABLE_UNIT.search(text) and not _table_period_header(text)
                and not TABLE_QUALIFIER.fullmatch(text))


def _bundles(rows, error_type):
    """Whole HTML paragraphs or tables, with actual heading/column context.

    No character windows: a table is indivisible, as are wrapped paragraphs and
    referenced definition sections. Line numbers continue to refer to disk.
    """
    # EDGAR layout spacers are visually empty. Normalize recognition only;
    # selected evidence continues to use the original text and line numbers.
    lines = [re.sub('[\u200b\ufeff]', '', r['text']) for r in rows]
    headings = [i for i, text in enumerate(lines) if _heading(text)]
    result = []
    def wrapped_label(index):
        # A label split before its value cells is part of the same table.
        # Do not cross sentences, captions, or arbitrary numeric narrative.
        text = lines[index].strip()
        return (index + 1 < len(lines) and '|' in lines[index + 1]
                and bool(text) and not re.search(r'[!?;]$|\d', text)
                and (not text.endswith('.') or bool(re.search(r'\bCo\.$', text, re.I)))
                and (text.isupper() or re.match(
                    r'^(?:net earnings|current portion|net total debt)\b', text, re.I)))
    i = 0
    while i < len(rows):
        start = i
        table = '|' in lines[i] or TABLE_UNIT.search(lines[i]) or _table_period_header(lines[i])
        i += 1
        if table:
            while i < len(rows) and (not lines[i].strip() or '|' in lines[i] or TABLE_UNIT.search(lines[i])
                                      or _table_period_header(lines[i]) or FOOTNOTE.search(lines[i])
                                      or TABLE_QUALIFIER.fullmatch(lines[i]) or wrapped_label(i)
                                      or _wrapped_period_continuation(lines[i-1], lines[i])):
                # A new caption/header after body rows starts another table.
                if ((TABLE_UNIT.search(lines[i]) and not re.search(r'\d', lines[i])) or
                        _table_period_header(lines[i])) and any(
                        '|' in lines[n] and re.search(r'\d', lines[n]) and
                        not _table_period_header(lines[n])
                        for n in range(start, i)):
                    break
                i += 1
            # Certain filings place an explicit percentage-only table caption
            # immediately before its decorative/header rows. Associate only
            # this narrowly defined caption; never scan backward across prose.
            # An immediately adjacent units/qualifier stack belongs to this
            # table (for example units -> Unaudited -> decorative header row).
            # Stop at any other prose or table so context cannot leak backward.
            indexes_prefix = set()
            cursor = start - 1
            while cursor >= 0 and (not lines[cursor].strip() or
                                   (TABLE_UNIT.search(lines[cursor]) and
                                    not re.search(r'\d', lines[cursor])) or
                                   re.match(r'^The (?:purpose of this table\b|following table\b)',
                                            lines[cursor], re.I) or
                                   TABLE_QUALIFIER.fullmatch(lines[cursor])):
                indexes_prefix.add(cursor)
                cursor -= 1
            if cursor >= 0 and PERCENT_TABLE_CAPTION.search(lines[cursor]):
                indexes_prefix.add(cursor)
        elif not _heading(lines[start]):
            while (i < len(rows) and lines[i].strip() and '|' not in lines[i] and
                   not _heading(lines[i]) and not re.search(r'[.!?;]$', lines[i-1].rstrip())):
                i += 1
        indexes = set(range(start, i)) | (indexes_prefix if table else set())
        # Preserve the enclosing Item and nearest subsection heading.
        previous = [n for n in headings if n <= start]
        indexes.update(previous[-1:])
        indexes.add(0)
        missing = []
        if table:
            # Only this table's caption/rows can supply its units and columns.
            units = [n for n in set(range(start, i)) | indexes_prefix if TABLE_UNIT.search(lines[n])]
            wrapped_periods = [n for n in range(start + 1, i)
                               if _wrapped_period_continuation(lines[n-1], lines[n])]
            periods = [n for n in set(range(start, i)) | indexes_prefix if _table_period_header(lines[n]) or
                       (TABLE_UNIT.search(lines[n]) and len(re.findall(r'\b(?:19|20)\d{2}\b', lines[n])) >= 2)]
            if wrapped_periods:
                periods.extend(wrapped_periods)
                indexes.update(index for n in wrapped_periods for index in (n-1, n))
            indexes.update(units[-1:]); indexes.update(periods[-1:])
            scales=set(re.findall(r'\b(?:thousands|millions|billions|trillions)\b',
                                  '\n'.join(lines[n] for n in units), re.I))
            if len({scale.lower() for scale in scales}) > 1 or (
                    any(re.search(r'\(\s*\$M\s*\)', lines[n], re.I) for n in units) and
                    any(scale.lower() != 'millions' for scale in scales)):
                missing.append('nonconflicting units/scale for table')
            # A prose footnote in an HTML layout table is not an EPS data row.
            numeric_core = any('|' in lines[n] and re.search(r'\d', lines[n]) and
                               CORE_ROW.search(lines[n].split('|', 1)[0])
                               for n in range(start, i))
            if numeric_core:
                monetary = any('|' in lines[n] and re.search(r'\d', lines[n]) and
                               re.search(r'^\s*(?:total\s+)?revenues?\b|^\s*net sales\b', lines[n], re.I)
                               for n in range(start, i))
                percent_only = any(PERCENT_TABLE_CAPTION.search(lines[n])
                                   for n in set(range(start, i)) | indexes_prefix) and not any(
                    '$' in lines[n] or re.search(r'\b(?:USD|EUR|GBP|CAD|AUD|JPY)\b', lines[n], re.I)
                    for n in range(start, i))
                if not units and not percent_only and (monetary or not any(re.search(r'per.share|\bEPS\b', lines[n], re.I) for n in range(start, i))):
                    missing.append('units/scale for table')
                if not periods:
                    missing.append('period/column headers for table')
        # References are followed by title, never silently discarded. Only
        # permitted sections are searchable; an absent required note fails.
        pending = list(indexes)
        seen = set()
        while pending:
            n = pending.pop()
            if n in seen:
                continue
            seen.add(n)
            references = NOTE.findall(lines[n])
            references += re.findall(r'(?:refer to|see) (?:the )?([A-Za-z -]+?) section', lines[n], re.I)
            for reference in references:
                matches = [h for h in headings if re.match(r'^\s*' + re.escape(reference) + r'\b', lines[h], re.I)]
                if not matches:
                    missing.append(reference)
                    continue
                for h in matches:
                    end = next((v for v in headings if v > h), len(rows))
                    more = set(range(h, end)) - indexes
                    indexes.update(more); pending.extend(sorted(more))
        result.append((start, i, indexes, missing))
    return result


def research_evidence_ids(catalog, research, sources, error_type):
    """Keep complete relevant lines, their definitions, and period/unit context.

    Small inputs retain all permitted text. Large inputs prioritize revenue/EPS
    table rows and Step 6, then operating/growth/competitive narrative in source
    order. Every candidate closes over required context before size accounting.
    No required line is sliced, and essential evidence cannot be budget-skipped.
    """
    allowed = set()
    groups = []
    for alias, data in research['sources'].items():
        if alias not in {'annual', 'release'}:
            continue
        for field in (('business', 'mda') if alias == 'annual' else ('lines',)):
            rows = data.get(field, [])
            if rows:
                groups.append((alias, field, rows))
                allowed.update(catalog.line_ids[alias, row['line']] for row in rows)
    limits = {key for key in catalog.research_ids
              if catalog.records[key]['kind'] in {'limitation', 'missing_input'} and
              catalog.records[key]['source_id'] == 'evidence.inventory'}
    peer_keys = {key for key, row in catalog.records.items()
                 if key.startswith('peer.') and
                 (row.get('kind') == 'xbrl_fact' or
                  (row.get('kind') == 'calculation' and key.endswith('.operating_margin')))}
    # A peer margin may close only over peer facts, never subject Step 4/5 data.
    peers = catalog.select(peer_keys)
    if any(not key.startswith('peer.') for key in peers):
        raise error_type('Research peer evidence depends on a forbidden desk-step output.')
    step6 = {key for key in catalog.select(catalog.quarter_ids)
             if catalog.records[key]['kind'] == 'text'}
    if not step6 <= allowed:
        raise error_type('Research Step 6 evidence lies outside the permitted release text.')

    def size(keys):
        return len(json.dumps({key: catalog.records[key]['text'] for key in sorted(keys)}, ensure_ascii=False))

    if size(allowed) <= TEXT_BRIEF_LIMIT:
        return allowed | limits | set(peers)
    chosen = set()
    mandatory, optional_groups = [], []
    for alias, field, rows in groups:
        optional = []
        for start, end, indexes, missing in _bundles(rows, error_type):
            targets = rows[start:end]
            candidate = (alias, rows, indexes, missing)
            if (start == 0 or any(catalog.line_ids[alias, row['line']] in step6 or
                (re.search(r'\d', row['text']) and CORE_ROW.search(row['text']))
                for row in targets)):
                mandatory.append(candidate)
            elif any(TOPICS.search(row['text']) for row in targets):
                optional.append(candidate)
        optional_groups.append(optional)
    # Do not let a long Business section crowd out all MD&A/release narrative.
    optional = [candidate for turn in zip_longest(*optional_groups)
                for candidate in turn if candidate is not None]
    for required, candidates in ((True, mandatory), (False, optional)):
        for alias, rows, indexes, missing in candidates:
            if missing:
                if required:
                    raise error_type('Required Research evidence is missing referenced ' + ', '.join(missing))
                continue
            additions = {catalog.line_ids[alias, rows[index]['line']] for index in indexes}
            if not additions <= allowed:
                if required:
                    raise error_type('Required Research context is outside the permitted filing sections.')
                continue
            if size(chosen | additions) > TEXT_BRIEF_LIMIT:
                if required:
                    raise error_type('Required Research filing evidence exceeds the brief budget intact; no evidence was truncated.')
                continue
            chosen.update(additions)
    if not step6 <= chosen:
        raise error_type('Required Research Step 6 source lines were not selected.')
    return chosen | limits | set(peers)
