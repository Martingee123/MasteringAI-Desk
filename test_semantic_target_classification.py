"""Classification is not approval: saved failures are inputs, never verdict fixtures."""
import json
from pathlib import Path
import tempfile
import unittest

from desk_verifier import (Verifier, normalized, semantic_targets,
                           semantic_response_schema, SemanticResponseError,
                           require_verified_completion)
from semantic_batches import plan_batches, TASK
import test_semantic_target_reliability as target_fixtures
from test_insight_verifier_compatibility import SemanticFixture

ROOT = Path(__file__).parent
SAVED = ROOT/'runs/desk/VEEV_human_candidate_20261204T173156Z'


class TargetClassificationTests(unittest.TestCase):
    def quote(self, text, source=None):
        return target_fixtures.SemanticTargetTests().quote(text, source)

    def insight(self, claim, source, supported):
        return target_fixtures.SemanticTargetTests().insight(claim, source, supported)

    def test_saved_twelve_negative_targets_reproduced_with_correct_kinds(self):
        if not SAVED.exists(): self.skipTest('Read-only saved VEEV contract unavailable')
        codes = json.loads((SAVED/'verifier_code_checks.json').read_text(encoding='utf-8'))
        verdicts = json.loads((SAVED/'verifier_semantic_results.json').read_text(encoding='utf-8'))
        expected = {1:'document_heading', 2:'financial_number',
                    **{n:'operational_count' for n in range(3,10)},
                    13:'footnote_marker', 14:'context_claim', 16:'financial_number'}
        for number, kind in expected.items():
            old = next(c for c in codes if c['id'] == f'number_{number}')
            with self.subTest(check=old['id']):
                self.assertFalse(verdicts['checks'][old['id']]['supported'])
                target = old['source_binding']['target']
                checks = self.quote(old['quote'], (SAVED/old['file']).read_text(encoding='utf-8'))
                check = next(c for c in checks if c['source_binding']['target']['start'] == target['start'])
                new = check['source_binding']['target']
                self.assertEqual(new['kind'], kind)
                for field in ('start','end','text','offset_basis'):
                    self.assertEqual(new[field], target[field])
                self.assertTrue(check['semantic'])
                self.assertEqual(check['quote'], old['quote'])
                # Provisional source binding never removes independent review.
                self.assertIn(check['id'], semantic_targets(checks))

    def test_counts_headings_footnotes_and_unknown_numbers_remain_reviewed(self):
        for text, kind in [('ITEM 1. BUSINESS.', 'document_heading'),
                           ('Operating income was USD 42 million. (2)', 'footnote_marker'),
                           ('We added 28 Vault CRM customers.', 'operational_count'),
                           ('We secured 14 top 20 commitments.', 'operational_count'),
                           ('The source states 17.', 'source_number')]:
            with self.subTest(text=text):
                checks = self.quote(text)
                self.assertIn(kind, [c['source_binding']['target']['kind'] for c in checks])
                self.assertTrue(all(c['semantic'] for c in checks))
                self.assertEqual([text[c['source_binding']['target']['start']:c['source_binding']['target']['end']]
                                  for c in checks], [c['source_binding']['target']['text'] for c in checks])

    def test_altered_counts_amounts_and_footnote_bindings_fail_even_positive_verdict(self):
        for claim, source in [('We added 29 customers.', 'We added 28 customers.'),
                              ('Revenue was USD 43 million.', 'Revenue was USD 42 million.'),
                              ('Operating income was USD 42 million. (3)', 'Operating income was USD 42 million. (2)'),
                              ('ITEM 2. BUSINESS.', 'ITEM 1. BUSINESS.')]:
            with self.subTest(claim=claim):
                checks = self.quote(claim, source)
                self.assertTrue(any(c['mark'] == 'unsupported' for c in checks))

    def test_financial_amounts_and_percentages_keep_precise_financial_targets(self):
        for text in ('Revenue was USD 2027 million in fiscal 2027.',
                     'Growth was 10% and total revenues between $3,714 and $3,717 million.',
                     'Operating margin was 25% and the P/E ratio was 31.7x.'):
            checks = self.quote(text)
            self.assertTrue(all(c['source_binding']['target']['kind']=='financial_number' for c in checks))

    def test_negative_verdict_blocks_copied_quotes_and_authored_claims(self):
        for claim, source in [('We added 28 customers.', 'We added 28 customers.'),
                              ('The strategy caused 28 customer wins.', 'We added 28 customers.'),
                              ('Revenue will reach USD 42 billion.', 'Revenue was USD 42 million.'),
                              ('Revenue was EUR 42 million.', 'Revenue was USD 42 million.'),
                              ('Annual revenue guidance is USD 950 million.', 'Quarterly revenue guidance is USD 950 million.')]:
            checks, calls, accepted = self.insight(claim, source, False)
            self.assertFalse(accepted)
            self.assertTrue(calls)
            self.assertTrue(any(c['mark'] != 'correct' for c in checks))

    def test_exact_copied_quotation_cannot_bypass_negative_semantic_verdict(self):
        text='We added 28 customers.'
        payload={'id':'fictional.text','record':{'kind':'text','text':text},
                 'source':{'file':'10-K.txt'}}
        sources={'compiled_report':'Filings read: 10-K.txt\n\n<!-- desk-record '+json.dumps(payload)+' -->\n> '+text+'\n<!-- /desk-record -->\n',
                 'saved_filing_texts':{'10-K.txt':text},'saved_facts':{}}
        for supported in (False,True):
            with tempfile.TemporaryDirectory() as temp:
                folder=Path(temp)
                client=SemanticFixture(supported)
                verifier=Verifier(client)
                verifier.run(sources,folder)
                self.assertTrue(client.calls)
                if supported:require_verified_completion(folder)
                else:
                    with self.assertRaises(ValueError):require_verified_completion(folder)

    def test_draft_insights_are_scoped_and_citation_valid_without_approval(self):
        folder=ROOT/'diagnostics/VEEV_semantic_target_repair_insight_plan'
        if not (folder/'proposal.json').exists() or not SAVED.exists():self.skipTest('Local plan unavailable')
        from insight_contract import insight_errors, part_insight_audit, opening_paragraph
        plan=json.loads((folder/'proposal.json').read_text(encoding='utf-8'))
        self.assertEqual(plan['status'],'PROPOSAL_ONLY_NOT_AUTHORIZED')
        self.assertIsNone(plan['authorization'])
        self.assertFalse(plan['semantic_approval'])
        original=json.loads((SAVED/'role_outputs.json').read_text(encoding='utf-8'))
        catalog=json.loads((SAVED/'evidence_catalog.json').read_text(encoding='utf-8'))['evidence']
        scopes=json.loads((SAVED/'role_evidence_scopes.json').read_text(encoding='utf-8'))
        opening=opening_paragraph((SAVED/'earnings_release.txt').read_text(encoding='utf-8'))
        for edit in plan['edits']:
            self.assertEqual(edit['original_object'],original[edit['role']]['insight'])
            insight=edit['proposed_object']
            block={'text':insight['text'],'evidence_ids':insight['evidence_ids']}
            supplied={k:catalog[k] for k in scopes[edit['role']]}
            self.assertEqual(insight_errors(block,supplied),[])
            self.assertEqual(part_insight_audit([block],supplied,opening)[0],[])

    def test_saved_genuine_period_errors_still_require_full_claim_review(self):
        if not SAVED.exists(): self.skipTest('Saved VEEV contract unavailable')
        roles = json.loads((SAVED/'role_outputs.json').read_text(encoding='utf-8'))
        lines=(SAVED/'earnings_release.txt').read_text(encoding='utf-8').splitlines()
        from insight_contract import parse_insight
        for role in ('Research Analyst', 'Investment Advisor'):
            original=roles[role]['insight']['text']
            claim=parse_insight(original)['claim']
            sources={'compiled_report':'Filings read: earnings_release.txt\n\n'+original+'\n',
                     'saved_filing_texts':{'earnings_release.txt':'\n'.join(lines)},'saved_facts':{}}
            with tempfile.TemporaryDirectory() as temp:
                verifier=Verifier(SemanticFixture(False))
                verifier.run(sources,Path(temp))
                with self.assertRaises(ValueError):require_verified_completion(Path(temp))
            self.assertTrue(all(c['source_binding']['statement']==claim for c in verifier.checks))
            targets=semantic_targets(verifier.checks)
            batches=plan_batches(verifier.checks,sources,original,
                (ROOT/'roles/verifier.txt').read_text(encoding='utf-8'),
                lambda ids:semantic_response_schema(ids,targets),normalized,SemanticResponseError)
            selected=batches[0]['context']['saved_filing_texts']['earnings_release.txt']
            self.assertIn('L26: '+lines[25],selected)
            self.assertIn('L27: '+lines[26],selected)

    def test_batch_task_uses_kinds_without_changing_legacy_persona(self):
        text='We added 28 customers.'
        checks=self.quote(text)
        sources={'saved_filing_texts':{'10-K.txt':text},'saved_facts':{}}
        targets=semantic_targets(checks)
        for persona in ('Historical persona', (ROOT/'roles/verifier.txt').read_text(encoding='utf-8')):
            batches=plan_batches(checks,sources,text,persona,
                lambda ids:semantic_response_schema(ids,targets),normalized,SemanticResponseError)
            self.assertEqual(len(batches),1)
            if persona=='Historical persona': self.assertTrue(batches[0]['task'].startswith(TASK))
            else: self.assertIn('actual kind, meaning, period and definition',batches[0]['task'])

    def test_completed_nvda_quotes_reclassify_without_losing_source_spans(self):
        folder=ROOT/'runs/desk/NVDA_2026-12-03_12-40-51_629123'
        if not folder.exists():self.skipTest('Saved NVDA fixture unavailable')
        snapshot=(folder/'verifier_code_checks.json').read_bytes()
        rows=json.loads(snapshot)
        seen=set()
        for old in rows:
            if not old.get('semantic') or not old.get('quote') or old.get('quoted_input'):continue
            identity=(old.get('file'),old['quote'])
            if identity in seen:continue
            seen.add(identity)
            checks=self.quote(old['quote'], (folder/old['file']).read_text(encoding='utf-8'))
            self.assertTrue(checks)
            self.assertTrue(all(c['semantic'] for c in checks))
        self.assertTrue(seen)
        self.assertEqual(snapshot,(folder/'verifier_code_checks.json').read_bytes())


if __name__=='__main__':unittest.main()
