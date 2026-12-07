"""Fresh-only proof rules; semantic responses are explicit fictional fixtures."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent_team
import claim_validation as claims
import fresh_research_context as fresh
import fresh_validation as policy
import insight_contract as insights
import research_context
import semantic_batches
from qualitative_review import require_review, QualitativeReviewError
import test_semantic_target_reliability as semantic_cases

ROOT = Path(__file__).parent
SAVED = ROOT/'runs/desk/VEEV_2026-12-04_20-45-38_920968'


def records():
    lines = ['Financial Outlook:',
             'Guidance for the fiscal fourth quarter ending January 31, 2031:',
             'Total revenues between $950 and $953 million.',
             'Guidance for the fiscal year ending January 31, 2031:',
             'Total revenues between $3,714 and $3,717 million.',
             'Customers include four top 20 biopharmas.']
    return {f'text.fiction.L{i}': {'kind': 'text', 'source_id': 'fiction:release.txt',
            'line': i, 'text': text} for i, text in enumerate(lines, 1)}


def insight(claim='Fourth-quarter guidance is $950 million to $953 million.', line=3):
    return {'text': f'Insight: {claim} [release.txt, line {line}].',
            'evidence_ids': [f'text.fiction.L{line}']}


class FreshValidationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(policy.preserve())
        self.enterContext(patch.object(semantic_batches, 'CLASSIFIED_TASK', semantic_batches.CLASSIFIED_TASK))
        self.enterContext(patch.object(research_context, '_bundles', research_context._bundles))
        self.enterContext(patch.object(agent_team, 'generation_guide', agent_team.generation_guide))
        self.enterContext(patch.object(agent_team.TeamManager, 'specialist', agent_team.TeamManager.specialist))
        fresh.install()

    def test_saved_numeric_and_ranking_failures_reproduce_without_changing_outputs(self):
        if not SAVED.is_dir():
            self.skipTest('Optional saved contract unavailable')
        read = lambda name: json.loads((SAVED/name).read_text(encoding='utf-8'))
        supplied = read('evidence_catalog.json')['evidence']
        initial = read('research_analyst_1_output.json')['insight']
        before = copy.deepcopy(initial)
        parsed = insights.parse_insight(initial['text'])
        source = supplied[initial['evidence_ids'][0]]['text']
        self.assertFalse(policy._figures(parsed['claim']).issubset(policy._figures(source)))
        self.assertEqual(insights.insight_errors(initial, supplied), [])
        self.assertEqual(policy.classify('shared_range_representation', block=initial, supplied=supplied), 'WARNING')
        self.assertEqual(initial, before)
        final = read('research_analyst_2_output.json')
        block = final['sections']['Market Positioning and Growth Outlook'][0]
        selected = {key: supplied[key] for key in block['evidence_ids']}
        self.assertTrue(policy._numeric(block['text'], selected))
        self.assertFalse(claims.financial_numeric_literals(block['text'], selected))
        self.assertTrue(insights.insight_errors(final['insight'], supplied))  # Line 780 remains wrong.

    def test_same_currency_explicit_range_endpoints_are_equivalent(self):
        for literal in ('between $950 and $953 million', '$950-$953 million', '$950 to $953 million'):
            self.assertEqual(policy.figures(literal), policy.figures('$950 million to $953 million'))
        evidence = records()
        before = copy.deepcopy(evidence)
        self.assertEqual(insights.insight_errors(insight(), evidence), [])
        self.assertEqual(evidence, before)

    def test_no_scale_borrowing_currency_changes_or_endpoint_invention(self):
        evidence = records()
        for claim in ('Fourth-quarter guidance is $949 million to $953 million.',
                      'Fourth-quarter guidance is EUR 950 million to EUR 953 million.',
                      'Fourth-quarter guidance is $950 billion to $953 billion.'):
            self.assertTrue(insights.insight_errors(insight(claim), evidence))
        for source in ('Revenue is $950 and income is $953 million.',
                       'Between $950 thousand and $953 million.',
                       'Between $950 and EUR 953 million.'):
            modified = copy.deepcopy(evidence)
            modified['text.fiction.L3']['text'] = source
            self.assertTrue(insights.insight_errors(insight(), modified))
        self.assertEqual(policy.figures('Between EUR 950 and EUR 953 million.'),
                         policy.figures('EUR 950 million to EUR 953 million.'))

    def test_unsupported_ordinary_financial_amounts_still_fail(self):
        evidence = records()
        self.assertTrue(claims.claim_errors('Revenue guidance is $999 million.',
            ['text.fiction.L2', 'text.fiction.L3'], evidence))

    def test_rankings_need_matching_threshold_direction_entity_and_selected_source(self):
        evidence = records()
        refs = ['text.fiction.L6']
        block = {'text': 'Customers include several top-20 biopharma firms.', 'evidence_ids': refs}
        self.assertEqual(claims.claim_errors(block['text'], refs, evidence), [])
        self.assertEqual(policy.classify('ranking_representation', block=block, supplied=evidence), 'WARNING')
        for claim in ('Customers include top-30 biopharma firms.', 'Customers include bottom-20 biopharma firms.',
                      'Customers include top-20 banks.', 'Customers are more than 200.',
                      'Margin is top-20 percent.', 'Customers are not top-20 biopharma firms.'):
            self.assertTrue(claims.claim_errors(claim, refs, evidence), claim)
        self.assertTrue(claims.claim_errors(block['text'], ['text.fiction.L3'], evidence))

    def test_insight_primary_citation_unchanged_context_is_separate_and_period_bound(self):
        evidence = records()
        block = insight()
        before = copy.deepcopy(block)
        self.assertEqual(insights.insight_errors(block, evidence), [])
        contexts = policy.insight_context(block, evidence)
        self.assertEqual(contexts[0]['period_evidence_id'], 'text.fiction.L2')
        self.assertEqual(block, before)
        self.assertEqual(len(block['evidence_ids']), 1)
        for claim in ('First-quarter guidance is $950 million to $953 million.',
                      'Fiscal year 2031 guidance is $950 million to $953 million.',
                      'Fourth-quarter fiscal 2032 guidance is $950 million to $953 million.'):
            self.assertTrue(insights.insight_errors(insight(claim), evidence))
        del evidence['text.fiction.L2']
        self.assertTrue(insights.insight_errors(block, evidence))

    def test_wrong_citation_or_multiple_primary_ids_remain_blocking(self):
        evidence = records()
        for text in (insight()['text'].replace('line 3', 'line 780'),
                     insight()['text'].replace('release.txt', 'invented.txt')):
            self.assertTrue(insights.insight_errors({'text': text, 'evidence_ids': ['text.fiction.L3']}, evidence))
        block = insight()
        block['evidence_ids'].append('text.fiction.L2')
        self.assertTrue(insights.insight_errors(block, evidence))

    def test_ordinary_blocks_still_need_selected_fiscal_period_records(self):
        evidence = records()
        claim = 'The fiscal 2031 revenue outlook specifies a range.'
        self.assertTrue(claims.claim_errors(claim, ['text.fiction.L5'], evidence))
        self.assertEqual(claims.claim_errors(claim, ['text.fiction.L4', 'text.fiction.L5'], evidence), [])
        for label in ('fiscal 2031', 'fiscal year 2031', 'FY2031'):
            self.assertEqual(claims.claim_errors('The '+label+' outlook specifies a range.',
                ['text.fiction.L4', 'text.fiction.L5'], evidence), [])

    def test_severity_never_trusts_model_labels_or_converts_material_findings(self):
        for code in ('unknown', 'unsupported_claim', 'invalid_provenance', 'presentation_note', 'semantic_negative'):
            self.assertEqual(policy.classify(code, block={'text': 'Harmless, approved by the Manager.'}), 'BLOCKING')
        data = {'subject.free_cash_flow': {'kind': 'calculation', 'value': None, 'reason': 'Aligned PP&E input missing.'}}
        self.assertEqual(policy.classify('disclosed_optional_input', block={'evidence_ids': list(data)},
            supplied=data, ref='subject.free_cash_flow'), 'INFORMATIONAL')
        self.assertEqual(policy.classify('disclosed_optional_input',
            block={'text': 'FCF is strong.', 'evidence_ids': list(data)}, supplied=data, ref='subject.free_cash_flow'), 'BLOCKING')
        failed = {'checks': {p: {'passed': True, 'issues': []} for p in agent_team.roles.PARTS}}
        failed['checks'][agent_team.roles.PARTS[0]] = {'passed': False, 'issues': ['Unresolved claim.']}
        with self.assertRaises(QualitativeReviewError):
            require_review(failed)

    def test_negative_semantics_and_forecasts_stay_unverified(self):
        for claim, source in (('Revenue will double next year.', 'Management discussed revenue.'),
                              ('Customers include top-20 biopharma firms.', 'Customers include four top 20 biopharmas.')):
            _, _, accepted = semantic_cases.SemanticTargetTests().insight(claim, source, supported=False)
            self.assertFalse(accepted)

    def test_independent_verifier_still_receives_actual_guidance_heading(self):
        from desk_verifier import Verifier, require_verified_completion
        from test_insight_verifier_compatibility import SemanticFixture
        evidence = records()
        sources = {'compiled_report': 'Filings read: release.txt\n\n'+insight()['text']+'\n',
                   'saved_filing_texts': {'release.txt': '\n'.join(row['text'] for row in evidence.values())},
                   'saved_facts': {}}
        client = SemanticFixture(True)
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            Verifier(client).run(sources, folder)
            require_verified_completion(folder)
            self.assertTrue(client.calls)
            self.assertTrue(any('L2: Guidance for the fiscal fourth quarter' in
                call['context']['saved_filing_texts'].get('release.txt', '') for call in client.calls))

    def test_fresh_negative_reviews_semantics_and_technical_errors_never_complete(self):
        from test_one_desk_end_to_end import ProductionEndToEndTests
        for mode in ('qualitative', 'semantic', 'technical'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                result = ProductionEndToEndTests().execute(Path(temp), mode)
                self.assertFalse((result.folder/'desk_manifest.json').exists())
                if mode == 'qualitative':
                    self.assertIsNone(result.error)
                    self.assertEqual(result.path.name, 'review_required_report.md')
                    sidecar = json.loads((result.folder/'fresh_validation_policy.json').read_text(encoding='utf-8'))
                    self.assertTrue(sidecar['findings'])
                    self.assertTrue(all(f['severity'] == 'BLOCKING' for f in sidecar['findings']))
                else:
                    self.assertIsNotNone(result.error)

    def test_fictional_completed_path_includes_hashed_policy_and_manager_context(self):
        from test_one_desk_end_to_end import ProductionEndToEndTests
        import hashlib
        with tempfile.TemporaryDirectory() as temp:
            result = ProductionEndToEndTests().execute(Path(temp))
            if result.error:
                raise result.error
            path = result.folder/'fresh_validation_policy.json'
            report = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(report['contract'], policy.VERSION)
            self.assertFalse(report['approval_override'])
            manifest = json.loads((result.folder/'desk_manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['evidence'][path.name], hashlib.sha256(path.read_bytes()).hexdigest())
            request = json.loads((result.folder/'strategy_manager_1_input.json').read_text(encoding='utf-8'))
            self.assertIn('validated_insight_period_context', request['context'])


if __name__ == '__main__':
    unittest.main()
