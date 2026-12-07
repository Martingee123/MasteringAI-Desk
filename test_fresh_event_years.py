"""Historical associations are comparison proofs, never semantic approvals."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import agent_team as team
import claim_validation as claims
import desk_verifier as verifier
import fresh_coordinator as coordinator
import fresh_event_years as events
import fresh_research_context as fresh
import fresh_validation
import research_context
import research_roles as roles
import semantic_batches
from test_insight_verifier_compatibility import SemanticFixture
import test_advisor_attribution as historical

ROOT = Path(__file__).parent
SAVED = ROOT/'runs/desk/NVDA_2026-12-04_23-19-12_473354'
SOURCE = ('Our invention of the GPU in 1999 changed computing. '
          'Our introduction of CUDA in 2006 opened parallel processing.')
CLAIM = 'Our innovations include inventing the GPU in 1999 and introducing CUDA in 2006.'


class EventYearTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(fresh_validation.preserve())
        self.enterContext(patch.object(semantic_batches, 'CLASSIFIED_TASK', semantic_batches.CLASSIFIED_TASK))
        self.enterContext(patch.object(research_context, '_bundles', research_context._bundles))
        self.enterContext(patch.object(team, 'generation_guide', team.generation_guide))
        self.enterContext(patch.object(team.TeamManager, 'specialist', team.TeamManager.specialist))
        fresh.install()

    def selected(self, text=SOURCE):
        return {'text.fiction.L1': {'kind': 'text', 'source_id': 'fiction:10-K.txt', 'line': 1, 'text': text}}

    def run_claim(self, claim=CLAIM, source=SOURCE, supported=True, ordinary=False, actual=None):
        client = SemanticFixture(supported)
        report = 'Filings read: 10-K.txt\n'+events.marker()+'\n'
        if ordinary:
            payload = {'id': 'text.fiction.L1', 'record': self.selected(source)['text.fiction.L1'],
                       'source': {'file': '10-K.txt'}}
            report += ('<!-- desk-prose-evidence ["text.fiction.L1"] -->\n<!-- desk-prose -->\n'+claim+
                       '\n<!-- /desk-prose -->\n\n<!-- desk-record '+json.dumps(payload)+' -->\n> '+source+
                       '\n<!-- /desk-record -->\n')
        else:
            report += 'Insight: '+claim+' [10-K.txt, line 1].\n'
        sources = {'compiled_report': report, 'saved_filing_texts': {'10-K.txt': actual or source}, 'saved_facts': {}}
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

    def test_saved_rejection_reproduces_and_exact_event_pairs_clear_early_numeric_error(self):
        if not SAVED.is_dir():
            self.skipTest('Optional historical fixture unavailable')
        read = lambda name: json.loads((SAVED/name).read_text(encoding='utf-8'))
        records = read('evidence_catalog.json')['evidence']
        result = read('role_outputs.json')[roles.RESEARCH]
        supplied = {key: records[key] for key in read('role_evidence_scopes.json')[roles.RESEARCH]}
        block = result['sections']['Overview'][1]
        selected = {key: supplied[key] for key in block['evidence_ids']}
        self.assertTrue(fresh_validation._numeric(block['text'], selected))
        manager = SimpleNamespace(output=SAVED, results={roles.RESEARCH: result}, supplied={roles.RESEARCH: supplied})
        self.assertTrue(coordinator.audit(manager, roles.RESEARCH)['Overview'])
        before = copy.deepcopy(result)
        with coordinator.installed():
            self.assertNotIn('Overview', coordinator.audit(manager, roles.RESEARCH))
        found = events.proofs(block['text'], selected)
        self.assertEqual([(p['event'], p['object'], p['year']) for p in found],
                         [('invention', ('gpu',), '1999'), ('introduction', ('cuda',), '2006')])
        for proof in found:
            self.assertEqual(proof['source_id'], 'text.352a136f4baa.L108')
            self.assertEqual(proof['source_sha256'], hashlib.sha256(selected[proof['source_id']]['text'].encode()).hexdigest())
        self.assertEqual(result, before)
        self.assertEqual(read('research_analyst_correction_audit.json')['status'], 'rejected')

    def test_wrong_year_swaps_events_missing_source_and_distant_years_stay_blocking(self):
        cases = [CLAIM.replace('1999', '1998'), CLAIM.replace('2006', '2005'),
                 'Our innovations include inventing the GPU in 2006 and introducing CUDA in 1999.',
                 'Our innovations include acquiring the GPU in 1999 and introducing CUDA in 2006.',
                 'We invented the Robot in 1999.']
        with coordinator.installed():
            self.assertFalse(roles.financial_numeric_literals(CLAIM, self.selected()))
            self.assertTrue(roles.financial_numeric_literals(CLAIM, {}))
            for text in cases:
                with self.subTest(text=text):
                    self.assertTrue(roles.financial_numeric_literals(text, self.selected()))
            self.assertTrue(roles.financial_numeric_literals('We introduced CUDA in 1999.',
                self.selected('The GPU was released in 1999. We introduced CUDA in 2006.')))

    def test_unrelated_companies_event_nouns_gerunds_and_prefix_years(self):
        pairs = [
            ('Acme launched the Nimbus platform in 2014.', 'Our launch of the Nimbus platform in 2014 was successful.'),
            ('We introduced the Orion service in 2011.', 'In 2011, Acme introduced the Orion service.'),
            ('We acquired Beacon in 2010.', 'Our acquisition of Beacon in 2010 expanded the business.'),
            ('We opened the Atlas facility in 2012.', 'Our opening of the Atlas facility in 2012 expanded capacity.'),
        ]
        with coordinator.installed():
            for claim, source in pairs:
                with self.subTest(claim=claim):
                    self.assertFalse(roles.financial_numeric_literals(claim, self.selected(source)))
                    self.assertTrue(events.proofs(claim, self.selected(source)))

    def test_financial_values_fiscal_guidance_identifiers_and_forecasts_not_event_years(self):
        for text in ('We invested USD 1999 in the GPU.', 'We introduced the GPU in 1999 million dollars.',
                     'Guidance is for fiscal year 2027.', 'We launched GPU-1999.',
                     'We will launch the GPU in 2099.', 'We expect launching the GPU in 1999.',
                     'We did not invent the GPU in 1999.', 'We invented the GPU in 1999-X.',
                     'We opened the service in 1999 stores.'):
            with self.subTest(text=text):
                self.assertFalse(events.proofs(text, self.selected(text)))
        with coordinator.installed():
            for text in ('Revenue was USD 1999.', 'We invented the GPU in 1998.',
                         'We will launch the GPU in 2099.'):
                self.assertTrue(roles.financial_numeric_literals(text, self.selected()))

    def test_insight_has_full_claim_target_and_negative_semantics_still_block(self):
        for supported in (True, False):
            checks, calls, accepted = self.run_claim(supported=supported)
            self.assertEqual(accepted, supported)
            self.assertTrue(calls)
            self.assertEqual(len(checks), 1)
            target = checks[0]['source_binding']['target']
            self.assertEqual(target['kind'], 'context_claim')
            self.assertEqual(target['text'], CLAIM)
            self.assertEqual([c['text'] for c in target['context'] if c['kind'] == 'historical_event_year'], ['1999', '2006'])
        self.assertFalse(self.run_claim('We invented the GPU in 2006.')[2])

    def test_ordinary_prose_receives_independent_full_claim_and_exact_source_binding(self):
        for supported in (True, False):
            checks, calls, accepted = self.run_claim(supported=supported, ordinary=True)
            self.assertEqual(accepted, supported)
            authored = [c for c in checks if c.get('definition', '').startswith('Verify full authored claim, event subjects')]
            self.assertTrue(authored)
            self.assertTrue(all(c['semantic'] for c in authored))
            self.assertTrue(all(c['source_binding']['statement'] == CLAIM for c in authored))
            self.assertEqual(authored[0]['source_binding']['quotation']['line'], 1)
            self.assertIn(CLAIM, calls[0]['context']['compiled_report'])

    def test_missing_or_altered_source_cannot_borrow_event_proofs(self):
        with self.assertRaises(verifier.SemanticResponseError):
            self.run_claim(source=SOURCE, actual='We introduced a different product in 2006.', ordinary=True)

    def test_false_causality_and_forecasts_remain_semantic_failures(self):
        for claim in ('We invented the GPU in 1999, guaranteeing future profits.',
                      'Introducing CUDA in 2006 caused all subsequent revenue growth.'):
            _, calls, accepted = self.run_claim(claim, supported=False)
            self.assertTrue(calls)
            self.assertFalse(accepted)

    def test_unmarked_contract_unchanged_and_stale_marker_rejected(self):
        self.assertTrue(claims.financial_numeric_literals(CLAIM, self.selected()))
        self.assertFalse(any(c['kind'] == 'historical_event_year' for c in verifier.context_spans(CLAIM, SOURCE)))
        client = SemanticFixture(True)
        with tempfile.TemporaryDirectory() as temp, self.assertRaisesRegex(ValueError, 'event-year contract'):
            verifier.Verifier(client).run({'compiled_report': events.marker().replace(events.contract_hash(), '0'*64),
                'saved_filing_texts': {}, 'saved_facts': {}}, Path(temp))
        self.assertFalse(client.calls)

    def test_completed_frozen_contracts_still_validate(self):
        historical.AdvisorAttributionTests().test_completed_frozen_veev_and_nvda_contracts_still_validate()

    def test_fictional_event_year_through_real_fresh_production_gates(self):
        import test_fresh_coordinator as integration
        source = 'Our invention of the Widget engine in 2010 changed manufacturing.'
        claim = 'Our innovations include inventing the Widget engine in 2010.'

        class EventServices(integration.CorrectionServices):
            def sec_documents(self):
                documents = super().sec_documents()
                for url, text in list(documents.items()):
                    if isinstance(text, str) and 'Explicitly fictional test filing' in text:
                        documents[url] = text.replace('<p>Item 1A.', '<p>'+source+'</p><p>Item 1A.')
                return documents

            def model(self, url, **kwargs):
                answer = super().model(url, **kwargs)
                request = json.loads(kwargs['json']['messages'][1]['content'])
                props = request['expected_output']['properties']
                if 'sections' in props and 'recommendation' not in props and 'calculator_requests' not in props:
                    body = answer.json()
                    result = json.loads(body['choices'][0]['message']['content'])
                    ref = next(k for k, v in request['context']['evidence'].items() if v == source)
                    result['sections'][roles.PARTS[0]][0] = {'text': claim, 'evidence_ids': [ref]}
                    body['choices'][0]['message']['content'] = json.dumps(result)
                    return integration.e2e.response(url, body)
                return answer

        for mode in ('valid', 'semantic'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp, coordinator.installed(), \
                    patch.object(integration.e2e, 'FictionalServices', EventServices):
                result = integration.e2e.ProductionEndToEndTests().execute(Path(temp), mode,
                    boundary_context=coordinator.session())
                checks = integration.e2e.read(result.folder, 'verifier_code_checks.json')
                event_checks = [c for c in checks if c.get('definition', '').startswith('Verify full authored claim, event subjects')]
                self.assertTrue(event_checks)
                self.assertTrue(all(c['semantic'] for c in event_checks))
                self.assertTrue(all(c['mark'] == 'correct' for c in event_checks))
                if mode == 'valid':
                    if result.error:
                        raise result.error
                    self.assertIn(claim, result.path.read_text(encoding='utf-8'))
                    self.assertEqual(integration.e2e.read(result.folder, 'desk_manifest.json')['status'], 'completed')
                    self.assertFalse((result.folder/'research_analyst_correction_audit.json').exists())
                else:
                    self.assertIsNotNone(result.error)
                    self.assertFalse((result.folder/'desk_manifest.json').exists())


if __name__ == '__main__':
    unittest.main()
