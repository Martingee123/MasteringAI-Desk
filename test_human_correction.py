"""Fictional candidates through real review, Verifier and continuation gates."""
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
import one_desk
import research_roles as roles
from qualitative_review import require_saved_review
import test_one_desk_end_to_end as e2e
from test_one_desk_end_to_end import FictionalServices, response, CLAIM, TICKER


class CorrectionServices(FictionalServices):
    reject_review = True

    def model(self, url, **kwargs):
        envelope = json.loads(kwargs['json']['messages'][1]['content'])
        props = envelope['expected_output']['properties']
        if ('sections' in props and hc.SECTION in props['sections']['properties']
                and 'recommendation' not in props):
            # A part-only Advisor revision intentionally omits decision fields.
            self.model_calls.append(copy.deepcopy(envelope))
            previous = envelope['context']['revision'][hc.SECTION]['previous']
            result = {'sections': {hc.SECTION: previous}, 'limitations': []}
            return response(url, {'choices': [{'finish_reason': 'stop',
                             'message': {'content': json.dumps(result)}}]})
        reply = super().model(url, **kwargs)
        body = reply.json()
        result = json.loads(body['choices'][0]['message']['content'])
        if 'recommendation' in props:
            result['sections'][hc.SECTION][0]['text'] = 'Revenue will grow by 999% with guaranteed profits.'
        if 'checks' in props and 'Overview' in props['checks']['properties'] and self.reject_review:
            result['checks'][hc.SECTION].update(passed=False, issues=[{
                'code': 'unsupported_claim', 'text': 'sections["'+hc.SECTION+'"][0].text: guaranteed revenue growth is unsupported.'}])
        body['choices'][0]['message']['content'] = json.dumps(result)
        return response(url, body)


class HumanCorrectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = tempfile.TemporaryDirectory()
        with patch('test_one_desk_end_to_end.FictionalServices', CorrectionServices), redirect_stdout(io.StringIO()):
            cls.saved = e2e.ProductionEndToEndTests().execute(Path(cls.fixture.name))
        if cls.saved.error:
            raise cls.saved.error
        assert cls.saved.path.name == 'review_required_report.md'

    @classmethod
    def tearDownClass(cls):
        cls.fixture.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.original = self.root/'original'
        shutil.copytree(self.saved.folder, self.original)
        self.before = hc.inventory(self.original)
        self.auth = self.root/'authorization.json'
        self.candidate = self.root/'candidate'
        self.refs = hc.block(hc.read(self.original/'role_outputs.json'))['evidence_ids']

    def tearDown(self):
        self.assertEqual(hc.inventory(self.original), self.before)
        self.temp.cleanup()

    def authorize(self, **kwargs):
        args = dict(original=self.original, replacement=CLAIM,
                    reviewer='Fictional Reviewer', reason='Remove unsupported numeric forecast.',
                    refs=self.refs, output=self.auth, confirm=True)
        args.update(kwargs)
        return hc.authorize(**args)

    def prepared(self):
        self.authorize()
        return hc.prepare(self.auth, self.candidate)

    def review(self, *, semantic=False, reject=False):
        service = self.saved.services
        service.reject_review = reject
        service.mode = 'semantic' if semantic else 'valid'
        with patch('requests.post', side_effect=service.model), redirect_stdout(io.StringIO()):
            return hc.review_and_verify(self.candidate, 'fictional-key')

    def test_missing_authorization_name_confirm_reason_and_citations_rejected(self):
        for change in ({'reviewer': ''}, {'reason': ''}, {'refs': []}, {'confirm': False},
                       {'refs': ['text.invented.L1']}, {'replacement': 'Revenue will grow by 999%.'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.authorize(**change)
        self.assertFalse(self.candidate.exists())

    def test_hash_mismatch_wrong_field_and_stale_original_rejected(self):
        self.authorize()
        original = hc.read(self.auth)
        for key, value in (('original_claim_sha256', '0'*64), ('replacement_sha256', '0'*64),
                           ('field', 'reason'), ('authorized', False), ('source_references', []),
                           ('original_inventory', {})):
            data = copy.deepcopy(original); data[key] = value
            self.auth.write_text(json.dumps(data), encoding='utf-8')
            with self.subTest(key=key), self.assertRaises(ValueError):
                hc.prepare(self.auth, self.candidate)
        self.assertFalse(self.candidate.exists())

    def test_cli_preserves_exact_utf8_replacement_bytes(self):
        replacement = self.root/'reviewed.txt'
        raw = (CLAIM+'\r\n').encode('utf-8')
        replacement.write_bytes(raw)
        argv = ['human_correction.py', 'authorize', '--run', str(self.original),
                '--replacement-file', str(replacement), '--reviewer', 'Fictional Reviewer',
                '--reason', 'Remove unsupported forecast.', '--output', str(self.auth), '--confirm']
        for ref in self.refs:
            argv.extend(['--source-id', ref])
        with patch('sys.argv', argv), redirect_stdout(io.StringIO()):
            hc.main()
        auth = hc.read(self.auth)
        import hashlib
        self.assertEqual(auth['replacement_sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(auth['replacement_text'].encode('utf-8'), raw)

    def test_isolated_candidate_exactly_one_edit_preserves_all_history(self):
        self.prepared()
        self.assertEqual(hc.inventory(self.candidate/hc.HISTORY), self.before)
        expected = hc.read(self.original/'role_outputs.json')
        hc.block(expected)['text'] = CLAIM
        self.assertEqual(hc.read(self.candidate/'role_outputs.json'), expected)
        self.assertEqual((self.candidate/hc.AUTH).read_bytes(), self.auth.read_bytes())
        for name in ('review_final.json', 'view.json', 'compiled_report.md', 'verified_report.md'):
            self.assertFalse((self.candidate/name).exists())
        self.assertEqual(hc.read(self.candidate/hc.MANIFEST)['specialist_history'][roles.ADVISOR], 2)
        with self.assertRaises((ValueError, OSError)):
            require_saved_review(self.candidate)

    def test_unauthorized_candidate_edit_and_copied_original_approval_rejected(self):
        self.prepared()
        d = hc.read(self.candidate/'role_outputs.json')
        d[roles.ADVISOR]['recommendation'] = 'Buy'
        (self.candidate/'role_outputs.json').write_text(json.dumps(d), encoding='utf-8')
        with self.assertRaises(ValueError):
            hc.validate_candidate(self.candidate)
        shutil.copyfile(self.original/'review_final.json', self.candidate/'review_final.json')
        with self.assertRaises((ValueError, OSError)):
            require_saved_review(self.candidate)

    def test_old_approval_cannot_substitute_for_fresh_candidate_review(self):
        self.prepared()
        old = hc.read(self.original/'review_final.json')
        for check in old['checks'].values():
            check.update(passed=True, issues=[])
        (self.candidate/'review_final.json').write_text(json.dumps(old), encoding='utf-8')
        with self.assertRaises((ValueError, OSError)):
            require_saved_review(self.candidate)
        with self.assertRaises(FileExistsError):
            self.review()

    def test_revision_history_cannot_be_reset(self):
        self.prepared()
        manifest = hc.read(self.candidate/hc.MANIFEST)
        manifest['specialist_history'][roles.ADVISOR] = 0
        (self.candidate/hc.MANIFEST).write_text(json.dumps(manifest), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'history'):
            hc.validate_candidate(self.candidate)

    def test_authorization_is_single_use_and_candidate_chaining_is_rejected(self):
        self.prepared()
        with self.assertRaises(FileExistsError):
            hc.prepare(self.auth, self.root/'another_candidate')
        with self.assertRaisesRegex(ValueError, 'chained'):
            hc.authorize(self.candidate, CLAIM, 'Fictional Reviewer', 'Another edit',
                         self.refs, self.root/'another_authorization.json', confirm=True)

    def test_removing_candidate_manifest_cannot_enable_legacy_promotion(self):
        self.prepared()
        (self.candidate/hc.MANIFEST).unlink()
        with self.assertRaisesRegex(ValueError, 'manifest is missing'):
            require_saved_review(self.candidate)

    def test_technical_model_failure_remains_unfinished(self):
        self.prepared()
        import requests
        with patch('requests.post', side_effect=requests.ConnectionError('fictional secret')):
            with self.assertRaises(roles.RoleError):
                hc.review_and_verify(self.candidate, 'fictional-key')
        self.assertFalse((self.candidate/'desk_manifest.json').exists())
        self.assertFalse((self.candidate/'review_required_report.md').exists())
        self.assertEqual(hc.read(self.candidate/'strategy_manager_1_output.json')['error'], 'ConnectionError')

    def test_fresh_review_rejection_stays_diagnostic_no_specialist_calls(self):
        self.prepared()
        before = len(self.saved.services.model_calls)
        result = self.review(reject=True)
        self.assertEqual(result.name, 'review_required_report.md')
        self.assertEqual(len(self.saved.services.model_calls)-before, 1)
        self.assertFalse((self.candidate/'verified_report.md').exists())
        with self.assertRaises((ValueError, OSError)):
            require_saved_review(self.candidate)
        with self.assertRaises(FileExistsError):
            self.review()

    def test_semantic_rejection_blocks_completion(self):
        self.prepared()
        with self.assertRaises(ValueError):
            self.review(semantic=True)
        self.assertFalse((self.candidate/'desk_manifest.json').exists())
        with self.assertRaises(ValueError):
            one_desk.continuation_prerequisites(self.candidate)

    def test_unsupported_causal_replacement_cannot_bypass_semantic_gate(self):
        self.authorize(replacement='Recurring contracts guarantee future investment profits.')
        hc.prepare(self.auth, self.candidate)
        with self.assertRaises(ValueError):
            self.review(semantic=True)
        self.assertFalse((self.candidate/'desk_manifest.json').exists())
        self.assertFalse(list((self.candidate/'live_references').glob('verified_report_*.json')))

    def test_worksheet_rejection_blocks_completed_publication(self):
        self.prepared()
        self.review()
        self.saved.services.mode = 'worksheet'
        with patch('requests.post', side_effect=self.saved.services.model), redirect_stdout(io.StringIO()):
            with self.assertRaises(one_desk.PartFailure):
                one_desk.continue_run(self.candidate, settings={'API_KEY': 'fictional-key'})
        self.assertFalse((self.candidate/'desk_manifest.json').exists())

    def test_valid_candidate_real_verifier_worksheet_hooks_and_gui(self):
        self.prepared()
        before_sec = len(self.saved.services.http_calls)
        before_lseg = len(self.saved.services.lseg_calls)
        result = self.review()
        self.assertEqual(result.name, 'verified_report.md')
        self.assertEqual(set(hc.read(self.candidate/'review_final.json')['checks']), set(roles.PARTS))
        self.assertEqual(len(self.saved.services.http_calls), before_sec)
        self.assertEqual(len(self.saved.services.lseg_calls), before_lseg)
        self.assertFalse((self.candidate/'desk_manifest.json').exists())
        service = self.saved.services
        settings = {'API_KEY': 'fictional-key'}
        with patch('requests.post', side_effect=service.model), redirect_stdout(io.StringIO()):
            final = one_desk.continue_run(self.candidate, settings=settings)
        manifest = hc.read(self.candidate/'desk_manifest.json')
        self.assertEqual(manifest['status'], 'completed')
        self.assertTrue((self.candidate/manifest['worksheet']).is_file())
        self.assertEqual(final.read_bytes(), one_desk.compose(self.candidate, manifest))
        from agent_team_ui import validate_completed_run
        validate_completed_run(final, self.root, TICKER)
        # Corrupting the candidate must invalidate subsequent publication.
        with (self.candidate/'role_outputs.json').open('a', encoding='utf-8') as f:
            f.write(' ')
        with self.assertRaises(ValueError):
            require_saved_review(self.candidate)


if __name__ == '__main__':
    unittest.main()
