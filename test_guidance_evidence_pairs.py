"""Guidance source-pair metadata and one-revision handoff, without live APIs."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent_team
import fresh_research_context as fresh
import research_context
import research_roles as roles
import semantic_batches
from claim_validation import claim_errors
from test_fresh_research_context import Capture, StoppedAtModelBoundary

ROOT = Path(__file__).parent
SAVED = ROOT/'runs/desk/VEEV_2026-12-04_20-30-39_319240'


def fictional():
    lines = ['Fictional Earnings Release', 'Financial Outlook:',
             'Guidance for the fiscal fourth quarter ending January 31, 2031:',
             '\u2022 Total revenues between $42 and $45 million.',
             'Guidance for the fiscal year ending January 31, 2031:',
             '\u2022 Total revenues between $140 and $145 million.']
    records = {f'text.fictional.L{n}': {'kind': 'text', 'source_id': 'fictional',
               'line': n, 'text': text} for n, text in enumerate(lines, 1)}
    return records, {'fictional': {'file': 'fictional_release.txt'}}


class GuidancePairsTests(unittest.TestCase):
    def setUp(self):
        import fresh_validation
        self.enterContext(fresh_validation.preserve())
        self.enterContext(patch.object(semantic_batches, 'CLASSIFIED_TASK', semantic_batches.CLASSIFIED_TASK))
        self.enterContext(patch.object(research_context, '_bundles', research_context._bundles))
        self.enterContext(patch.object(agent_team, 'generation_guide', agent_team.generation_guide))
        self.enterContext(patch.object(agent_team.TeamManager, 'specialist', agent_team.TeamManager.specialist))
        fresh.install()

    def saved(self):
        if not SAVED.is_dir():
            self.skipTest('Optional read-only saved VEEV contract unavailable')
        return lambda name: json.loads((SAVED/name).read_text(encoding='utf-8'))

    def test_saved_failure_reproduces_and_both_supplied_records_satisfy_existing_contract(self):
        read = self.saved()
        block = read('research_analyst_2_output.json')['sections'][roles.PARTS[1]][1]
        supplied = read('evidence_catalog.json')['evidence']
        for number in (1, 2):
            scope = read(f'research_analyst_{number}_input.json')['context']['evidence']
            self.assertTrue({'text.02c4973a1307.L30', 'text.02c4973a1307.L31'} <= scope.keys())
        before = copy.deepcopy(block)
        self.assertEqual(block['evidence_ids'], ['text.02c4973a1307.L31'])
        self.assertTrue(claim_errors(block['text'], block['evidence_ids'], supplied))
        self.assertEqual(claim_errors(block['text'], block['evidence_ids'] + ['text.02c4973a1307.L30'], supplied), [])
        self.assertEqual(block, before)

    def test_actual_production_initial_and_revision_requests_include_exact_pairs_and_feedback(self):
        read = self.saved()
        client = Capture()
        manager = agent_team.TeamManager(SAVED, client)
        with self.assertRaises(StoppedAtModelBoundary):
            manager.specialist(roles.RESEARCH)
        initial = client.context
        manager.results[roles.RESEARCH] = read('research_analyst_1_output.json')
        original = copy.deepcopy(manager.results)
        feedback = {roles.PARTS[1]: read('review_initial.json')['checks'][roles.PARTS[1]]['issues']}
        original_feedback = copy.deepcopy(feedback)
        with self.assertRaises(StoppedAtModelBoundary):
            manager.specialist(roles.RESEARCH, feedback)
        revision = client.context
        for ctx in (initial, revision):
            guide = ctx['generation_guide']
            self.assertEqual(guide['guidance_pair_rule'], fresh.PAIR_RULE)
            pairs = {(p['value_line'], p['period_line']): p for p in guide['guidance_evidence_pairs']}
            for value, period in ((31, 30), (27, 26), (28, 26)):
                pair = pairs[value, period]
                self.assertEqual(pair['value_evidence_id'], f'text.02c4973a1307.L{value}')
                self.assertEqual(pair['period_evidence_id'], f'text.02c4973a1307.L{period}')
                self.assertEqual(pair['file'], 'earnings_release.txt')
                self.assertIn(pair['value_evidence_id'], ctx['evidence'])
                self.assertIn(pair['period_evidence_id'], ctx['evidence'])
        issues = revision['revision'][roles.PARTS[1]]['issues']
        self.assertEqual(issues[:len(original_feedback[roles.PARTS[1]])], original_feedback[roles.PARTS[1]])
        self.assertTrue(any('sections["Market Positioning and Growth Outlook"][1].text' in issue
                            and 'text.02c4973a1307.L30' in issue for issue in issues))
        self.assertEqual(feedback, original_feedback)
        self.assertEqual(manager.results, original)

    def test_quarterly_annual_and_table_pairs_keep_exact_source_records(self):
        for table in (False, True):
            records, sources = fictional()
            if table:
                records['text.fictional.L4']['text'] = 'Revenue | $42-$45 million'
                records['text.fictional.L6']['text'] = 'Revenue | $140-$145 million'
            before = copy.deepcopy(records)
            pairs = fresh.guidance_pairs(records, sources)
            self.assertEqual({(p['value_line'], p['period_line']) for p in pairs}, {(4, 3), (6, 5)})
            self.assertEqual(records, before)
            self.assertEqual(claim_errors('The fiscal 2031 revenue outlook specifies a range.',
                ['text.fictional.L5', 'text.fictional.L6'], records), [])

    def test_missing_heading_record_does_not_reuse_another_period_or_global_catalog(self):
        records, sources = fictional()
        del records['text.fictional.L5']
        pairs = fresh.guidance_pairs(records, sources)
        self.assertFalse(any(p['value_line'] == 6 for p in pairs))
        self.assertEqual({p['period_line'] for p in pairs}, {3})
        del records['text.fictional.L3']
        self.assertEqual(fresh.guidance_pairs(records, sources), [])
        self.assertEqual(fresh.guidance_pairs(records, {}), [])

    def test_pairing_never_crosses_sources_or_an_unrelated_section(self):
        records, sources = fictional()
        records['text.fictional.L5']['text'] = 'Business Risks:'
        self.assertFalse(any(p['value_line'] == 6 for p in fresh.guidance_pairs(records, sources)))
        records['text.other.L4'] = {**records['text.fictional.L4'], 'source_id': 'other'}
        sources['other'] = {'file': 'other_release.txt'}
        self.assertFalse(any(p['file'] == 'other_release.txt' for p in fresh.guidance_pairs(records, sources)))

    def test_wrong_period_and_invented_amounts_still_fail(self):
        records, _ = fictional()
        self.assertTrue(claim_errors('The fiscal 2032 revenue outlook specifies a range.',
            ['text.fictional.L5', 'text.fictional.L6'], records))
        self.assertTrue(claim_errors('The fiscal 2031 revenue outlook specifies a range.',
            ['text.fictional.L3', 'text.fictional.L6'], records))
        self.assertTrue(claim_errors('Guidance is $999 million.',
            ['text.fictional.L5', 'text.fictional.L6'], records))

    def test_unsupported_comparison_is_not_approved_by_pair_metadata(self):
        import test_semantic_target_reliability as targets
        _, _, accepted = targets.SemanticTargetTests().insight(
            'Management reaffirmed the previously announced revenue outlook.',
            'Management announced its revenue outlook.', supported=False)
        self.assertFalse(accepted)

    def test_missing_period_feedback_is_bounded_to_affected_parts(self):
        from test_agent_generation_guide import GenerationGuideTests
        helper = GenerationGuideTests()
        with tempfile.TemporaryDirectory() as temp:
            manager = helper.manager(Path(temp))
            records, sources = fictional()
            manager.catalog.sources.update(sources)
            manager.supplied[roles.RESEARCH] = records
            manager.results[roles.RESEARCH] = {'sections': {
                roles.PARTS[0]: [{'text': 'The fiscal 2031 revenue outlook specifies a range.',
                                 'evidence_ids': ['text.fictional.L6']}],
                roles.PARTS[1]: [{'text': 'The fiscal 2031 revenue outlook specifies a range.',
                                 'evidence_ids': ['text.fictional.L5', 'text.fictional.L6']}]}}
            feedback = {roles.PARTS[1]: ['Unrelated existing finding.']}
            self.assertEqual(fresh.guidance_revision_feedback(manager, feedback), feedback)
            requested = {roles.PARTS[0]: ['Check period evidence.']}
            result = fresh.guidance_revision_feedback(manager, requested)
            self.assertEqual(set(result), {roles.PARTS[0]})
            self.assertIn('text.fictional.L5', result[roles.PARTS[0]][1])

    def test_real_serialized_request_has_pairs_and_preserves_hard_input_budget(self):
        self.saved()
        for overflow in (False, True):
            with self.subTest(overflow=overflow), tempfile.TemporaryDirectory() as temp:
                output = Path(temp)
                client = agent_team.NodeClient('fictional-offline-key', output)
                with patch.object(agent_team.requests, 'post', side_effect=StoppedAtModelBoundary) as transport:
                    if overflow:
                        with patch.object(agent_team, 'MODEL_INPUT_CHAR_LIMIT', 1):
                            with self.assertRaisesRegex(roles.RoleError, 'exceeds the model budget'):
                                agent_team.TeamManager(SAVED, client).specialist(roles.RESEARCH)
                        transport.assert_not_called()
                    else:
                        with self.assertRaises(StoppedAtModelBoundary):
                            agent_team.TeamManager(SAVED, client).specialist(roles.RESEARCH)
                        transport.assert_called_once()  # Intercepted: zero API requests.
                request = json.loads((output/'research_analyst_1_input.json').read_text(encoding='utf-8'))
                self.assertTrue(request['context']['generation_guide']['guidance_evidence_pairs'])


if __name__ == '__main__':
    unittest.main()
