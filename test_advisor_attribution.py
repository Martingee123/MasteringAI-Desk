"""Offline Advisor handoff and gate contracts, not a live-model accuracy test.

Semantic answers below are explicit fictional fixtures. No lexical approval
rule is introduced, and historical negative answers are never overwritten.
"""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import agent_team as team
import fresh_coordinator as coordinator
import fresh_research_context as fresh
import fresh_validation
import research_context
import research_roles as roles
import semantic_batches
import test_agent_generation_guide as generation
import test_semantic_target_reliability as targets


ROOT = Path(__file__).parent
GUIDANCE = (
    'Attribute management assessments explicitly. '
    'Use momentum, trend or comparative language only when the selected evidence directly supports it. '
    'Preserve its period and scope. '
    'Do not present management commentary as an independently established conclusion.'
)
SOURCE = ('Management said third-quarter results exceeded guidance, reflecting another '
          'quarter of profitable growth. Management described strong momentum across the business.')
CLAIM = 'Management described strong business momentum alongside third-quarter results exceeding guidance.'


class AdvisorAttributionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(fresh_validation.preserve())
        self.enterContext(patch.object(semantic_batches, 'CLASSIFIED_TASK', semantic_batches.CLASSIFIED_TASK))
        self.enterContext(patch.object(research_context, '_bundles', research_context._bundles))
        self.enterContext(patch.object(team, 'generation_guide', team.generation_guide))
        self.enterContext(patch.object(team.TeamManager, 'specialist', team.TeamManager.specialist))
        fresh.install()

    def manager(self, folder):
        manager = generation.GenerationGuideTests().manager(folder)
        records = {'text.fictional.L8': manager.catalog.records['text.fictional.L8']}
        records['text.fictional.L8']['text'] = SOURCE
        manager.advisor_context = Mock(return_value=(
            {'_deterministic_evidence': copy.deepcopy(records)}, records))
        response = {
            'sections': {part: [{'text': 'The supplied evidence warrants caution.',
                                'evidence_ids': ['text.fictional.L8']}]
                         for part in roles.PARTS if roles.OWNERS[part] == roles.ADVISOR},
            'limitations': [],
            'insight': {'part': roles.PARTS[-1], 'text': 'Insight: '+CLAIM+' [10-K.txt, line 8].',
                        'evidence_ids': ['text.fictional.L8']},
            'recommendation': 'Hold', 'direction': 'not computed',
            'thesis': 'Management commentary alone does not establish valuation.',
            'thesis_evidence_ids': ['text.fictional.L8'],
            'reason': 'A neutral stance reflects limited valuation support.',
            'reason_evidence_ids': ['text.fictional.L8'], 'deciding_evidence_id': None,
        }
        manager.client.call.return_value = copy.deepcopy(response)
        return manager, response

    def test_initial_and_actual_bounded_field_correction_receive_same_instruction(self):
        with tempfile.TemporaryDirectory() as temp, coordinator.session():
            manager, response = self.manager(Path(temp))
            manager.specialist(roles.ADVISOR)
            initial = manager.client.call.call_args.args[2]
            self.assertEqual(initial['generation_guide']['management_attribution'], GUIDANCE)
            original = coordinator.authored(manager.results[roles.ADVISOR])
            self.assertEqual(original, response)
            replacement = ('Insight: Management described strong momentum across the business '
                           'when discussing third-quarter results. [10-K.txt, line 8].')
            manager.client.call.return_value = {'/insight/text': replacement}
            feedback = {roles.PARTS[-1]: ['insight.text: Attribute the management assessment explicitly.']}
            self.assertTrue(coordinator.correct(manager, roles.ADVISOR, feedback))
            revision = manager.client.call.call_args.args[2]
            self.assertEqual(revision['generation_guide']['management_attribution'], GUIDANCE)
            self.assertEqual(revision['revision_edit_rules']['allowed_paths'], ['/insight/text'])
            expected = copy.deepcopy(original)
            expected['insight']['text'] = replacement
            self.assertEqual(coordinator.authored(manager.results[roles.ADVISOR]), expected)
            self.assertFalse(coordinator.correct(manager, roles.ADVISOR, feedback))
            self.assertEqual(manager.client.call.call_count, 2)

    def test_instruction_is_advisor_only_idempotent_and_does_not_change_evidence(self):
        records, sources = generation.inputs()
        before = copy.deepcopy(records)
        fresh.install()
        for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR):
            parts = [p for p in roles.PARTS if roles.OWNERS[p] == role]
            self.assertNotIn('management_attribution', team.generation_guide(role, parts, records, sources, {}))
            with coordinator.session():
                guide = team.generation_guide(role, parts, records, sources, {})
                self.assertEqual(guide.get('management_attribution'), GUIDANCE if role == roles.ADVISOR else None)
        self.assertEqual(records, before)

    def test_attributed_paraphrase_keeps_full_source_binding_and_independent_review(self):
        checks, calls, accepted = targets.SemanticTargetTests().insight(CLAIM, SOURCE)
        self.assertTrue(accepted)  # Explicit fictional positive semantic answer.
        self.assertEqual(len(calls), 1)
        self.assertTrue(all(c['semantic'] for c in checks))
        self.assertEqual(checks[0]['quote'], SOURCE)
        self.assertEqual(checks[0]['source_binding']['statement'], CLAIM)
        self.assertEqual(checks[0]['source_binding']['insight'], {'file': '10-K.txt', 'line': 1})
        # Attribution and a real source are never automatic semantic approval.
        self.assertFalse(targets.SemanticTargetTests().insight(CLAIM, SOURCE, supported=False)[2])

    def test_unsupported_momentum_comparison_forecast_and_wrong_period_still_block(self):
        source = 'Management reported third-quarter results in line with guidance.'
        for claim in (
            'Results establish continued business momentum.',
            'Management reported stronger momentum than in the prior quarter.',
            'Management confirmed the business will certainly deliver future growth.',
            'Management reported fourth-quarter results in line with guidance.',
        ):
            with self.subTest(claim=claim):
                checks, calls, accepted = targets.SemanticTargetTests().insight(claim, source, supported=False)
                self.assertFalse(accepted)
                self.assertTrue(calls)
                self.assertTrue(any(c['mark'] == 'unsupported' for c in checks))

    def test_saved_veev_negative_verdict_and_full_momentum_source_remain_intact(self):
        folder = ROOT/'runs/desk/VEEV_2026-12-04_21-54-58_751324'
        if not folder.is_dir():
            self.skipTest('Optional read-only historical fixture unavailable')
        checks = json.loads((folder/'verifier_code_checks.json').read_text(encoding='utf-8'))
        target = next(c for c in checks if c['id'] == 'number_83')
        line = (folder/'earnings_release.txt').read_text(encoding='utf-8').splitlines()[16]
        self.assertEqual(target['quote'], line)
        self.assertIn('Strong momentum across the business', line)
        result = json.loads((folder/'verifier_semantic_results.json').read_text(encoding='utf-8'))
        self.assertFalse(result['checks']['number_83']['supported'])

    def test_fresh_production_completion_saves_advisor_guidance_without_changing_other_roles(self):
        import test_fresh_coordinator as integration
        with tempfile.TemporaryDirectory() as temp, coordinator.installed():
            result = integration.CoordinatorTests().execute(Path(temp))
            if result.error:
                raise result.error
            advisor_calls = [call for call in result.services.model_calls
                             if 'recommendation' in call['expected_output']['properties']]
            self.assertEqual(len(advisor_calls), 1)
            self.assertEqual(advisor_calls[0]['context']['generation_guide']['management_attribution'], GUIDANCE)
            saved = json.loads((result.folder/'investment_advisor_1_input.json').read_text(encoding='utf-8'))
            self.assertEqual(saved['context']['generation_guide']['management_attribution'], GUIDANCE)
            manifest = json.loads((result.folder/'desk_manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['status'], 'completed')
            for call in result.services.model_calls:
                guide = call['context'].get('generation_guide')
                if guide is not None and call not in advisor_calls:
                    self.assertNotIn('management_attribution', guide)

    def test_completed_frozen_veev_and_nvda_contracts_still_validate(self):
        # The GUI saved-loader and fresh worker are separate processes in
        # production. Fresh validation mutates runtime review context, so do
        # not apply that worker's adapters to historical request reconstruction.
        for name in ('VEEV_completion_candidate_20261204T202624Z', 'NVDA_2026-12-03_12-40-51_629123'):
            if not (ROOT/'runs/desk'/name/'desk_report.md').is_file():
                self.skipTest('Optional completed historical fixture unavailable')
        script = '''
import socket
def blocked(*args, **kwargs):
    raise AssertionError('External networking blocked')
socket.socket.connect = socket.socket.connect_ex = blocked
socket.create_connection = socket.getaddrinfo = blocked
from pathlib import Path
import optimized_agent_team_ui as fast
import agent_team_ui as ui
fast.install()
root = Path('runs/desk').resolve()
for ticker, name in [('VEEV', 'VEEV_completion_candidate_20261204T202624Z'),
                     ('NVDA', 'NVDA_2026-12-03_12-40-51_629123')]:
    assert ui.validate_completed_run(root/name/'desk_report.md', root, ticker)
    print(ticker+' historical validation PASS')
'''
        result = subprocess.run([sys.executable, '-B', '-c', script], cwd=ROOT,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertIn('VEEV historical validation PASS', result.stdout)
        self.assertIn('NVDA historical validation PASS', result.stdout)


if __name__ == '__main__':
    unittest.main()
