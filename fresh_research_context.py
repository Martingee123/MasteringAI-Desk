"""Fresh-run Research context adapter; frozen historical contracts stay intact.

The optimized GUI launches this entry point for Standard analyses. It delegates
to One Desk unchanged after installing context selection and generation guidance.
No approval, extraction, arithmetic or verification rule is replaced.
"""
import copy
from functools import wraps
import re
import time

FRESH_PROCESS_STARTED = time.monotonic()

import research_context as context


GUIDANCE = re.compile(r'\b(?:guidance|outlook|forecast)\b', re.I)
PERIOD = re.compile(
    r'\b(?:fiscal\s+)?(?:first|second|third|fourth)\s+quarter\b|'
    r'\bQ[1-4]\b|\b(?:fiscal\s+)?(?:quarter|year)\s+(?:ending|ended)\b|'
    r'\bfiscal\s+(?:year\s+)?20\d{2}\b|\bFY\s*20\d{2}\b|'
    r'\b(?:annual|full[- ]year)\b', re.I)
AMOUNT = re.compile(r'[$€£]\s*\d|\b(?:USD|EUR|GBP)\s*\d|'
                    r'\d[\d,.]*\s*(?:million|billion|thousand|%)', re.I)
DISCIPLINE = (
    'Guidance values must retain their exact fiscal quarter or annual period.',
    'Prior-guidance comparisons require explicit supporting prior evidence; otherwise omit the comparison.',
    'Insights must be source-specific, supported by their exact cited filename and line, and not restate the release opening headline.',
)
ADVISOR_ATTRIBUTION = (
    'Attribute management assessments explicitly. '
    'Use momentum, trend or comparative language only when the selected evidence directly supports it. '
    'Preserve its period and scope. '
    'Do not present management commentary as an independently established conclusion.'
)
FINANCIAL_INSIGHT_GUIDANCE = (
    'Prefer short, self-contained, directly source-supported Insights. '
    'For table-derived Insights, preserve the exact source period, financial definition '
    'and unit context. Keep existing citation and financial-number rules; do not round '
    'or rescale source values yourself.'
)
CHECK_ID_GUIDANCE = (
    'Check IDs are opaque routing identifiers; Python validates machine-readable '
    'response keys and exact target echoes deterministically. Do not infer an ID '
    'mismatch from your own explanatory prose, including zero-width characters '
    'mentioned there. Decide supported from the actual source-bound claim and '
    'evidence, preserving all numerical, period, currency, scale and causal checks. '
    'Copy each assigned target echo exactly. Genuine machine-readable ID or echo '
    'mismatches still fail Python validation; explanatory prose cannot repair them. '
)
_original_bundles = context._bundles
PAIR_RULE = (
    'For each period-specific guidance claim in ordinary prose, select its exact value record and '
    'governing period-heading record in the SAME block evidence_ids, using '
    'guidance_evidence_pairs. These pointers do not approve a claim or a table '
    'column. Verify the metric and period in the original records; if either '
    'record is unavailable, omit or qualify the claim. For an Insight keep exactly '
    'ONE primary value ID and its exact filename/line citation; the supplied '
    'governing heading is separately validated source context, not a second '
    'selected ID or citation. A self-contained record needs only its own ID. '
    'Keep financial amounts out of ordinary section prose; '
    'prior-guidance comparisons still require explicit prior evidence.'
)


def guidance_bindings(rows):
    """Recognize actual guidance context; never bridge omitted source lines."""
    bindings = {}
    scope, governing = False, None
    for index, row in enumerate(rows):
        if index and row['line'] != rows[index - 1]['line'] + 1:
            scope, governing = False, None
        text = row['text']
        announces = bool(GUIDANCE.search(text))
        period = bool(PERIOD.search(text) or context._table_period_header(text))
        numeric = bool(AMOUNT.search(text) or ('|' in text and re.search(r'\d', text)))
        if announces:
            scope = True
            # A new outlook cannot silently inherit an earlier period.
            # A value row mentioning "guidance" still belongs to its heading.
            if period or not numeric:
                governing = index if period else None
        elif context._heading(text) and not period and not context.TABLE_UNIT.search(text):
            scope, governing = False, None
        elif scope and period and not AMOUNT.search(text):
            governing = index
        if scope and numeric:
            bindings[index] = index if period else governing
    return bindings


def guidance_bundles(rows, error_type):
    """Close guidance bundles over their headings before budget accounting."""
    bindings = guidance_bindings(rows)

    bundles = _original_bundles(rows, error_type)
    owners = {n: bundle for bundle in bundles for n in range(bundle[0], bundle[1])}
    result = []
    for start, end, indexes, missing in bundles:
        indexes, missing = set(indexes), list(missing)
        # Check target rows, not incidental headings/footnotes from other bundles.
        targets = [n for n in range(start, end) if n in bindings]
        for target in targets:
            heading = bindings[target]
            if heading is not None:
                # Retain the complete original caption bundle, including split
                # date/unit rows, rather than an isolated fragment of it.
                indexes.update(owners[heading][2])
                missing.extend(owners[heading][3])
            elif not any(PERIOD.search(rows[n]['text']) or
                         context._table_period_header(rows[n]['text'])
                         for n in range(start, target + 1)):
                missing.append('governing reporting period for financial guidance')
        result.append((start, end, indexes, missing))
    return result


def guidance_pairs(supplied, sources):
    """Only pointers to text records actually supplied to this Research call."""
    groups = {}
    for key, row in supplied.items():
        if row.get('kind') == 'text' and type(row.get('line')) is int and row['line'] > 0:
            groups.setdefault(row['source_id'], []).append((key, row))
    pairs = []
    for source_id, entries in sorted(groups.items()):
        filename = sources.get(source_id, {}).get('file')
        if not filename:
            continue
        entries.sort(key=lambda item: item[1]['line'])
        rows = [row for _, row in entries]
        for value, period in guidance_bindings(rows).items():
            if period is not None:
                pairs.append({'value_evidence_id': entries[value][0],
                              'period_evidence_id': entries[period][0],
                              'file': filename, 'value_line': rows[value]['line'],
                              'period_line': rows[period]['line']})
    return pairs


def guidance_revision_feedback(manager, feedback):
    """Clarify an affected block's missing heading without changing its output."""
    import research_roles as roles
    supplied = manager.supplied.get(roles.RESEARCH, {})
    pairs = guidance_pairs(supplied, manager.catalog.sources)
    result = copy.deepcopy(feedback)
    previous = manager.results.get(roles.RESEARCH, {})
    for part, issues in result.items():
        fields = [(f'sections["{part}"][{i}].text', block)
                  for i, block in enumerate(previous.get('sections', {}).get(part, []))]
        for field, block in fields:
            if not PERIOD.search(block.get('text', '')):
                continue
            refs = block.get('evidence_ids', [])
            for pair in pairs:
                value, period = pair['value_evidence_id'], pair['period_evidence_id']
                if value in refs and period not in refs:
                    issues.append(
                        f'{field}: Selected guidance value {value} ({pair["file"]}, '
                        f'line {pair["value_line"]}) lacks its governing period-heading '
                        f'{period} (line {pair["period_line"]}) in this block. Select '
                        'both only if the exact metric and period support this claim; '
                        'otherwise omit or qualify it. This does not permit authored '
                        'financial amounts in ordinary section prose.')
    return result


def install():
    """Install once in the fresh subprocess, for initial AND bounded revision."""
    import agent_team
    import research_roles as roles
    import semantic_batches
    import fresh_validation
    fresh_validation.install()
    import fresh_table_context
    fresh_table_context.install()
    import fresh_numeric_context
    fresh_numeric_context.install()
    import fresh_event_years
    fresh_event_years.install()
    # Task instructions are saved verbatim with every request. Insert before
    # planning so the existing batch/input budgets include the clarification.
    # Frozen persona files and all response/identity validators remain intact.
    if CHECK_ID_GUIDANCE not in semantic_batches.CLASSIFIED_TASK:
        semantic_batches.CLASSIFIED_TASK = semantic_batches.CLASSIFIED_TASK.replace(
            'Code checks: ', CHECK_ID_GUIDANCE + 'Code checks: ')
    context._bundles = guidance_bundles
    if not getattr(agent_team.generation_guide, '_guidance_context', False):
        original = agent_team.generation_guide

        @wraps(original)
        def generation_guide(role, parts, supplied, sources, opening):
            guide = original(role, parts, supplied, sources, opening)
            guide['validation_contract'] = fresh_validation.VERSION
            guide['insight_period_context_rule'] = (
                'Insight has one primary supplied text ID and exact filename/line citation. '
                'For guidance, preserve its exact period; a supplied governing heading is '
                'separate validated source context, never an extra automatically selected ID. '
                'Missing context and wrong periods still block; independent semantic review remains mandatory.')
            if role == roles.RESEARCH:
                guide['source_discipline'] = list(DISCIPLINE)
                guide['guidance_evidence_pairs'] = guidance_pairs(supplied, sources)
                guide['guidance_pair_rule'] = PAIR_RULE
            if role in (roles.ADVISOR, roles.FINANCIAL):
                # Historical candidate validation reconstructs generation guides
                # in this process too. Keep its frozen request context unchanged.
                from fresh_coordinator import SESSION
                if SESSION.get() is not None:
                    if role == roles.ADVISOR:
                        guide['management_attribution'] = ADVISOR_ATTRIBUTION
                    else:
                        guide['financial_insight_discipline'] = FINANCIAL_INSIGHT_GUIDANCE
            return guide

        generation_guide._guidance_context = True
        agent_team.generation_guide = generation_guide

    if not getattr(agent_team.TeamManager.specialist, '_guidance_pairs', False):
        original_specialist = agent_team.TeamManager.specialist

        @wraps(original_specialist)
        def specialist(manager, role, feedback=None):
            if role == roles.RESEARCH and feedback:
                feedback = guidance_revision_feedback(manager, feedback)
            return original_specialist(manager, role, feedback)

        specialist._guidance_pairs = True
        agent_team.TeamManager.specialist = specialist


if __name__ == '__main__':
    import sys
    # Historical replay/continuation must use its original frozen contract.
    if any(arg in {'--continue', '--replay', '--finalize', '--reuse-desk', '--saved-screen'}
           for arg in sys.argv[1:]):
        raise SystemExit('This entry point is for fresh analyses only; use one_desk.py for saved workflows.')
    install()
    import fresh_coordinator
    raise SystemExit(fresh_coordinator.main(started=FRESH_PROCESS_STARTED))
