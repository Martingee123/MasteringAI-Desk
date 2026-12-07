"""Source-bound target regressions; semantic judgments are explicit fixtures.

These tests check construction, binding and rejection mechanics, not live-model
accuracy. Historical requests and decisions remain immutable, including errors.
"""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from desk_verifier import (Verifier, SemanticResponseError, semantic_targets,
    semantic_response_schema, validate_semantic_response, require_verified_completion,
    normalized, semantic_request_report)
from semantic_batches import plan_batches
from test_insight_verifier_compatibility import SemanticFixture

ROOT = Path(__file__).parent


class SemanticTargetTests(unittest.TestCase):
    def quote(self, text, source=None):
        sources = {'saved_filing_texts': {'10-K.txt': source or text}, 'saved_facts': {}}
        verifier = Verifier(None)
        _, checks = verifier.check_record({'record': {'kind': 'text', 'text': text},
            'source': {'file': '10-K.txt'}}, '> '+text+'\n', sources)
        return checks

    def insight(self, claim, source, supported=True):
        client = SemanticFixture(supported)
        sources = {'compiled_report': 'Filings read: 10-K.txt\n\nInsight: '+claim+' [10-K.txt, line 1]\n',
                   'saved_filing_texts': {'10-K.txt': source}, 'saved_facts': {}}
        original = copy.deepcopy(sources)
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            verifier = Verifier(client)
            verifier.run(sources, folder)
            accepted = True
            try:require_verified_completion(folder)
            except ValueError:accepted = False
        self.assertEqual(sources, original)
        return verifier.checks, client.calls, accepted

    def test_supported_fiscal_years_are_claim_context_not_financial_amounts(self):
        for claim in ('Results in fiscal year 2027.', 'Results in fiscal 2027.', 'Results in FY2027.'):
            checks, calls, accepted = self.insight(claim, 'Results in fiscal year 2027.')
            self.assertTrue(accepted)
            self.assertTrue(calls)
            self.assertEqual(len(checks), 1)
            target = checks[0]['source_binding']['target']
            self.assertEqual(target['kind'], 'context_claim')
            self.assertEqual(target['context'][0]['kind'], 'reporting_period')

    def test_invented_years_and_incompatible_quarters_fail_even_positive_model(self):
        for claim in ('Results in FY2028.', 'Results in fiscal 2028.', 'Results in second quarter fiscal 2027.'):
            checks, _, accepted = self.insight(claim, 'Results in first quarter fiscal year 2027.')
            self.assertFalse(accepted)
            self.assertTrue(any(c['mark'] != 'correct' for c in checks))

    def test_documented_identifiers_are_context_and_invented_identifiers_fail(self):
        source = 'The X20 product and PA-400 firewall use Unit 42 expertise.'
        for claim, supported in ((source, True), ('The X20 product uses Unit 42 expertise.', True),
                                 ('The X30 product uses Unit 42 expertise.', False),
                                 ('The PA-500 firewall uses Unit 42 expertise.', False)):
            checks, calls, accepted = self.insight(claim, source)
            self.assertEqual(accepted, supported)
            self.assertTrue(calls)
            self.assertTrue(all(c['source_binding']['target']['kind'] == 'context_claim' for c in checks))

    def test_dates_and_nonfinancial_counts_still_get_full_claim_review(self):
        for source in ('We reported results on Nov. 17, 2026.', 'We operate 2 segments.'):
            checks = self.quote(source)
            self.assertEqual(len(checks), 1)
            self.assertEqual(checks[0]['source_binding']['target']['kind'], 'context_claim')
            self.assertTrue(checks[0]['semantic'])
            _, _, accepted = self.insight(source, source, supported=False)
            self.assertFalse(accepted)

    def test_each_financial_value_has_its_own_exact_span_and_period_context(self):
        statement = 'Revenue rose 68% in fiscal year 2027; operating margin was 25%.'
        checks = self.quote(statement)
        self.assertEqual([c['original'] for c in checks], ['68', '25'])
        for check in checks:
            binding = check['source_binding']
            target = binding['target']
            self.assertEqual(statement[target['start']:target['end']], check['original'])
            self.assertEqual(target['kind'], 'financial_number')
            self.assertEqual(target['context'][0]['text'], 'fiscal year 2027')
            self.assertEqual(target['offset_basis'], 'quote')
            self.assertEqual(check['quote'], statement)
            self.assertNotIn('statement', binding)  # Do not resend long quotes.
        self.assertEqual(len(set(semantic_targets(checks).values())), 2)

    def test_amounts_rates_and_forecasts_are_not_erased_as_periods_or_codes(self):
        for text in ('Revenue was USD 2027 million in fiscal 2027.',
                     'Growth was 99% for the X20 product in FY2027.',
                     'Forecast revenue is 500 million in fiscal 2027.'):
            checks = self.quote(text)
            self.assertTrue(any(c['source_binding']['target']['kind'] == 'financial_number' for c in checks))
        checks, _, accepted = self.insight('Revenue was USD 43 million in FY2027.',
                                          'Revenue was USD 42 million in fiscal 2027.')
        self.assertFalse(accepted)
        self.assertTrue(any(c['mark'] != 'correct' for c in checks))

    def test_faithful_paraphrase_and_harmless_hyphen_spacing(self):
        checks, calls, accepted = self.insight('The PA\u2011400 firewall generated USD 42 million in FY2027.',
                                              'The PA-400 firewall generated USD 42 million in fiscal year 2027.')
        self.assertTrue(accepted)
        self.assertTrue(calls)
        self.assertEqual([c['original'] for c in checks], ['42'])

    def test_altered_causality_period_currency_scale_require_negative_semantic_handling(self):
        source = 'Widget revenue was USD 42 million in fiscal year 2027.'
        for claim in ('The strategy caused Widget revenue of USD 42 million in fiscal 2027.',
                      'Widget profit was USD 42 million in fiscal 2027.',
                      'Widget revenue was EUR 42 million in fiscal 2027.',
                      'Widget revenue was USD 42 billion in fiscal 2027.'):
            checks, calls, accepted = self.insight(claim, source, supported=False)
            self.assertFalse(accepted)
            self.assertTrue(calls)
            self.assertTrue(any(c['mark'] != 'correct' for c in checks))

    def test_swapped_target_echo_missing_and_fabricated_ids_fail(self):
        checks = self.quote('Revenue grew 68% and margin was 25%.')
        targets = semantic_targets(checks)
        keys = list(targets)
        answer = {'checks': {k: {'supported': True, 'reason': 'Fixture judgment.',
            'correction': None, 'target': targets[k]} for k in keys}}
        validate_semantic_response(answer, keys, targets)
        swapped = copy.deepcopy(answer)
        swapped['checks'][keys[0]]['target'] = targets[keys[1]]
        with self.assertRaises(SemanticResponseError):validate_semantic_response(swapped, keys, targets)
        missing = copy.deepcopy(answer)
        missing['checks'][keys[0]].pop('target')
        with self.assertRaises(SemanticResponseError):validate_semantic_response(missing, keys, targets)
        for actual in ({}, {'invented': answer['checks'][keys[0]]}):
            with self.assertRaises(SemanticResponseError):validate_semantic_response({'checks': actual}, keys, targets)

    def test_missing_citations_do_not_borrow_support(self):
        for filename, line in (('invented.txt', 1), ('10-K.txt', 99)):
            source = {'compiled_report': f'Filings read: 10-K.txt\n\nInsight: Revenue was USD 42 million. [{filename}, line {line}]\n',
                      'saved_filing_texts': {'10-K.txt': 'Revenue was USD 42 million.'}, 'saved_facts': {}}
            with tempfile.TemporaryDirectory() as temp:
                try:
                    verifier = Verifier(SemanticFixture())
                    verifier.run(source, Path(temp))
                except SemanticResponseError:continue
                self.assertTrue(any(c['mark'] != 'correct' for c in verifier.checks))

    def test_existing_batcher_preserves_one_call_and_strict_targets(self):
        statement = 'Revenue grew 68% in fiscal year 2027; margin was 25%.'
        checks = self.quote(statement)
        sources = {'saved_filing_texts': {'10-K.txt': statement}, 'saved_facts': {}}
        targets = semantic_targets(checks)
        batches = plan_batches(checks, sources, statement, 'Fixture persona',
            lambda ids: semantic_response_schema(ids, targets), normalized, SemanticResponseError)
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0]['ids'], [c['id'] for c in checks])
        for key in targets:
            self.assertEqual(batches[0]['schema']['properties']['checks']['properties'][key]['properties']['target']['enum'], [targets[key]])

    def test_legacy_persona_keeps_old_request_contract_for_saved_replay(self):
        client = SemanticFixture()
        source = 'Results in fiscal year 2027.'
        sources = {'compiled_report': 'Filings read: 10-K.txt\n\nInsight: '+source+' [10-K.txt, line 1]\n',
                   'saved_filing_texts': {'10-K.txt': source}, 'saved_facts': {}}
        with tempfile.TemporaryDirectory() as temp:
            verifier = Verifier(client)
            verifier.run(sources, Path(temp), instructions='Historical persona without a target contract.')
        self.assertFalse(verifier.precise_targets)
        self.assertEqual([c['original'] for c in verifier.checks], ['2027'])
        self.assertFalse(semantic_targets(verifier.checks))


class SavedSemanticTargetTests(unittest.TestCase):
    def test_historical_quote_batch_counts_do_not_increase(self):
        for relative in ('runs/desk/NVDA_2026-12-02_00-06-45_799693',
                         'runs/live/PANW_2026-11-22_16-40-43_157876'):
            folder = ROOT/relative
            if not folder.exists():self.skipTest('Historical fixtures unavailable')
            source = {'saved_filing_texts': {p.name: p.read_text(encoding='utf-8') for p in folder.glob('*.txt')},
                      'saved_facts': {}}
            quotes = {(row['file'], row['quote']) for row in json.loads((folder/'verifier_code_checks.json').read_text(encoding='utf-8'))
                      if row.get('semantic') and row.get('file') in source['saved_filing_texts'] and row.get('quote')}
            counts = []
            for precise in (False, True):
                verifier = Verifier(None)
                verifier.precise_targets = precise
                for filename, quote in sorted(quotes):
                    verifier.check_record({'record': {'kind': 'text', 'text': quote}, 'source': {'file': filename}}, '> '+quote+'\n', source)
                targets = semantic_targets(verifier.checks)
                counts.append(len(plan_batches(verifier.checks, source,
                    semantic_request_report((folder/'compiled_report.md').read_text(encoding='utf-8')),
                    (ROOT/'roles/verifier.txt').read_text(encoding='utf-8'),
                    lambda ids: semantic_response_schema(ids, targets), normalized, SemanticResponseError)))
            with self.subTest(run=folder.name):self.assertLessEqual(counts[1], counts[0])

    def test_historical_supported_context_and_targets_without_changing_decisions(self):
        paths = [ROOT/'runs/desk/NVDA_2026-12-02_00-06-45_799693',
                 ROOT/'runs/live/PANW_2026-11-22_16-40-43_157876']
        if not all((p/'verifier_code_checks.json').exists() for p in paths):self.skipTest('Historical fixtures unavailable')
        count = 0
        for folder in paths:
            before = (folder/'verifier_semantic_results.json').read_bytes()
            verdicts = json.loads(before)['checks']
            sources = {'saved_filing_texts': {p.name: p.read_text(encoding='utf-8') for p in folder.glob('*.txt')},
                       'saved_facts': {}}
            for row in json.loads((folder/'verifier_code_checks.json').read_text(encoding='utf-8')):
                if verdicts.get(row['id'], {}).get('supported') is not False:continue
                with self.subTest(run=folder.name, id=row['id']):
                    verifier = Verifier(None)
                    _, checks = verifier.check_record({'record': {'kind': 'text', 'text': row['quote']},
                        'source': {'file': row['file']}}, '> '+row['quote']+'\n', sources)
                    # Context remains attached to the full financial claim; it
                    # is never a financial-value target or automatically approved.
                    self.assertNotIn(row['original'], [c['original'] for c in checks])
                    self.assertTrue(checks)
                    self.assertTrue(all(c.get('semantic') for c in checks))
                    count += 1
            self.assertEqual(before, (folder/'verifier_semantic_results.json').read_bytes())
        self.assertEqual(count, 7)


if __name__ == '__main__':unittest.main()
