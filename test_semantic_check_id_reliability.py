"""Opaque check identity versus semantic support; all model answers are fixtures.

Historical responses are inspected unchanged, never replayed as approvals.
"""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent_team
import fresh_research_context as fresh
import research_context
import semantic_batches
from desk_verifier import (SemanticResponseError, require_verified_completion,
                           semantic_targets, validate_semantic_response)
import test_semantic_target_reliability as targets

ROOT = Path(__file__).parent


class CheckIdentityTests(unittest.TestCase):
    def setUp(self):
        import fresh_validation
        self.enterContext(fresh_validation.preserve())
        self.enterContext(patch.object(semantic_batches, 'CLASSIFIED_TASK', semantic_batches.CLASSIFIED_TASK))
        self.enterContext(patch.object(research_context, '_bundles', research_context._bundles))
        self.enterContext(patch.object(agent_team, 'generation_guide', agent_team.generation_guide))
        self.enterContext(patch.object(agent_team.TeamManager, 'specialist', agent_team.TeamManager.specialist))
        fresh.install()

    def answer(self, supported=True, reason='Fictional source supports the claim.'):
        return {'checks': {'number_37': {'supported': supported, 'reason': reason,
            'correction': None, 'target': 'number_37:context_claim:0:20:claim'}}}

    def validate(self, answer):
        return validate_semantic_response(answer, ['number_37'],
            {'number_37': 'number_37:context_claim:0:20:claim'})

    def test_correct_identity_and_supported_claim(self):
        helper = targets.SemanticTargetTests()
        _, calls, accepted = helper.insight('Reported Widget revenue amounted to USD 42 million in fiscal 2026.',
            'Widget revenue totaled USD 42 million in fiscal 2026.')
        self.assertTrue(accepted)
        self.assertIn(fresh.CHECK_ID_GUIDANCE, calls[0]['task'])
        self.assertTrue(self.validate(self.answer())['number_37']['supported'])

    def test_actual_mismatched_missing_extra_and_zero_width_keys_fail(self):
        for wrong in ('number_38', 'number_3\u200b7'):
            answer = self.answer()
            answer['checks'][wrong] = answer['checks'].pop('number_37')
            with self.subTest(wrong=wrong), self.assertRaises(SemanticResponseError):
                self.validate(answer)
        for keys in ({}, {**self.answer()['checks'], 'number_38': self.answer()['checks']['number_37']}):
            with self.assertRaises(SemanticResponseError):
                self.validate({'checks': keys})

    def test_wrong_or_zero_width_target_echo_fails_even_supported(self):
        for echo in ('number_38:context_claim:0:20:claim',
                     'number_3\u200b7:context_claim:0:20:claim'):
            answer = self.answer()
            answer['checks']['number_37']['target'] = echo
            with self.assertRaises(SemanticResponseError):
                self.validate(answer)

    def test_explanatory_zero_width_text_does_not_define_identity_or_approve_verdict(self):
        reason = 'Alleged ID number_3\u200b7 is explanatory text only.'
        for supported in (True, False):
            answer = self.answer(supported, reason)
            before = copy.deepcopy(answer)
            result = self.validate(answer)
            self.assertIs(result['number_37']['supported'], supported)
            self.assertEqual(answer, before)

    def test_negative_semantic_verdict_with_correct_identity_still_blocks_completion(self):
        answer = self.answer(False, 'Alleged mismatch number_3\u200b7.')
        self.validate(answer)
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder/'verification_marks.json').write_text(json.dumps([{'mark': 'correct'}]))
            (folder/'verifier_semantic_results.json').write_text(json.dumps({
                'complete': True, 'checks': answer['checks']}))
            with self.assertRaisesRegex(ValueError, 'unresolved numerical or semantic'):
                require_verified_completion(folder)

    def test_wrong_values_periods_and_missing_evidence_remain_unverified(self):
        helper = targets.SemanticTargetTests()
        source = 'Widget revenue totaled USD 42 million in first quarter fiscal 2026.'
        for claim in ('Widget revenue totaled USD 99 million in first quarter fiscal 2026.',
                      'Widget revenue totaled USD 42 million in second quarter fiscal 2026.',
                      'Widget revenue totaled EUR 42 billion in first quarter fiscal 2026.'):
            _, _, accepted = helper.insight(claim, source, supported=False)
            self.assertFalse(accepted)
        from desk_verifier import Verifier
        from test_insight_verifier_compatibility import SemanticFixture
        for citation in ('[invented.txt, line 1]', '[10-K.txt, line 999]'):
            with tempfile.TemporaryDirectory() as temp:
                folder = Path(temp)
                with self.assertRaises(ValueError):
                    Verifier(SemanticFixture(True)).run({
                        'compiled_report': 'Filings read: 10-K.txt\n\nInsight: Widget revenue increased. '+citation+'\n',
                        'saved_filing_texts': {'10-K.txt': source}, 'saved_facts': {}}, folder)
                    require_verified_completion(folder)

    def test_saved_veev_actual_identity_matches_and_negative_verdict_is_preserved(self):
        folder = ROOT/'runs/desk/VEEV_2026-12-04_19-31-23_053188'
        if not folder.is_dir():
            self.skipTest('Optional historical read-only fixture unavailable')
        def read(name):
            return json.loads((folder/name).read_text(encoding='utf-8'))
        checks = read('verifier_code_checks.json')
        request, response = read('verifier_1_input.json'), read('verifier_1_output.json')
        ids = request['expected_output']['properties']['checks']['required']
        validate_semantic_response(response, ids, semantic_targets(checks))
        check = next(c for c in checks if c['id'] == 'number_37')
        self.assertEqual(check['mark'], 'correct')
        self.assertFalse(response['checks']['number_37']['supported'])
        self.assertEqual(response['checks']['number_37']['target'], check['source_binding']['target']['key'])
        for name in ('verifier_1_input.json', 'verifier_1_instructions.json'):
            text = (folder/name).read_text(encoding='utf-8')
            self.assertNotIn('number_3\u200b7', text)
            self.assertNotIn('number_3\\u200b7', text)
        line = (folder/'10-K.txt').read_text(encoding='utf-8').splitlines()[775]
        self.assertEqual(check['quote'], line)
        self.assertIn('increased $449 million, of which $400 million', line)
        self.assertIn('fiscal year ended January 31, 2026', line)
        with self.assertRaises(ValueError):
            require_verified_completion(folder)

    def test_guidance_is_idempotent_and_budgeted_with_actual_batch_task(self):
        from desk_verifier import semantic_response_schema
        from model_budget import request_characters
        _, calls, _ = targets.SemanticTargetTests().insight('Results in FY2027.', 'Results in fiscal year 2027.')
        call = calls[0]
        self.assertEqual(call['task'].count(fresh.CHECK_ID_GUIDANCE), 1)
        before = semantic_batches.CLASSIFIED_TASK
        fresh.install()
        self.assertEqual(before, semantic_batches.CLASSIFIED_TASK)
        # Planning uses the modified task, before applying its hard budget.
        checks = json.loads(call['task'].split('Code checks: ', 1)[1])
        self.assertEqual(len(checks), 1)
        sources = {'saved_filing_texts': {'10-K.txt': 'Results in fiscal year 2027.'}, 'saved_facts': {}}
        from desk_verifier import semantic_request_report, normalized
        report = 'Filings read: 10-K.txt\n\nInsight: Results in FY2027. [10-K.txt, line 1]\n'
        instructions = (ROOT/'roles/verifier.txt').read_text(encoding='utf-8')
        factory = lambda ids: semantic_response_schema(ids, semantic_targets(checks))
        batches = semantic_batches.plan_batches(checks, sources, semantic_request_report(report),
            instructions, factory, normalized, SemanticResponseError)
        batch = batches[0]
        self.assertEqual(batch['input_characters'], request_characters(
            instructions, batch['task'], batch['context'], batch['schema']))
        with self.assertRaises(SemanticResponseError):
            semantic_batches.plan_batches(checks, sources, semantic_request_report(report),
                instructions, factory, normalized, SemanticResponseError,
                max_characters=batch['input_characters']-1)

    def test_actual_fresh_veev_verifier_transport_receives_guidance_without_api_call(self):
        from desk_verifier import Verifier
        folder = ROOT/'runs/desk/VEEV_2026-12-04_19-31-23_053188'
        if not folder.is_dir():
            self.skipTest('Optional historical read-only fixture unavailable')
        source = json.loads((folder/'verifier_input.json').read_text(encoding='utf-8'))
        class BoundaryReached(Exception):
            pass
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            client = agent_team.NodeClient('fictional-offline-key', output)
            with patch.object(agent_team.requests, 'post', side_effect=BoundaryReached) as transport:
                with self.assertRaises(BoundaryReached):
                    Verifier(client).run(source, output)
            transport.assert_called_once()  # Intercepted, never sent.
            body = transport.call_args.kwargs['json']
            envelope = json.loads(body['messages'][1]['content'])
            self.assertIn(fresh.CHECK_ID_GUIDANCE, envelope['task'])
            self.assertEqual(body['messages'][0]['content'], (ROOT/'roles/verifier.txt').read_text(encoding='utf-8'))
            plan = json.loads((output/'verifier_semantic_batches.json').read_text(encoding='utf-8'))
            self.assertEqual(len(plan['batches']), 1)
            self.assertEqual(len(plan['expected_ids']), 11)
            self.assertEqual(envelope, json.loads((output/'verifier_1_input.json').read_text(encoding='utf-8')))
            self.assertEqual(envelope['expected_output']['properties']['checks']['required'], plan['expected_ids'])


if __name__ == '__main__':
    unittest.main()
