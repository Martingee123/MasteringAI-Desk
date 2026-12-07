"""Phase 5 offline validation for evidence matching and actionable correction feedback."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest

import agent_team as team
import course_evidence as evidence
import course_workflow as workflow
import fresh_coordinator as bounded
import research_roles as roles
import test_course_workflow as production
import test_one_desk_end_to_end as integration

ROOT = Path(__file__).parent
SAVED = ROOT / 'runs/desk/VEEV_2026-12-05_13-28-39_003917'


class FinalEvidenceAndCorrectionRepairTests(unittest.TestCase):
    def setUp(self):
        self.read = lambda n: json.loads((SAVED / n).read_text(encoding='utf-8'))
        self.catalog = self.read('evidence_catalog.json')
        self.scopes = {
            role: {k: self.catalog['evidence'][k] for k in ids}
            for role, ids in self.read('role_evidence_scopes.json').items()
        }
        self.outputs = self.read('role_outputs.json')
        self.sources = {p.name: p.read_text(encoding='utf-8') for p in SAVED.glob('*.txt')}
        token = evidence.SOURCE_TEXTS.set(self.sources)
        self.addCleanup(evidence.SOURCE_TEXTS.reset, token)

    def check(self, role, block):
        scope = self.scopes[role]
        selected = {k: scope[k] for k in block['evidence_ids'] if k in scope}
        return evidence.validate(block['text'], evidence.selected_bundles(selected, scope))

    def manager(self, folder, client=None):
        mgr = team.TeamManager(SAVED, client)
        mgr.output = folder
        mgr.catalog.records = copy.deepcopy(self.catalog['evidence'])
        mgr.catalog.sources = copy.deepcopy(self.catalog['sources'])
        mgr.results = copy.deepcopy(self.outputs)
        mgr.supplied = copy.deepcopy(self.scopes)
        mgr.errors = {part: [] for part in roles.PARTS}
        for src in mgr.sources.values():
            path = SAVED / src['file']
            if path.is_file():
                shutil.copyfile(path, folder / path.name)
        return mgr

    def test_replay_both_saved_veev_false_positives_now_pass(self):
        # 1) Saved 16% subscription revenue growth in Research Analyst 1 Market Positioning
        r1 = self.read('research_analyst_1_output.json')
        mkt_block = r1['sections'][roles.PARTS[1]][0]
        res1 = self.check(roles.RESEARCH, mkt_block)
        self.assertEqual(res1['errors'], [])
        sub_pct = next(t for t in res1['targets'] if t['text'] == '16')
        self.assertTrue(sub_pct['supported'])
        self.assertEqual(sub_pct['proof']['meaning']['measure'], 'subscription_revenue')
        self.assertFalse(res1['semantic_approval'])

        # 2) Saved 1,552-customer dated observation in Research Analyst 2 patch
        r2 = self.read('research_analyst_2_output.json')
        ov_patch = {
            'text': r2['/sections/Overview/0/text'],
            'evidence_ids': r2['/sections/Overview/0/evidence_ids'],
        }
        res2 = self.check(roles.RESEARCH, ov_patch)
        self.assertEqual(res2['errors'], [])
        cust = next(t for t in res2['targets'] if t['text'] == '1,552')
        self.assertTrue(cust['supported'])
        self.assertEqual(cust['proof']['source_id'], 'text.3d9e87195af3.L684')
        self.assertFalse(res2['semantic_approval'])

        # Saved historical verdicts on disk remain untouched
        self.assertEqual(self.read('research_analyst_correction_audit.json')['status'], 'rejected')
        self.assertFalse(self.read('review_final.json')['checks'][roles.PARTS[1]]['passed'])
        self.assertFalse(self.read('review_final.json')['checks'][roles.PARTS[0]]['passed'])

    def test_subscription_growth_adversarial_mutations_rejected(self):
        r1 = self.read('research_analyst_1_output.json')
        base = r1['sections'][roles.PARTS[1]][0]
        # Wrong subscription growth percentage
        wrong_pct = {**base, 'text': base['text'].replace('16%', '17%')}
        self.assertTrue(self.check(roles.RESEARCH, wrong_pct)['errors'])
        # Wrong revenue metric (swapping 18% total vs 16% subscription, or calling 16% total revenue)
        wrong_metric_1 = {
            'text': 'Total revenues for the third quarter were $953.4 million, up 16% year-over-year.',
            'evidence_ids': ['text.02c4973a1307.L13'],
        }
        wrong_metric_2 = {
            'text': 'Subscription revenues for the third quarter increased 18% year-over-year to $792.2 million.',
            'evidence_ids': ['text.02c4973a1307.L13'],
        }
        wrong_metric_3 = {
            'text': 'Total growth was 16% in the third quarter.',
            'evidence_ids': ['text.02c4973a1307.L13'],
        }
        for bad in (wrong_metric_1, wrong_metric_2, wrong_metric_3):
            with self.subTest(text=bad['text']):
                self.assertTrue(self.check(roles.RESEARCH, bad)['errors'])
        # Wrong fiscal period
        wrong_period = {
            'text': 'Subscription revenues for the fourth quarter increased 16% year-over-year to $792.2 million.',
            'evidence_ids': ['text.02c4973a1307.L13'],
        }
        self.assertTrue(self.check(roles.RESEARCH, wrong_period)['errors'])
        # Inline YoY modifier between % and subscription revenues still binds correctly
        valid_yoy = {
            'text': 'Total revenues for the third quarter were $953.4 million, up 18% year-over-year, driven by a 16% year-over-year increase in subscription revenues to $792.2 million.',
            'evidence_ids': ['text.02c4973a1307.L13'],
        }
        self.assertEqual(self.check(roles.RESEARCH, valid_yoy)['errors'], [])

    def test_dated_customer_count_adversaries_and_non_vector_dates(self):
        r2 = self.read('research_analyst_2_output.json')
        base = {
            'text': r2['/sections/Overview/0/text'],
            'evidence_ids': r2['/sections/Overview/0/evidence_ids'],
        }
        for old, new in [
            ('1,552 customers', '1,553 customers'),          # wrong customer count
            ('1,552 customers', '1,477 customers'),          # wrong year's count for Jan 31 2026
            ('1,552 customers', 'more than 1,552 customers'),  # wrong qualifier
            ('January\u202f31\u202f2026', 'January 31, 2025'),  # wrong observation date
        ]:
            changed = {**base, 'text': base['text'].replace(old, new)}
            with self.subTest(old=old, new=new):
                self.assertTrue(self.check(roles.RESEARCH, changed)['errors'])

        # Confusing calendar observation date with fiscal reporting period must fail
        fiscal_confused = {
            'text': 'In fiscal 2026, the company served 1,552 customers.',
            'evidence_ids': ['text.3d9e87195af3.L684'],
        }
        self.assertTrue(self.check(roles.RESEARCH, fiscal_confused)['errors'])

        # Swapped two dates in the same sentence must fail
        swapped = {
            'text': 'As of January 31, 2025, Veeva served 1,552 customers, and as of January 31, 2026, Veeva served 1,477 customers.',
            'evidence_ids': ['text.3d9e87195af3.L684'],
        }
        self.assertTrue(self.check(roles.RESEARCH, swapped)['errors'])

        # Single-date (non-respectively) source observation date binding
        row = {
            'kind': 'text',
            'source_id': '10-K:fiction:10-K.txt',
            'line': 1,
            'text': 'As of January 31, 2026, we served 1,552 customers, compared to 1,477 customers as of January 31, 2025.',
        }
        bundles = evidence.selected_bundles({'text.fict.L1': row})
        self.assertEqual(evidence.validate('As of January 31, 2026, we served 1,552 customers.', bundles)['errors'], [])
        self.assertTrue(evidence.validate('As of January 31, 2025, we served 1,552 customers.', bundles)['errors'])
        self.assertTrue(evidence.validate('In fiscal 2026, we served 1,552 customers.', bundles)['errors'])

    def test_missing_id_wrong_line_duplicate_and_unsupported_forward_inference(self):
        # Missing evidence ID
        ov = self.outputs[roles.RESEARCH]['sections'][roles.PARTS[0]][0]
        self.assertTrue(self.check(roles.RESEARCH, {**ov, 'evidence_ids': []})['errors'])
        # Unselected inline evidence ID in prose
        bad_inline = {
            'text': 'Veeva serves more than 1,500 customers (text.02c4973a1307.L50).',
            'evidence_ids': ['text.3d9e87195af3.L143'],
        }
        self.assertTrue(self.check(roles.RESEARCH, bad_inline)['errors'])

        # Saved Financial Analyst citation error
        fa_insight = self.outputs[roles.FINANCIAL]['insight']
        self.assertTrue(workflow.insight_errors(fa_insight, self.scopes[roles.FINANCIAL]))
        # Saved Financial Analyst patch ($400 million model-calculated sum) still fails
        fa2 = self.read('financial_analyst_2_output.json')
        fa_patched = {'text': fa2['/insight/text'], 'evidence_ids': fa2['/insight/evidence_ids']}
        self.assertTrue(workflow.insight_errors(fa_patched, self.scopes[roles.FINANCIAL]))

        # Saved Advisor duplicate Insight
        mgr = SimpleNamespace(results=self.outputs)
        self.assertTrue(workflow.duplicate_insight_errors(mgr, roles.ADVISOR))
        # Saved Advisor patch (missing [file, line N] citation & unsupported 13.9% on L27)
        adv2 = self.read('investment_advisor_2_output.json')
        adv_patched = {'text': adv2['/insight/text'], 'evidence_ids': adv2['/insight/evidence_ids']}
        self.assertTrue(workflow.insight_errors(adv_patched, self.scopes[roles.ADVISOR]))

        # Unsupported forward-looking inference still requires Manager/Verifier semantic approval
        from course_evidence import Verifier
        forward_claim = 'Subscription revenue growth will certainly accelerate next year.'
        entry = {'evidence': evidence.selected_bundles({'text.02c4973a1307.L13': self.scopes[roles.RESEARCH]['text.02c4973a1307.L13']}, self.scopes[roles.RESEARCH])}
        checks = Verifier(None).authored_check(forward_claim, entry, {}, 'forward-key')
        self.assertEqual(len(checks), 1)
        self.assertTrue(checks[0]['semantic'])
        self.assertIn('independent', checks[0]['reason'].lower())

    def test_actionable_correction_feedback_is_role_scoped_and_never_auto_inserts(self):
        captured = {}
        class Stop(Exception):
            pass
        class CaptureClient:
            def call(self, role, task, context, schema):
                captured[role] = copy.deepcopy(context)
                raise Stop()

        with tempfile.TemporaryDirectory() as tmp, workflow.installed():
            mgr = self.manager(Path(tmp), CaptureClient())
            before_results = copy.deepcopy(mgr.results)
            failures = {p: c['issues'] for p, c in self.read('review_initial.json')['checks'].items() if not c['passed']}

            for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR):
                with self.assertRaises(Stop):
                    bounded.correct(mgr, role, failures)
            # Results are never modified automatically when no edit was applied
            self.assertEqual(mgr.results, before_results)

            # Research feedback identifies exact field, unsupported 1,500, and eligible text.02c4973a1307.L50
            rf = captured[roles.RESEARCH]['field_feedback']
            ov_fb = rf['/sections/Overview/0/text']
            self.assertEqual(ov_fb['path'], '/sections/Overview/0/text')
            self.assertEqual(ov_fb['selected_evidence_ids'], ['text.3d9e87195af3.L142', 'text.3d9e87195af3.L143', 'text.3d9e87195af3.L144'])
            self.assertTrue(any(u['text'] == '1,500' for u in ov_fb['unsupported_components']))
            cand_ids = [c['evidence_id'] for c in ov_fb['candidate_evidence']]
            self.assertIn('text.02c4973a1307.L50', cand_ids)
            self.assertTrue(all(cid in self.scopes[roles.RESEARCH] for cid in cand_ids))
            self.assertIn('1,500 customers', ov_fb['candidate_evidence'][0]['excerpt'])
            self.assertFalse(ov_fb['no_supporting_evidence'])

            # Financial feedback has no text ID supporting 28.68%, explicitly tells specialist to replace/remove/qualify
            ff = captured[roles.FINANCIAL]['field_feedback']['/insight/text']
            self.assertTrue(any(u['text'] == '28.68' for u in ff['unsupported_components']))
            self.assertEqual(ff['candidate_evidence'], [])
            self.assertTrue(ff['no_supporting_evidence'])
            self.assertIn('No directly validated supporting record was identified', ff['required_correction'])

            # Advisor feedback includes both Research and Financial Insights to prevent duplication
            af = captured[roles.ADVISOR]['field_feedback']['/insight/text']
            self.assertEqual({x['role'] for x in af['other_specialist_insights']}, {roles.RESEARCH, roles.FINANCIAL})
            self.assertEqual(
                {x['role'] for x in captured[roles.ADVISOR]['advisor_insight_distinctness']['existing_specialist_insights']},
                {roles.RESEARCH, roles.FINANCIAL},
            )
            self.assertIn('duplicates', af['required_correction'].lower())

            # Fictional completely unsupported claim triggers explicit remove/qualify instruction
            mgr.results[roles.RESEARCH]['sections'][roles.PARTS[0]][0]['text'] = 'Veeva serves 9,999 customers globally.'
            fab_fb = bounded.feedback_fields(mgr, roles.RESEARCH, {roles.PARTS[0]: ['sections["Overview"][0].text: Unsupported count.']})
            self.assertEqual(fab_fb['/sections/Overview/0/text']['candidate_evidence'], [])
            self.assertTrue(fab_fb['/sections/Overview/0/text']['no_supporting_evidence'])
            self.assertIn('remove the unsupported claim or qualify', fab_fb['/sections/Overview/0/text']['required_correction'])

    def test_correction_feedback_suggests_exact_dated_count_source_in_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            mgr = self.manager(folder, None)
            block = mgr.results[roles.RESEARCH]['sections']['Overview'][0]
            block['text'] = 'As of January 31, 2026, Veeva served 1,552 customers.'
            block['evidence_ids'] = ['text.3d9e87195af3.L143']
            with workflow.installed():
                fields = bounded.feedback_fields(mgr, roles.RESEARCH, {
                    roles.PARTS[0]: ['sections["Overview"][0].text: Missing selected source for the dated customer count.']})
            row = fields['/sections/Overview/0/text']
            self.assertEqual(row['path'], '/sections/Overview/0/text')
            self.assertEqual(row['original_rejected_claim'], block['text'])
            self.assertTrue(row['reason_for_rejection'])
            self.assertEqual(row['selected_evidence_ids'], ['text.3d9e87195af3.L143'])
            candidate = next(c for c in row['candidate_evidence'] if c['evidence_id'] == 'text.3d9e87195af3.L684')
            self.assertTrue(candidate['resolves_errors'])
            self.assertIn('1,552', candidate['excerpt'])
            self.assertIn('January 31, 2026', candidate['excerpt'])
            self.assertTrue(all(c['evidence_id'] in self.scopes[roles.RESEARCH] for c in row['candidate_evidence']))
            self.assertNotIn('text.3d9e87195af3.L684', block['evidence_ids'])
            self.assertIn('select candidate IDs in evidence_ids only if they directly support', row['required_correction'])

    def test_insight_citation_feedback_searches_only_role_scope_and_finds_no_false_fa_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            mgr = self.manager(folder, None)
            mgr.results[roles.FINANCIAL]['insight']['text'] = (
                'Insight: For FY2026, total revenues increased $449 million, of which $400 million came from subscription revenue growth [10-K.txt, line 777].')
            claim = 'For FY2026, total revenues increased $449 million, of which $400 million came from subscription revenue growth'
            trial = evidence.validate(claim,
                evidence.selected_bundles({'text.3d9e87195af3.L776': self.scopes[roles.FINANCIAL]['text.3d9e87195af3.L776']},
                                           self.scopes[roles.FINANCIAL]))
            self.assertEqual(trial['errors'], [], json.dumps(trial, ensure_ascii=True))
            insight = mgr.results[roles.FINANCIAL]['insight']
            with workflow.installed():
                fields = bounded.feedback_fields(mgr, roles.FINANCIAL, {
                    roles.PARTS[2]: ['Insight filing and line differ from the selected evidence.']})
            self.assertIn('/insight/evidence_ids', fields, repr(list(fields)))
            row = fields['/insight/evidence_ids']
            self.assertEqual(row['selected_evidence_ids'], insight['evidence_ids'])
            self.assertTrue(all(c['evidence_id'] in self.scopes[roles.FINANCIAL] for c in row['candidate_evidence']))
            candidate = next((c for c in row['candidate_evidence'] if c['evidence_id'] == 'text.3d9e87195af3.L776'), None)
            self.assertIsNotNone(candidate, repr(row))
            self.assertIn('$400 million', candidate['excerpt'])
            self.assertEqual(candidate['citation'], '[10-K.txt, line 776]')
            self.assertNotIn('text.3d9e87195af3.L776', insight['evidence_ids'])

    def test_citation_only_insight_feedback_does_not_invent_supporting_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = self.manager(Path(tmp), None)
            mgr.results[roles.FINANCIAL]['insight']['text'] = (
                'Insight: FY2026 operating margin was 28.68% [10-K.txt, line 780].')
            with workflow.installed():
                fields = bounded.feedback_fields(mgr, roles.FINANCIAL, {
                    roles.PARTS[2]: ['Insight filing and line differ from the selected evidence.']})
            row = fields['/insight/evidence_ids']
            self.assertEqual(row['candidate_evidence'], [])
            self.assertTrue(row['no_supporting_evidence'])
            self.assertIn('remove the unsupported claim or qualify', row['required_correction'])
            topical = workflow._candidate_records('Customer relationships remain strategically important.',
                ['text.3d9e87195af3.L777'], self.scopes[roles.FINANCIAL], [],
                ['Insight filing and line differ from its supplied evidence record.'], insight_only=True)
            self.assertEqual(topical, [])


if __name__ == '__main__':
    unittest.main()
