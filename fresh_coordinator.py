"""Fresh Standard Runs only: bounded corrections, immutable fields and budgets.

Historical managers, personas, continuation and validation entry points are not
modified on disk. Install only in the dedicated fresh worker subprocess.
"""
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
import copy
from datetime import date
from functools import wraps
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

import agent_team as team
import research_roles as roles
import fresh_validation as policy
from insight_contract import (insight_locations, role_insight_audit, role_sections,
                              opening_paragraph)

VERSION = 'team9.fresh-coordinator.v1'
SESSION = ContextVar('fresh_budget', default=None)
MODEL_ROLE = ContextVar('fresh_model_role', default=None)
AUTHORED = ('sections', 'insight', 'limitations', 'thesis', 'thesis_evidence_ids',
            'reason', 'reason_evidence_ids', 'deciding_evidence_id',
            'recommendation', 'direction', 'calculator_requests')
MONTHS = 'January February March April May June July August September October November December'.split()
DATES = re.compile(r'\b('+'|'.join(MONTHS)+r')\s+(\d{1,2}),?\s+(\d{4})\b', re.I)


def sha(value):
    return policy.digest(value)


def date_proofs(text, selected):
    def parsed(match):
        try:
            return date(int(match[3]), [m.lower() for m in MONTHS].index(match[1].lower())+1, int(match[2]))
        except ValueError:
            return None
    def eligible(match, original):
        return (not re.search(r'(?:[$€£]|\b(?:USD|EUR|GBP|CAD|AUD|JPY))\s*$', original[:match.start()], re.I)
                and not re.match(r'\s*(?:%|percent\b|million\b|billion\b|USD\b|EUR\b|GBP\b|dollars\b|shares\b|customers\b|times\b)',
                                 original[match.end():], re.I))
    proofs = []
    for match in DATES.finditer(text):
        value = parsed(match)
        if not value or not eligible(match, text):
            continue
        for ref, row in selected.items():
            source = row.get('text', '')
            cq, sq = policy.period(text)[1], policy.period(source)[1]
            if cq is not None and sq is not None and cq != sq:
                continue
            if row.get('kind') == 'text' and any(parsed(m) == value and eligible(m, source) for m in DATES.finditer(source)):
                proofs.append({'span': match.span(), 'source_id': ref, 'source_sha256': sha(row),
                               'date': value.isoformat()})
                break
    return proofs


def authored(result):
    return {k: copy.deepcopy(result[k]) for k in AUTHORED if k in result}


def flatten(value, path=''):
    """JSON pointers to leaves. Empty containers are leaves too."""
    if isinstance(value, dict) and value:
        return {p: v for key, child in value.items() for p, v in flatten(
            child, path+'/'+str(key).replace('~', '~0').replace('/', '~1')).items()}
    if isinstance(value, list) and value:
        return {p: v for i, child in enumerate(value) for p, v in flatten(child, path+'/'+str(i)).items()}
    return {path: value}


def at(value, path):
    for key in path.strip('/').split('/'):
        key = key.replace('~1', '/').replace('~0', '~')
        value = value[int(key)] if isinstance(value, list) else value[key]
    return value


def put(value, path, replacement):
    keys = path.strip('/').split('/')
    parent = value
    for key in keys[:-1]:
        key = key.replace('~1', '/').replace('~0', '~')
        parent = parent[int(key)] if isinstance(parent, list) else parent[key]
    key = keys[-1].replace('~1', '/').replace('~0', '~')
    parent[int(key) if isinstance(parent, list) else key] = copy.deepcopy(replacement)


def section_path(part, index):
    return '/sections/'+part.replace('~', '~0').replace('/', '~1')+'/'+str(index)


def audit(manager, role):
    result, supplied = manager.results[role], manager.supplied[role]
    errors = roles.validate_content(role, result, supplied)
    release = manager.output/'earnings_release.txt'
    opening = opening_paragraph(release.read_text(encoding='utf-8') if release.exists() else '')
    extra, _ = role_insight_audit(role_sections(result), supplied, opening,
        insight_locations(roles.PARTS, roles.OWNERS)[role],
        extra_text=[result.get(k, '') for k in ('thesis', 'reason')])
    for part, issues in extra.items():
        errors.setdefault(part, []).extend(x for x in issues if x not in errors.get(part, []))
    return {p: list(dict.fromkeys(v)) for p, v in errors.items() if v}


def feedback_fields(manager, role, failures):
    """Resolve findings to actual fields; ambiguous findings never widen scope."""
    result, supplied = authored(manager.results[role]), manager.supplied[role]
    fields = {}
    def add(path, issue, part):
        try:
            value = at(result, path)
        except (KeyError, IndexError, TypeError):
            return
        parent_path = path.rsplit('/', 1)[0]
        parent = at(result, parent_path) if parent_path else result
        refs = parent.get('evidence_ids', []) if isinstance(parent, dict) else []
        if path in ('/thesis', '/reason'):
            refs = result.get(path[1:]+'_evidence_ids', [])
        rows = {key: supplied[key] for key in refs if key in supplied}
        entry = fields.setdefault(path, {'path': path, 'part': part, 'original': copy.deepcopy(value),
            'original_sha256': sha(value), 'issues': [], 'selected_evidence_ids': refs,
            'selected_source_context': rows,
            'required_correction': 'Correct only this rejected field using supplied evidence. Do not invent numbers, periods, citations or forecasts. Keep financial values out of ordinary prose; select eligible deterministic evidence IDs instead.'})
        entry['issues'].append(issue)
        if isinstance(value, str):
            entry['original_rejected_claim'] = value
        entry['reason_for_rejection'] = entry['issues']
    for part, issues in failures.items():
        if roles.OWNERS.get(part) != role:
            continue
        for issue in issues:
            located = False
            for match in re.finditer(r'sections\["([^"]+)"\]\[(\d+)\](?:\.(text|evidence_ids))?', issue):
                if match[1] != part:
                    continue
                field = match[3] or 'text'
                if re.search(r'period.heading|evidence ID|evidence reference|missing.*evidence', issue, re.I):
                    field = 'evidence_ids'
                add(section_path(part, int(match[2]))+'/'+field, issue, part)
                located = True
            for field in ('thesis', 'reason', 'deciding_evidence_id', 'reason_evidence_ids',
                          'thesis_evidence_ids', 'recommendation', 'direction', 'limitations'):
                if re.search(r'(?<!\w)'+field+r'\s*:', issue) or ('"'+field+'"' in issue):
                    add('/'+field, issue, part)
                    located = True
            if not located and 'insight' in issue.lower() and part == insight_locations(roles.PARTS, roles.OWNERS)[role]:
                if isinstance(result.get('insight'), dict):
                    field = 'evidence_ids' if re.search(r'unknown|unsupplied|select.*evidence|one primary', issue, re.I) else 'text'
                    add('/insight/'+field, issue, part)
                elif 'insight' in result:
                    add('/insight', issue, part)
                located = True
            if not located:
                # Resolve quoted offending prose only when it identifies one block.
                candidates = [(i, b) for i, b in enumerate(result['sections'].get(part, []))
                              if b['text'] and b['text'] in issue]
                if len(candidates) == 1:
                    add(section_path(part, candidates[0][0])+'/text', issue, part)
    return fields


def apply_edits(original, edits, fields):
    if not isinstance(edits, dict) or not edits or set(edits)-set(fields):
        raise roles.RoleError('Fresh correction contains unauthorized or empty field edits.')
    before = flatten(original)
    untouched = {p: sha(v) for p, v in before.items()
                 if not any(p == q or p.startswith(q+'/') for q in fields)}
    candidate = copy.deepcopy(original)
    for path, value in edits.items():
        if sha(at(original, path)) != fields[path]['original_sha256']:
            raise roles.RoleError('Fresh correction original-field hash mismatch.')
        put(candidate, path, value)
    after = flatten(candidate)
    if any(p not in after or sha(after[p]) != digest for p, digest in untouched.items()):
        raise roles.RoleError('Fresh correction changed an untouched field or evidence selection.')
    return candidate, untouched


def field_schema(schema, path):
    node = schema
    for key in path.strip('/').split('/'):
        key = key.replace('~1', '/').replace('~0', '~')
        node = node['items'] if key.isdigit() else node['properties'][key]
    return copy.deepcopy(node)


def correct(manager, role, failures):
    used = manager.__dict__.setdefault('_fresh_corrections', set())
    if role in used:
        return False
    if role == roles.RESEARCH:
        from fresh_research_context import guidance_revision_feedback
        failures = guidance_revision_feedback(manager, failures)
    fields = feedback_fields(manager, role, failures)
    if not fields:
        return False
    original = authored(manager.results[role])
    full_schema = manager.specialist_schema(role, manager.supplied[role],
        [p for p in roles.PARTS if roles.OWNERS[p] == role])
    patch_schema = roles.object_schema({path: field_schema(full_schema, path) for path in fields})
    patch_schema['$defs'] = copy.deepcopy(full_schema.get('$defs', {}))
    context = {'contract': VERSION, 'field_feedback': fields,
        'supplied_evidence': roles.compact_evidence_records(manager.supplied[role]),
        'sources': manager.catalog.source_records(manager.supplied[role]),
        'generation_guide': team.generation_guide(role,
            [p for p in roles.PARTS if roles.OWNERS[p] == role], manager.supplied[role],
            manager.catalog.sources, opening_paragraph((manager.output/'earnings_release.txt').read_text(encoding='utf-8'))
            if (manager.output/'earnings_release.txt').exists() else {}),
        'revision_edit_rules': {'allowed_paths': list(fields), 'single_shared_allowance': True,
            'rule': 'Return replacement values for these exact JSON pointers only. Preserve every other claim and evidence ID. Do not introduce amounts in ordinary prose. Evidence IDs must be supplied and directly support this field.'}}
    if role == roles.ADVISOR:
        context['supported_analysts'] = manager.advisor_context()[0]
    used.add(role)  # Failed transports and invalid responses consume the allowance.
    record = {'version': VERSION, 'role': role, 'fields': fields, 'original_sha256': sha(original),
              'status': 'requested', 'allowance_consumed': True}
    target = manager.output/(role.lower().replace(' ', '_')+'_correction_audit.json')
    roles.write_json(target, record)
    try:
        edits = manager.client.call(role, 'Correct only the rejected fields in field_feedback once. '+
            team.revision_guidance(role), context, patch_schema)
        roles.validate_shape(edits, patch_schema)
        candidate, untouched = apply_edits(original, edits, fields)
        roles.validate_shape(candidate, full_schema)
        old = manager.results[role]
        manager.results[role] = manager.enrich(role, copy.deepcopy(candidate))
        errors = audit(manager, role)
        record.update(candidate_sha256=sha(candidate), untouched_sha256=untouched, findings=errors)
        # A correction must remove its targeted failures and introduce none.
        if errors:
            manager.results[role] = old
            record['status'] = 'rejected'
            return False
        record['status'] = 'accepted' if candidate != original else 'unchanged'
        manager.errors.update(roles.validate_content(role, candidate, manager.supplied[role]))
        return candidate != original
    except Exception as exc:
        record.update(status='error', error_type=type(exc).__name__)
        raise
    finally:
        roles.write_json(target, record)


def supported_snapshot(manager):
    return copy.deepcopy(manager.analyst_context())


def dependent_fields(manager, before):
    """Only an upstream change used by Advisor authorizes reconciliation."""
    after = supported_snapshot(manager)
    if before == after:
        return {}
    changed = set()
    for role in (roles.RESEARCH, roles.FINANCIAL):
        old, new = before[role], after[role]
        left, right = old['cited_evidence'], new['cited_evidence']
        changed.update(ref for ref in left.keys() | right.keys() if left.get(ref) != right.get(ref))
    # Rewording an analyst block with identical evidence does not establish a
    # financial dependency change. A changed/removed cited record does.
    _, current_scope = manager.advisor_context()
    manager.supplied[roles.ADVISOR] = copy.deepcopy(current_scope)
    advisor = authored(manager.results[roles.ADVISOR])
    feedback = {}
    for part, blocks in advisor['sections'].items():
        for i, block in enumerate(blocks):
            if changed.intersection(block['evidence_ids']):
                feedback.setdefault(part, []).append(f'sections["{part}"][{i}].text: Reconcile this claim with changed upstream evidence; preserve all unaffected fields.')
                if any(ref not in current_scope for ref in block['evidence_ids']):
                    feedback[part].append(f'sections["{part}"][{i}].evidence_ids: Replace removed evidence only with eligible supporting supplied evidence IDs.')
    for field in ('thesis', 'reason'):
        if changed.intersection(advisor[field+'_evidence_ids']):
            feedback.setdefault(roles.PARTS[4], []).append(field+': Reconcile with changed upstream evidence.')
            if any(ref not in current_scope for ref in advisor[field+'_evidence_ids']):
                feedback[roles.PARTS[4]].append(field+'_evidence_ids: Replace removed evidence only with eligible supporting supplied evidence IDs.')
    return feedback


def finish(manager):
    from qualitative_review import (review_status, require_review, record_dispositions,
                                    QualitativeReviewError, ReviewRequired)
    from live_run import freeze_view
    if (manager.output/'view.json').exists():
        raise FileExistsError('Fresh coordinator cannot overwrite a finalized view.')
    initial = manager.review()
    roles.write_json(manager.output/'review_initial.json', initial)
    failures = {p: initial['checks'][p]['issues'] for p, status in review_status(initial).items()
                if status != 'passed'}
    before = supported_snapshot(manager)
    changed = False
    for role in (roles.RESEARCH, roles.FINANCIAL):
        changed = correct(manager, role, failures) or changed
    reconciliation = dependent_fields(manager, before)
    advisor_feedback = {p: list(v) for p, v in failures.items() if roles.OWNERS[p] == roles.ADVISOR}
    for part, issues in reconciliation.items():
        advisor_feedback.setdefault(part, []).extend(issues)
    advisor_corrected = correct(manager, roles.ADVISOR, advisor_feedback)
    final = manager.review() if changed or advisor_corrected else copy.deepcopy(initial)
    # If an affected Advisor could not be reconciled within its allowance,
    # an approving model cannot silently waive that unresolved dependency.
    if reconciliation and not advisor_corrected:
        for part in reconciliation:
            final['checks'][part]['passed'] = False
            final['checks'][part]['issues'].append('Advisor reconciliation remains unresolved within the shared correction allowance.')
        record_dispositions(final)
    freeze_view(manager.output, manager.results[roles.ADVISOR])
    roles.write_json(manager.output/'review_final.json', final)
    roles.write_json(manager.output/'role_outputs.json', manager.results)
    roles.write_json(manager.output/'evidence_catalog.json', manager.catalog.snapshot())
    roles.write_json(manager.output/'role_evidence_scopes.json', {r: sorted(s) for r, s in manager.supplied.items()})
    roles.write_json(manager.output/'fresh_validation_policy.json', policy.report_policy(manager, final))
    roles.write_json(manager.output/'fresh_coordinator.json', {'version': VERSION,
        'implementation_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'corrections_consumed': sorted(manager.__dict__.get('_fresh_corrections', [])),
        'max_model_requests': 11, 'deadline_seconds': 900, 'approval_override': False})
    report = manager.compile_report(final)
    try:
        require_review(final)
    except QualitativeReviewError as exc:
        raise ReviewRequired(str(exc)) from exc
    return report


class Budget:
    def __init__(self, seconds=900, maximum=11, clock=time.monotonic):
        if not 0 < seconds <= 900 or type(maximum) is not int or not 0 < maximum <= 11:
            raise ValueError('Fresh budgets cannot exceed 11 requests or 900 seconds.')
        self.clock, self.deadline = clock, clock()+seconds
        self.maximum, self.calls, self.folder = maximum, [], None

    def save(self):
        if self.folder is not None:
            roles.write_json(self.folder/'fresh_request_budget.json', {'version': VERSION,
                'maximum': self.maximum, 'calls': self.calls, 'requests_sent': len(self.calls),
                'remaining_seconds_at_checkpoint': max(0, self.deadline-self.clock()), 'automatic_retries': False})

    def remaining(self):
        seconds = self.deadline-self.clock()
        if seconds <= 0:
            self.save()
            raise roles.RoleError('Fresh whole-run deadline exhausted; no retry.')
        return seconds

    def post(self, transport, url, **kwargs):
        if url != roles.ENDPOINT:
            raise roles.RoleError('Fresh model transport attempted an unexpected endpoint.')
        remaining = self.remaining()
        if len(self.calls) >= self.maximum:
            self.save()
            raise roles.RoleError('Fresh model-request budget exhausted; no retry.')
        row = {'request': len(self.calls)+1, 'status': 'started', 'role': MODEL_ROLE.get() or 'Worksheet',
               'request_sha256': sha(kwargs.get('json', {}))}
        self.calls.append(row)
        self.save()
        kwargs['timeout'] = (min(15, remaining), min(60, remaining))
        kwargs['allow_redirects'] = False
        try:
            answer = transport(url, **kwargs)
            row['status'] = 'returned'
            self.remaining()
            return answer
        except Exception as exc:
            row.update(status='failed', error_type=type(exc).__name__)
            raise
        finally:
            self.save()


@contextmanager
def session(budget=None):
    """Covers agent and Worksheet HTTP through one shared ledger."""
    import requests
    import one_desk
    from unittest.mock import patch
    budget = budget or Budget()
    token = SESSION.set(budget)
    post, init, relocate = requests.post, one_desk.SavedSEC.__init__, one_desk.SavedSEC.relocate
    def saved_init(client, folder, *args, **kwargs):
        init(client, folder, *args, **kwargs)
        budget.folder = Path(folder)
        budget.save()
    def saved_relocate(client, folder):
        relocate(client, folder)
        budget.folder = Path(folder)
        budget.save()
    try:
        with patch.object(requests, 'post', lambda url, **kw: budget.post(post, url, **kw)), \
             patch.object(one_desk.SavedSEC, '__init__', saved_init), \
             patch.object(one_desk.SavedSEC, 'relocate', saved_relocate):
            yield budget
    finally:
        SESSION.reset(token)


@contextmanager
def installed():
    """Explicit lifetime also enables hermetic fictional production tests."""
    from unittest.mock import patch
    import claim_validation as claims
    import fresh_date_verification
    import fresh_event_years
    fresh_date_verification.install()
    fresh_event_years.install()
    original_numeric = claims.financial_numeric_literals
    original_specialist = team.TeamManager.specialist
    original_prepare = team.NodeClient.prepare_verifier_batches
    original_call = team.NodeClient.call
    original_compile = team.TeamManager.compile_report
    def compile_report(manager, review):
        import fresh_table_context
        fresh_table_context.install()
        import fresh_numeric_context
        fresh_numeric_context.install()
        path = original_compile(manager, review)
        first, separator, rest = path.read_text(encoding='utf-8').partition('\n')
        text = first+separator+fresh_date_verification.marker()+fresh_table_context.marker()+fresh_numeric_context.marker()+fresh_event_years.marker()+rest
        path.write_text(text, encoding='utf-8')
        (manager.output/'report.md').write_text(text, encoding='utf-8')
        return path
    def call(client, role, *args, **kwargs):
        token = MODEL_ROLE.set(role)
        try:
            return original_call(client, role, *args, **kwargs)
        finally:
            MODEL_ROLE.reset(token)
    def numeric(text, selected):
        clean = list(text)
        for proof in date_proofs(text, selected):
            start, end = proof['span']
            clean[start:end] = ' '*(end-start)
        return original_numeric(fresh_event_years.masked(''.join(clean), selected), selected)
    def specialist(manager, role, feedback=None):
        if feedback is not None:
            return correct(manager, role, feedback)
        if role in manager.results:
            raise roles.RoleError('Fresh specialist initial generation was already performed.')
        original_specialist(manager, role)
        findings = audit(manager, role)
        roles.write_json(manager.output/(role.lower().replace(' ', '_')+'_initial_validation.json'),
                         {'version': VERSION, 'findings': findings,
                          'field_feedback': feedback_fields(manager, role, findings)})
        if findings:
            correct(manager, role, findings)
    def prepare(client, batches):
        batches = list(batches)
        if len(batches) > 2:
            raise roles.RoleError('Fresh semantic plan exceeds two batches; no checks were discarded.')
        return original_prepare(client, batches)
    with ExitStack() as stack:
        for obj, key, value in [(claims, 'financial_numeric_literals', numeric),
                                (roles, 'financial_numeric_literals', numeric),
                                (team.TeamManager, 'specialist', specialist),
                                (team.TeamManager, 'finish', finish),
                                (team.TeamManager, 'compile_report', compile_report),
                                (team.NodeClient, 'call', call),
                                (team.NodeClient, 'prepare_verifier_batches', prepare)]:
            stack.enter_context(patch.object(obj, key, value))
        yield


def supervised(command, *, seconds=900, popen=subprocess.Popen):
    """Hard parent deadline includes provider hangs and deterministic stages."""
    started = time.monotonic()
    if seconds <= 5:
        print('Error: Fresh Standard Run deadline exhausted before worker launch.', flush=True)
        return 1
    folder = []
    with popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
               encoding='utf-8', errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as worker:
        def output():
            for line in worker.stdout:
                if line.startswith('Desk folder: '):
                    folder[:] = [Path(line.removeprefix('Desk folder: ').strip())]
                print(line, end='', flush=True)
        reader = threading.Thread(target=output, daemon=True)
        reader.start()
        try:
            return worker.wait(timeout=max(.01, seconds-(time.monotonic()-started)-10))
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait(timeout=5)
            reader.join(timeout=1)
            if folder and folder[0].is_dir():
                manifest = folder[0]/'desk_manifest.json'
                try:
                    completed = manifest.is_file() and json.loads(manifest.read_text(encoding='utf-8')).get('status') == 'completed'
                except (ValueError, OSError):
                    completed = False
                if not completed:
                    roles.write_json(folder[0]/'fresh_execution_timeout.json',
                        {'version': VERSION, 'error': 'Whole-run deadline exhausted', 'status': 'FAILED'})
            print('Error: Fresh Standard Run exceeded its whole-run deadline; saved stages retained.', flush=True)
            return 1
        finally:
            reader.join(timeout=1)


def main(*, started=None):
    if '--bounded-worker' not in sys.argv:
        started = time.monotonic() if started is None else started
        return supervised([sys.executable, '-B', '-u', str(Path(__file__).with_name('fresh_research_context.py')),
                           '--bounded-worker', *sys.argv[1:]], seconds=
                          900-(time.monotonic()-started))
    sys.argv.remove('--bounded-worker')
    import one_desk
    with installed(), session():
        return one_desk.main()
