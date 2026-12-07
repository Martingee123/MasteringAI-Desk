"""Table context regression fixtures; semantic verdicts are scripted, not approvals.

Saved VEEV sources are read only. All new verifier artifacts live in temp dirs.
"""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent_team as team
import desk_verifier as verifier
import fresh_coordinator as coordinator
import fresh_research_context as fresh
import fresh_table_context as tables
import fresh_validation
import research_context
import research_roles as roles
import semantic_batches
from semantic_evidence import EvidenceSelector
import test_advisor_attribution as advisor
import test_agent_generation_guide as generation
from test_insight_verifier_compatibility import SemanticFixture

ROOT = Path(__file__).parent
SAVED = ROOT/'runs/desk/VEEV_2026-12-04_22-36-14_604810'
TABLE = ('Fictional annual results\n'
         '| Fiscal year ended January 31, |\n'
         '| 2030 | 2029 |\n'
         '| (USD in thousands) |\n'
         'GAAP net income | $ | 120,000 | $ | 90,000 |\n')


class TableContextTests(unittest.TestCase):
    def setUp(self):
        tables.install()

    def indexes(self, text, anchor, active=True):
        selector = EvidenceSelector({'saved_filing_texts': {'10-K.txt': text}}, '',
            {'10-K.txt': semantic_batches.blocks(text.splitlines(), filing=True)},
            verifier.normalized, verifier.SemanticResponseError)
        token = tables.ACTIVE.set(active)
        try:
            return selector.source_context({'id': 'fixture'}, '10-K.txt', {anchor})
        finally:
            tables.ACTIVE.reset(token)

    def run_claim(self, text, claim, line, supported=True, marked=True, filename='10-K.txt'):
        client = SemanticFixture(supported)
        report = ('Filings read: 10-K.txt\n'+(tables.marker() if marked else '')+
                  f'\nInsight: {claim} [{filename}, line {line}].\n')
        sources = {'compiled_report': report, 'saved_filing_texts': {'10-K.txt': text}, 'saved_facts': {}}
        before = copy.deepcopy(sources)
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            engine = verifier.Verifier(client)
            engine.run(sources, folder)
            accepted = True
            try:
                verifier.require_verified_completion(folder)
            except ValueError:
                accepted = False
        self.assertEqual(sources, before)
        return engine.checks, client.calls, accepted

    def test_saved_exact_failure_reproduces_and_new_context_reaches_both_checks(self):
        if not SAVED.is_dir():
            self.skipTest('Optional historical source unavailable')
        text = (SAVED/'10-K.txt').read_text(encoding='utf-8')
        claim = 'Veeva reported GAAP net income for fiscal year 2026'
        old = self.indexes(text, 894, active=False)
        new = self.indexes(text, 894)
        self.assertNotIn(879, old)
        self.assertTrue({879, 880, 882, 894} <= new)
        self.assertEqual(new-old, {879})
        old_checks, _, old_accepted = self.run_claim(text, claim, 895, marked=False)
        self.assertFalse(old_accepted)
        self.assertEqual(old_checks[0]['mark'], 'unsupported')
        checks, calls, accepted = self.run_claim(text, claim, 895)
        self.assertTrue(accepted)  # Fictional positive independent verdict only.
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0]['mark'], 'correct')
        self.assertTrue(checks[0]['source_binding']['target']['context'][0]['supported'])
        selected = calls[0]['context']['saved_filing_texts']['10-K.txt']
        for n in (880, 881, 883, 895):
            self.assertIn(f'L{n}: '+text.splitlines()[n-1], selected)
        self.assertEqual(len(calls), 1)
        saved = json.loads((SAVED/'verifier_semantic_results.json').read_text(encoding='utf-8'))
        self.assertFalse(saved['checks']['number_45']['supported'])
        # Repack the full historical check set as metadata only. Do not reuse
        # or alter its negative decisions, and preserve the existing budgets.
        codes = json.loads((SAVED/'verifier_code_checks.json').read_text(encoding='utf-8'))
        sources = json.loads((SAVED/'verifier_input.json').read_text(encoding='utf-8'))
        token = tables.ACTIVE.set(True)
        try:
            batches = semantic_batches.plan_batches([c for c in codes if c.get('semantic')], sources,
                verifier.semantic_request_report(sources['compiled_report']),
                (SAVED/'verifier_persona.txt').read_text(encoding='utf-8'),
                verifier.semantic_response_schema, verifier.normalized, verifier.SemanticResponseError)
        finally:
            tables.ACTIVE.reset(token)
        self.assertEqual(len(batches), 1)
        self.assertIn('L880: '+text.splitlines()[879], batches[0]['context']['saved_filing_texts']['10-K.txt'])
        _, _, accepted = self.run_claim(text, claim, 895, supported=False)
        self.assertFalse(accepted)

    def test_annual_quarterly_and_split_headers_preserve_exact_lines(self):
        variants = [
            TABLE,
            TABLE.replace('Fiscal year ended January 31,', 'Fiscal year ended |\n| January 31,'),
            TABLE.replace('Fiscal year ended January 31,', 'Three months ended |\n| July 31,'),
            TABLE.replace('Fiscal year ended January 31,', 'Third quarter of fiscal year ended July 31,'),
        ]
        for text in variants:
            with self.subTest(text=text):
                lines = text.splitlines()
                selected = self.indexes(text, len(lines)-1)
                self.assertTrue(set(range(1, len(lines))) <= selected)
        for year in (2030, 2029):
            for text in variants[:2]:
                checks, _, accepted = self.run_claim(text, f'GAAP net income was reported for fiscal year {year}', len(text.splitlines()))
                self.assertTrue(accepted)
                self.assertTrue(checks[0]['source_binding']['target']['context'][0]['supported'])

    def test_headers_do_not_bleed_across_tables_or_sections(self):
        text = (TABLE+'\nManagement commentary ends the first table.\n'
                '| Calendar year ended December 31, |\n| 2032 | 2031 |\n'
                '| (EUR in millions) |\nGAAP net income | 50 | 40 |\n')
        lines = text.splitlines()
        selected = self.indexes(text, len(lines)-1)
        self.assertNotIn(1, selected)
        self.assertNotIn(2, selected)
        self.assertNotIn(3, selected)
        self.assertFalse(list(tables.fiscal_comparisons('\n'.join(lines[i] for i in sorted(selected)))))
        self.assertFalse(list(tables.fiscal_comparisons('| Fiscal year ended January 31, |\nRevenue | 2030 | 2029 |')))

    def test_missing_heading_invented_year_amount_and_citation_are_not_repaired(self):
        for text, claim, line, filename in (
            (TABLE, 'GAAP net income was reported for fiscal year 2038', 5, '10-K.txt'),
            (TABLE.replace('| Fiscal year ended January 31, |\n', ''),
             'GAAP net income was reported for fiscal year 2030', 4, '10-K.txt'),
            (TABLE, 'GAAP net income was USD 888 million for fiscal year 2030', 5, '10-K.txt'),
            (TABLE, 'GAAP net income was reported for fiscal year 2030', 999, '10-K.txt'),
            (TABLE, 'GAAP net income was reported for fiscal year 2030', 5, 'invented.txt'),
        ):
            with self.subTest(claim=claim, filename=filename, line=line):
                try:
                    _, _, accepted = self.run_claim(text, claim, line, filename=filename)
                except verifier.SemanticResponseError:
                    accepted = False
                self.assertFalse(accepted)

    def test_wrong_columns_currency_scale_and_definition_remain_independently_blocking(self):
        for claim in (
            'GAAP net income was USD 90,000 thousand for fiscal year 2030',
            'GAAP net income was EUR 120,000 thousand for fiscal year 2030',
            'GAAP net income was USD 120,000 billion for fiscal year 2030',
            'Non-GAAP net income was USD 120,000 thousand for fiscal year 2030',
            'GAAP net income for the fourth quarter was USD 120,000 thousand in fiscal year 2030',
        ):
            with self.subTest(claim=claim):
                _, calls, accepted = self.run_claim(TABLE, claim, 5, supported=False)
                self.assertTrue(calls)
                self.assertFalse(accepted)
                self.assertIn('L2: | Fiscal year ended January 31, |',
                              calls[0]['context']['saved_filing_texts']['10-K.txt'])

    def test_stale_marker_and_context_over_budget_fail_without_model_calls(self):
        client = SemanticFixture(True)
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, 'table-context contract'):
                verifier.Verifier(client).run({'compiled_report': tables.marker().replace(tables.contract_hash(), '0'*64),
                    'saved_filing_texts': {}, 'saved_facts': {}}, Path(temp))
        self.assertFalse(client.calls)
        from desk_verifier import semantic_response_schema
        token = tables.ACTIVE.set(True)
        try:
            # Existing packer must reject overflow, never drop required headers.
            check = {'id': 'fixture', 'original': '120,000', 'semantic': True,
                     'file': '10-K.txt', 'quote': TABLE.splitlines()[-1], 'period': '2030-01-31'}
            with self.assertRaises(verifier.SemanticResponseError):
                semantic_batches.plan_batches([check], {'saved_filing_texts': {'10-K.txt': TABLE}, 'saved_facts': {}},
                    '', '', semantic_response_schema, verifier.normalized, verifier.SemanticResponseError,
                    max_characters=100)
        finally:
            tables.ACTIVE.reset(token)

    def test_initial_financial_request_and_bounded_correction_get_guidance(self):
        with fresh_validation.preserve(), \
             patch.object(semantic_batches, 'CLASSIFIED_TASK', semantic_batches.CLASSIFIED_TASK), \
             patch.object(research_context, '_bundles', research_context._bundles), \
             patch.object(team, 'generation_guide', team.generation_guide), \
             patch.object(team.TeamManager, 'specialist', team.TeamManager.specialist), \
             tempfile.TemporaryDirectory() as temp, coordinator.session():
            fresh.install()
            manager = generation.GenerationGuideTests().manager(Path(temp))
            manager.metrics = {}
            manager.financial.update(step4_facts={}, step5_metrics={})
            ref = 'text.fictional.L8'
            result = {'sections': {roles.PARTS[2]: [{'text': 'Supply delays remain a stated possibility.',
                       'evidence_ids': [ref]}]}, 'limitations': [], 'calculator_requests': [],
                      'insight': {'part': roles.PARTS[2], 'evidence_ids': [ref],
                       'text': 'Insight: Widget may face supply delays in fiscal 2027. [10-K.txt, line 8].'}}
            manager.client.call.return_value = copy.deepcopy(result)
            with patch.object(roles, 'financial_evidence_ids', return_value={ref}):
                manager.specialist(roles.FINANCIAL)
            self.assertEqual(manager.client.call.call_args.args[2]['generation_guide']['financial_insight_discipline'],
                             fresh.FINANCIAL_INSIGHT_GUIDANCE)
            replacement = 'Insight: The Widget product may face supply delays in fiscal 2027. [10-K.txt, line 8].'
            manager.client.call.return_value = {'/insight/text': replacement}
            feedback = {roles.PARTS[2]: ['insight.text: Keep the source-specific claim concise.']}
            self.assertTrue(coordinator.correct(manager, roles.FINANCIAL, feedback))
            self.assertEqual(manager.client.call.call_args.args[2]['generation_guide']['financial_insight_discipline'],
                             fresh.FINANCIAL_INSIGHT_GUIDANCE)
            self.assertFalse(coordinator.correct(manager, roles.FINANCIAL, feedback))
            self.assertEqual(manager.results[roles.FINANCIAL]['insight']['evidence_ids'], [ref])

    def test_historical_completed_contracts_validate_with_adapter_installed(self):
        advisor.AdvisorAttributionTests().test_completed_frozen_veev_and_nvda_contracts_still_validate()


if __name__ == '__main__':
    unittest.main()
