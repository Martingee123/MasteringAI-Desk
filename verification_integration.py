"""Offline, immutable binding of an isolated pass to unchanged human-v2 claims.

This prepares continuation inputs only. It never calls a model or runs Worksheet,
Numeric Hook or final assembly. Original authorizations remain path-bound to their
original candidates; this is not another correction or a new review approval.
"""
import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import tempfile

import human_correction as hc
from live_run import atomic_create, reference

ROOT = Path(__file__).resolve().parent
MANIFEST = 'verification_integration.json'
HISTORY = 'integration_source_history'
SCHEMA = 'team9.isolated-verification-integration.v1'
# These adapters add this integration path; their old logic is not used to
# generate new semantic targets. Every other previously pinned file must match.
ADAPTERS = ('qualitative_review.py', 'one_desk.py', 'agent_team_ui.py')


def adapter_hashes():
    return {name: hc.sha(ROOT / name) for name in (*ADAPTERS, 'verification_integration.py')}


def is_verifier_file(name):
    return name.startswith('verifier_') or name in ('verified_report.md', 'verification_marks.json')


def active_sources(source_inventory):
    selected = {}
    for name, digest in source_inventory.items():
        parts = Path(name).parts
        if (len(parts) == 1 and not name.startswith('human_') and not is_verifier_file(name)
                and name not in ('desk_manifest.json', 'desk_report.md', 'report.md', 'verification_origin.json', MANIFEST)):
            selected[name] = digest
        elif parts[0] == 'sec_sources':
            selected[name] = digest
    return selected


def validate_attempt(source, attempt, *, reconstruct=False):
    """Validate real history, unchanged inputs and the actual positive response.

    Optional offline reconstruction recomputes production checks/rendering with
    the exact saved successful response. It is not a fresh semantic judgment.
    """
    from isolated_semantic_verification import BUDGET, model_contract, validate_source
    from desk_verifier import Verifier, require_verified_completion
    source, attempt = Path(source).resolve(), Path(attempt).resolve()
    prepared = hc.read(attempt / 'prepared.json')
    if (Path(prepared['source']).resolve() != source or prepared['budget'] != BUDGET
            or prepared['source_inventory'] != hc.inventory(source)
            or prepared['model_contract'] != model_contract()):
        raise ValueError('Isolated attempt source, inventory, model or budget changed.')
    if hc.read(source / hc.MANIFEST)['schema'] != 'team9.human-candidate.v2':
        raise ValueError('Integration requires the existing authorized human-v2 candidate.')
    # This validates both authorizations, exact two edits and all predecessor
    # histories using their original absolute paths, without relocating them.
    sources = validate_source(source)
    if any(hc.sha(attempt / name) != digest for name, digest in prepared['files'].items()):
        raise ValueError('Isolated prepared input hash mismatch.')
    required = {'desk_verifier.py', 'semantic_batches.py', 'semantic_evidence.py',
                'semantic_target_meaning.py', 'roles/verifier.txt'}
    if not required <= prepared['code'].keys() or any(
            hc.sha(ROOT / name) != digest for name, digest in prepared['code'].items() if name not in ADAPTERS):
        raise ValueError('Isolated verification used a stale verification contract.')
    persona = (attempt / 'verifier_persona.txt').read_text(encoding='utf-8')
    if persona != (ROOT / 'roles/verifier.txt').read_text(encoding='utf-8'):
        raise ValueError('Isolated Verifier instructions are stale.')
    if (hc.read(attempt / 'outcome.json') != {'status': 'INDEPENDENT_CHECKS_PASSED', 'publication_approved': False}
            or hc.read(attempt / 'execution_started.json') != {'nonpublishing': True}
            or hc.read(attempt / 'request_consumed.json') != {'requests_allowed': 1}):
        raise ValueError('A consumed, successful independent attempt is required.')
    results = attempt / 'results'
    require_verified_completion(results)
    codes = hc.read(results / 'verifier_code_checks.json')
    marks = hc.read(results / 'verification_marks.json')
    semantic = hc.read(results / 'verifier_semantic_results.json')
    batches = hc.read(results / 'verifier_semantic_batches.json')
    if (sources != hc.read(attempt / 'sources.json') or sources != hc.read(results / 'verifier_input.json')
            or codes != hc.read(attempt / 'preflight_code_checks.json')
            or batches != hc.read(attempt / 'preflight_batches.json')
            or len(batches['batches']) != 1
            or any(c['mark'] != 'correct' for c in codes)
            or len(codes) != len(marks)
            or hc.read(results / 'verifier_output.json') != {'verified_report': 'verified_report.md', 'marks': marks}):
        raise ValueError('Isolated checks, inputs, batch plan or result copies differ.')
    if (hc.read(attempt / 'preflight_request.json') != hc.read(results / 'verifier_1_input.json')
            or hc.read(results / 'verifier_semantic_batch_001_input.json') != hc.read(results / 'verifier_1_input.json')
            or hc.read(results / 'verifier_semantic_batch_001_output.json') != hc.read(results / 'verifier_1_output.json')
            or hc.read(results / 'verifier_1_instructions.json') != {'instructions': persona}):
        raise ValueError('Isolated request, response or persona binding differs.')
    expected_files = {'verifier_input.json', 'verifier_code_checks.json', 'verifier_semantic_batches.json',
                      'verifier_semantic_results.json', 'verifier_output.json', 'verification_marks.json',
                      'verified_report.md', 'verifier_1_input.json', 'verifier_1_output.json',
                      'verifier_1_instructions.json', 'verifier_semantic_batch_001_input.json',
                      'verifier_semantic_batch_001_output.json'}
    if set(hc.inventory(results)) != expected_files:
        raise ValueError('Unexpected isolated result artifacts or additional batches.')
    # Reproduce marks from code checks and the independently returned decisions.
    expected_marks = json.loads(json.dumps(codes))
    for row in expected_marks:
        if row.get('semantic'):
            answer = semantic['checks'][semantic['aliases'][row['id']]]
            if answer['supported'] is not True:
                raise ValueError('Unsupported semantic decision cannot be integrated.')
            row['semantic_reason'] = answer['reason']
    if expected_marks != marks:
        raise ValueError('Verification marks do not match code checks and semantic decisions.')
    if reconstruct:
        class SavedResponse:
            calls = 0
            def call(self, role, task, context, schema):
                self.calls += 1
                if (role != 'Verifier' or self.calls != 1 or hc.read(results / 'verifier_1_input.json') !=
                        {'task': task, 'context': context, 'expected_output': schema}):
                    raise ValueError('Recomputed verification request differs from the successful request.')
                return hc.read(results / 'verifier_1_output.json')
        with tempfile.TemporaryDirectory(prefix='desk_integration_audit_') as temp, redirect_stdout(io.StringIO()):
            scratch = Path(temp)
            Verifier(SavedResponse()).run(sources, scratch, instructions=persona)
            require_verified_completion(scratch)
            for name in ('verifier_code_checks.json', 'verification_marks.json', 'verifier_semantic_results.json'):
                if hc.read(scratch / name) != hc.read(results / name):
                    raise ValueError('Recomputed independent result differs: ' + name)
            if (scratch / 'verified_report.md').read_bytes() != (results / 'verified_report.md').read_bytes():
                raise ValueError('Saved verified report differs from production rendering.')
    return {'source': str(source), 'source_inventory': prepared['source_inventory'],
            'attempt': str(attempt), 'attempt_inventory': hc.inventory(attempt),
            'result_inventory': hc.inventory(results)}


def validate_review(folder):
    """Bind inherited review ONLY to identical, already reviewed claims."""
    folder = Path(folder).resolve()
    manifest = hc.read(folder / MANIFEST)
    if (manifest['schema'] != SCHEMA or manifest['candidate'] != str(folder)
            or manifest['adapter_hashes'] != adapter_hashes()):
        raise ValueError('Integration identity or adapter code changed.')
    source, attempt = Path(manifest['upstream']['source']), Path(manifest['upstream']['attempt'])
    if (folder == source or folder.is_relative_to(source) or folder.is_relative_to(attempt)
            or source.is_relative_to(folder) or attempt.is_relative_to(folder)):
        raise ValueError('Integration must be isolated from its immutable predecessors.')
    if manifest['upstream'] != validate_attempt(source, attempt):
        raise ValueError('Immutable upstream verification or history changed.')
    if hc.inventory(folder / HISTORY) != manifest['upstream']['source_inventory']:
        raise ValueError('Archived original history changed.')
    expected = active_sources(manifest['upstream']['source_inventory'])
    if manifest['active_source_files'] != expected:
        raise ValueError('Integration source projection changed.')
    for name, digest in manifest['active_files'].items():
        path = (folder / name).resolve()
        if not path.is_relative_to(folder) or not path.is_file() or hc.sha(path) != digest:
            raise ValueError('Integrated input or result changed: ' + name)
    required = {**expected, **manifest['upstream']['result_inventory'],
                'verifier_persona.txt': hc.sha(attempt / 'verifier_persona.txt')}
    if manifest['active_files'] != required:
        raise ValueError('Incomplete or altered active integration inventory.')
    if any((folder / name).exists() for name in (hc.MANIFEST, hc.AUTH, 'human_review_binding.json',
                                                'review_required_manifest.json', 'review_required_report.md')):
        raise ValueError('Integration cannot masquerade as a relocated authorization or unapproved draft.')
    return manifest


def prepare(source, attempt, output):
    from isolated_semantic_verification import offline
    from desk_continuation import validate_verification
    source, attempt, output = (Path(p).resolve() for p in (source, attempt, output))
    if output.exists() or output.parent != source.parent or output == source:
        raise ValueError('Completion candidate must be a new sibling of its source.')
    with offline():
        upstream = validate_attempt(source, attempt, reconstruct=True)
        source_files = active_sources(upstream['source_inventory'])
        output.mkdir(exist_ok=False)
        # An incomplete preparation is never executable: manifest is published last.
        shutil.copytree(source, output / HISTORY)
        for name in source_files:
            target = output / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, target)
        for name in upstream['result_inventory']:
            shutil.copyfile(attempt / 'results' / name, output / name)
        shutil.copyfile(attempt / 'verifier_persona.txt', output / 'verifier_persona.txt')
        active = {**source_files, **upstream['result_inventory'],
                  'verifier_persona.txt': hc.sha(attempt / 'verifier_persona.txt')}
        record = {'schema': SCHEMA, 'candidate': str(output), 'upstream': upstream,
                  'adapter_hashes': adapter_hashes(), 'active_source_files': source_files,
                  'active_files': active, 'purpose': 'Verified inputs only; Worksheet and final gates pending.'}
        atomic_create(output / MANIFEST, record)
        reference(output, 'verified_report', output / 'verified_report.md')
        validate_review(output)
        validate_verification(output)
        from one_desk import continuation_prerequisites
        continuation_prerequisites(output)  # Read-only; no Worksheet/transport.
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'check'))
    parser.add_argument('--source')
    parser.add_argument('--attempt')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    if args.action == 'prepare':
        if not args.source or not args.attempt:
            parser.error('prepare requires --source and --attempt')
        print(prepare(args.source, args.attempt, args.output))
    else:
        from isolated_semantic_verification import offline
        from one_desk import continuation_prerequisites
        with offline():
            continuation_prerequisites(args.output)
        print('Integration intact; mandatory downstream gates pending. No API calls.')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        raise SystemExit('Verification integration stopped: ' + type(exc).__name__) from None
