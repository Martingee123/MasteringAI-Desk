"""Explicit local human authorization, isolated candidates, unchanged review gates.

authorize/prepare are offline. review is an explicit model-using command; it
never calls specialists or collects SEC/LSEG data. Use One Desk continuation
only after successful candidate verification. A named local attestation is not
cryptographic proof of a person's identity.
"""
import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil

from live_run import atomic_create, atomic_bytes

MANIFEST = 'human_correction_manifest.json'
AUTH = 'human_authorization.json'
HISTORY = 'original_attempt'
ROLE = 'Investment Advisor'
SECTION = 'Future Developments and Strategic Recommendations'
FIELD = 'sections["Future Developments and Strategic Recommendations"][0].text'


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def text_hash(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def inventory(folder):
    result = {}
    for p in Path(folder).rglob('*'):
        if p.is_symlink():
            raise ValueError('Linked evidence is not permitted.')
        if p.is_file():
            result[p.relative_to(folder).as_posix()] = sha(p)
    return result


def block(outputs):
    return outputs[ROLE]['sections'][SECTION][0]


def source_state(folder):
    """Validate original diagnostic/source contracts and reconstruct role scopes."""
    from agent_team import TeamManager
    from review_required_report import validate_diagnostic
    from market_price_provenance import validate_record
    from desk_verifier import Verifier, load_verifier_sources
    from desk_continuation import child
    folder = Path(folder)
    outputs = read(folder/'role_outputs.json')
    ticker = read(folder/'run.json')['company']['ticker']
    validate_diagnostic(folder/'review_required_report.md', folder.parent, ticker)
    validate_record(folder, required=True)
    if read(folder/'seven_steps_output.json')['steps'] != list(range(1, 8)):
        raise ValueError('Incomplete saved deterministic steps.')
    for path in (folder/'sec_sources').glob('*.json'):
        meta = read(path)
        if (sha(path.with_suffix('.bin')) != meta['sha256'] or
                path.stem != hashlib.sha256(meta['url'].encode()).hexdigest()):
            raise ValueError('Invalid archived SEC source hash or URL.')
    manager = TeamManager(folder, None)
    extra = read(folder/'additional_calculations.json') if (folder/'additional_calculations.json').exists() else {}
    for key, row in extra.items():
        if key.startswith('extra.'):
            manager.catalog.add_calculation(key, row)
    snapshot = read(folder/'evidence_catalog.json')
    for key, row in snapshot['evidence'].items():
        if manager.catalog.records.get(key) != row:
            raise ValueError('Saved evidence differs from reconstructed deterministic records: '+key)
    if manager.catalog.sources != snapshot['sources']:
        raise ValueError('Saved source catalog differs from reconstructed provenance.')
    sources = load_verifier_sources(folder)
    verifier = Verifier(None)
    for key, row in snapshot['evidence'].items():
        if row['kind'] not in {'xbrl_fact', 'calculation'}:
            continue
        if row['kind'] == 'calculation' and row.get('value') is None:
            from claim_validation import numeric_record_errors
            if numeric_record_errors(key, snapshot['evidence']):
                raise ValueError('Invalid unavailable calculation provenance: '+key)
            continue  # Preserve N/A; never certify it as a numerical value.
        shallow = copy.deepcopy(row)
        shallow['references'] = []
        manager.catalog.records[key] = shallow
        try:
            visible = '\n'.join(manager.catalog.render(key))
        finally:
            manager.catalog.records[key] = row
        payload = {'id': key, 'record': row, 'source': snapshot['sources'][row['source_id']],
                   'inputs': {ref: snapshot['evidence'][ref] for ref in row.get('references', [])}}
        _, checks = verifier.check_record(payload, visible, sources)
        if not checks or any(c['mark'] != 'correct' or c.get('semantic') for c in checks):
            raise ValueError('Unvalidated deterministic evidence: '+key)
    scopes = read(folder/'role_evidence_scopes.json')
    manager.results = copy.deepcopy(outputs)
    for role, ids in scopes.items():
        if any(key not in snapshot['evidence'] for key in ids):
            raise ValueError('Saved role scope contains unavailable evidence.')
        manager.supplied[role] = manager.catalog.select(ids)
    # Resolve catalog source files as local children, never arbitrary paths.
    for source in snapshot['sources'].values():
        if source.get('form') and source.get('text_sha256'):
            child(folder, source['file'])
    return manager


def validate_authorization(auth, original):
    from claim_validation import claim_errors
    original = Path(original).resolve()
    if (original/MANIFEST).exists() or (original/AUTH).exists():
        raise ValueError('Human candidates cannot be chained to reset correction history.')
    fields = {'schema', 'authorized', 'reviewer', 'authorized_at', 'reason', 'original_run',
              'original_inventory', 'role', 'field', 'original_claim_sha256',
              'replacement_text', 'replacement_sha256', 'source_references'}
    if set(auth) != fields or auth['schema'] != 'team9.human-authorization.v1' or auth['authorized'] is not True:
        raise ValueError('Explicit human authorization is missing or malformed.')
    if any(not isinstance(auth[k], str) or not auth[k].strip() for k in ('reviewer', 'reason', 'replacement_text')):
        raise ValueError('A named reviewer, reason and replacement are required.')
    stamp = datetime.fromisoformat(auth['authorized_at'])
    if stamp.tzinfo is None or stamp > datetime.now(timezone.utc):
        raise ValueError('Authorization must be recorded with a valid past timezone-aware time.')
    if auth['role'] != ROLE or auth['field'] != FIELD:
        raise ValueError('Only the designated Advisor paragraph may be edited.')
    if Path(auth['original_run']).resolve() != original or inventory(original) != auth['original_inventory']:
        raise ValueError('Original evidence inventory or location changed after authorization.')
    manager = source_state(original)
    old = block(manager.results)
    if text_hash(old['text']) != auth['original_claim_sha256'] or text_hash(auth['replacement_text']) != auth['replacement_sha256']:
        raise ValueError('Authorized claim/replacement hash mismatch.')
    refs = auth['source_references']
    if not refs or not isinstance(refs, list) or len(refs) != len(set(refs)) or refs != old['evidence_ids']:
        raise ValueError('Explicit unchanged paragraph citations are required.')
    if any(ref not in manager.supplied[ROLE] for ref in refs):
        raise ValueError('Correction references evidence outside the original Advisor scope.')
    if claim_errors(auth['replacement_text'], refs, manager.supplied[ROLE]):
        raise ValueError('Correction fails deterministic claim validation.')
    return manager


def authorize(original, replacement, reviewer, reason, refs, output, *, confirm=False):
    if not confirm:
        raise ValueError('Human authorization requires the explicit --confirm flag.')
    original = Path(original).resolve()
    old = block(read(original/'role_outputs.json'))
    auth = {'schema': 'team9.human-authorization.v1', 'authorized': True,
            'reviewer': reviewer, 'authorized_at': datetime.now(timezone.utc).isoformat(),
            'reason': reason, 'original_run': str(original), 'original_inventory': inventory(original),
            'role': ROLE, 'field': FIELD, 'original_claim_sha256': text_hash(old['text']),
            'replacement_text': replacement, 'replacement_sha256': text_hash(replacement),
            'source_references': list(refs)}
    destination = Path(output).resolve()
    if destination.is_relative_to(original):
        raise ValueError('Authorization must be recorded outside original evidence.')
    validate_authorization(auth, original)
    atomic_create(destination, auth)
    return destination


def prepare(authorization, candidate):
    authorization = Path(authorization).resolve()
    auth = read(authorization)
    original, candidate = Path(auth['original_run']).resolve(), Path(candidate).resolve()
    manager = validate_authorization(auth, original)
    if (candidate.exists() or candidate.is_relative_to(original) or original.is_relative_to(candidate)
            or authorization.is_relative_to(candidate)):
        raise ValueError('Candidate must be a fresh separate folder.')
    application = {'authorization_sha256': sha(authorization), 'candidate': str(candidate),
                   'started_at': datetime.now(timezone.utc).isoformat()}
    # A failed application remains recorded; a second candidate needs a new
    # explicit human attestation, not silent reuse of the same authorization.
    atomic_create(authorization.with_name(authorization.name+'.application.json'), application)
    candidate.mkdir(parents=True, exist_ok=False)
    # Record the already-issued authorization before copying/applying anything.
    atomic_bytes(candidate/AUTH, authorization.read_bytes())
    atomic_create(candidate/'human_authorization_application.json', application)
    shutil.copytree(original, candidate/HISTORY)
    if inventory(candidate/HISTORY) != auth['original_inventory']:
        raise ValueError('Original snapshot copy differs from authorized evidence.')
    # Copy data/resources only; approvals, model responses and frozen outputs
    # remain intact under original_attempt, never as candidate approvals.
    excluded = {'view.json', 'role_outputs.json', 'compiled_report.md', 'report.md',
                'review_initial.json', 'review_final.json', 'review_required_report.md',
                'review_required_findings.json', 'review_required_manifest.json'}
    for name in auth['original_inventory']:
        if ('/' in name and name.split('/')[0] not in {'sec_sources'}) or name in excluded:
            continue
        if re.match(r'(research_analyst|financial_analyst|investment_advisor|strategy_manager|verifier)_\d+_', name):
            continue
        source, target = original/name, candidate/name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    outputs = copy.deepcopy(manager.results)
    block(outputs)['text'] = auth['replacement_text']
    atomic_create(candidate/'role_outputs.json', outputs)
    manifest = {'schema': 'team9.human-candidate.v1', 'applied_at': datetime.now(timezone.utc).isoformat(),
                'purpose': 'Human-authored candidate; preparation confers no review or publication approval.',
                'authorization_sha256': sha(candidate/AUTH),
                'source_run': str(original), 'original_inventory': auth['original_inventory'],
                'base_inventory': inventory(candidate),
                'specialist_history': {role: len(list(original.glob(role.lower().replace(' ', '_')+'_*_output.json')))
                                       for role in manager.results}}
    atomic_create(candidate/MANIFEST, manifest)
    validate_candidate(candidate)
    return candidate


def candidate_manager(folder, client):
    folder = Path(folder)
    history = folder/HISTORY
    if (folder/'human_candidate_manifest.json').is_file():
        from human_correction_v3 import validate_candidate
        validate_candidate(folder)
        history = folder/HISTORY
    elif read(folder/MANIFEST)['schema'] == 'team9.human-candidate.v2':
        history = history/HISTORY  # v2 archives exactly one validated v1 predecessor.
    manager = source_state(history)
    manager.output, manager.client = folder, client
    manager.results = read(folder/'role_outputs.json')
    return manager


def validate_candidate(folder, *, require_review=False):
    """Read-only integrity and fresh-review binding, also used by publication."""
    import research_roles as roles
    folder = Path(folder).resolve()
    if (folder/'human_candidate_manifest.json').is_file():
        from human_correction_v3 import validate_candidate_v3
        result = validate_candidate_v3(folder)
        if require_review:
            validate_fresh_review(folder)
        return result
    manifest, auth = read(folder/MANIFEST), read(folder/AUTH)
    if manifest.get('schema') == 'team9.human-candidate.v2':
        from human_correction_v2 import validate_candidate_v2
        result = validate_candidate_v2(folder)
        if require_review:
            validate_fresh_review(folder)
        return result
    if manifest['schema'] != 'team9.human-candidate.v1' or sha(folder/AUTH) != manifest['authorization_sha256']:
        raise ValueError('Candidate authorization changed.')
    if datetime.fromisoformat(manifest['applied_at']) < datetime.fromisoformat(auth['authorized_at']):
        raise ValueError('Candidate predates human authorization.')
    application = read(folder/'human_authorization_application.json')
    if (application['authorization_sha256'] != sha(folder/AUTH) or
            application['candidate'] != str(folder) or
            not datetime.fromisoformat(auth['authorized_at']) <= datetime.fromisoformat(application['started_at']) <= datetime.fromisoformat(manifest['applied_at'])):
        raise ValueError('Authorization application record is inconsistent.')
    if (manifest['source_run'] != auth['original_run'] or
            manifest['original_inventory'] != auth['original_inventory'] or
            inventory(folder/HISTORY) != auth['original_inventory']):
        raise ValueError('Original candidate history changed.')
    # Validate the actual authorized original as well as the immutable copy.
    validate_authorization(auth, Path(auth['original_run']))
    for name, digest in manifest['base_inventory'].items():
        path = (folder/name).resolve()
        if not path.is_relative_to(folder) or not path.is_file() or sha(path) != digest:
            raise ValueError('Candidate base evidence changed: '+name)
    expected = read(folder/HISTORY/'role_outputs.json')
    history = {role: len(list((folder/HISTORY).glob(role.lower().replace(' ', '_')+'_*_output.json')))
               for role in expected}
    if manifest['specialist_history'] != history:
        raise ValueError('Original specialist revision history was reset or changed.')
    block(expected)['text'] = auth['replacement_text']
    if read(folder/'role_outputs.json') != expected:
        raise ValueError('Unauthorized candidate field edit.')
    for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR):
        if list(folder.glob(role.lower().replace(' ', '_')+'_[0-9]*_*.json')):
            raise ValueError('Human correction cannot add specialist calls or reset revision history.')
    if require_review:
        validate_fresh_review(folder)
    return manifest


def validate_fresh_review(folder):
    """Shared v1/v2 gate; archived decisions never approve a new candidate."""
    from contextlib import ExitStack
    import research_roles as roles
    proof = read(folder/'human_review_binding.json')
    required = {'review_final.json', 'compiled_report.md', 'view.json',
                'strategy_manager_1_input.json', 'strategy_manager_1_output.json',
                'strategy_manager_1_instructions.json'}
    if set(proof) != required:
        raise ValueError('Fresh complete candidate review is missing.')
    for name, digest in proof.items():
        if sha(folder/name) != digest:
            raise ValueError('Fresh candidate review binding changed.')
    if list(folder.glob('strategy_manager_[2-9]*_output.json')):
        raise ValueError('Candidate review may not start another automatic revision loop.')
    class SavedReview:
        def call(self, role, task, context, schema):
            request = read(folder/'strategy_manager_1_input.json')
            if role != roles.MANAGER or request != {'task': task,
                    'context': roles.compact_strategy_context(context), 'expected_output': schema}:
                raise ValueError('Review did not evaluate the complete corrected candidate.')
            answer = read(folder/'strategy_manager_1_output.json')
            roles.validate_shape(answer, schema)
            return answer
    with ExitStack() as stack:
        if (folder/'source_context_contract.json').is_file() or (folder/HISTORY/'source_context_contract.json').is_file():
            import course_evidence as evidence
            import course_workflow as workflow
            stack.enter_context(workflow.installed())
            source_texts = {p.name: p.read_text(encoding='utf-8') for p in folder.glob('*.txt')}
            token = evidence.SOURCE_TEXTS.set(source_texts)
            stack.callback(evidence.SOURCE_TEXTS.reset, token)
        manager = candidate_manager(folder, SavedReview())
        if read(folder/'strategy_manager_1_instructions.json') != {'instructions': roles.load_instructions(roles.MANAGER)}:
            raise ValueError('Candidate Manager instructions differ from current review contract.')
        if manager.review() != read(folder/'review_final.json'):
            raise ValueError('Saved approval differs from fresh deterministic candidate review.')


def review_and_verify(folder, key):
    """Explicit execution only: one full review, zero owner revisions, real Verifier."""
    from contextlib import ExitStack
    from agent_team import NodeClient
    from desk_verifier import load_verifier_sources
    from qualitative_review import review_approved
    from live_run import freeze_view, reference
    folder = Path(folder).resolve()
    validate_candidate(folder)
    if (folder/MANIFEST).is_file() and read(folder/MANIFEST)['schema'] == 'team9.human-candidate.v2' or (folder/'human_candidate_manifest.json').is_file():
        if (folder/'verifier_persona.txt').read_bytes() != (Path(__file__).parent/'roles/verifier.txt').read_bytes():
            raise ValueError('Verifier instructions changed after preparation; fresh approval cannot use a stale persona.')
    if any((folder/name).exists() for name in ('human_review_started.json', 'review_final.json', 'view.json', 'compiled_report.md')) or list(folder.glob('strategy_manager_*_input.json')):
        raise FileExistsError('Candidate already has review artifacts; refusing overwrite or another review attempt.')
    atomic_create(folder/'human_review_started.json', {'started_at': datetime.now(timezone.utc).isoformat()})
    client = NodeClient(key, folder)
    course_v2 = (folder/HISTORY/'source_context_contract.json').is_file() or (
        (folder/HISTORY/'fresh_coordinator.json').is_file()
        and read(folder/HISTORY/'fresh_coordinator.json').get('version') == 'team9.course-workflow.v2')
    with ExitStack() as stack:
        if course_v2:
            import course_evidence as evidence
            import course_workflow as workflow
            stack.enter_context(workflow.installed())
            source_texts = {p.name: p.read_text(encoding='utf-8') for p in folder.glob('*.txt')}
            token = evidence.SOURCE_TEXTS.set(source_texts)
            stack.callback(evidence.SOURCE_TEXTS.reset, token)
        import desk_verifier
        manager = candidate_manager(folder, client)
        review = manager.review()  # All five sections; deliberately never finish()/specialist().
        atomic_create(folder/'review_initial.json', review)
        atomic_create(folder/'review_final.json', review)
        freeze_view(folder, manager.results[ROLE])
        manager.compile_report(review)
        names = ('review_final.json', 'compiled_report.md', 'view.json',
                 'strategy_manager_1_input.json', 'strategy_manager_1_output.json',
                 'strategy_manager_1_instructions.json')
        atomic_create(folder/'human_review_binding.json', {name: sha(folder/name) for name in names})
        validate_candidate(folder, require_review=True)
        if not review_approved(review):
            from review_required_report import publish_diagnostic
            return publish_diagnostic(folder, manager.run['company']['ticker'])
        result = desk_verifier.Verifier(client).run(load_verifier_sources(folder), folder)
    from desk_verifier import require_verified_completion
    require_verified_completion(folder)
    reference(folder, 'verified_report', result)
    return result  # No COMPLETED status; existing One Desk continuation still required.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    a = sub.add_parser('authorize', help='Offline, explicit named human attestation')
    for flag in ('run', 'replacement-file', 'reviewer', 'reason', 'output'):
        a.add_argument('--'+flag, required=True)
    a.add_argument('--source-id', action='append', required=True)
    a.add_argument('--confirm', action='store_true')
    v2 = sub.add_parser('authorize-v2', help='Offline explicit two-Insight attestation; never prepares or runs')
    for flag in ('base', 'proposal', 'reviewer', 'reason', 'output'):
        v2.add_argument('--'+flag, required=True)
    v2.add_argument('--confirm', action='store_true')
    p2 = sub.add_parser('prepare-v2', help='Offline isolated application of a new v2 authorization')
    p2.add_argument('--authorization', required=True)
    p2.add_argument('--output', required=True)
    p = sub.add_parser('prepare', help='Offline application to a fresh isolated candidate')
    p.add_argument('--authorization', required=True); p.add_argument('--output', required=True)
    r = sub.add_parser('review', help='USES MODEL APIs: fresh complete review and independent verification')
    r.add_argument('--candidate', required=True)
    args = parser.parse_args()
    if args.command == 'authorize':
        result = authorize(args.run, Path(args.replacement_file).read_bytes().decode('utf-8'),
                           args.reviewer, args.reason, args.source_id, args.output, confirm=args.confirm)
    elif args.command == 'authorize-v2':
        from human_correction_v2 import authorize_v2
        result = authorize_v2(args.base, args.proposal, args.reviewer, args.reason,
                              args.output, confirm=args.confirm)
    elif args.command == 'prepare-v2':
        from human_correction_v2 import prepare_v2
        result = prepare_v2(args.authorization, args.output)
    elif args.command == 'prepare':
        result = prepare(args.authorization, args.output)
    else:
        from dotenv import dotenv_values
        key = (dotenv_values(Path(__file__).parent/'.env').get('API_KEY') or '').strip()
        if not key:
            raise ValueError('API_KEY is required for explicitly requested candidate review.')
        result = review_and_verify(args.candidate, key)
    print(result)


if __name__ == '__main__':
    main()
