"""Offline tests for precise, non-approving Advisor correction guidance."""
import json
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path

import course_evidence as evidence
import course_workflow as workflow
import fresh_coordinator as bounded
import research_roles as roles


class AdvisorFeedbackPrecisionTests(unittest.TestCase):
    def setUp(self):
        self.scope = {
            'subject.revenue_growth': {
                'kind': 'calculation', 'value': 0.1633615729, 'unit': 'fraction',
                'definition': 'Annual total revenue growth; fraction.', 'inputs': [],
            },
            'subject.operating_margin': {
                'kind': 'calculation', 'value': 0.2867855429, 'unit': 'fraction',
                'definition': 'Annual operating income / annual revenue; fraction.', 'inputs': [],
            },
        }

    def test_saved_veev_feedback_is_claim_specific_and_does_not_offer_false_sources(self):
        run = Path(__file__).resolve().parent/'runs/desk/VEEV_2026-12-06_14-24-42_511655'
        request = json.loads((run/'investment_advisor_2_input.json').read_text(encoding='utf-8'))
        pack = json.loads((run/'investment_advisor_evidence_pack_d170a629772d5ce3.json').read_text(encoding='utf-8'))
        source_lines = {path.name: path.read_text(encoding='utf-8').splitlines() for path in run.glob('*.txt')}
        scope = {}
        for ref, saved in pack['records'].items():
            record = {key: value for key, value in saved.items()
                      if key not in {'evidence_id', 'record_sha256'}}
            if record.get('kind') == 'text':
                filename = record['source_id'].rsplit(':', 1)[-1]
                record['line'] = int(record['source_line'])
                record['text'] = source_lines[filename][record['line'] - 1]
            else:
                record['text'] = record.get('definition') or record.get('label') or ''
            scope[ref] = record

        manager = roles.StrategyManager(run, None)
        manager.supplied[roles.ADVISOR] = scope
        manager.results[roles.RESEARCH] = request['context']['supported_analysts'][roles.RESEARCH]
        manager.results[roles.FINANCIAL] = request['context']['supported_analysts'][roles.FINANCIAL]
        manager.results[roles.ADVISOR] = json.loads(
            (run/'investment_advisor_1_output.json').read_text(encoding='utf-8'))
        failures = {
            roles.PARTS[3]: [
                'sections["Future Developments and Strategic Recommendations"][1].text: Source mismatch.'],
            roles.PARTS[4]: [
                'reason: Numeric claim lacks matching selected source value, unit, definition, qualifier or reporting period.',
                'insight: Insight only repeats an opening earnings-release figure.'],
        }
        with tempfile.TemporaryDirectory() as tmp:
            manager.output = Path(tmp)
            for source in run.glob('*.txt'):
                shutil.copyfile(source, manager.output/source.name)
            with workflow.installed(), workflow.evidence_context(manager):
                fields = bounded.feedback_fields(manager, roles.ADVISOR, failures)

        reason = fields['/reason']
        self.assertEqual([row['evidence_id'] for row in reason['selected_target_support']],
                         ['subject.operating_margin'])
        self.assertIn('reason_evidence_ids', reason['required_correction'])
        self.assertIn('does NOT authorize numeric financial prose', reason['required_correction'])

        insight = fields['/insight/text']
        options = insight['eligible_alternative_sources']
        self.assertIn('text.02c4973a1307.L50', [option['evidence_id'] for option in options])
        self.assertTrue(all(option['not_approval'] for option in options))
        self.assertIn('underpins', insight['required_correction'])
        self.assertNotIn('text.02c4973a1307.L14', [c['evidence_id'] for c in insight['candidate_evidence']])
        supported_count_claim = evidence.validate(
            'Veeva serves more than 1,500 customers, ranging from the world’s largest pharmaceutical companies to emerging biotechs.',
            evidence.selected_bundles({'text.02c4973a1307.L50': scope['text.02c4973a1307.L50']}, scope))
        self.assertEqual(supported_count_claim['errors'], [])
        self.assertFalse(supported_count_claim['semantic_approval'])

        future = fields['/sections/Future Developments and Strategic Recommendations/1/text']
        self.assertEqual(future['candidate_evidence'], [])
        self.assertTrue(future['no_supporting_evidence'])

    def test_separate_metric_feedback_names_exact_selected_support_without_approving_combination(self):
        text = ('The high P/E suggests limited upside despite the 16.3% revenue growth '
                'and 28.7% operating margin; the recommendation remains Hold.')
        target = {'kind': 'percentage', 'text': '28.7',
                  'start': text.index('28.7'), 'end': text.index('28.7') + 4}
        matches = workflow._selected_target_support(
            text, target, ['subject.revenue_growth', 'subject.operating_margin'], self.scope)
        self.assertEqual([m['evidence_id'] for m in matches], ['subject.operating_margin'])
        self.assertIn('28.7% operating margin', matches[0]['claim_fragment'])
        self.assertTrue(matches[0]['not_approval'])

        full = evidence.validate(text, evidence.selected_bundles(self.scope, self.scope))
        self.assertTrue(full['errors'])
        wrong = {**target, 'text': '28.6', 'start': text.index('28.7'), 'end': text.index('28.7') + 4}
        self.assertEqual(workflow._selected_target_support(
            text.replace('28.7', '28.6'), wrong,
            ['subject.revenue_growth', 'subject.operating_margin'], self.scope), [])

    def test_advisor_correction_does_not_offer_partial_record_as_claim_support(self):
        candidates = [
            {'evidence_id': 'text.fiction.L14', 'resolves_errors': False},
            {'evidence_id': 'text.fiction.L13', 'resolves_errors': True},
        ]
        self.assertEqual(
            [c['evidence_id'] for c in workflow._correction_candidates(roles.ADVISOR, candidates)],
            ['text.fiction.L13'])
        self.assertEqual(workflow._correction_candidates(roles.RESEARCH, candidates), candidates)

    def test_alternative_insight_options_are_role_scoped_and_explicitly_not_approval(self):
        line50 = {
            'kind': 'text', 'source_id': '8-K:fiction:earnings_release.txt', 'line': 50,
            'text': 'Fictional issuer serves more than 1,500 customers, from global pharmaceutical companies to emerging biotechs.',
        }
        line14 = {
            'kind': 'text', 'source_id': '8-K:fiction:earnings_release.txt', 'line': 14,
            'text': 'Fictional issuer operating income increased 25%.',
        }
        manager = SimpleNamespace(results={
            roles.RESEARCH: {'sections': {'Overview': [{'evidence_ids': ['text.fiction.L50']}]}},
            roles.FINANCIAL: {'sections': {'Valuation Insights': [{'evidence_ids': ['text.fiction.L14']}]}},
        })
        options = workflow._advisor_insight_source_options(
            manager, {'text.fiction.L50': line50, 'text.fiction.L14': line14},
            excluded={'text.fiction.L14', 'text.fiction.opening'})
        self.assertEqual([o['evidence_id'] for o in options], ['text.fiction.L50'])
        self.assertEqual(options[0]['citation'], '[earnings_release.txt, line 50]')
        self.assertIn('1,500 customers', options[0]['excerpt'])
        self.assertTrue(options[0]['not_approval'])


if __name__ == '__main__':
    unittest.main()
