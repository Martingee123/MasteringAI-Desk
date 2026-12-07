"""Exactly two explicitly authorized Insight objects over one failed v1 candidate.

No transport or automatic authorization. v1 chaining remains prohibited. A v2
candidate cannot be used as another predecessor. Preparation is not approval.
"""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil

import human_correction as hc
from live_run import atomic_bytes, atomic_create

SCHEMA = 'team9.human-authorization.v2'
CANDIDATE_SCHEMA = 'team9.human-candidate.v2'
ROLES = ('Research Analyst', 'Investment Advisor')


def object_hash(value):
    return hc.text_hash(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False))


def failed_predecessor(base):
    """Validate a real v1 review/negative semantic attempt without re-executing it."""
    from desk_verifier import (load_verifier_sources, semantic_targets,
                               validate_semantic_response)
    from desk_continuation import validate_semantic_context
    from qualitative_review import require_review
    base = Path(base).resolve()
    if hc.read(base/hc.MANIFEST)['schema'] != 'team9.human-candidate.v1':
        raise ValueError('v2 requires exactly one v1 predecessor; further chaining is forbidden.')
    manifest = hc.validate_candidate(base, require_review=True)
    require_review(hc.read(base/'review_final.json'))
    if (base/'desk_manifest.json').exists() or list((base/'live_references').glob('verified_report_*.json')):
        raise ValueError('Predecessor must be failed independent verification, not approved publication.')
    snapshot = hc.read(base/'verifier_input.json')
    if load_verifier_sources(base) != snapshot:
        raise ValueError('Predecessor verification input differs from its saved sources.')
    codes = hc.read(base/'verifier_code_checks.json')
    plan = hc.read(base/'verifier_semantic_batches.json')
    aggregate = hc.read(base/'verifier_semantic_results.json')
    required = plan['expected_ids']
    if aggregate.get('complete') is not True or set(aggregate['checks']) != set(required):
        raise ValueError('Predecessor semantic history is incomplete.')
    semantic = {c['id']: c for c in codes if c.get('semantic')}
    if plan['aliases'] != aggregate['aliases'] or set(plan['aliases']) != set(semantic):
        raise ValueError('Predecessor semantic aliases differ from its checks.')
    if set(plan['aliases'].values()) != set(required):
        raise ValueError('Predecessor semantic target coverage differs.')
    targets = semantic_targets([semantic[key] for key in required])
    validate_semantic_response({'checks': aggregate['checks']}, required, targets)
    returned = {}
    check_fields = ('id','original','mark','reason','file','quote','candidate_quote',
                    'period','definition','semantic','quoted_input','source_binding','calculation_context')
    for number, batch in enumerate(plan['batches'], 1):
        request = hc.read(base/f'verifier_semantic_batch_{number:03d}_input.json')
        response = hc.read(base/f'verifier_semantic_batch_{number:03d}_output.json')
        ids = batch['expected_ids']
        expected_checks = [{key:semantic[check_id][key] for key in check_fields if key in semantic[check_id]}
                           for check_id in ids]
        if (batch['batch'] != number
                or hc.read(base/f'verifier_{number}_input.json') != request
                or hc.read(base/f'verifier_{number}_output.json') != response
                or hc.read(base/f'verifier_{number}_instructions.json') !=
                   {'instructions':(base/'verifier_persona.txt').read_text(encoding='utf-8')}
                or request['expected_output']['properties']['checks']['required'] != ids
                or json.loads(request['task'].split('Code checks: ',1)[1]) != expected_checks):
            raise ValueError('Predecessor request/response, instructions or target provenance differs.')
        validate_semantic_context(request['context'], snapshot, has_checks=bool(ids))
        validate_semantic_response(response, ids, targets)
        if set(ids) & set(returned):
            raise ValueError('Duplicate predecessor semantic decision.')
        returned.update(response['checks'])
    if returned != aggregate['checks'] or all(c['supported'] for c in returned.values()):
        raise ValueError('Predecessor must preserve a complete negative semantic attempt.')
    marks = hc.read(base/'verification_marks.json')
    if hc.read(base/'verifier_output.json') != {'verified_report': 'verified_report.md', 'marks': marks}:
        raise ValueError('Predecessor verification result differs from saved marks.')
    if len(marks) != len(codes):
        raise ValueError('Predecessor verification marks are incomplete.')
    for code, mark in zip(codes, marks):
        if code['id'] != mark['id']:
            raise ValueError('Predecessor verification IDs differ.')
        if code.get('semantic'):
            result = returned[plan['aliases'][code['id']]]
            expected = 'correct' if code['mark'] == 'correct' and result['supported'] else 'unsupported'
            if mark['mark'] != expected or mark.get('semantic_reason') != result['reason']:
                raise ValueError('Predecessor semantic mark differs from its assigned response.')
        elif mark != code:
            raise ValueError('Predecessor deterministic check changed.')
    manager = hc.candidate_manager(base, None)
    return manifest, manager


def period_guard(claim, lines, line):
    """Reject explicit annual/quarterly contradictions; no semantic certification."""
    def label(text):
        lower = text.casefold()
        ordinal = re.search(r'\b(first|second|third|fourth)\s+quarter\b', lower)
        if ordinal:
            return 'quarter', ordinal[1]
        if re.search(r'\b(?:quarterly|quarter)\b', lower):
            return 'quarter', None
        if re.search(r'\b(?:annual|fiscal year|full.year)\b', lower):
            return 'year', None
        return None
    wanted = label(claim)
    if wanted:
        # Stop at the nearest period-bearing line, never borrow an annual
        # heading following quarterly guidance or a different source section.
        available = next((label(text) for text in reversed(lines[:line]) if label(text)), None)
        if available is None or wanted[0] != available[0] or (wanted[1] and wanted[1] != available[1]):
            raise ValueError('Insight reporting period contradicts its cited source context.')


def validate_proposal(proposal, base, manager):
    from insight_contract import insight_errors, parse_insight, opening_paragraph, part_insight_audit
    import research_roles as roles
    base = Path(base).resolve()
    fields = {'status', 'human_reviewer', 'authorization', 'base_candidate',
              'base_manifest_sha256', 'edits', 'semantic_approval'}
    if (set(proposal) != fields or proposal['status'] != 'PROPOSAL_ONLY_NOT_AUTHORIZED'
            or proposal['human_reviewer'] is not None or proposal['authorization'] is not None
            or proposal['semantic_approval'] is not False
            or Path(proposal['base_candidate']).resolve() != base
            or proposal['base_manifest_sha256'] != hc.sha(base/hc.MANIFEST)):
        raise ValueError('Proposal identity or predecessor hash mismatch.')
    edits = proposal['edits']
    if not isinstance(edits, list) or len(edits) != 2 or [e.get('role') for e in edits] != list(ROLES):
        raise ValueError('Exactly the Research and Advisor Insight edits are required, in that order.')
    expected_fields = {'role','field','original_object','proposed_object','original_object_sha256',
                       'proposed_object_sha256','original_text_sha256','proposed_text_sha256',
                       'source_record','context_lines'}
    bindings = []
    for edit in edits:
        role = edit['role']
        old, new = edit['original_object'], edit['proposed_object']
        if (set(edit) != expected_fields or edit['field'] != 'insight'
                or set(old) != {'part','text','evidence_ids'} or set(new) != set(old)
                or old != manager.results[role].get('insight') or old == new
                or new['part'] != old['part'] or roles.OWNERS.get(new['part']) != role
                or new['part'] != [part for part in roles.PARTS if roles.OWNERS[part] == role][-1]):
            raise ValueError('Unauthorized field, section ownership or original Insight mismatch.')
        for prefix, obj in (('original',old), ('proposed',new)):
            if (object_hash(obj) != edit[prefix+'_object_sha256']
                    or hc.text_hash(obj['text']) != edit[prefix+'_text_sha256']):
                raise ValueError('Insight object or exact text hash mismatch.')
        refs = new['evidence_ids']
        supplied = manager.supplied[role]
        if not isinstance(refs, list) or len(refs) != 1 or refs[0] not in supplied:
            raise ValueError('Insight citation is missing or outside the original role scope.')
        record = supplied[refs[0]]
        if record != edit['source_record'] or record.get('kind') != 'text':
            raise ValueError('Proposed source record differs from the scoped SEC evidence.')
        source = manager.catalog.sources[record['source_id']]
        filename, line = source['file'], record['line']
        path = (base/filename).resolve()
        if not path.is_relative_to(base) or not path.is_file():
            raise ValueError('Insight source filename or source hash is invalid.')
        lines = path.read_text(encoding='utf-8').splitlines()
        # EvidenceCatalog hashes the source identity plus normalized lines,
        # separately from the byte-level file hash bound by authorization.
        if hc.text_hash(record['source_id']+'\n'+'\n'.join(lines)) != source['text_sha256']:
            raise ValueError('Insight catalog source hash differs from its saved lines.')
        if not isinstance(line, int) or not 0 < line <= len(lines) or lines[line-1] != record['text']:
            raise ValueError('Insight source line differs from its saved evidence.')
        context = edit['context_lines']
        if (not isinstance(context, list) or not context or len(context) != len(set(context))
                or line not in context or any(type(n) is not int or not 0 < n <= line for n in context)):
            raise ValueError('Invalid Insight context line references.')
        block = {'text':new['text'], 'evidence_ids':refs}
        if insight_errors(block, supplied):
            raise ValueError('Proposed Insight fails citation or financial-figure checks.')
        parsed = parse_insight(new['text'])
        from desk_verifier import context_spans, normalized, SemanticResponseError
        from semantic_evidence import EvidenceSelector
        from semantic_batches import blocks
        selector = EvidenceSelector({'saved_filing_texts':{filename:'\n'.join(lines)},'saved_facts':{}},
                                    '', {filename:blocks(lines,filing=True)}, normalized, SemanticResponseError)
        selected = selector.source_context({'id':'v2 Insight'},filename,{line-1})
        if not set(n-1 for n in context).issubset(selected):
            raise ValueError('Proposed context is not attached to its exact cited source line.')
        bounded = [lines[n] for n in sorted(selected) if n < line]
        if any(not span['supported'] for span in context_spans(parsed['claim'],'\n'.join(bounded))):
            raise ValueError('Insight period, date or identifier is absent from its bound context.')
        period_guard(parsed['claim'], bounded, len(bounded))
        opening = opening_paragraph((base/'earnings_release.txt').read_text(encoding='utf-8'))
        if part_insight_audit([block], supplied, opening)[0]:
            raise ValueError('Proposed Insight fails mandatory Insight requirements.')
        proposed_result = copy.deepcopy(manager.results[role])
        proposed_result['insight'] = copy.deepcopy(new)
        enriched = manager.enrich(role, proposed_result)
        if any(enriched.get(key) != manager.results[role].get(key)
               for key in ('cited_evidence','evidence_sources')):
            raise ValueError('Insight edit would require an unauthorized attached-evidence closure change.')
        bindings.append({'role':role, 'field_path':f'role_outputs.json["{role}"].insight',
                         'filename':filename, 'line':line, 'evidence_ids':refs,
                         'source_sha256':hc.sha(path),
                         'context':[{'line':n,'text':lines[n-1]} for n in context]})
    return bindings


def validate_authorization_v2(auth):
    fields = {'schema','authorized','reviewer','authorized_at','reason','predecessor_run',
              'predecessor_inventory','predecessor_manifest_sha256','predecessor_authorization_sha256',
              'proposal','proposal_sha256','edits','authorization_path'}
    if set(auth) != fields or auth['schema'] != SCHEMA or auth['authorized'] is not True:
        raise ValueError('Explicit v2 authorization is missing or malformed.')
    if any(not isinstance(auth[k],str) or not auth[k].strip() for k in ('reviewer','reason')):
        raise ValueError('A named human reviewer and correction reason are required.')
    stamp = datetime.fromisoformat(auth['authorized_at'])
    if stamp.tzinfo is None or stamp > datetime.now(timezone.utc):
        raise ValueError('Invalid authorization timestamp.')
    base = Path(auth['predecessor_run']).resolve()
    if (hc.inventory(base) != auth['predecessor_inventory']
            or hc.sha(base/hc.MANIFEST) != auth['predecessor_manifest_sha256']
            or hc.sha(base/hc.AUTH) != auth['predecessor_authorization_sha256']
            or object_hash(auth['proposal']) != auth['proposal_sha256']):
        raise ValueError('Predecessor history or proposed correction hashes changed.')
    manifest, manager = failed_predecessor(base)
    bindings = validate_proposal(auth['proposal'], base, manager)
    expected = [{**copy.deepcopy(edit), 'binding':binding, 'reviewer':auth['reviewer'],
                 'authorized':True, 'reason':auth['reason']}
                for edit,binding in zip(auth['proposal']['edits'],bindings)]
    if auth['edits'] != expected:
        raise ValueError('Exact per-edit authorization, source binding or reviewer mismatch.')
    return manifest, manager


def authorize_v2(base, proposal_file, reviewer, reason, output, *, confirm=False):
    if not confirm:
        raise ValueError('New explicit human authorization requires --confirm.')
    base, output = Path(base).resolve(), Path(output).resolve()
    if output.is_relative_to(base) or output.is_relative_to(Path(hc.read(base/hc.AUTH)['original_run'])):
        raise ValueError('Authorization must be outside both predecessor and original evidence.')
    _, manager = failed_predecessor(base)
    proposal = hc.read(proposal_file)
    bindings = validate_proposal(proposal, base, manager)
    auth = {'schema':SCHEMA, 'authorized':True, 'reviewer':reviewer,
            'authorized_at':datetime.now(timezone.utc).isoformat(), 'reason':reason,
            'predecessor_run':str(base), 'predecessor_inventory':hc.inventory(base),
            'predecessor_manifest_sha256':hc.sha(base/hc.MANIFEST),
            'predecessor_authorization_sha256':hc.sha(base/hc.AUTH),
            'authorization_path':str(output),
            'proposal':proposal, 'proposal_sha256':object_hash(proposal),
            'edits':[{**copy.deepcopy(edit), 'binding':binding, 'reviewer':reviewer,
                      'authorized':True, 'reason':reason}
                     for edit,binding in zip(proposal['edits'],bindings)]}
    validate_authorization_v2(auth)
    atomic_create(output, auth)
    return output


def prepare_v2(authorization, candidate):
    authorization, candidate = Path(authorization).resolve(), Path(candidate).resolve()
    auth = hc.read(authorization)
    if str(authorization) != auth.get('authorization_path'):
        raise ValueError('Authorization cannot be copied to a new path for reuse.')
    predecessor, manager = validate_authorization_v2(auth)
    base = Path(auth['predecessor_run']).resolve()
    original = Path(hc.read(base/hc.AUTH)['original_run']).resolve()
    if (candidate.exists() or candidate.is_relative_to(base) or base.is_relative_to(candidate)
            or candidate.is_relative_to(original) or original.is_relative_to(candidate)
            or authorization.is_relative_to(candidate)):
        raise ValueError('v2 candidate must be a new isolated sibling directory.')
    application = {'authorization_sha256':hc.sha(authorization), 'candidate':str(candidate),
                   'started_at':datetime.now(timezone.utc).isoformat()}
    atomic_create(authorization.with_name(authorization.name+'.application.json'), application)
    candidate.mkdir(parents=True, exist_ok=False)
    atomic_bytes(candidate/hc.AUTH, authorization.read_bytes())
    atomic_create(candidate/'human_authorization_application.json', application)
    shutil.copytree(base, candidate/hc.HISTORY)
    if hc.inventory(candidate/hc.HISTORY) != auth['predecessor_inventory']:
        raise ValueError('Predecessor archive differs from the authorized inventory.')
    # Positive allowlist: no review, verifier, worksheet, hook, manifest or live
    # reference from the predecessor can become a current approval artifact.
    root_history = candidate/hc.HISTORY/hc.HISTORY
    source_files = {source['file'] for source in manager.catalog.sources.values() if source.get('file')}
    for name in hc.inventory(root_history):
        if '/' in name and name.split('/')[0] != 'sec_sources':
            continue
        if (name.split('/')[0] != 'sec_sources' and
                not (name in source_files or name in {
                    '10-K.html','10-Q.html','8-K.html','earnings_release.html',
                    'investment_advisor.txt','spinoff_factors.txt','spinoff_worksheet.txt',
                    'run.json','company.json','companyfacts.json','submissions.json','filings.json',
                    'filing_history.json','filing_time.json','facts.json','input_facts.json',
                    'metrics.json','financial_health.json','additional_calculations.json',
                    'market_price.json','reader_snapshot.json','evidence_catalog.json',
                    'role_evidence_scopes.json','release_lines.json','peers.json','registry.json',
                    'seven_steps_input.json','seven_steps_output.json'} or
                    re.fullmatch(r'step_[1-7]_(?:input|output)\.json',name))):
            continue
        source, target = root_history/name, candidate/name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source,target)
    outputs = copy.deepcopy(manager.results)
    for edit in auth['edits']:
        outputs[edit['role']]['insight'] = copy.deepcopy(edit['proposed_object'])
    atomic_create(candidate/'role_outputs.json', outputs)
    # New verification needs its own current instruction snapshot. The failed
    # predecessor's persona remains archived, never substituted as a new verdict.
    atomic_bytes(candidate/'verifier_persona.txt', (Path(hc.__file__).parent/'roles/verifier.txt').read_bytes())
    manifest = {'schema':CANDIDATE_SCHEMA, 'applied_at':datetime.now(timezone.utc).isoformat(),
                'purpose':'Two explicitly authorized Insights; no review or publication approval.',
                'authorization_sha256':hc.sha(candidate/hc.AUTH), 'source_run':str(base),
                'original_inventory':auth['predecessor_inventory'],
                'specialist_history':predecessor['specialist_history'],
                'base_inventory':hc.inventory(candidate)}
    atomic_create(candidate/hc.MANIFEST,manifest)
    hc.validate_candidate(candidate)
    return candidate


def validate_candidate_v2(folder):
    folder = Path(folder).resolve()
    manifest, auth = hc.read(folder/hc.MANIFEST), hc.read(folder/hc.AUTH)
    predecessor, manager = validate_authorization_v2(auth)
    if (manifest['schema'] != CANDIDATE_SCHEMA or manifest['source_run'] != auth['predecessor_run']
            or manifest['authorization_sha256'] != hc.sha(folder/hc.AUTH)
            or manifest['original_inventory'] != auth['predecessor_inventory']
            or hc.inventory(folder/hc.HISTORY) != auth['predecessor_inventory']
            or manifest['specialist_history'] != predecessor['specialist_history']):
        raise ValueError('v2 predecessor history, specialist counts or authorization changed.')
    application = hc.read(folder/'human_authorization_application.json')
    issued = Path(auth['authorization_path'])
    if (not issued.is_file() or issued.read_bytes() != (folder/hc.AUTH).read_bytes()
            or hc.read(issued.with_name(issued.name+'.application.json')) != application):
        raise ValueError('Original v2 authorization or its single-use receipt changed.')
    if (application['authorization_sha256'] != hc.sha(folder/hc.AUTH)
            or application['candidate'] != str(folder)
            or not datetime.fromisoformat(auth['authorized_at']) <= datetime.fromisoformat(application['started_at']) <= datetime.fromisoformat(manifest['applied_at'])):
        raise ValueError('v2 authorization application record is inconsistent.')
    for name,digest in manifest['base_inventory'].items():
        path = (folder/name).resolve()
        if not path.is_relative_to(folder) or not path.is_file() or hc.sha(path) != digest:
            raise ValueError('v2 candidate base evidence changed: '+name)
    expected = copy.deepcopy(manager.results)
    for edit in auth['edits']:
        expected[edit['role']]['insight'] = edit['proposed_object']
    if hc.read(folder/'role_outputs.json') != expected:
        raise ValueError('Unauthorized third edit or unapproved Insight change.')
    for role in manager.results:
        if role != 'Strategy Manager' and list(folder.glob(role.lower().replace(' ','_')+'_[0-9]*_*.json')):
            raise ValueError('v2 cannot reset or regenerate specialists.')
    return manifest
