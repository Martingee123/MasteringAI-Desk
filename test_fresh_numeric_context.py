"""Source-bound population/amount contracts; semantic answers are fixtures.

Historical quotations and negative decisions are read only, never approvals.
"""
import copy
import hashlib
import json
from pathlib import Path
import re
import tempfile
import unittest

import desk_verifier as verifier
import fresh_numeric_context as numeric
from test_insight_verifier_compatibility import SemanticFixture
import test_advisor_attribution as historical

ROOT = Path(__file__).parent
SAVED = ROOT/'runs/desk/NVDA_2026-12-04_23-03-50_419834'


class FreshNumericTests(unittest.TestCase):
    def setUp(self):
        numeric.install()

    def run_insight(self, claim, source, supported=True):
        client = SemanticFixture(supported)
        sources = {'compiled_report': 'Filings read: 10-K.txt\n'+numeric.marker()+
                   '\nInsight: '+claim+' [10-K.txt, line 1].\n',
                   'saved_filing_texts': {'10-K.txt': source}, 'saved_facts': {}}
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
        self.assertEqual(before, sources)
        return engine.checks, client.calls, accepted

    def test_saved_number_13_reproduces_with_exact_source_span_and_no_fabricated_usd(self):
        if not SAVED.is_dir():
            self.skipTest('Optional saved source unavailable')
        checks = json.loads((SAVED/'verifier_code_checks.json').read_text(encoding='utf-8'))
        old = next(c for c in checks if c['id'] == 'number_13')
        quote = (SAVED/'10-K.txt').read_text(encoding='utf-8').splitlines()[154]
        self.assertEqual(quote, old['quote'])
        span = old['source_binding']['target']
        self.assertEqual(quote[span['start']:span['end']], '7.5')
        self.assertEqual(verifier.numeric_target_kind(quote, re.search('7.5', quote)), 'financial_number')
        self.assertNotIn('currency', old)
        engine = verifier.Verifier(None)
        engine.checks = [{} for _ in range(12)]  # Reproduce the saved ordinal.
        token = numeric.ACTIVE.set(True)
        try:
            row = engine.target_checks(quote, quote, True, file=old['file'], quote=quote,
                source=old['source'], period=old['period'], definition=old['definition'],
                binding={'quotation': copy.deepcopy(old['source_binding']['quotation'])})[0]
        finally:
            numeric.ACTIVE.reset(token)
        target = row['source_binding']['target']
        self.assertEqual(row['id'], 'number_13')
        self.assertEqual((target['start'], target['end']), (224, 227))
        self.assertEqual(target['kind'], 'operational_count')
        self.assertEqual(target['meaning']['unit'], 'developer')
        self.assertEqual(target['meaning']['scale'], 'million')
        self.assertEqual(target['meaning']['relation'], 'gt')
        self.assertEqual(target['meaning']['phrase']['text'], 'over 7.5 million developers')
        self.assertEqual(row['source_binding']['quotation'], old['source_binding']['quotation'])
        self.assertEqual(hashlib.sha256(quote.encode()).hexdigest(), row['source_binding']['quotation']['sha256'])
        # A predecessor echo cannot be reused under the corrected target kind.
        with self.assertRaises(verifier.SemanticResponseError):
            verifier.validate_semantic_response({'checks': {'number_13': {
                'supported': True, 'reason': 'Fictional stale response.', 'correction': None,
                'target': span['key']}}}, ['number_13'], {'number_13': target['key']})
        saved_plan = json.loads((SAVED/'verifier_semantic_batches.json').read_text(encoding='utf-8'))
        fields = ('id', 'original', 'mark', 'reason', 'file', 'quote', 'candidate_quote',
                  'period', 'definition', 'semantic', 'quoted_input', 'source_binding', 'calculation_context')
        # Preserve the existing production deduplication representatives. Only
        # construct metadata; no saved decisions are replayed or changed.
        model_checks = [{k: c[k] for k in fields if k in c}
                        for c in [row if c['id'] == 'number_13' else c for c in checks]
                        if c['id'] in saved_plan['expected_ids']]
        sources = json.loads((SAVED/'verifier_input.json').read_text(encoding='utf-8'))
        targets = verifier.semantic_targets(model_checks)
        batches = verifier.plan_batches(model_checks, sources,
            verifier.semantic_request_report(sources['compiled_report']),
            (SAVED/'verifier_persona.txt').read_text(encoding='utf-8'),
            lambda ids: verifier.semantic_response_schema(ids, targets),
            verifier.normalized, verifier.SemanticResponseError)
        self.assertEqual(len(batches), len(saved_plan['batches']))
        self.assertFalse(json.loads((SAVED/'verifier_semantic_results.json').read_text(encoding='utf-8'))['checks']['number_13']['supported'])
        checks, calls, accepted = self.run_insight('There are over 7.5 million developers using the platform.', quote, False)
        self.assertTrue(calls)
        self.assertFalse(accepted)
        self.assertEqual(checks[0]['source_binding']['target']['kind'], 'operational_count')

    def test_population_entities_scales_qualifiers_and_rankings(self):
        token = numeric.ACTIVE.set(True)
        try:
            for entity in ('developers', 'customers', 'users', 'employees', 'devices'):
                for scale in ('', 'million ', 'thousand '):
                    text = 'We serve more than 7.5 '+scale+entity+'.'
                    match = re.search('7.5', text)
                    self.assertEqual(verifier.numeric_target_kind(text, match), 'operational_count')
                    description = verifier.describe_target(text, match)
                    self.assertEqual(description['unit'], entity.rstrip('s'))
                    self.assertEqual(description['scale'], scale.strip() or None)
                    self.assertEqual(description['relation'], 'gt')
            for text in ('top-20 customers', 'top 20 developers', 'bottom 20 users'):
                match = re.search('20', text)
                self.assertEqual(verifier.numeric_target_kind(text, match), 'operational_count')
                self.assertEqual(verifier.describe_target(text, match)['category'], 'ranking_category')
            for text in ('Adoption reached 25% of customers.', '25 percent of users adopted the service.',
                         'The top 25% of customers adopted the service.'):
                description = verifier.describe_target(text, re.search('25', text))
                self.assertEqual(description['category'], 'percentage')
                self.assertEqual(description['unit'], 'percent')
                self.assertEqual(verifier.numeric_target_kind(text, re.search('25', text)), 'financial_number')
        finally:
            numeric.ACTIVE.reset(token)

    def test_financial_currency_scale_and_shared_range_unchanged(self):
        token = numeric.ACTIVE.set(True)
        try:
            for text, value, unit, scale in (
                ('Developers spent USD 7.5 million.', '7.5', 'USD', 'million'),
                ('Customer revenue was EUR 8 billion in fiscal 2027.', '8', 'EUR', 'billion'),
                ('Employee costs were $9 thousand.', '9', 'USD', 'thousand'),
                ('Revenue is between $950 and $953 million.', '950', 'USD', 'million'),
            ):
                match = re.search(re.escape(value), text)
                self.assertEqual(verifier.numeric_target_kind(text, match), 'financial_number')
                description = verifier.describe_target(text, match)
                self.assertEqual((description['category'], description['unit'], description['scale']),
                                 ('monetary_amount', unit, scale))
        finally:
            numeric.ACTIVE.reset(token)

    def test_invented_counts_units_scales_qualifiers_money_and_periods_still_fail(self):
        source = 'We serve over 7.5 million developers in fiscal year 2027.'
        for claim in (
            'We serve over 8.5 million developers in fiscal year 2027.',
            'We serve over 7.5 million customers in fiscal year 2027.',
            'We serve over 7.5 billion developers in fiscal year 2027.',
            'We serve exactly 7.5 million developers in fiscal year 2027.',
            'We reported USD 7.5 million in fiscal year 2027.',
            'We serve over 7.5 million developers in fiscal year 2028.',
        ):
            with self.subTest(claim=claim):
                _, _, accepted = self.run_insight(claim, source)
                self.assertFalse(accepted)  # A scripted positive cannot override code failures.
        # A matched population value cannot approve causality or forecasts.
        for claim in ('Our strategy caused over 7.5 million developers to adopt the platform in fiscal year 2027.',
                      'Over 7.5 million developers guarantee future revenue growth in fiscal year 2027.'):
            _, calls, accepted = self.run_insight(claim, source, False)
            self.assertTrue(calls)
            self.assertFalse(accepted)

    def test_positive_population_still_requires_independent_support_and_real_citation(self):
        claim = 'We serve over 7.5 million active users.'
        checks, calls, accepted = self.run_insight(claim, claim)
        self.assertTrue(accepted)  # Explicit fictional positive semantic answer.
        self.assertEqual(len(calls), 1)
        self.assertTrue(all(c['semantic'] for c in checks))
        self.assertIn('operational_count', calls[0]['task'])
        self.assertFalse(self.run_insight(claim, claim, False)[2])
        self.assertFalse(self.run_insight(claim, 'An unrelated source discusses the business.')[2])

    def test_saved_veev_counts_and_frozen_classifier_hashes(self):
        prepared = ROOT/'diagnostics/VEEV_semantic_v4_attempt_20261204T200620Z/prepared.json'
        if not prepared.is_file():
            self.skipTest('Optional historical contract unavailable')
        code = json.loads(prepared.read_text(encoding='utf-8'))['code']
        for name in ('desk_verifier.py', 'semantic_target_meaning.py'):
            self.assertEqual(code[name], hashlib.sha256((ROOT/name).read_bytes()).hexdigest())
        token = numeric.ACTIVE.set(True)
        try:
            for text, unit, relation in [('More than 200 customers are live.', 'customer', 'gt'),
                                         ('We have 14 commitments.', 'commitment', 'eq')]:
                match = next(verifier.NUMBER.finditer(text))
                description = verifier.describe_target(text, match)
                self.assertEqual((description['unit'], description['relation']), (unit, relation))
            veev = ROOT/'runs/desk/VEEV_2026-12-04_22-36-14_604810/earnings_release.txt'
            if veev.exists():
                line = veev.read_text(encoding='utf-8').splitlines()[18]
                match = re.search(r'\b200\b', line)
                self.assertIsNotNone(match)
                self.assertEqual(verifier.numeric_target_kind(line, match), 'operational_count')
                description = verifier.describe_target(line, match)
                self.assertEqual((description['unit'], description['relation']), ('customer', 'gt'))
                self.assertEqual(line[match.start():match.end()], '200')
        finally:
            numeric.ACTIVE.reset(token)

    def test_stale_marker_fails_before_any_model_request(self):
        client = SemanticFixture(True)
        with tempfile.TemporaryDirectory() as temp, self.assertRaisesRegex(ValueError, 'numeric-context contract'):
            verifier.Verifier(client).run({'compiled_report': numeric.marker().replace(numeric.contract_hash(), '0'*64),
                'saved_filing_texts': {}, 'saved_facts': {}}, Path(temp))
        self.assertFalse(client.calls)

    def test_completed_historical_contracts_with_opt_in_adapter_installed(self):
        historical.AdvisorAttributionTests().test_completed_frozen_veev_and_nvda_contracts_still_validate()


if __name__ == '__main__':
    unittest.main()
