"""Evidence Pack scaffolding never changes approval or saved agent claims."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import course_evidence as evidence
import course_workflow as workflow
import research_roles as roles
import test_course_workflow as course_tests
import test_one_desk_end_to_end as integration

ROOT = Path(__file__).parent
VEEV = ROOT/'runs/desk/VEEV_2026-12-05_11-04-01_743635'
NVDA = ROOT/'runs/desk/NVDA_2026-12-03_12-40-51_629123'


class EvidenceFirstTests(unittest.TestCase):
    def load(self, folder, role):
        read = lambda n: json.loads((folder/n).read_text(encoding='utf-8'))
        catalog = read('evidence_catalog.json')
        scope = {k: catalog['evidence'][k] for k in read('role_evidence_scopes.json')[role]}
        sources = {p.name: p.read_text(encoding='utf-8') for p in folder.glob('*.txt')}
        return read, catalog['sources'], scope, sources

    def pack(self, folder, role):
        read, sources, scope, texts = self.load(folder, role)
        token = evidence.SOURCE_TEXTS.set(texts)
        try:
            return evidence.evidence_pack(scope, sources, role), scope
        finally:
            evidence.SOURCE_TEXTS.reset(token)

    def test_saved_guidance_and_customer_pack_has_exact_bound_values_and_citations(self):
        pack, scope = self.pack(VEEV, roles.RESEARCH)
        self.assertEqual(set(pack['records']), set(scope))
        self.assertFalse(pack['semantic_approval'])
        row = pack['records']['text.02c4973a1307.L27']
        self.assertEqual(row['citation'], '[earnings_release.txt, line 27]')
        self.assertEqual(row['period'], ['quarter', 4, '2027'])
        self.assertEqual(row['assertion_origin'], 'issuer_guidance')
        self.assertEqual(row['source_text_sha256'], hashlib.sha256(scope[row['evidence_id']]['text'].encode()).hexdigest())
        self.assertEqual([(o['value'], o['currency'], o['scale']) for o in row['observations']],
                         [('950', 'USD', 'million'), ('953', 'USD', 'million')])
        preview = evidence.compact_pack(pack)
        self.assertLessEqual(len(json.dumps(preview, ensure_ascii=True)), 14000)
        self.assertIn('text.02c4973a1307.L50', preview['records'])
        count = preview['records']['text.02c4973a1307.L50']['observations'][0]
        self.assertEqual((count['value'], count['unit'], count['qualifier']), ('1,500', 'customer', 'gt'))
        self.assertTrue(set(preview['records']) <= set(scope))

    def test_saved_calculations_na_comparison_period_and_frozen_price_preserved(self):
        pack, scope = self.pack(NVDA, roles.FINANCIAL)
        for ref in ('subject.operating_margin', 'subject.revenue_growth', 'subject.pe', 'subject.free_cash_flow'):
            row = pack['records'][ref]
            self.assertEqual(row['value'], scope[ref]['value'])
            self.assertEqual(row['definition'], scope[ref]['definition'])
            self.assertEqual(row['unit'], scope[ref]['unit'])
        self.assertTrue(pack['records']['subject.revenue_growth']['comparison_period'])
        fcf = pack['records']['subject.free_cash_flow']
        self.assertEqual(fcf['availability'], 'unavailable')
        self.assertIsNone(fcf['value'])
        self.assertTrue(fcf['limitation'])
        price = pack['records']['price']
        self.assertEqual(price['value'], scope['price']['val'])
        self.assertEqual(price['currency'], 'USD')
        self.assertEqual(price['provenance']['market_price_sha256'], scope['price']['market_price_sha256'])

    def test_modified_records_hashes_source_lines_and_calculations_fail(self):
        read, sources, scope, texts = self.load(NVDA, roles.FINANCIAL)
        token = evidence.SOURCE_TEXTS.set(texts)
        try:
            for fault in ('text', 'line', 'source', 'calculation'):
                altered = copy.deepcopy(scope)
                ref = next(k for k, r in altered.items() if r['kind'] == 'text')
                if fault == 'calculation':
                    altered['subject.operating_margin']['value'] = 999
                elif fault == 'source':
                    altered[ref]['source_id'] = 'invented.txt'
                elif fault == 'line':
                    altered[ref]['line'] = 9999999
                else:
                    altered[ref]['text'] += ' Fabricated amount USD 999 million.'
                with self.subTest(fault=fault), self.assertRaises(ValueError):
                    evidence.evidence_pack(altered, sources, roles.FINANCIAL)
            pack = evidence.evidence_pack(scope, sources, roles.FINANCIAL)
            pack['records']['subject.operating_margin']['value'] = 999
            with self.assertRaises(ValueError):
                evidence.compact_pack(pack)
        finally:
            evidence.SOURCE_TEXTS.reset(token)

    def test_identical_saved_outputs_keep_identical_validation_before_after_pack(self):
        totals = {'blocks': 0, 'numeric_rejections_before': 0, 'numeric_rejections_after': 0, 'missing_or_unknown_id_blocks': 0}
        for folder in (VEEV, NVDA, ROOT/'runs/desk/VEEV_2026-12-05_11-54-33_442439'):
            read = lambda n: json.loads((folder/n).read_text(encoding='utf-8'))
            outputs = read('role_outputs.json')
            original = copy.deepcopy(outputs)
            for role, output in outputs.items():
                _, sources, scope, texts = self.load(folder, role)
                token = evidence.SOURCE_TEXTS.set(texts)
                try:
                    blocks = [b for rows in output['sections'].values() for b in rows]
                    bound = [evidence.selected_bundles({k: scope[k] for k in b['evidence_ids'] if k in scope}, scope) for b in blocks]
                    before = [evidence.validate(b['text'], bundle) for b, bundle in zip(blocks, bound)]
                    evidence.compact_pack(evidence.evidence_pack(scope, sources, role))
                    after = [evidence.validate(b['text'], bundle) for b, bundle in zip(blocks, bound)]
                    self.assertEqual(before, after)
                    totals['blocks'] += len(blocks)
                    totals['numeric_rejections_before'] += sum(bool(v['errors']) for v in before)
                    totals['numeric_rejections_after'] += sum(bool(v['errors']) for v in after)
                    totals['missing_or_unknown_id_blocks'] += sum(not b['evidence_ids'] or any(k not in scope for k in b['evidence_ids']) for b in blocks)
                finally:
                    evidence.SOURCE_TEXTS.reset(token)
            self.assertEqual(outputs, original)
        print('EVIDENCE PACK SAVED DIFFERENTIAL:', totals)

    def test_initial_correction_and_manager_handoff_preserves_real_completion(self):
        class Inspect(course_tests.CorrectionServices):
            fault = 'missing'
            def model(service, url, **kwargs):
                envelope = json.loads(kwargs['json']['messages'][1]['content'])
                context = envelope['context']
                if 'generation_guide' in context:
                    preview = context['generation_guide']['evidence_pack']
                    self.assertFalse(preview['semantic_approval'])
                    self.assertLessEqual(len(json.dumps(preview, ensure_ascii=True)), 14000)
                if 'required_parts' in context:
                    self.assertIn('evidence_pack', context)
                return super().model(url, **kwargs)
        with tempfile.TemporaryDirectory() as temp, patch.object(integration, 'TICKER', 'ORBX'):
            result = course_tests.CourseTests().execute(Path(temp), services=Inspect)
            if result.error:
                raise result.error
            manifest = integration.read(result.folder, 'desk_manifest.json')
            self.assertEqual(manifest['status'], 'completed')
            self.assertEqual(len(result.services.model_calls), 8)
            snapshots = list(result.folder.glob('*_evidence_pack_*.json'))
            self.assertTrue(snapshots)
            for path in snapshots:
                self.assertEqual(manifest['evidence'][path.name], hashlib.sha256(path.read_bytes()).hexdigest())
            for call in result.services.model_calls:
                preview = call['context'].get('generation_guide', {}).get('evidence_pack')
                if preview:
                    role = preview['role'].lower().replace(' ', '_')
                    self.assertTrue((result.folder/(role+'_evidence_pack_'+preview['pack_sha256'][:16]+'.json')).is_file())
            catalog = integration.read(result.folder, 'evidence_catalog.json')['evidence']
            metric = catalog['subject.operating_margin']
            compiled = (result.folder/'compiled_report.md').read_text(encoding='utf-8')
            self.assertIn(f"subject.operating_margin: {metric['arithmetic']} = {metric['value']} {metric['unit']}", compiled)
            checks = integration.read(result.folder, 'verifier_code_checks.json')
            self.assertEqual(sum(c.get('check_kind') == 'authored_claim' for c in checks), 9)


if __name__ == '__main__':
    unittest.main()
