"""Saved v2 patch replay, strict dates, correction context and safe GUI grouping."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import agent_team as team
import course_evidence as evidence
import course_workflow as workflow
import fresh_coordinator as bounded
import gui_status_views as gui
import research_roles as roles
import test_course_workflow as production
import test_one_desk_end_to_end as integration

ROOT = Path(__file__).parent
SAVED = ROOT/'runs/desk/VEEV_2026-12-05_13-03-07_814760'


class CorrectionReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.read = lambda n: json.loads((SAVED/n).read_text(encoding='utf-8'))
        catalog = self.read('evidence_catalog.json')
        self.scopes = {role: {k: catalog['evidence'][k] for k in ids}
                       for role, ids in self.read('role_evidence_scopes.json').items()}
        self.catalog = catalog
        token = evidence.SOURCE_TEXTS.set({p.name: p.read_text(encoding='utf-8') for p in SAVED.glob('*.txt')})
        self.addCleanup(evidence.SOURCE_TEXTS.reset, token)

    def manager(self, folder, client):
        manager = team.TeamManager(SAVED, client)
        manager.output = folder
        manager.catalog.records = copy.deepcopy(self.catalog['evidence'])
        manager.catalog.sources = copy.deepcopy(self.catalog['sources'])
        manager.results = self.read('role_outputs.json')
        manager.supplied = copy.deepcopy(self.scopes)
        manager.errors = {part: [] for part in roles.PARTS}
        for source in manager.sources.values():
            path = SAVED/source['file']
            if path.is_file():
                shutil.copyfile(path, folder/path.name)
        return manager

    def test_exact_rejected_research_patch_accepted_by_real_correction_function(self):
        outer = self
        class SavedPatch:
            calls = 0
            def call(client, role, task, context, schema):
                client.calls += 1
                outer.assertEqual(role, roles.RESEARCH)
                return outer.read('research_analyst_2_output.json')
        before = hashlib.sha256((SAVED/'review_final.json').read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory() as temp, workflow.installed():
            folder = Path(temp)
            client = SavedPatch()
            manager = self.manager(folder, client)
            issues = {p: c['issues'] for p, c in self.read('review_initial.json')['checks'].items()}
            self.assertTrue(workflow.correct(manager, roles.RESEARCH, issues))
            audit = integration.read(folder, 'research_analyst_correction_audit.json')
            self.assertEqual(audit['status'], 'accepted')
            self.assertFalse(audit['findings'])
            self.assertTrue(audit['untouched_sha256'])
            self.assertFalse(workflow.correct(manager, roles.RESEARCH, issues))
            self.assertEqual(client.calls, 1)
            self.assertFalse((folder/'desk_manifest.json').exists())
        self.assertEqual(before, hashlib.sha256((SAVED/'review_final.json').read_bytes()).hexdigest())
        self.assertEqual(self.read('research_analyst_correction_audit.json')['status'], 'rejected')

    def test_calendar_end_and_explicit_fiscal_year_positive_and_adversaries(self):
        scope = self.scopes[roles.RESEARCH]
        refs = ['text.02c4973a1307.L10', 'text.02c4973a1307.L13']
        bundles = evidence.selected_bundles({k: scope[k] for k in refs}, scope)
        good = 'For the third quarter ended October 31, 2026, revenue was USD 953.4 million, up 18%.'
        explicit = good.replace('third quarter ended', 'third quarter of fiscal 2027 ended')
        for text in [good, explicit]:
            self.assertFalse(evidence.validate(text, bundles)['errors'])
        for text in [good.replace('October 31', 'October 30'), good.replace('2026', '2025'),
                     explicit.replace('fiscal 2027', 'fiscal 2026'),
                     explicit.replace('fiscal 2027', 'fiscal 2028'),
                     good.replace('third', 'fourth'), good.replace('USD', 'EUR'),
                     good.replace('953.4', '954.4'), good.replace('million', 'billion')]:
            with self.subTest(text=text):
                self.assertTrue(evidence.validate(text, bundles)['errors'])
        self.assertTrue(evidence.validate(good, [b for b in bundles if not b['id'].endswith('.L10')])['errors'])

    def test_unfamiliar_fictional_issuer_calendar_fiscal_mapping_is_not_year_arithmetic(self):
        text = 'Fiscal 2031 Third Quarter Results:\nPublished September 2, 2030; the third quarter ended July 31, 2030.\nThird quarter revenue was $80M.'
        scope = {f'text.other.L{i}': {'kind':'text', 'source_id':'8-K:fiction:other.txt', 'line':i, 'text':line}
                 for i, line in enumerate(text.splitlines(), 1)}
        token = evidence.SOURCE_TEXTS.set({'other.txt': text})
        try:
            bundles = evidence.selected_bundles({k: scope[k] for k in ['text.other.L2','text.other.L3']}, scope)
            good = 'For Q3 fiscal 2031 ended July 31, 2030, revenue was USD 80 million.'
            self.assertFalse(evidence.validate(good, bundles)['errors'])
            self.assertTrue(evidence.validate(good.replace('fiscal 2031', 'fiscal 2030'), bundles)['errors'])
            self.assertTrue(evidence.validate(good.replace('July 31', 'July 30'), bundles)['errors'])
            self.assertTrue(evidence.validate(good.replace('July 31', 'September 2'), bundles)['errors'])
            unrelated = {'kind':'text','source_id':'8-K:other-filing:unrelated.txt','line':1,
                         'text':'Fiscal 2031 third quarter revenue was USD 80 million.'}
            foreign = evidence.bundle('text.unrelated.L1', {'text.unrelated.L1':unrelated})
            self.assertTrue(evidence.validate(good, [bundles[0], foreign])['errors'])
        finally:
            evidence.SOURCE_TEXTS.reset(token)

    def test_advisor_correction_keeps_rejected_insight_atomic_and_accepts_only_valid_section_unit(self):
        outer = self
        captured = {}
        class SavedPatch:
            def call(client, role, task, context, schema):
                captured.update(copy.deepcopy(context))
                return outer.read('investment_advisor_2_output.json')
        with tempfile.TemporaryDirectory() as temp, workflow.installed():
            folder = Path(temp)
            manager = self.manager(folder, SavedPatch())
            issues = {p: c['issues'] for p, c in self.read('review_initial.json')['checks'].items()}
            original = copy.deepcopy(manager.results[roles.ADVISOR])
            self.assertTrue(workflow.correct(manager, roles.ADVISOR, issues))
            others = captured['field_feedback']['/insight/text']['other_specialist_insights']
            self.assertEqual({x['role'] for x in others}, {roles.RESEARCH, roles.FINANCIAL})
            for item in others:
                expected = self.read('role_outputs.json')[item['role']]['insight']
                self.assertEqual({k:v for k,v in item.items() if k!='role'}, expected)
            audit = integration.read(folder, 'investment_advisor_correction_audit.json')
            self.assertEqual(audit['status'], 'partially_accepted')
            self.assertEqual(audit['units']['/insight']['status'], 'rejected')
            self.assertEqual(audit['units']['/sections/Investment Recommendation/0']['status'], 'accepted')
            self.assertEqual(manager.results[roles.ADVISOR]['insight'], original['insight'])
            for path, digest in audit['rejected_field_hashes'].items():
                self.assertEqual(bounded.sha(bounded.at(manager.results[roles.ADVISOR], path)), digest)
            self.assertIn('Research Analyst', json.dumps(audit['units']['/insight']['findings']))
            self.assertTrue(audit['findings'])

    def test_manager_contract_and_null_with_unsupported_rationale_remains_unapproved(self):
        outer = self
        class Unsupported(production.CorrectionServices):
            def model(service, url, **kwargs):
                answer = super().model(url, **kwargs)
                request = service.model_calls[-1]
                context = request['context']
                props = request['expected_output']['properties']
                body = answer.json()
                output = json.loads(body['choices'][0]['message']['content'])
                if 'recommendation' in props:
                    output['reason'] = 'Revenue will reach USD 999 billion with certainty.'
                    output['deciding_evidence_id'] = None
                elif 'required_parts' in context:
                    outer.assertIn('null alone is not an approval failure', context['recommendation_evidence_rule'])
                    outer.assertEqual(context['headline_comparison_contract']['opening'], context['insight_requirements']['opening_paragraph'])
                    output['checks'][roles.PARTS[4]].update(passed=False, issues=[{
                        'code':'unsupported_claim','text':'reason: Revenue forecast is unsupported by selected evidence.'}])
                elif 'field_feedback' in context:
                    output = {path: field['original'] for path, field in context['field_feedback'].items()}
                body['choices'][0]['message']['content'] = json.dumps(output)
                return integration.response(url, body)
        with tempfile.TemporaryDirectory() as temp:
            result = production.CourseTests().execute(Path(temp), services=Unsupported)
            self.assertIsNone(result.error)
            self.assertEqual(result.path.name, 'review_required_report.md')
            self.assertFalse((result.folder/'desk_manifest.json').exists())
            self.assertFalse(integration.read(result.folder,'review_final.json')['checks'][roles.PARTS[4]]['passed'])

    def test_saved_gui_groups_only_provable_locations_and_keeps_all_raw_findings(self):
        data = {'review':self.read('review_final.json'), 'facts':self.read('facts.json'),
                'metrics':self.read('metrics.json'), 'health':self.read('financial_health.json')}
        original = copy.deepcopy(data)
        view = gui.dashboard_data(data, 'REVIEW_REQUIRED')
        blocking = [n for n in view['analysis_notices'] if n['blocking']]
        self.assertEqual(len(blocking), 11)
        self.assertEqual(sum(n['finding_count'] for n in blocking), 12)
        self.assertEqual(len(view['analysis_raw_findings']), 12)
        self.assertEqual(sum(not n['blocking'] for n in view['analysis_notices']), 3)
        self.assertEqual(data, original)
        uncertain = [{'section':'Overview','blocking':True,'explanation':message} for message in
                     ['A related financial claim is unsupported.', 'Another related financial claim is unsupported.']]
        self.assertEqual(len(gui.group_findings(uncertain)), 2)
        uncertain = [{'section':'Overview','blocking':True,'explanation':message} for message in
                     ['Insight is not a duplicate of "related claim".', 'Possible duplicate Insight about "related claim".']]
        self.assertEqual(len(gui.group_findings(uncertain)), 2)


if __name__ == '__main__':
    unittest.main()
