"""Lab 05 boundaries: meaning is reviewed, numbers and source identity checked.

Reference: https://cinderzhang.github.io/FIN67110-Fall2026/week-03/lab-05-make-the-team-yours.html
Semantic verdicts below are fictional fixtures, never new model calls or saved approvals.
"""
import copy
import json
from pathlib import Path
import unittest

import agent_team
import research_roles as roles
from claim_validation import claim_errors
from insight_contract import insight_errors, part_insight_audit
from qualitative_review import QualitativeReviewError, require_review
import test_review_responsibilities as responsibility_fixtures


def evidence():
    return {'text.fictional.L1': {'kind': 'text', 'source_id': 'fictional:10-K.txt', 'line': 1,
             'text': 'Supply constraints may delay Widget production in fiscal 2027.'}}


class Lab05ScopeTests(unittest.TestCase):
    @unittest.skipUnless((Path(__file__).parent / 'runs/desk/NVDA_2026-12-03_08-59-48_072801').is_dir(),
                         'Local saved diagnostic contract is unavailable.')
    def test_saved_false_positive_patterns_clear_without_approving_or_rewriting_saved_review(self):
        folder = Path(__file__).parent / 'runs/desk/NVDA_2026-12-03_08-59-48_072801'
        def load(name):
            return json.loads((folder / name).read_text(encoding='utf-8'))
        before = (folder / 'role_outputs.json').read_bytes()
        records = load('evidence_catalog.json')['evidence']
        scopes = load('role_evidence_scopes.json')
        for role, result in load('role_outputs.json').items():
            audit = roles.validate_content(role, result, {key: records[key] for key in scopes[role]})
            self.assertFalse(any(audit.values()))
        with self.assertRaises(QualitativeReviewError):
            require_review(load('review_final.json'))
        self.assertEqual((folder / 'role_outputs.json').read_bytes(), before)

    def test_supported_paraphrases_do_not_need_exact_source_or_templates(self):
        supplied = evidence()
        for text in ('Widget production could be delayed by supply constraints in fiscal 2027.',
                     'The filing describes a risk to Widget production from supply constraints.'):
            self.assertEqual(claim_errors(text, list(supplied), supplied), [])
        manager, _ = responsibility_fixtures.ReviewResponsibilityTests()._manager(text='The fictional business makes tools.')
        require_review(manager.review())

    def test_noun_results_in_and_segment_summaries_are_not_causal_keyword_failures(self):
        supplied = {'text.fictional.L1': {'kind': 'text', 'source_id': 'fictional:10-K.txt', 'line': 1,
            'text': 'We report business results in two segments. The Widget and Services segments are described below.'}}
        self.assertEqual(claim_errors('The company reports its business results in two segments, Widget and Services.',
                                     list(supplied), supplied), [])

    def test_unsupported_causal_forecast_and_recommendation_findings_remain_blocking(self):
        for claim in ('Supply constraints guarantee higher profits.', 'Revenue will double.',
                      'Buy because missing financial inputs prove undervaluation.'):
            manager, _ = responsibility_fixtures.ReviewResponsibilityTests()._manager(
                {'code': 'unsupported_claim', 'text': 'sections["Overview"][0].text: ' + claim + ' lacks support.'}, text=claim)
            with self.subTest(claim=claim), self.assertRaises(QualitativeReviewError):
                require_review(manager.review())

    def test_financial_numbers_are_not_laundered_by_product_codes_and_fiscal_years(self):
        supplied = evidence()
        supplied['text.fictional.L1']['text'] += ' Our X20 product is subject to this risk.'
        self.assertEqual(claim_errors('The X20 product faces supply risks in fiscal 2027.', list(supplied), supplied), [])
        self.assertTrue(claim_errors('The X20 product grows revenue 30% in fiscal 2027.', list(supplied), supplied))

    def test_source_supported_insight_paraphrase_is_not_required_to_be_extractive(self):
        block = {'text': 'Insight: Widget output could face supply delays in fiscal 2027. [10-K.txt, line 1]',
                 'evidence_ids': ['text.fictional.L1']}
        self.assertEqual(insight_errors(block, evidence()), [])
        invalid = copy.deepcopy(block)
        invalid['text'] = invalid['text'].replace('supply delays', '30% growth')
        self.assertTrue(insight_errors(invalid, evidence()))

    def test_missing_and_headline_repeating_insights_remain_failures(self):
        issues, _ = part_insight_audit([], evidence(), {'text': 'Fictional opening.'})
        self.assertTrue(issues)
        supplied = evidence()
        supplied['text.fictional.L1']['text'] = 'Revenue was 42 million.'
        block = {'text': 'Insight: Revenue was 42 million. [10-K.txt, line 1]', 'evidence_ids': list(supplied)}
        issues, _ = part_insight_audit([block], supplied, {'text': 'Revenue was 42 million.'})
        self.assertTrue(any('first paragraph' in error for error in issues))
        manager, _ = responsibility_fixtures.ReviewResponsibilityTests()._manager()
        value = manager.client.call.return_value
        value['checks'][roles.PARTS[1]]['insight_not_headline_restatement'] = False
        with self.assertRaises(QualitativeReviewError):
            require_review(manager.review())

    def test_inline_or_structured_insight_is_valid_without_duplicate_field_placement_rules(self):
        manager = agent_team.TeamManager.__new__(agent_team.TeamManager)
        schema = manager.specialist_schema(roles.RESEARCH, evidence(), roles.PARTS[:2])
        self.assertIn('null', schema['properties']['insight']['type'])
        roles.validate_shape(None, schema['properties']['insight'])

    def test_single_revision_reconciles_advisor_and_approved_path_reaches_downstream(self):
        from test_qualitative_review_gate import ReviewGateTests
        gate = ReviewGateTests()
        gate.test_upstream_and_advisor_findings_share_one_revision_without_mutating_review()
        gate.test_fictional_one_desk_pipeline_reaches_final_report_in_fixed_order()


if __name__ == '__main__':
    unittest.main()
