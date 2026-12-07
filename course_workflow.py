"""Course-aligned v2 fresh workflow; historical execution paths stay intact."""
from contextlib import contextmanager, ExitStack
from collections import Counter
from decimal import Decimal, InvalidOperation
from functools import wraps
import copy
import hashlib
import json
import re
from pathlib import Path
import sys
import time
from unittest.mock import patch

import agent_team as team
import research_roles as roles
import claim_validation as claims
import insight_contract as insights
import fresh_coordinator as bounded
import fresh_research_context as generation
import research_context
import course_evidence as evidence

VERSION = 'team9.course-workflow.v2'
NUMERIC_GUIDANCE = ('Supported financial prose is permitted only with selected source-bound '
    'values, units, rounding, definitions and reporting periods. Never calculate in the model. '
    'Use eligible deterministic records for calculations. Source citations and independent '
    'verification remain mandatory; a matching number alone never proves a claim.')


def instructions(text):
    """Replace superseded numeric-only restrictions, preserve the role's substance."""
    replacements = {
        'Financial numbers are rendered by Python from selected evidence IDs.': NUMERIC_GUIDANCE,
        'Ordinary prose is interpretation: do not copy financial amounts, percentages, ratios or inline financial citations into sections[].text, thesis or reason, even when the numbers are supported. Select their evidence IDs instead; Python renders the exact financial values and provenance. Source-supported fiscal years and product identifiers are permitted context. The sourced Insight is the explicit exception for a financial number already supported by its cited text.': NUMERIC_GUIDANCE,
        'Do not copy any financial amount or percentage into thesis/reason: Python renders the selected metrics.': NUMERIC_GUIDANCE,
        'select calculation IDs rather than typing their values.': 'select calculation IDs and preserve their exact definition, period and source-bound values.',
        'Do not calculate, round or rescale a financial value in the model.': 'Do not calculate a financial value in the model. Display rounding and scale conversions must match supplied source values.',
        'ordinary prose selects evidence IDs and Python renders financial numbers and provenance.': 'ordinary prose selects source-bound evidence IDs; supported numeric wording is permitted under source_context_contract and remains independently verified.',
        'During either correction or reconciliation, do not introduce model-authored financial numbers into thesis, reason or section prose; select eligible deterministic evidence IDs for financial calculations instead.': NUMERIC_GUIDANCE,
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    return text


def insight_errors(block, supplied):
    parsed = insights.parse_insight(block['text'])
    if not parsed:
        return ['Insight must be one line: Insight: one claim [filing.txt, line N].']
    refs = block.get('evidence_ids', [])
    if len(refs) != 1 or refs[0] not in supplied or supplied[refs[0]].get('kind') != 'text':
        return ['Insight must select exactly one supplied filing-text evidence ID.']
    row = supplied[refs[0]]
    if row['source_id'].rsplit(':', 1)[-1] != parsed['file'] or row['line'] != int(parsed['line']):
        return ['Insight filing and line differ from its supplied evidence record.']
    return evidence.validate(parsed['claim'], evidence.selected_bundles(
        {refs[0]: row}, supplied))['errors']


def guide(original, role, parts, supplied, sources, opening):
    result = original(role, parts, supplied, sources, opening)
    result['numeric_prose_rule'] = NUMERIC_GUIDANCE
    result['evidence_first'] = ('Before writing a block, choose its supporting IDs from evidence_pack or the original supplied scope. '
        'Within this same request, select the exact supporting records FIRST for each factual claim, then draft that claim. '
        'Return their IDs in the existing block evidence_ids field; do not add a planning field or change the schema. '
        'Separate claims with different periods or metrics into self-contained sentences. '
        'Each claim must retain its own metric, period, currency, scale, qualifier and comparison. '
        'Check the exact metric, source, period, currency, scale and qualifier; then write only what those records support. '
        'Use actual start/end dates: XBRL fy can be filing focus rather than the year of a prior operand. '
        'Causal, comparative and forward-looking interpretations require their own selected support; issuer attribution does not supply missing support. '
        'Do not turn expanding adoption into acceleration, join distinct customer measures with an unsupported causal link, '
        'or infer market-share gains or future certainty from related themes. A real citation alone is insufficient.')
    result['ordinary_prose'] = NUMERIC_GUIDANCE
    result['metric_use'] = ('Use supplied deterministic metrics and their exact input definitions and periods. '
                            'N/A remains N/A, never zero. No metric automatically decides a recommendation.')
    result['pre_submit'] = [NUMERIC_GUIDANCE if 'financial values out' in item else item
                            for item in result.get('pre_submit', [])]
    result['validation_contract'] = evidence.VERSION
    result['insight_distinctness_rule'] = ('Use a substantively distinct, independently source-supported Insight. '
        'Do not repeat another specialist\'s Insight claim, even with a different citation or paraphrase.')
    # Exact records already occur in the request; avoid repeating long quotations.
    result['source_context_contract'] = evidence.generation_index(supplied)
    pack = evidence.evidence_pack(supplied, sources, role)
    result['evidence_pack'] = evidence.compact_pack(pack)
    capture = evidence.PACK_CAPTURE.get()
    if capture:
        capture(pack)
    if role == roles.RESEARCH:
        result['source_discipline'] = list(generation.DISCIPLINE)
        result['guidance_evidence_pairs'] = generation.guidance_pairs(supplied, sources)
        result['guidance_pair_rule'] = ('Select the actual supplied guidance value ID. Its governing period '
            'heading is source context in source_context_contract, not an automatically inserted output ID. '
            'Preserve the exact quarter or annual period. No unsupported prior-guidance comparison.')
    if role == roles.ADVISOR:
        result['management_attribution'] = generation.ADVISOR_ATTRIBUTION
    if role == roles.FINANCIAL:
        result['financial_insight_discipline'] = ('Prefer short, self-contained Insights. Preserve the exact '
            'table period, definition and units. Supported display rounding must retain the source value.')
    return result


def save_pack(manager, pack):
    """Content-addressed audit snapshots; never overwrite an earlier input."""
    name = pack['role'].lower().replace(' ', '_')+'_evidence_pack_'+pack['sha256'][:16]+'.json'
    path = manager.output/name
    if path.exists():
        if json.loads(path.read_text(encoding='utf-8')) != pack:
            raise ValueError('Existing Evidence Pack snapshot differs from its content hash.')
    else:
        roles.write_json(path, pack)


@contextmanager
def evidence_context(manager):
    """The same source/capture lifetime for generation, correction and review."""
    token = evidence.SOURCE_TEXTS.set({s['file']: (manager.output/s['file']).read_text(encoding='utf-8')
        for s in manager.sources.values() if (manager.output/s['file']).is_file()})
    capture = evidence.PACK_CAPTURE.set(lambda pack: save_pack(manager, pack))
    try:
        yield
    finally:
        evidence.PACK_CAPTURE.reset(capture)
        evidence.SOURCE_TEXTS.reset(token)


def report_claims(manager):
    result = {}
    for role, output in manager.results.items():
        scope = manager.supplied[role]
        blocks = [b for rows in output['sections'].values() for b in rows]
        if output.get('insight'):
            blocks.append(output['insight'])
        if role == roles.ADVISOR:
            blocks.append({'text': output['reason'], 'evidence_ids': output['reason_evidence_ids']})
            # Thesis is deliberately excluded from the independent Verifier by Lab 04.
        for block in blocks:
            text, refs = block['text'], block['evidence_ids']
            parsed = insights.parse_insight(text)
            selected = {key: scope[key] for key in refs if key in scope}
            bundles = evidence.selected_bundles(selected, scope)
            key = evidence.claim_key(text, [] if parsed else refs)
            entry = {'refs': refs, 'evidence': bundles, 'role': role}
            if key in result and result[key]['evidence'] != bundles:
                raise ValueError('Same authored claim has conflicting scoped source contexts.')
            result[key] = entry
    return result


def policy(manager, review):
    return {'contract': VERSION, 'source_context_contract': evidence.VERSION,
        'implementation': evidence.implementation(), 'approval_override': False,
        'independent_verification_required': True,
        'findings': [{'section': p, 'severity': 'BLOCKING', 'original_finding': issue}
                     for p, c in review['checks'].items() for issue in c['issues']]}


def duplicate_insight_errors(manager, role):
    """Exact cross-role duplicates are proofs; paraphrases remain Manager work."""
    owners = (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR)
    result = manager.results.get(role, {})
    parsed = insights.parse_insight((result.get('insight') or {}).get('text', ''))
    if not parsed:
        return []
    claim = evidence.comparison_text(parsed['claim']).strip().rstrip('.').casefold()
    for earlier in owners[:owners.index(role)]:
        other = insights.parse_insight((manager.results.get(earlier, {}).get('insight') or {}).get('text', ''))
        if other and evidence.comparison_text(other['claim']).strip().rstrip('.').casefold() == claim:
            return [f'insight.text: Exact duplicate of {earlier} Insight: "{parsed["claim"]}". '
                    'Provide a substantively distinct, independently source-supported Insight in the assigned section; '
                    'select its actual supplied source ID and matching filename/line. Rewording the same claim is insufficient.']
    return []


def review_claims(manager):
    """Exact authored spans and selections, not guessed finding-to-claim links."""
    result = []
    for role, output in manager.results.items():
        blocks = [(part, f'/sections/{part}/{i}/text', block)
                  for part, rows in output['sections'].items() for i, block in enumerate(rows)]
        if output.get('insight'):
            blocks.append((output['insight']['part'], '/insight/text', output['insight']))
        for part, path, block in blocks:
            for start, end in evidence.claim_spans(block['text']):
                text = block['text'][start:end]
                result.append({'role': role, 'section': part, 'field': path,
                    'start': start, 'end': end, 'claim': text, 'claim_sha256': evidence.digest(text),
                    'selected_evidence_ids': list(block['evidence_ids']),
                    'selection_sha256': evidence.digest(block['evidence_ids'])})
    return result


def record_review_consistency(manager, review, inventory):
    """Audit changed Manager judgments; never resolve or replace a finding."""
    current = {'claims': inventory, 'checks': copy.deepcopy(review.get('model_review', review)['checks'])}
    previous = manager.__dict__.get('_course_previous_review')
    changes = []
    if previous:
        prior = {(c['role'], c['field'], c['claim_sha256']): c for c in previous['claims']}
        for claim in inventory:
            old = prior.get((claim['role'], claim['field'], claim['claim_sha256']))
            before = previous['checks'].get(claim['section'])
            after = current['checks'].get(claim['section'])
            if old and before != after:
                changes.append({**claim, 'selection_unchanged': old['selection_sha256'] == claim['selection_sha256'],
                    'previous_manager_check': before, 'current_manager_check': after,
                    'attribution': 'Section-level judgment changed; not an inferred finding-to-claim association.',
                    'action': 'Retain current findings and mandatory approval gates; no additional correction allowance.'})
    history = manager.__dict__.setdefault('_course_review_history', [])
    history.append({'review_number': len(history)+1, **current, 'unchanged_claim_judgment_changes': changes})
    manager._course_previous_review = current
    roles.write_json(manager.output/'review_consistency.json', {'contract': VERSION,
        'approval_override': False, 'reviews': history})


def correct(manager, role, failures):
    with evidence_context(manager):
        return _correct(manager, role, failures)


def _correct(manager, role, failures):
    """V2 correction uses the same contract as generation and both reviews.

    Reuse the bounded edit/hash machinery, but not v1's guidance-ID preprocessor.
    Only the rejected block and its explicitly authorized source selection may
    change; every other field remains hash protected.
    """
    used = manager.__dict__.setdefault('_fresh_corrections', set())
    if role in used:
        return False
    fields = bounded.feedback_fields(manager, role, failures)
    if not fields:
        return False
    original = bounded.authored(manager.results[role])
    schema = manager.specialist_schema(role, manager.supplied[role],
        [p for p in roles.PARTS if roles.OWNERS[p] == role])
    patch_schema = roles.object_schema({p: bounded.field_schema(schema, p) for p in fields})
    patch_schema['$defs'] = copy.deepcopy(schema.get('$defs', {}))
    context = {'contract': VERSION, 'field_feedback': fields,
        'supplied_evidence': roles.compact_evidence_records(manager.supplied[role]),
        'sources': manager.catalog.source_records(manager.supplied[role]),
        'generation_guide': team.generation_guide(role,
            [p for p in roles.PARTS if roles.OWNERS[p] == role], manager.supplied[role],
            manager.catalog.sources, bounded.opening_paragraph((manager.output/'earnings_release.txt').read_text(encoding='utf-8'))
            if (manager.output/'earnings_release.txt').exists() else {}),
        'revision_edit_rules': {'allowed_paths': list(fields), 'single_shared_allowance': True,
            'rule': 'Return only the authorized JSON pointers. Preserve all other fields and IDs. '+NUMERIC_GUIDANCE}}
    if role == roles.ADVISOR:
        context['supported_analysts'] = manager.advisor_context()[0]
        existing = []
        for owner in (roles.RESEARCH, roles.FINANCIAL):
            out = manager.results.get(owner, {})
            if out.get('insight'):
                existing.append({'role': owner, **copy.deepcopy(out['insight'])})
            else:
                part = insights.insight_locations(roles.PARTS, roles.OWNERS)[owner]
                blocks = out.get('sections', {}).get(part, [])
                if blocks and insights.parse_insight(blocks[-1].get('text', '')):
                    existing.append({'role': owner, 'part': part, **copy.deepcopy(blocks[-1])})
        context['advisor_insight_distinctness'] = {'existing_specialist_insights': existing,
            'rule': 'Any authorized replacement Insight must be substantively distinct from BOTH existing specialist Insights, '
                    'not merely differently worded or differently cited. Choose independent support from your supplied scope. '
                    'Do not copy either claim or invent a replacement. All unauthorized fields remain unchanged.'}
        if '/insight/text' in fields:
            fields['/insight/text']['other_specialist_insights'] = copy.deepcopy(existing)
    used.add(role)
    record = {'version': VERSION, 'role': role, 'fields': fields,
        'original_sha256': bounded.sha(original), 'status': 'requested', 'allowance_consumed': True}
    target = manager.output/(role.lower().replace(' ', '_')+'_correction_audit.json')
    roles.write_json(target, record)
    old = manager.results[role]
    phase = 'model_request'
    try:
        edits = manager.client.call(role, 'Correct only the rejected fields in field_feedback once. '+
            team.revision_guidance(role), context, patch_schema)
        phase = 'patch_schema_validation'
        roles.validate_shape(edits, patch_schema)
        phase = 'atomic_correction_integration'
        candidate, untouched, units, errors, status = _apply_atomic_correction_units(
            manager, role, original, edits, fields, patch_schema, schema,
            lambda current_manager, current_role: bounded.audit(current_manager, current_role))
        record.update(candidate_sha256=bounded.sha(candidate), untouched_sha256=untouched,
                      findings=errors, units=units,
                      rejected_field_hashes={path: fields[path]['original_sha256']
                          for unit in units.values() if unit['status'] == 'rejected'
                          for path in unit['paths']})
        record['status'] = status
        if status != 'accepted':
            record['required_action'] = ('Some corrected claim units were retained, while unresolved units remain unchanged and blocking; '
                                         'the single correction allowance is consumed. No retry is available.')
        manager.errors.update(roles.validate_content(role, manager.results[role], manager.supplied[role]))
        return candidate != original
    except Exception as exc:
        manager.results[role] = old
        record.update(status='error', error_type=type(exc).__name__, error_phase=phase,
            error_category=_correction_error_category(exc, phase),
            required_action='Inspect the saved correction response against allowed paths, field hashes, schema and supplied source IDs. Original output retained; no retry.')
        raise
    finally:
        roles.write_json(target, record)


def _excerpt(text, spans=(), limit=260):
    """Return an exact contiguous substring of a supplied source line."""
    if len(text) <= limit:
        return text
    anchor = spans[0] if spans else (0, min(len(text), limit))
    start = max(0, min(anchor[0] - limit // 3, len(text) - limit))
    end = start + limit
    if start > 0 and not text[start - 1].isspace():
        space = text.find(' ', start, anchor[0])
        if space != -1 and space + 1 + limit <= len(text):
            start = space + 1
            end = min(len(text), start + limit)
    if end < len(text) and not text[end].isspace():
        space = text.rfind(' ', anchor[1], end)
        if space > start:
            end = space
    return text[start:end]


def _actionable_instruction(path, no_support, *, duplicate=False):
    if path in {'/thesis', '/thesis_evidence_ids'}:
        return ('Correct the Advisor thesis and thesis_evidence_ids together as one claim/evidence unit. '
                'Select eligible supplied IDs in thesis_evidence_ids; do not put evidence IDs in thesis prose. '
                'Each candidate supports only its stated metric, definition and period. An annual margin level '
                'does not establish annual profitability growth. Remove or qualify any clause without matching '
                'annual evidence. Preserve unrelated fields and the existing one-correction limit. '+NUMERIC_GUIDANCE)
    if duplicate and path.startswith('/insight'):
        return ('Correct only this rejected field. This Insight duplicates another specialist Insight; '
                'replace it with a substantively distinct, independently source-supported claim from an eligible text ID '
                'in your supplied scope with its exact [filename, line N] citation. ' + NUMERIC_GUIDANCE)
    if no_support:
        extra = ('For an Insight, replace it with one distinct, source-supported claim from an eligible text ID in your supplied scope with its exact [filename, line N] citation. '
                 if path.startswith('/insight') else '')
        return ('Correct only this rejected field. No directly validated supporting record was identified in your supplied scope for this claim; '
                'remove the unsupported claim or qualify it strictly to what your selected supplied evidence supports. '
                + extra + NUMERIC_GUIDANCE)
    return ('Correct only this rejected field. Review unsupported_components and candidate_evidence (from your supplied scope only); '
            'select candidate IDs in evidence_ids only if they directly support the claim, or remove/qualify unsupported prose. '
            + NUMERIC_GUIDANCE)


def _advisor_annual_metric_candidates(claim_text, scope):
    """Expose only in-scope annual calculations that match the thesis topic.

    These are correction suggestions, not approvals. A calculated annual metric
    can support that metric's statement, but cannot establish a different
    interpretation such as profitability *growth* from a margin level.
    """
    text = claim_text.casefold().translate(str.maketrans({'\u2010': '-', '\u2011': '-', '\u2012': '-',
                                                         '\u2013': '-', '\u2014': '-', '\u2212': '-'}))
    if not re.search(r'\b(?:fy\s*20\d{2}|fiscal(?:\s+year)?\s+20\d{2}|annual|year[- ]ended)\b', text):
        return None
    wants_revenue_growth = bool(
        re.search(r'\b(?:revenue|top[ -]?line)\b', text) and re.search(r'\bgrowth\b', text))
    if not wants_revenue_growth:
        return None
    ref = 'subject.revenue_growth'
    record = scope.get(ref)
    if not isinstance(record, dict) or record.get('kind') != 'calculation' or record.get('value') is None:
        return []
    periods = set()
    for input_id in record.get('inputs', []):
        input_record = scope.get(input_id)
        if not isinstance(input_record, dict):
            continue
        for bundle in evidence.selected_bundles({input_id: input_record}, scope):
            periods.update(tuple(period) for period in bundle.get('periods', [])
                           if period and period[0] == 'annual' and period[2])
    period_labels = sorted({f'FY{period[2]}' for period in periods})
    return [{
        'evidence_id': ref,
        'kind': 'calculation',
        'definition': record.get('definition'),
        'value': record.get('value'),
        'unit': record.get('unit'),
        'period': ', '.join(period_labels) if period_labels else 'annual; year not resolved',
        'excerpt': record.get('arithmetic', '')[:200],
        'resolves_errors': False,
        'note': 'Eligible deterministic annual revenue-growth metric. Selecting it does not approve other thesis clauses.',
    }]


def _metric_phrase_for_target(claim, target):
    """Isolate a local metric phrase for feedback diagnostics, never approval."""
    if evidence.reporting_period(claim)[0]:
        # Do not detach a number from a period that may govern the whole clause.
        return None
    start, end = target.get('start', 0), target.get('end', 0)
    if not (0 <= start < end <= len(claim)):
        return None
    separators = re.compile(r'[,;:]|\b(?:and|but|despite|whereas|while)\b', re.I)
    left = list(separators.finditer(claim[:start]))
    right = separators.search(claim[end:])
    local_start = left[-1].end() if left else 0
    local_end = end + right.start() if right else len(claim)
    phrase = claim[local_start:local_end].strip(' ,;:')
    return phrase if phrase and phrase != claim else None


def _selected_target_support(claim, target, refs, scope):
    """Find selected records that verify an isolated numeric phrase.

    This is correction guidance only. The full authored claim still has to pass
    deterministic validation, Manager review and independent semantic review.
    """
    phrase = _metric_phrase_for_target(claim, target)
    if not phrase:
        return []
    matches = []
    for ref in refs:
        record = scope.get(ref)
        if not isinstance(record, dict):
            continue
        result = evidence.validate(phrase, evidence.selected_bundles({ref: record}, scope))
        match = next((item for item in result['targets']
                      if item.get('text') == target.get('text') and item.get('supported') is True
                      and (item.get('proof') or {}).get('source_id') == ref), None)
        if match:
            matches.append({
                'text': target.get('text'), 'kind': target.get('kind'),
                'claim_fragment': phrase, 'evidence_id': ref,
                'value': record.get('value', record.get('val')),
                'unit': record.get('unit'), 'definition': record.get('definition'),
                'period_context': record.get('input_periods') or record.get('periods') or record.get('period'),
                'not_approval': True,
            })
    return matches


def _correction_candidates(role, candidates):
    """For Advisor edits, expose only records that support the full claim as written."""
    if role == roles.ADVISOR:
        return [candidate for candidate in candidates if candidate.get('resolves_errors') is True]
    return candidates


def _advisor_insight_source_options(manager, scope, excluded=(), limit=4):
    """Expose only already-used, role-eligible text sources as rewrite options."""
    blocked = set(excluded)
    options, seen = [], set()
    for owner in (roles.RESEARCH, roles.FINANCIAL):
        output = manager.results.get(owner, {})
        for part, blocks in output.get('sections', {}).items():
            for block in blocks if isinstance(blocks, list) else []:
                for ref in block.get('evidence_ids', []):
                    record = scope.get(ref)
                    if ref in blocked or ref in seen or not isinstance(record, dict) or record.get('kind') != 'text':
                        continue
                    filename = record.get('source_id', '').rsplit(':', 1)[-1]
                    options.append({
                        'evidence_id': ref, 'file': filename, 'line': record.get('line'),
                        'citation': f'[{filename}, line {record.get("line")}]',
                        'excerpt': _excerpt(record.get('text', '')),
                        'used_in': f'{owner}: {part}',
                        'not_approval': True,
                    })
                    seen.add(ref)
                    if len(options) >= limit:
                        return options
    return options


def _correction_unit(path):
    """Treat a claim's authored text and evidence selection as one edit unit."""
    raw = path.strip('/').split('/')
    decoded = [part.replace('~1', '/').replace('~0', '~') for part in raw]
    if len(decoded) >= 4 and decoded[0] == 'sections' and decoded[-1] in {'text', 'evidence_ids'}:
        return '/sections/'+raw[1]+'/'+raw[2]
    if len(decoded) == 2 and decoded[0] == 'insight' and decoded[1] in {'text', 'evidence_ids'}:
        return '/insight'
    if len(decoded) == 1 and decoded[0] in {'thesis', 'reason', 'thesis_evidence_ids', 'reason_evidence_ids'}:
        return '/'+('thesis' if decoded[0].startswith('thesis') else 'reason')
    return path


def _audit_rows(errors):
    return [(part, str(issue)) for part, issues in (errors or {}).items() for issue in issues]


def _unit_audit_rows(unit, fields, errors):
    decoded = [part.replace('~1', '/').replace('~0', '~') for part in unit.strip('/').split('/')]
    expected = [issue for path, row in fields.items() if _correction_unit(path) == unit
                for issue in row.get('issues', [])]
    prefix = f'sections["{decoded[1]}"][{decoded[2]}]' if len(decoded) == 3 and decoded[0] == 'sections' else None
    return [(part, issue) for part, issue in _audit_rows(errors)
            if (prefix and prefix in issue) or
               any(expected_issue and expected_issue in issue for expected_issue in expected)]


def _apply_atomic_correction_units(manager, role, original, edits, fields,
                                   patch_schema, full_schema, audit):
    """Apply only independently validated claim/evidence units from one patch.

    The complete response must first satisfy the authorization, original-field
    hashes and schema. Each text/ID pair is then tested against the complete
    production audit. Invalid units retain their original bytes and stay in the
    final findings; the caller's one-revision allowance is not reset.
    """
    proposed, _ = bounded.apply_edits(original, edits, fields)
    roles.validate_shape(edits, patch_schema)
    roles.validate_shape(proposed, full_schema)
    groups = {}
    for path, value in edits.items():
        groups.setdefault(_correction_unit(path), {})[path] = value

    current = copy.deepcopy(original)
    manager.results[role] = manager.enrich(role, copy.deepcopy(current))
    current_errors = audit(manager, role)
    unit_results, accepted_edits = {}, {}
    for unit, unit_edits in groups.items():
        if all(bounded.sha(bounded.at(current, path)) == bounded.sha(value)
               for path, value in unit_edits.items()):
            unit_results[unit] = {'status': 'rejected', 'paths': list(unit_edits),
                                  'reason': 'Correction returned the original values.'}
            continue
        trial = copy.deepcopy(current)
        for path, value in unit_edits.items():
            if bounded.sha(bounded.at(original, path)) != fields[path]['original_sha256']:
                raise roles.RoleError('Fresh correction original-field hash mismatch.')
            bounded.put(trial, path, value)
        # A correction can repair stale evidence IDs in more than one atomic
        # unit.  The complete proposed response was schema-validated above;
        # checking an intermediate partial response here can reject an
        # otherwise valid patch because a not-yet-visited unit still contains
        # an ID from the predecessor evidence scope.  Each unit is audited
        # below, and the final assembled response is still schema-validated.
        manager.results[role] = manager.enrich(role, copy.deepcopy(trial))
        trial_errors = audit(manager, role)
        target_errors = _unit_audit_rows(unit, fields, trial_errors)
        new_errors = Counter(_audit_rows(trial_errors)) - Counter(_audit_rows(current_errors))
        if target_errors or new_errors:
            unit_results[unit] = {
                'status': 'rejected', 'paths': list(unit_edits),
                'findings': [issue for _, issue in target_errors] or
                            [issue for _, issue in new_errors.elements()],
            }
            manager.results[role] = manager.enrich(role, copy.deepcopy(current))
            continue
        current = trial
        current_errors = trial_errors
        accepted_edits.update(unit_edits)
        unit_results[unit] = {'status': 'accepted', 'paths': list(unit_edits)}

    # Rebuild from the original, applying accepted paths only. Rejected fields
    # are explicitly hash-checked and cannot inherit stale or incompatible IDs.
    if accepted_edits:
        final, untouched = bounded.apply_edits(original, accepted_edits, fields)
    else:
        final = copy.deepcopy(original)
        untouched = {path: bounded.sha(value) for path, value in bounded.flatten(original).items()
                     if not any(path == authorized or path.startswith(authorized+'/') for authorized in fields)}
    rejected_paths = [path for unit, result in unit_results.items() if result['status'] == 'rejected'
                      for path in result['paths']]
    for path in rejected_paths:
        if bounded.sha(bounded.at(final, path)) != fields[path]['original_sha256']:
            raise roles.RoleError('Rejected correction unit changed its original field.')
    schema_valid = True
    try:
        roles.validate_shape(final, full_schema)
    except roles.RoleError:
        # Do not preserve a subset whose combination leaves the response
        # invalid.  Reject the correction as a whole and keep the original
        # output; the original findings remain blocking and review continues
        # through the normal gate.
        for unit, result in unit_results.items():
            if result['status'] == 'accepted':
                result['status'] = 'rejected'
                result['reason'] = ('Accepted edit units depend on another correction unit; '
                                    'the partial response does not satisfy the current schema.')
        final = copy.deepcopy(original)
        untouched = {path: bounded.sha(value) for path, value in bounded.flatten(original).items()
                     if not any(path == authorized or path.startswith(authorized+'/') for authorized in fields)}
        rejected_paths = [path for unit, result in unit_results.items() if result['status'] == 'rejected'
                          for path in result['paths']]
        for path in rejected_paths:
            if bounded.sha(bounded.at(final, path)) != fields[path]['original_sha256']:
                raise roles.RoleError('Rejected correction unit changed its original field.')
        manager.results[role] = manager.enrich(role, copy.deepcopy(final))
        final_errors = audit(manager, role)
        final_errors.setdefault('Correction', []).append(
            'The complete set of accepted edits did not satisfy the current specialist schema; all edits were retained as unapproved.')
        schema_valid = False
        status = 'rejected'
    manager.results[role] = manager.enrich(role, copy.deepcopy(final))
    if schema_valid:
        final_errors = audit(manager, role)
        accepted_count = sum(result['status'] == 'accepted' for result in unit_results.values())
        if accepted_count == len(unit_results) and not final_errors:
            status = 'accepted'
        elif accepted_count:
            status = 'partially_accepted'
        else:
            status = 'rejected'
    return final, untouched, unit_results, final_errors, status


def _correction_error_category(exc, phase):
    """Return a credential/content-free diagnostic category for correction audits."""
    if isinstance(exc, roles.RoleError):
        safe_messages = {
            'Model response has an invalid enum value.': 'schema_enum_mismatch',
            'Model response does not match the expected JSON type.': 'schema_type_mismatch',
            'Model response has missing or unexpected JSON fields.': 'schema_field_mismatch',
            'Model response has an invalid list length.': 'schema_list_length_mismatch',
            'No evidence IDs are available for this field.': 'schema_has_no_evidence_choices',
            'Fresh correction contains unauthorized or empty field edits.': 'unauthorized_or_empty_edits',
            'Fresh correction original-field hash mismatch.': 'original_field_hash_mismatch',
        }
        return safe_messages.get(str(exc), 'role_validation_error')
    if phase == 'model_request':
        return 'correction_request_error'
    return 'correction_integration_error'


def _candidate_records(claim_text, refs, scope, targets, errors, *, insight_only=False, excluded=(), limit=3):
    """Find concise eligible records within scope when deterministic matching proves relevance."""
    selected = {k: scope[k] for k in refs if k in scope}
    base = evidence.validate(claim_text, evidence.selected_bundles(selected, scope))
    base_bad = sum(1 for t in base['targets'] if t.get('supported') is False)
    need_nums = set()
    for t in base['targets']:
        if t.get('supported') is False and t.get('kind') != 'historical_event_year':
            try:
                need_nums.add(Decimal(t['text'].replace(',', '')))
            except (InvalidOperation, ValueError):
                pass
    need_period = any('Reporting period' in e for e in base['errors'])
    citation_issue = any('Insight filing and line differ' in e or 'Insight cites' in e or 'citation' in e.lower() for e in errors)
    if not need_nums and not need_period and not citation_issue:
        return []
    # A citation-only defect on qualitative prose has no deterministic anchor
    # for choosing a different source. Avoid suggesting topical but unproven IDs.
    if citation_issue and not need_nums and not need_period:
        return []
    candidates = []
    for k, rec in sorted(scope.items()):
        if k in excluded:
            continue
        kind = rec.get('kind')
        if kind in ('limitation', 'missing_input') or (kind == 'calculation' and rec.get('value') is None):
            continue
        if insight_only and kind != 'text':
            continue
        if k in selected and not (insight_only and citation_issue):
            continue
        if kind == 'text':
            text_val = rec.get('text', '')
            if need_nums:
                nums = set()
                for m in evidence.NUMBER.finditer(text_val):
                    try:
                        nums.add(Decimal(m[0].replace(',', '')))
                    except (InvalidOperation, ValueError):
                        pass
                if not (nums & need_nums) and not (need_period and evidence.period(text_val)[0]):
                    continue
            elif need_period and not evidence.period(text_val)[0]:
                continue
        trial_selected = {k: rec} if insight_only else {**selected, k: rec}
        trial = evidence.validate(claim_text, evidence.selected_bundles(trial_selected, scope))
        trial_bad = sum(1 for t in trial['targets'] if t.get('supported') is False)
        improved = ((not trial['errors'] and bool(base['errors'] or citation_issue))
                    or (trial_bad < base_bad)
                    or (need_period and 'Reporting period lacks matching selected source context.' not in trial['errors']))
        if not improved:
            continue
        if kind == 'text':
            spans = [tuple(t['proof']['source_span']) for t in trial['targets']
                     if (t.get('proof') or {}).get('source_id') == k and 'source_span' in t['proof']]
            filename = rec['source_id'].rsplit(':', 1)[-1]
            candidates.append({'evidence_id': k, 'file': filename, 'line': rec['line'],
                               'citation': f'[{filename}, line {rec["line"]}]',
                               'excerpt': _excerpt(rec['text'], spans),
                               'resolves_errors': not trial['errors']})
        else:
            candidates.append({'evidence_id': k, 'kind': kind,
                               'definition': rec.get('definition') or rec.get('label'),
                               'value': rec.get('value', rec.get('val')), 'unit': rec.get('unit'),
                               'excerpt': str(rec.get('arithmetic') or rec.get('label') or '')[:200],
                               'resolves_errors': not trial['errors']})
    candidates.sort(key=lambda c: (not c['resolves_errors'], c['evidence_id']))
    return candidates[:limit]


@contextmanager
def installed():
    """One policy dispatch for new runs, not a chain of exception adapters."""
    evidence.install_verifier()
    old_validate, old_guide = roles.validate_content, team.generation_guide
    old_specialist, old_compile = team.TeamManager.specialist, team.TeamManager.compile_report
    old_load, old_call = roles.load_instructions, team.NodeClient.call
    old_feedback = bounded.feedback_fields
    old_prepare = team.NodeClient.prepare_verifier_batches
    old_review_context = team.TeamManager.review_context
    old_review = team.TeamManager.review
    old_claim_errors = claims.claim_errors
    old_audit = bounded.audit

    def audit(manager, role):
        errors = old_audit(manager, role)
        duplicates = duplicate_insight_errors(manager, role)
        if duplicates:
            errors.setdefault(insights.insight_locations(roles.PARTS, roles.OWNERS)[role], []).extend(duplicates)
        return errors

    def claim_errors(text, refs, supplied, **kwargs):
        errors = old_claim_errors(text, refs, supplied, **kwargs)
        legacy_message = 'Financial numeric prose must be rendered from deterministic evidence, not authored by the model.'
        if legacy_message in errors:
            selected = {ref: supplied[ref] for ref in refs if ref in supplied}
            detail = evidence.validate(text, evidence.selected_bundles(selected, supplied))['errors']
            errors = [error for error in errors if error != legacy_message]
            # An empty detail list means the typed, source-bound validator
            # accepted the expression. Do not turn that valid result back
            # into a rejection merely because the legacy lexical check fired.
            errors.extend(detail)
        return list(dict.fromkeys(errors))

    def validate(role, result, supplied, *args, **kwargs):
        token = evidence.ACTIVE_SCOPE.set(supplied)
        budget = bounded.SESSION.get()
        folder = budget.folder if budget else None
        source_token = evidence.SOURCE_TEXTS.set({file: (folder/file).read_text(encoding='utf-8')
            for file in {r['source_id'].rsplit(':', 1)[-1] for r in supplied.values() if r.get('kind') == 'text'}
            if folder and (folder/file).is_file()} or evidence.SOURCE_TEXTS.get())
        try:
            return old_validate(role, result, supplied, *args, **kwargs)
        finally:
            evidence.SOURCE_TEXTS.reset(source_token)
            evidence.ACTIVE_SCOPE.reset(token)

    def specialist(manager, role, feedback=None):
        if feedback is not None:
            return bounded.correct(manager, role, feedback)
        if role in manager.results:
            raise roles.RoleError('Fresh specialist initial generation was already performed.')
        with evidence_context(manager):
            old_specialist(manager, role)
            findings = bounded.audit(manager, role)
        roles.write_json(manager.output/(role.lower().replace(' ', '_')+'_initial_validation.json'),
            {'version': VERSION, 'findings': findings, 'correction_deferred_until_manager': True})

    def feedback(manager, role, failures):
        fields = old_feedback(manager, role, failures)
        import re
        for part, issues in failures.items():
            if roles.OWNERS.get(part) != role:
                continue
            for issue in issues:
                if any(issue in row['issues'] for row in fields.values()):
                    continue
                quoted = re.findall(r'"([^"\n]{8,})"|\u201c([^\u201d\n]{8,})\u201d|\x27([^\x27\n]{8,})\x27', issue)
                fragments = [p for group in quoted for p in group if p]
                matches = [f'sections["{part}"][{i}].text' for i, b in enumerate(manager.results[role]['sections'].get(part, []))
                           if any(fragment in b['text'] for fragment in fragments)]
                insight = manager.results[role].get('insight')
                if (insight and insight['part'] == part and
                        any(fragment in insight['text'] for fragment in fragments)):
                    matches.append('insight.text')
                if not matches and role == roles.ADVISOR:
                    for field in ('thesis', 'reason'):
                        text_val = manager.results[role].get(field, '')
                        if text_val and any(fragment in text_val for fragment in fragments):
                            matches.append(field)
                if len(matches) == 1:
                    located = matches[0]+': '+issue
                    for path, row in old_feedback(manager, role, {part: [located]}).items():
                        if path in fields:
                            fields[path]['issues'].extend(row['issues'])
                        else:
                            fields[path] = row
        # Source selection belongs to the rejected claim. Explicitly authorize
        # its paired IDs without opening unrelated blocks or inserting any ID.
        for path, row in list(fields.items()):
            if not path.endswith('/text'):
                continue
            parent = path.rsplit('/', 1)[0]
            paired = parent+'/evidence_ids'
            block = bounded.at(bounded.authored(manager.results[role]), parent)
            if paired not in fields and isinstance(block, dict) and 'evidence_ids' in block:
                fields[paired] = {**copy.deepcopy(row), 'path': paired,
                    'original': copy.deepcopy(block['evidence_ids']), 'original_sha256': bounded.sha(block['evidence_ids'])}
        # A top-level Advisor thesis is a claim/evidence pair just like a
        # section block. Authorize both paths so the single correction request
        # cannot change thesis prose while silently retaining stale IDs.
        thesis_row = fields.get('/thesis')
        authored_result = bounded.authored(manager.results[role])
        if role == roles.ADVISOR and thesis_row and 'thesis_evidence_ids' in authored_result:
            paired = '/thesis_evidence_ids'
            if paired not in fields:
                fields[paired] = {**copy.deepcopy(thesis_row), 'path': paired,
                    'original': copy.deepcopy(authored_result['thesis_evidence_ids']),
                    'original_sha256': bounded.sha(authored_result['thesis_evidence_ids']),
                    'selected_evidence_ids': copy.deepcopy(authored_result['thesis_evidence_ids'])}
        scope = manager.supplied[role]
        excluded_insight_ids = set()
        if role == roles.ADVISOR:
            for owner in (roles.RESEARCH, roles.FINANCIAL):
                ins = manager.results.get(owner, {}).get('insight')
                if ins:
                    excluded_insight_ids.update(ins.get('evidence_ids', []))
        for path, row in fields.items():
            refs = row['selected_evidence_ids']
            value = row['original']
            if isinstance(value, str):
                parsed = insights.parse_insight(value)
                claim_text = parsed['claim'] if parsed else value
                selected = {k: scope[k] for k in refs if k in scope}
                audit_result = evidence.validate(claim_text, evidence.selected_bundles(selected, scope))
                row['numeric_audit'] = audit_result
                is_insight = path.startswith('/insight') or bool(insights.parse_insight(value))
                is_duplicate = any('duplicate' in issue.lower() for issue in row['issues'])
                is_headline_repeat = any('repeats an opening earnings-release figure' in issue.lower()
                                         for issue in row['issues'])
                diagnostics, all_candidates, unsupported_components = [], [], []
                selected_target_support = []
                seen_candidates = set()
                for claim in audit_result['claims']:
                    if not claim['errors']:
                        continue
                    c_targets = [{'kind': t['kind'], 'text': t['text']} for t in audit_result['targets']
                                 if claim['start'] <= t['start'] < claim['end'] and t.get('supported') is False]
                    target_matches = []
                    for target in audit_result['targets']:
                        if not (claim['start'] <= target['start'] < claim['end'] and
                                target.get('supported') is False):
                            continue
                        local_target = {**target, 'start': target['start'] - claim['start'],
                                        'end': target['end'] - claim['start']}
                        target_matches.extend(_selected_target_support(
                            claim['text'], local_target, refs, scope))
                    selected_target_support.extend(target_matches)
                    if any('Reporting period' in e for e in claim['errors']):
                        c_targets.append({'kind': 'reporting_period', 'text': str(claim['period'])})
                    unsupported_components.extend(c_targets or [{'kind': 'claim', 'text': claim['text']}])
                    cands = _candidate_records(claim['text'], refs, scope, audit_result['targets'],
                                               claim['errors'], insight_only=is_insight,
                                               excluded=excluded_insight_ids if is_insight and is_duplicate else set())
                    # A partially relevant Advisor record is not a source for
                    # the rejected claim; keep it out of the support candidates.
                    cands = _correction_candidates(role, cands)
                    for cand in cands:
                        if cand['evidence_id'] not in seen_candidates:
                            seen_candidates.add(cand['evidence_id'])
                            all_candidates.append(cand)
                    diagnostics.append({'claim': claim['text'], 'errors': claim['errors'],
                                        'unsupported_targets': c_targets,
                                        'selected_target_support': target_matches,
                                        'selected_evidence_ids': list(refs),
                                        'candidate_evidence': cands,
                                        'no_supporting_evidence': not cands})
                semantic_issues = [issue for issue in row['issues']
                                   if not issue.endswith('Numeric claim lacks matching selected source value, unit, definition, qualifier or reporting period.')]
                for issue in semantic_issues:
                    unsupported_components.append({'kind': 'semantic_or_citation', 'text': issue})
                if not diagnostics and semantic_issues:
                    cands = ([] if is_insight and is_duplicate else
                             _candidate_records(claim_text, refs, scope, audit_result['targets'],
                                                semantic_issues, insight_only=is_insight,
                                                excluded=excluded_insight_ids if is_insight and is_duplicate else set()))
                    cands = _correction_candidates(role, cands)
                    for cand in cands:
                        if cand['evidence_id'] not in seen_candidates:
                            seen_candidates.add(cand['evidence_id'])
                            all_candidates.append(cand)
                    diagnostics.append({'claim': claim_text, 'errors': semantic_issues,
                                        'unsupported_targets': [], 'selected_evidence_ids': list(refs),
                                        'candidate_evidence': cands,
                                        'no_supporting_evidence': not cands})
                all_candidates = all_candidates[:5]
                row['selected_target_support'] = selected_target_support
                if role == roles.ADVISOR and path == '/thesis':
                    annual_candidates = _advisor_annual_metric_candidates(claim_text, scope)
                    if annual_candidates is not None:
                        # Keep only deterministic suggestions that are directly
                        # relevant to this annual-growth claim. Related numbers
                        # from unrelated metrics must not distract the correction.
                        all_candidates = annual_candidates
                no_support = bool(unsupported_components) and not all_candidates
                row['unsupported_components'] = unsupported_components
                row['claim_diagnostics'] = diagnostics
                row['candidate_evidence'] = all_candidates
                row['no_supporting_evidence'] = no_support
                row['required_correction'] = _actionable_instruction(path, no_support, duplicate=is_insight and is_duplicate)
                if role == roles.ADVISOR and selected_target_support:
                    details = '; '.join(
                        f"{item['text']} ({item['claim_fragment']}) is individually supported by "
                        f"{item['evidence_id']} as {item.get('definition') or item.get('unit')}"
                        for item in selected_target_support)
                    row['required_correction'] = (
                        'The complete claim still fails. Component diagnostics show that '
                        f'{details}. This does NOT authorize numeric financial prose: remove financial amounts, '
                        'percentages and ratios from Advisor reason prose, retain the existing supporting IDs in '
                        'reason_evidence_ids, and let deterministic rendering supply those values. Keep any qualitative '
                        'interpretation concise and source-bound; this component check does not approve the combined '
                        'claim or causal/comparative language. Manager and independent semantic review remain mandatory.')
                if role == roles.ADVISOR and is_insight and is_headline_repeat:
                    options = _advisor_insight_source_options(manager, scope,
                        excluded_insight_ids | set(refs))
                    row['eligible_alternative_sources'] = options
                    row['required_correction'] = (
                        'Replace the opening-figure restatement with one distinct claim grounded in an eligible '
                        'alternative source below. These are source options, not approval: use an ID only if the '
                        'new exact claim is directly supported and cite its exact filename and line. Do not add a '
                        'causal or recurring-revenue conclusion such as "underpins" unless that relationship is '
                        'explicitly stated by the selected source. Remove or qualify unsupported interpretation; '
                        'the fresh Manager review and independent Semantic Verifier remain mandatory.')
        for path, row in fields.items():
            if path.endswith('/evidence_ids') or path == '/thesis_evidence_ids':
                text_row = fields.get(path.rsplit('/', 1)[0]+'/text')
                if path == '/thesis_evidence_ids':
                    text_row = fields.get('/thesis')
                if text_row:
                    row['unsupported_components'] = copy.deepcopy(text_row.get('unsupported_components', []))
                    row['candidate_evidence_ids'] = [c['evidence_id'] for c in text_row.get('candidate_evidence', [])]
                    row['candidate_evidence'] = copy.deepcopy(text_row.get('candidate_evidence', []))
                    row['claim_diagnostics'] = copy.deepcopy(text_row.get('claim_diagnostics', []))
                    row['original_rejected_claim'] = text_row.get('original_rejected_claim')
                    row['no_supporting_evidence'] = text_row.get('no_supporting_evidence', True)
                    row['required_correction'] = text_row['required_correction']
                else:
                    # Citation-only findings resolve to the evidence_ids field, but the
                    # candidate search must still evaluate the paired authored claim.
                    parent = path.rsplit('/', 1)[0]
                    try:
                        paired_path = parent if parent in {'/thesis', '/reason'} else parent+'/text'
                        paired_text = bounded.at(authored_result, paired_path)
                    except (KeyError, IndexError, TypeError):
                        paired_text = None
                    if isinstance(paired_text, str):
                        parsed = insights.parse_insight(paired_text) if parent == '/insight' else None
                        claim_text = parsed['claim'] if parsed else paired_text
                        scope = manager.supplied[role]
                        candidates = _candidate_records(claim_text, row['selected_evidence_ids'], scope,
                            [], row['issues'], insight_only=parent == '/insight',
                            excluded=excluded_insight_ids if parent == '/insight' and role == roles.ADVISOR else set())
                        candidates = _correction_candidates(role, candidates)
                        row['original_rejected_claim'] = paired_text
                        row['claim_diagnostics'] = [{'claim': claim_text, 'errors': list(row['issues']),
                            'selected_evidence_ids': list(row['selected_evidence_ids']),
                            'candidate_evidence': candidates, 'no_supporting_evidence': not candidates}]
                        row['candidate_evidence'] = candidates
                        row['candidate_evidence_ids'] = [c['evidence_id'] for c in candidates]
                        row['no_supporting_evidence'] = not candidates
                        row['required_correction'] = _actionable_instruction(path, not candidates)
                        if role == roles.ADVISOR and parent == '/insight' and any(
                                'repeats an opening earnings-release figure' in issue.lower() for issue in row['issues']):
                            options = _advisor_insight_source_options(manager, scope,
                                excluded_insight_ids | set(row['selected_evidence_ids']))
                            row['eligible_alternative_sources'] = options
                            row['required_correction'] = (
                                'Replace the opening-figure restatement with one distinct claim grounded in an eligible '
                                'alternative source below. These are source options, not approval: use an ID only if the '
                                'new exact claim is directly supported and cite its exact filename and line. Do not add a '
                                'causal or recurring-revenue conclusion such as "underpins" unless that relationship is '
                                'explicitly stated by the selected source. Remove or qualify unsupported interpretation; '
                                'fresh Manager and independent Semantic Verifier review remain mandatory.')
                    else:
                        row['required_correction'] = _actionable_instruction(path, True)
        return fields

    def call(client, role, task, context, schema):
        token = bounded.MODEL_ROLE.set(role)
        if 'revision_edit_rules' in context:
            context = copy.deepcopy(context)
            context['revision_edit_rules']['rule'] = ('Return only authorized JSON pointers. Preserve '
                'all other claims and IDs. '+NUMERIC_GUIDANCE)
        try:
            return old_call(client, role, instructions(task), context, schema)
        finally:
            bounded.MODEL_ROLE.reset(token)

    def compile_report(manager, review):
        path = old_compile(manager, review)
        text = path.read_text(encoding='utf-8')
        first, separator, rest = text.partition('\n')
        token = evidence.SOURCE_TEXTS.set({s['file']: (manager.output/s['file']).read_text(encoding='utf-8')
            for s in manager.sources.values() if (manager.output/s['file']).is_file()})
        try:
            compiled = first+separator+evidence.marker(report_claims(manager))+rest
        finally:
            evidence.SOURCE_TEXTS.reset(token)
        path.write_text(compiled, encoding='utf-8')
        (manager.output/'report.md').write_text(compiled, encoding='utf-8')
        roles.write_json(manager.output/'source_context_contract.json', json.loads(evidence.MARKER.findall(compiled)[0]))
        state = manager.output/'fresh_coordinator.json'
        if state.is_file():
            data = json.loads(state.read_text(encoding='utf-8'))
            data['implementation_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
            data['correction_timing'] = 'after_combined_manager_and_deterministic_review'
            roles.write_json(state, data)
        return path

    def finish(manager):
        # The established bounded implementation already combines the Manager's
        # deterministic audit with its model findings and preserves field hashes.
        # Only early correction timing and the numeric/source contract change.
        with evidence_context(manager):
            return bounded.finish(manager)

    def review_context(manager):
        context = old_review_context(manager)
        context['distinct_insight_findings'] = {}
        for role in manager.results:
            issues = duplicate_insight_errors(manager, role)
            if issues:
                part = insights.insight_locations(roles.PARTS, roles.OWNERS)[role]
                manager.errors.setdefault(part, []).extend(i for i in issues if i not in manager.errors.get(part, []))
                context['distinct_insight_findings'][role] = issues
        selected = {}
        for role, output in manager.results.items():
            refs = roles.evidence_keys(output)
            if output.get('deciding_evidence_id'):
                refs.add(output['deciding_evidence_id'])
            selected.update({ref: manager.supplied[role][ref] for ref in refs if ref in manager.supplied[role]})
        context['source_context_contract'] = evidence.generation_index(selected)
        allowed = {k: row for scope in manager.supplied.values() for k, row in scope.items()}
        records = {k: row for k, row in manager.catalog.select(selected).items() if k in allowed and row == allowed[k]}
        pack = evidence.evidence_pack(records, manager.catalog.sources, roles.MANAGER)
        context['evidence_pack'] = evidence.compact_pack(pack)
        capture = evidence.PACK_CAPTURE.get()
        if capture:
            capture(pack)
        context['claim_review_inventory'] = review_claims(manager)
        context['complete_review_rule'] = ('Before returning this review, assess every authored field and Insight in claim_review_inventory. '
            'Report all detected material issues together, with exact field and claim text, so the single correction can address them. '
            'Check the selected records for exact metric, period, qualifiers, acceleration, causal relationships, '
            'market-share inference and forecasts. Do not infer support from related themes. '
            'Preserve genuine late-discovered findings even for unchanged previously approved text; no earlier approval overrides evidence.')
        context['recommendation_evidence_rule'] = ('deciding_evidence_id=null is permitted when no single calculation decides the view. '
            'Evaluate the actual selected evidence and rationale; null alone is not an approval failure. '
            'An unsupported rationale or recommendation still fails, including for Hold. Do not invent or demand a deciding metric.')
        context['headline_comparison_contract'] = {
            'opening': copy.deepcopy(context['insight_requirements']['opening_paragraph']),
            'rule': 'Compare headline restatement only with this exact supplied earnings-release opening, '
                    'using the same metric, meaning and period. Another specialist Insight or report section is not the opening. '
                    'Assess cross-role duplication separately. Actual headline repetition remains blocking; '
                    'explain the matching opening claim when rejecting. These instructions do not grant approval.'}
        return context

    def review(manager):
        inventory = review_claims(manager)
        result = old_review(manager)
        record_review_consistency(manager, result, inventory)
        return result

    def prepare(client, batches):
        batches = list(batches)
        if len(batches) > 2:
            raise roles.RoleError('Fresh semantic plan exceeds two batches; no checks discarded.')
        return old_prepare(client, batches)

    with ExitStack() as stack:
        for obj, name, value in (
            (bounded, 'VERSION', VERSION), (bounded, 'feedback_fields', feedback),
            (bounded, 'correct', correct), (bounded, 'audit', audit),
            (bounded.policy, 'report_policy', policy),
            (claims, 'financial_numeric_literals', evidence.numeric_literals),
            (claims, 'claim_errors', claim_errors), (roles, 'claim_errors', claim_errors),
            (roles, 'financial_numeric_literals', evidence.numeric_literals),
            (roles, 'validate_content', validate),
            (roles, 'insight_errors', insight_errors), (insights, 'insight_errors', insight_errors),
            (insights, 'figures', evidence.figures),
            (roles, 'load_instructions', lambda role: instructions(old_load(role))),
            (team, 'generation_guide', lambda *args: guide(old_guide, *args)),
            (team.TeamManager, 'specialist', specialist), (team.TeamManager, 'finish', finish),
            (team.TeamManager, 'review_context', review_context),
            (team.TeamManager, 'review', review),
            (team.TeamManager, 'compile_report', compile_report),
            (team.NodeClient, 'call', call), (team.NodeClient, 'prepare_verifier_batches', prepare),
            (research_context, '_bundles', generation.guidance_bundles)):
            stack.enter_context(patch.object(obj, name, value))
        yield


def main(started):
    if '--bounded-worker' not in sys.argv:
        with patch.object(bounded, 'VERSION', VERSION):
            return bounded.supervised([sys.executable, '-B', '-u', str(Path(__file__).with_name('course_standard_run.py')),
                '--bounded-worker', *sys.argv[1:]], seconds=900-(time.monotonic()-started))
    sys.argv.remove('--bounded-worker')
    import one_desk
    with installed(), bounded.session():
        return one_desk.main()
