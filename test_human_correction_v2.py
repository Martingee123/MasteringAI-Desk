"""Fictional v2 lineage through real production gates; no live issuer is edited."""
from contextlib import redirect_stdout
import copy
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import human_correction as hc
import human_correction_v2 as v2
import test_human_correction as v1tests
import one_desk
from qualitative_review import require_saved_review
from test_one_desk_end_to_end import CLAIM, TICKER


class SharedEvidenceServices(v1tests.CorrectionServices):
    """Like VEEV, Research sections already select both Insight source records."""
    def model(self, url, **kwargs):
        reply = super().model(url, **kwargs)
        envelope = json.loads(kwargs['json']['messages'][1]['content'])
        props = envelope['expected_output']['properties']
        if 'insight' in props and 'recommendation' not in props and 'calculator_requests' not in props:
            body = reply.json()
            result = json.loads(body['choices'][0]['message']['content'])
            if isinstance(result.get('insight'),dict):
                ref = result['insight']['evidence_ids'][0]
                for blocks in result['sections'].values():
                    for block in blocks:
                        if ref not in block['evidence_ids']:block['evidence_ids'].append(ref)
                body['choices'][0]['message']['content'] = json.dumps(result)
                from test_one_desk_end_to_end import response
                return response(url,body)
        return reply


class TwoInsightCorrectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(v1tests,'CorrectionServices',SharedEvidenceServices):
            v1tests.HumanCorrectionTests.setUpClass()
        cls.saved = v1tests.HumanCorrectionTests.saved

    @classmethod
    def tearDownClass(cls):
        v1tests.HumanCorrectionTests.tearDownClass()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.original, self.base = self.root/'original', self.root/'v1'
        shutil.copytree(self.saved.folder,self.original)
        self.original_before = hc.inventory(self.original)
        auth = self.root/'v1_auth.json'
        refs = hc.block(hc.read(self.original/'role_outputs.json'))['evidence_ids']
        hc.authorize(self.original, CLAIM, 'Fictional Reviewer', 'Remove unsupported forecast.', refs,auth,confirm=True)
        hc.prepare(auth,self.base)
        self.service = self.saved.services
        self.service.reject_review = False
        self.service.mode = 'semantic'
        with patch('requests.post',side_effect=self.service.model),redirect_stdout(io.StringIO()):
            with self.assertRaises(ValueError):hc.review_and_verify(self.base,'fictional-key')
        self.before = hc.inventory(self.base)
        self.auth, self.candidate = self.root/'v2_auth.json',self.root/'v2'
        self.proposal = self.root/'proposal.json'
        self.write_proposal()

    def tearDown(self):
        self.assertEqual(hc.inventory(self.original),self.original_before)
        self.temp.cleanup()

    def write_proposal(self):
        outputs = hc.read(self.base/'role_outputs.json')
        catalog = hc.read(self.base/'evidence_catalog.json')['evidence']
        scopes = hc.read(self.base/'role_evidence_scopes.json')
        edits=[]
        for role in v2.ROLES:
            old=outputs[role]['insight']
            ref=(next(k for k in scopes[role] if catalog[k].get('text')==CLAIM)
                 if role=='Research Analyst' else old['evidence_ids'][0])
            row=catalog[ref]
            text=(CLAIM if role=='Research Analyst' else row['text'].replace('was','amounted to'))
            new={**old,'text':f'Insight: {text} [10-K.txt, line {row["line"]}].','evidence_ids':[ref]}
            edits.append({'role':role,'field':'insight','original_object':old,'proposed_object':new,
                          'original_object_sha256':v2.object_hash(old),'proposed_object_sha256':v2.object_hash(new),
                          'original_text_sha256':hc.text_hash(old['text']),'proposed_text_sha256':hc.text_hash(new['text']),
                          'source_record':row,'context_lines':[row['line']]})
        proposal={'status':'PROPOSAL_ONLY_NOT_AUTHORIZED','human_reviewer':None,'authorization':None,
                  'base_candidate':str(self.base),'base_manifest_sha256':hc.sha(self.base/hc.MANIFEST),
                  'edits':edits,'semantic_approval':False}
        self.proposal.write_text(json.dumps(proposal),encoding='utf-8')

    def authorize(self, **kwargs):
        args={'base':self.base,'proposal_file':self.proposal,'reviewer':'Fictional Human',
              'reason':'Correct exactly two sourced Insights.','output':self.auth,'confirm':True}
        args.update(kwargs)
        return v2.authorize_v2(**args)

    def prepared(self):
        self.authorize()
        return v2.prepare_v2(self.auth,self.candidate)

    def review(self, mode='valid'):
        self.service.mode=mode
        self.service.reject_review=(mode=='qualitative')
        with patch('requests.post',side_effect=self.service.model),redirect_stdout(io.StringIO()):
            return hc.review_and_verify(self.candidate,'fictional-key')

    def test_exact_two_edits_archive_complete_history_and_keep_counters(self):
        self.prepared()
        self.assertEqual(hc.inventory(self.candidate/hc.HISTORY),self.before)
        expected=hc.read(self.base/'role_outputs.json')
        for edit in hc.read(self.proposal)['edits']:
            expected[edit['role']]['insight']=edit['proposed_object']
        self.assertEqual(hc.read(self.candidate/'role_outputs.json'),expected)
        self.assertEqual(hc.read(self.candidate/hc.MANIFEST)['specialist_history'],hc.read(self.base/hc.MANIFEST)['specialist_history'])
        self.assertEqual(hc.inventory(self.base),self.before)
        for name in ('review_final.json','human_review_binding.json','verified_report.md','verification_marks.json','verifier_output.json','desk_manifest.json'):
            self.assertFalse((self.candidate/name).exists(),name)
        with self.assertRaises((ValueError,OSError)):require_saved_review(self.candidate)

    def test_confirmation_reviewer_reason_and_per_edit_hashes_required(self):
        for change in ({'confirm':False},{'reviewer':''},{'reason':''}):
            with self.subTest(change=change),self.assertRaises(ValueError):self.authorize(**change)
        self.authorize()
        original=hc.read(self.auth)
        for key,value in [('authorized',False),('reviewer',''),('original_text_sha256','0'*64),('proposed_text_sha256','0'*64),('field','reason')]:
            auth=copy.deepcopy(original)
            auth['edits'][0][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):v2.validate_authorization_v2(auth)

    def test_wrong_period_unsupported_amount_and_citation_line_rejected(self):
        original=hc.read(self.proposal)
        for change in ('period','year','amount','citation'):
            plan=copy.deepcopy(original)
            edit=plan['edits'][1]
            new=edit['proposed_object']
            if change=='period':new['text']=new['text'].replace('Annual','Quarterly')
            elif change=='year':new['text']=new['text'].replace('2025','2028')
            elif change=='amount':new['text']=new['text'].replace('24 million','999 million')
            else:new['text']=new['text'].replace('line '+str(edit['source_record']['line']),'line 99999')
            edit['proposed_object_sha256']=v2.object_hash(new)
            edit['proposed_text_sha256']=hc.text_hash(new['text'])
            self.proposal.write_text(json.dumps(plan),encoding='utf-8')
            with self.subTest(change=change),self.assertRaises(ValueError):self.authorize()
        self.assertFalse(self.auth.exists())

    def test_third_edit_wrong_owner_and_unbound_source_rejected(self):
        original=hc.read(self.proposal)
        for change in ('third','owner','source'):
            plan=copy.deepcopy(original)
            if change=='third':plan['edits'].append(copy.deepcopy(plan['edits'][0]))
            elif change=='owner':plan['edits'][0]['role']='Financial Analyst'
            else:plan['edits'][0]['source_record']['line']=99999
            self.proposal.write_text(json.dumps(plan),encoding='utf-8')
            with self.subTest(change=change),self.assertRaises(ValueError):self.authorize()

    def test_authorization_reuse_copy_and_v2_chaining_forbidden(self):
        self.prepared()
        with self.assertRaises(FileExistsError):v2.prepare_v2(self.auth,self.root/'another')
        copied=self.root/'copied_auth.json';shutil.copyfile(self.auth,copied)
        with self.assertRaises(ValueError):v2.prepare_v2(copied,self.root/'another')
        with self.assertRaises(ValueError):v2.failed_predecessor(self.candidate)
        refs=hc.block(hc.read(self.candidate/'role_outputs.json'))['evidence_ids']
        with self.assertRaises(ValueError):hc.authorize(self.candidate,CLAIM,'Human','Again',refs,self.root/'v1_again.json',confirm=True)

    def test_unauthorized_third_output_edit_and_reset_counters_rejected(self):
        self.prepared()
        path=self.candidate/hc.MANIFEST
        manifest=hc.read(path)
        bad=copy.deepcopy(manifest);bad['specialist_history']['Research Analyst']=0
        path.write_text(json.dumps(bad),encoding='utf-8')
        with self.assertRaises(ValueError):hc.validate_candidate(self.candidate)
        path.write_text(json.dumps(manifest),encoding='utf-8')
        outputs=hc.read(self.candidate/'role_outputs.json');outputs['Investment Advisor']['recommendation']='Buy'
        (self.candidate/'role_outputs.json').write_text(json.dumps(outputs),encoding='utf-8')
        with self.assertRaises(ValueError):hc.validate_candidate(self.candidate)

    def test_missing_and_altered_archived_history_rejected(self):
        self.prepared()
        path=self.candidate/hc.HISTORY/'verifier_semantic_results.json'
        original=path.read_bytes();path.write_bytes(original+b' ')
        with self.assertRaises(ValueError):hc.validate_candidate(self.candidate)
        path.unlink()
        with self.assertRaises(ValueError):hc.validate_candidate(self.candidate)

    def test_predecessor_changes_after_authorization_rejected(self):
        self.authorize()
        path=self.base/'verification_marks.json';original=path.read_bytes()
        path.write_bytes(original+b' ')
        try:
            with self.assertRaises(ValueError):v2.prepare_v2(self.auth,self.candidate)
            self.assertFalse(self.candidate.exists())
        finally:path.write_bytes(original)

    def test_predecessor_node_response_must_match_saved_batch_response(self):
        path=self.base/'verifier_1_output.json';original=path.read_bytes()
        changed=hc.read(path)
        first=next(iter(changed['checks']))
        changed['checks'][first]['supported']=True
        path.write_text(json.dumps(changed),encoding='utf-8')
        try:
            with self.assertRaises(ValueError):self.authorize()
            self.assertFalse(self.auth.exists())
        finally:path.write_bytes(original)

    def test_copied_old_approval_cannot_publish_or_start_another_review(self):
        self.prepared()
        for name in ('review_final.json','human_review_binding.json'):
            shutil.copyfile(self.base/name,self.candidate/name)
        with self.assertRaises((ValueError,OSError)):require_saved_review(self.candidate)
        with self.assertRaises(FileExistsError):self.review()
        with self.assertRaises((ValueError,OSError)):one_desk.continuation_prerequisites(self.candidate)

    def test_negative_semantic_decision_blocks_continuation(self):
        self.prepared()
        with self.assertRaises(ValueError):self.review('semantic')
        with self.assertRaises((ValueError,OSError)):one_desk.continuation_prerequisites(self.candidate)
        self.assertFalse((self.candidate/'desk_manifest.json').exists())
        with self.assertRaises(FileExistsError):self.review()

    def test_fresh_manager_rejection_stays_diagnostic(self):
        self.prepared()
        result=self.review('qualitative')
        self.assertEqual(result.name,'review_required_report.md')
        self.assertFalse((self.candidate/'verified_report.md').exists())

    def test_old_semantic_results_cannot_replace_fresh_candidate_results(self):
        self.prepared();self.review()
        shutil.copyfile(self.base/'verifier_semantic_results.json',self.candidate/'verifier_semantic_results.json')
        with self.assertRaises((ValueError,OSError)):one_desk.continuation_prerequisites(self.candidate)

    def test_worksheet_rejection_still_blocks_publication(self):
        self.prepared();self.review();self.service.mode='worksheet'
        with patch('requests.post',side_effect=self.service.model),redirect_stdout(io.StringIO()):
            with self.assertRaises(one_desk.PartFailure):
                one_desk.continue_run(self.candidate,settings={'API_KEY':'fictional-key'})
        self.assertFalse((self.candidate/'desk_manifest.json').exists())

    def test_stale_verifier_persona_blocks_before_model_execution(self):
        self.prepared()
        before=len(self.service.model_calls)
        # A changed active snapshot fails its base hash before any model call.
        with (self.candidate/'verifier_persona.txt').open('ab') as handle:handle.write(b' altered')
        with self.assertRaises(ValueError):self.review()
        self.assertEqual(len(self.service.model_calls),before)

    def test_valid_fictional_v2_runs_all_existing_completion_gates_and_gui(self):
        self.prepared()
        sec,lseg=len(self.service.http_calls),len(self.service.lseg_calls)
        self.review()
        hc.validate_candidate(self.candidate,require_review=True)
        self.assertFalse((self.candidate/'desk_manifest.json').exists())
        with patch('requests.post',side_effect=self.service.model),redirect_stdout(io.StringIO()):
            final=one_desk.continue_run(self.candidate,settings={'API_KEY':'fictional-key'})
        self.assertEqual(hc.read(self.candidate/'desk_manifest.json')['status'],'completed')
        from agent_team_ui import validate_completed_run
        validate_completed_run(final,self.root,TICKER)
        self.assertEqual((len(self.service.http_calls),len(self.service.lseg_calls)),(sec,lseg))
        self.assertEqual(hc.inventory(self.base),self.before)


class SavedV2ContractTests(unittest.TestCase):
    def test_actual_veev_plan_read_only_preflight(self):
        root=Path(__file__).parent
        base=root/'runs/desk/VEEV_human_candidate_20261204T173156Z'
        plan=root/'diagnostics/VEEV_semantic_target_repair_insight_plan/proposal.json'
        if not base.exists() or not plan.exists():self.skipTest('Saved VEEV contract unavailable')
        before=hc.inventory(base)
        _,manager=v2.failed_predecessor(base)
        bindings=v2.validate_proposal(hc.read(plan),base,manager)
        self.assertEqual([(b['role'],b['line']) for b in bindings],
                         [('Research Analyst',24),('Investment Advisor',27)])
        self.assertEqual(hc.inventory(base),before)

    def test_completed_nvda_verification_and_manifest_remain_compatible(self):
        root=Path(__file__).parent
        folder=root/'runs/desk/NVDA_2026-12-03_12-40-51_629123'
        if not folder.exists():self.skipTest('Saved NVDA contract unavailable')
        from desk_continuation import validate_verification
        before=hc.inventory(folder)
        validate_verification(folder)
        for name,digest in hc.read(folder/'desk_manifest.json')['evidence'].items():
            self.assertEqual(hc.sha(folder/name),digest)
        self.assertEqual(hc.inventory(folder),before)


if __name__=='__main__':unittest.main()
