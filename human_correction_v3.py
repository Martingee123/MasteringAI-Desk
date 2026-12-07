"""Field-scoped human correction candidates for saved REVIEW_REQUIRED runs.

Preparing a candidate is local and does not confer approval. Fresh Manager,
independent Verifier, Worksheet, Numeric Hook and final assembly remain required.
"""
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil

import human_correction as hc
from live_run import atomic_create

SCHEMA = 'team9.human-candidate.v3'
HISTORY = 'original_attempt'


def sha_bytes(value):
    return hashlib.sha256(value).hexdigest()


def _units(outputs, manager):
    import research_roles as roles
    findings = hc.read(manager.output/'review_final.json').get('checks', {})
    result = []
    owner_for_part = roles.OWNERS
    for role, output in outputs.items():
        if role not in manager.supplied or not isinstance(output, dict):
            continue
        for part, blocks in output.get('sections', {}).items():
            if not findings.get(part, {}).get('passed', False):
                for index, block in enumerate(blocks):
                    result.append({'unit_id':f'section:{role}:{part}:{index}', 'role':role,
                        'label':f'{part} — claim {index+1}', 'kind':'claim',
                        'value':{'text':block.get('text',''),'evidence_ids':copy.deepcopy(block.get('evidence_ids',[]))}})
        insight = output.get('insight')
        if isinstance(insight, dict) and not findings.get(insight.get('part'),{}).get('passed',False):
            result.append({'unit_id':f'insight:{role}', 'role':role,
                'label':f'{insight.get("part", "Insight")} — Insight', 'kind':'insight',
                'value':copy.deepcopy(insight)})
        if role == roles.ADVISOR and not findings.get(roles.PARTS[4],{}).get('passed',False):
            for field in ('thesis','reason'):
                result.append({'unit_id':f'advisor:{field}', 'role':role,
                    'label':f'Investment Recommendation — {field.title()}', 'kind':'advisor_pair',
                    'value':{'text':output.get(field,''),'evidence_ids':copy.deepcopy(output.get(field+'_evidence_ids',[]))}})
    return result


def _is_course_v2(folder):
    folder = Path(folder)
    if (folder/'source_context_contract.json').is_file():
        return True
    coord = folder/'fresh_coordinator.json'
    if coord.is_file():
        try:
            return hc.read(coord).get('version') == 'team9.course-workflow.v2'
        except (OSError, ValueError, TypeError):
            return False
    return False


def correction_workspace(folder):
    """Return blocked field units, blocking findings and eligible scoped evidence."""
    folder = Path(folder).resolve()
    if not (folder/'review_required_manifest.json').is_file():
        raise ValueError('Only a saved REVIEW_REQUIRED run can be corrected.')
    manager = hc.source_state(folder)
    outputs = hc.read(folder/'role_outputs.json')
    checks = hc.read(folder/'review_final.json').get('checks', {})
    units = _units(outputs, manager)
    for unit in units:
        supplied = manager.supplied[unit['role']]
        part = (unit['value'].get('part') if unit['kind'] == 'insight'
                else unit['unit_id'].split(':', 3)[2] if unit['kind'] == 'claim'
                else 'Investment Recommendation')
        unit['findings'] = list(checks.get(part, {}).get('issues', []))
        unit['evidence'] = [{'id':key,'excerpt':str(row.get('text',row.get('statement',row.get('label',row.get('value','')))))[:500]}
                            for key,row in sorted(supplied.items())]
    return {'status':'REVIEW_REQUIRED','candidate_schema':SCHEMA,'units':units}


def _apply(outputs, unit, value):
    import research_roles as roles
    role, kind = unit['role'], unit['kind']
    if kind == 'claim':
        _, owner, part, index = unit['unit_id'].split(':',3)
        if owner != role or roles.OWNERS.get(part) != role or not index.isdigit():
            raise ValueError('Correction field is not owned by this specialist.')
        blocks = outputs[role]['sections'].get(part,[])
        if int(index) >= len(blocks):
            raise ValueError('Correction field no longer matches the saved claim.')
        blocks[int(index)] = value
    elif kind == 'insight':
        if unit['unit_id'] != f'insight:{role}' or not isinstance(value,dict):
            raise ValueError('Insight correction must be one atomic object.')
        outputs[role]['insight'] = value
    elif kind == 'advisor_pair':
        field = unit['unit_id'].removeprefix('advisor:')
        if role != roles.ADVISOR or field not in {'thesis','reason'}:
            raise ValueError('Advisor correction field is not authorized.')
        outputs[role][field] = value['text']
        outputs[role][field+'_evidence_ids'] = value['evidence_ids']
    else:
        raise ValueError('Unknown correction unit.')


def _validate_outputs(outputs, manager, edited_roles):
    import research_roles as roles
    from contextlib import ExitStack
    from insight_contract import insight_locations, opening_paragraph, role_insight_audit, role_sections
    course_v2 = _is_course_v2(manager.output)
    release = manager.output/'earnings_release.txt'
    opening = opening_paragraph(release.read_text(encoding='utf-8') if release.is_file() else '')
    with ExitStack() as stack:
        if course_v2:
            import course_evidence as evidence
            import course_workflow as workflow
            stack.enter_context(workflow.installed())
            source_texts = {s['file']: (manager.output/s['file']).read_text(encoding='utf-8')
                            for s in manager.sources.values() if (manager.output/s['file']).is_file()}
            token = evidence.SOURCE_TEXTS.set(source_texts)
            stack.callback(evidence.SOURCE_TEXTS.reset, token)
        fake = type('M', (), {'results': outputs})()
        for role in edited_roles:
            supplied = manager.supplied[role]
            parts = list(outputs[role].get('sections',{}))
            schema = manager.specialist_schema(role, supplied, parts)
            authored = {k: v for k, v in outputs[role].items() if k not in ('cited_evidence', 'evidence_sources')}
            try:
                roles.validate_shape(authored, schema)
            except roles.RoleError as exc:
                raise ValueError(str(exc)) from None
            issues = roles.validate_content(role, authored, supplied)
            extra, _ = role_insight_audit(role_sections(outputs[role]), supplied, opening,
                                          insight_locations(roles.PARTS, roles.OWNERS)[role],
                                          extra_text=[outputs[role].get(k, '') for k in ('thesis', 'reason')])
            for part, items in extra.items():
                issues.setdefault(part, []).extend(items)
            if course_v2:
                import course_workflow as workflow
                dups = workflow.duplicate_insight_errors(fake, role)
                if dups:
                    issues.setdefault(insight_locations(roles.PARTS, roles.OWNERS)[role], []).extend(dups)
            failures = [f'{part}: {issue}' for part,rows in issues.items() for issue in rows]
            if failures:
                raise ValueError('Correction fails existing deterministic evidence checks: '+'; '.join(failures[:12]))


def _copy_evidence(original, candidate, manager):
    inventory = hc.inventory(original)
    filenames = {row.get('file') for row in manager.catalog.sources.values() if row.get('file')}
    keep = {'run.json','company.json','companyfacts.json','submissions.json','filings.json','filing_history.json',
            'filing_time.json','facts.json','input_facts.json','metrics.json','financial_health.json',
            'additional_calculations.json','market_price.json','reader_snapshot.json','evidence_catalog.json',
            'role_evidence_scopes.json','release_lines.json','peers.json','registry.json','seven_steps_input.json',
            'seven_steps_output.json','investment_advisor.txt','spinoff_factors.txt','spinoff_worksheet.txt'}
    for name in inventory:
        if name.startswith('sec_sources/') or name in keep or name in filenames or name.startswith('step_') and name.endswith(('_input.json','_output.json')):
            source, target = original/name, candidate/name
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,target)
    # The candidate receives current verifier instructions; historical instructions
    # and all responses remain sealed in original_attempt.
    (candidate/'verifier_persona.txt').write_bytes((Path(hc.__file__).parent/'roles/verifier.txt').read_bytes())


def prepare_candidate(folder, edits, reviewer, reason, *, output_root=None, authorization_acknowledged=False):
    """Create one isolated candidate from human-edited atomic units; no API calls."""
    from review_required_report import validate_diagnostic
    folder = Path(folder).resolve()
    if not isinstance(reviewer,str) or not reviewer.strip() or not isinstance(reason,str) or not reason.strip():
        raise ValueError('A named human reviewer and correction reason are required.')
    if authorization_acknowledged is not True:
        raise ValueError('Explicit human authorization of the selected edits is required.')
    if not isinstance(edits,list) or not edits:
        raise ValueError('At least one explicitly edited field is required.')
    root = Path(output_root or folder.parent).resolve()
    if folder == root or not folder.is_relative_to(root):
        raise ValueError('Saved source run is outside the configured run root.')
    validate_diagnostic(folder/'review_required_report.md',root,hc.read(folder/'run.json')['company']['ticker'])
    manager = hc.source_state(folder)
    original_outputs = hc.read(folder/'role_outputs.json')
    units = {unit['unit_id']:unit for unit in _units(original_outputs,manager)}
    if len({item.get('unit_id') for item in edits if isinstance(item,dict)}) != len(edits):
        raise ValueError('Correction units must be unique and field-scoped.')
    changed = copy.deepcopy(original_outputs)
    before_after=[]
    edited_roles=set()
    for edit in edits:
        if set(edit) != {'unit_id','value'} or edit['unit_id'] not in units:
            raise ValueError('Correction references an unavailable or unauthorized field.')
        unit=units[edit['unit_id']]
        old=unit['value']; new=edit['value']
        if unit['kind'] in {'claim','advisor_pair'}:
            if not isinstance(new,dict) or set(new)!={'text','evidence_ids'} or not isinstance(new['text'],str) or not isinstance(new['evidence_ids'],list):
                raise ValueError('Claim text and evidence IDs must be corrected atomically.')
        elif unit['kind']=='insight':
            if not isinstance(new,dict) or set(new)!={'part','text','evidence_ids'} or not isinstance(new['text'],str) or not isinstance(new['evidence_ids'],list):
                raise ValueError('Insight text and evidence IDs must be corrected atomically.')
        if new==old:
            raise ValueError('Correction must change the selected field.')
        allowed=set(manager.supplied[unit['role']])
        ids=new.get('evidence_ids',[])
        if not ids or len(ids)!=len(set(ids)) or any(ref not in allowed for ref in ids):
            raise ValueError('Evidence IDs must be selected from the role-scoped saved catalog.')
        _apply(changed,unit,new)
        edited_roles.add(unit['role'])
        before_after.append({'unit_id':unit['unit_id'],'role':unit['role'],'kind':unit['kind'],
            'before_sha256':hc.text_hash(json.dumps(old,sort_keys=True,ensure_ascii=False,separators=(',',':'))),
            'after_sha256':hc.text_hash(json.dumps(new,sort_keys=True,ensure_ascii=False,separators=(',',':'))),
            'evidence_ids':list(ids)})
    _validate_outputs(changed,manager,edited_roles)
    for role in edited_roles:
        authored = {k: v for k, v in changed[role].items() if k not in ('cited_evidence', 'evidence_sources')}
        changed[role] = manager.enrich(role, authored)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    candidate=root/f'{folder.name}_human_candidate_{stamp}'
    if candidate.exists():
        raise FileExistsError('Candidate directory already exists; no overwrite is permitted.')
    candidate.mkdir(parents=True,exist_ok=False)
    shutil.copytree(folder,candidate/HISTORY)
    if hc.inventory(candidate/HISTORY)!=hc.inventory(folder):
        raise ValueError('Original run snapshot differs after candidate copy.')
    _copy_evidence(folder,candidate,manager)
    hc.atomic_create(candidate/'role_outputs.json',changed)
    auth={'schema':SCHEMA,'reviewer':reviewer.strip(),'reason':reason.strip(),
          'authorization_acknowledged':True,
          'authorized_at':datetime.now(timezone.utc).isoformat(),'source_run':str(folder),
          'source_inventory':hc.inventory(folder),'edits':before_after,
          'validation_results':{'schema_valid':True,'deterministic_evidence_valid':True,
                                'contract':'team9.course-workflow.v2' if _is_course_v2(folder) else 'legacy'}}
    hc.atomic_create(candidate/'human_correction_manifest.json',auth)
    manifest={'schema':SCHEMA,'source_run':str(folder),'source_inventory':auth['source_inventory'],
        'historical_snapshot':HISTORY,'candidate_inventory':hc.inventory(candidate),
        'prepared_at':datetime.now(timezone.utc).isoformat(),'approval':'NOT_ESTABLISHED'}
    hc.atomic_create(candidate/'human_candidate_manifest.json',manifest)
    validate_candidate(candidate)
    return candidate


def validate_candidate_v3(candidate):
    candidate=Path(candidate).resolve(); auth=hc.read(candidate/'human_correction_manifest.json')
    manifest=hc.read(candidate/'human_candidate_manifest.json'); original=Path(auth['source_run']).resolve()
    if (auth.get('schema')!=SCHEMA or auth.get('authorization_acknowledged') is not True
            or manifest.get('schema')!=SCHEMA
            or hc.inventory(original)!=auth['source_inventory']
            or hc.inventory(candidate/HISTORY)!=auth['source_inventory']
            or manifest.get('source_inventory')!=auth['source_inventory']
            or manifest.get('approval')!='NOT_ESTABLISHED'):
        raise ValueError('Human correction provenance or original history changed.')
    manager=hc.source_state(candidate/HISTORY)
    base=hc.read(candidate/HISTORY/'role_outputs.json'); expected=copy.deepcopy(base); units={u['unit_id']:u for u in _units(base,manager)}
    edited_roles = set()
    for edit in auth['edits']:
        unit=units.get(edit['unit_id'])
        if not unit or unit['role']!=edit['role']:
            raise ValueError('Candidate edit no longer binds to the original field.')
        # Reconstruct the intended value from the candidate and verify every
        # edit hash before applying it to the sealed original output.
        current=copy.deepcopy(hc.read(candidate/'role_outputs.json'))
        value=_unit_value(current,unit)
        digest=hc.text_hash(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')))
        if digest!=edit['after_sha256']:
            raise ValueError('Human-edited claim or evidence selection changed after preparation.')
        _apply(expected,unit,value)
        edited_roles.add(unit['role'])
    for role in edited_roles:
        authored = {k: v for k, v in expected[role].items() if k not in ('cited_evidence', 'evidence_sources')}
        expected[role] = manager.enrich(role, authored)
    if hc.read(candidate/'role_outputs.json')!=expected:
        raise ValueError('Candidate contains an unauthorized extra edit.')
    _validate_outputs(expected,manager,edited_roles)
    for name,digest in manifest['candidate_inventory'].items():
        path=(candidate/name).resolve()
        if not path.is_relative_to(candidate) or not path.is_file() or hc.sha(path)!=digest:
            # Mutable workflow outputs are allowed only after the candidate is
            # explicitly marked as under fresh review; the initial candidate is immutable here.
            if name not in {'human_candidate_manifest.json'}:
                raise ValueError('Candidate evidence changed: '+name)
    return manifest


validate_candidate = validate_candidate_v3


def _unit_value(outputs,unit):
    if unit['kind']=='claim':
        _,role,part,index=unit['unit_id'].split(':',3);return outputs[role]['sections'][part][int(index)]
    if unit['kind']=='insight':return outputs[unit['role']]['insight']
    field=unit['unit_id'].split(':',1)[1];result=outputs[unit['role']]
    return {'text':result[field],'evidence_ids':result[field+'_evidence_ids']}


def estimate_revalidation_budget(candidate):
    """Offline model-request estimate before executing live revalidation."""
    candidate = Path(candidate).resolve()
    validate_candidate_v3(candidate)
    outputs = hc.read(candidate/'role_outputs.json')
    claims = sum(len(rows) for out in outputs.values() for rows in out.get('sections', {}).values()) + 3 + 1
    verifier_batches = 2 if _is_course_v2(candidate/HISTORY) else 1
    return {
        'candidate': str(candidate),
        'specialist_calls': 0,
        'qualitative_review_calls': 1,
        'semantic_verifier_calls': verifier_batches,
        'worksheet_calls': 1,
        'total_estimated_calls': 1 + verifier_batches + 1,
        'authored_claims_to_verify': claims,
        'budget_maximum': 11,
        'authorization_required': True,
    }
