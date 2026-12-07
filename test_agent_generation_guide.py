"""Fictional generation-contract checks; model support is never inferred here."""
import copy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import agent_team
import research_roles as roles
from insight_contract import insight_errors, opening_paragraph


def inputs():
    source = {'kind': 'text', 'source_id': 'fictional:10-K.txt', 'line': 8,
              'text': 'The fictional Widget product may face supply delays in fiscal 2027.'}
    records = {'text.fictional.L8': source,
               'subject.growth': {'kind': 'calculation', 'value': .1, 'unit': 'fraction',
                                  'definition': 'Current / prior - 1.', 'inputs': ['subject.revenue.current']},
               'subject.revenue.current': {'kind': 'xbrl_fact', 'val': 110, 'unit': 'USD',
                                           'start': '2025-01-02', 'end': '2026-01-01'},
               'subject.free_cash_flow': {'kind': 'calculation', 'value': None, 'unit': 'USD',
                                          'definition': 'CFO - PP&E additions.', 'reason': 'No aligned PP&E input.',
                                          'inputs': ['subject.capex.current']},
               'subject.capex.current': {'kind': 'missing_input', 'reason': 'No aligned PP&E input.'}}
    return records, {'fictional:10-K.txt': {'file': '10-K.txt', 'form': '10-K'}}


class GenerationGuideTests(unittest.TestCase):
    def test_metric_index_keeps_values_definitions_periods_and_scope(self):
        records, sources = inputs()
        original = copy.deepcopy(records)
        for role in (roles.FINANCIAL, roles.ADVISOR):
            parts = [p for p in roles.PARTS if roles.OWNERS[p] == role]
            guide = agent_team.generation_guide(role, parts, records, sources, {'text': 'Opening.'})
            metric = guide['deterministic_metrics']['subject.growth']
            self.assertEqual(metric['value'], .1)
            self.assertEqual(metric['input_periods']['subject.revenue.current']['end'], '2026-01-01')
            self.assertIsNone(guide['deterministic_metrics']['subject.free_cash_flow']['value'])
            self.assertEqual(guide['deterministic_metrics']['subject.free_cash_flow']['inputs'], ['subject.capex.current'])
            self.assertIn('even when supported', guide['ordinary_prose'])
        self.assertEqual(records, original)
        restricted = {'text.fictional.L8': records['text.fictional.L8']}
        guide = agent_team.generation_guide(roles.RESEARCH, list(roles.PARTS[:2]), restricted, sources, None)
        self.assertEqual(guide['deterministic_metrics'], {})

    def test_citation_examples_are_metadata_not_generated_claims(self):
        records, sources = inputs()
        guide = agent_team.generation_guide(roles.FINANCIAL, [roles.PARTS[2]], records, sources, None)
        example = guide['citation_examples_not_approved_claims'][0]
        self.assertEqual(example['citation_suffix'], '[10-K.txt, line 8]')
        self.assertNotIn('text', example)
        block = {'text': 'Insight: Widget may face supply delays in fiscal 2027. ' + example['citation_suffix'],
                 'evidence_ids': [example['evidence_id']]}
        self.assertEqual(insight_errors(block, records), [])
        block['text'] = block['text'].replace('line 8', 'line L8')
        self.assertTrue(insight_errors(block, records))

    def manager(self, folder):
        records, sources = inputs()
        manager = agent_team.TeamManager.__new__(agent_team.TeamManager)
        manager.output = folder
        manager.run = {'company': {'ticker': 'FIC'}}
        manager.results, manager.supplied, manager.errors = {}, {}, {}
        manager.research = {}
        manager.sources = {}
        manager.financial = {'step7_peers': {}}
        manager.catalog = SimpleNamespace(records=records, sources=sources, quarter_ids=[],
            select=lambda keys: {k: copy.deepcopy(records[k]) for k in keys},
            source_records=lambda rows: {k: copy.deepcopy(v) for k, v in sources.items() if any(r.get('source_id') == k for r in rows.values())})
        manager.client = Mock()
        return manager

    def research_result(self):
        return {'sections': {
            roles.PARTS[0]: [{'text': 'The filing describes the Widget product.', 'evidence_ids': ['text.fictional.L8']}],
            roles.PARTS[1]: [{'text': 'Supply delays remain a stated possibility.', 'evidence_ids': ['text.fictional.L8']}]},
            'limitations': [], 'insight': {'part': roles.PARTS[1], 'evidence_ids': ['text.fictional.L8'],
                'text': 'Insight: Widget may face supply delays in fiscal 2027. [10-K.txt, line 8]'}}

    def test_actual_research_call_receives_opening_and_bounded_revision_rules(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            release = 'Fictional release revenue was USD 42 million.\n'
            (folder / 'earnings_release.txt').write_text(release)
            manager = self.manager(folder)
            manager.client.call.return_value = self.research_result()
            with patch.object(agent_team, 'research_evidence_ids', return_value={'text.fictional.L8'}):
                manager.specialist(roles.RESEARCH)
                call = manager.client.call.call_args
                self.assertEqual(call.args[2]['generation_guide']['opening_release_paragraph'], opening_paragraph(release))
                self.assertEqual(manager.errors[roles.PARTS[0]], [])
                previous = copy.deepcopy(manager.results[roles.RESEARCH])
                revised = {'sections': {roles.PARTS[0]: copy.deepcopy(previous['sections'][roles.PARTS[0]])}, 'limitations': []}
                manager.client.call.return_value = revised
                feedback = {roles.PARTS[0]: ['sections["Overview"][0].text: clarify only this claim.']}
                manager.specialist(roles.RESEARCH, feedback)
            _, task, context, schema = manager.client.call.call_args.args
            self.assertEqual(set(schema['properties']['sections']['properties']), {roles.PARTS[0]})
            self.assertNotIn('insight', schema['properties'])
            self.assertIsNone(context['generation_guide']['insight_part'])
            self.assertEqual(context['revision'][roles.PARTS[0]]['issues'], feedback[roles.PARTS[0]])
            self.assertIn('unaffected', context['revision_edit_rules']['preserve'])
            self.assertIn('only these failed parts once', task)
            self.assertEqual(manager.results[roles.RESEARCH]['insight'], previous['insight'])
            self.assertEqual(manager.results[roles.RESEARCH]['sections'][roles.PARTS[1]], previous['sections'][roles.PARTS[1]])

    def test_advisor_call_has_metrics_without_upstream_citation_and_targets_exact_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = self.manager(Path(temp))
            records, _ = inputs()
            manager.advisor_context = Mock(return_value=({'_deterministic_evidence': copy.deepcopy(records)}, records))
            result = {'sections': {part: [{'text': 'The supplied evidence warrants caution.', 'evidence_ids': ['subject.growth']}]
                                  for part in roles.PARTS if roles.OWNERS[part] == roles.ADVISOR},
                      'limitations': [], 'insight': None, 'recommendation': 'Hold', 'direction': 'not computed',
                      'thesis': 'The growth calculation alone does not establish valuation.',
                      'thesis_evidence_ids': ['subject.growth'], 'reason': 'A neutral stance reflects limited valuation support.',
                      'reason_evidence_ids': ['subject.growth'], 'deciding_evidence_id': None}
            manager.results[roles.ADVISOR] = copy.deepcopy(result)
            manager.client.call.return_value = copy.deepcopy(result)
            feedback = {roles.PARTS[-1]: ['reason: Financial numeric prose must be rendered from deterministic evidence.']}
            manager.specialist(roles.ADVISOR, feedback)
            context = manager.client.call.call_args.args[2]
            self.assertEqual(context['generation_guide']['deterministic_metrics']['subject.growth']['value'], .1)
            self.assertIn('previous_decision', context['revision'][roles.PARTS[-1]])
            self.assertIn('remove the authored amount/rate', context['revision_edit_rules']['numeric_prose'])
            self.assertIsNone(manager.results[roles.ADVISOR]['deciding_evidence_id'])

    def test_prompts_keep_numeric_boundaries_and_correct_headline_comparator(self):
        for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR):
            prompt = roles.load_instructions(role)
            self.assertIn('do not copy financial amounts', prompt)
            self.assertIn('irrelevant limitations', prompt)
            self.assertNotIn('one sourced numerical claim', prompt)
        manager = roles.load_instructions(roles.MANAGER)
        self.assertIn('insight_requirements.opening_paragraph', manager)
        self.assertIn('report Overview', manager)


if __name__ == '__main__':
    unittest.main()
