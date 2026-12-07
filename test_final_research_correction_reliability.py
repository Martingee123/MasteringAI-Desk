"""Offline regressions for saved VEEV period matching and atomic corrections."""
import copy
import json
from pathlib import Path
import unittest
from types import SimpleNamespace

import course_evidence as evidence
import course_workflow as workflow
import claim_validation as claims
import fresh_coordinator as bounded
import agent_team
import research_roles as roles
from types import SimpleNamespace

ROOT = Path(__file__).parent
SAVED = ROOT/'runs/desk/VEEV_2026-12-06_12-35-51_980015'
LATEST_SAVED = ROOT/'runs/desk/VEEV_2026-12-06_13-35-17_363875'


class FinalResearchCorrectionReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.catalog = json.loads((SAVED/'evidence_catalog.json').read_text(encoding='utf-8'))
        self.records = self.catalog['evidence']
        refs = json.loads((SAVED/'role_evidence_scopes.json').read_text(encoding='utf-8'))[roles.RESEARCH]
        self.scope = {ref: self.records[ref] for ref in refs}

    def selected(self, refs, scope=None):
        scope = scope or self.scope
        return evidence.selected_bundles({ref: scope[ref] for ref in refs}, scope)

    def test_saved_q3_date_and_q4_guidance_period_corrections(self):
        text = ('In the third quarter ended October\u202f31\u202f2026, Veeva reported total revenues '
                'of $953.4\u202fmillion, up 18% year over year, and subscription revenues of '
                '$792.2\u202fmillion, up 16% year over year.')
        initial = evidence.validate(text, self.selected([
            'text.02c4973a1307.L13', 'text.02c4973a1307.L116']))
        self.assertTrue(initial['errors'])
        self.assertEqual({t['text'] for t in initial['targets'] if t.get('supported') is False}, {'31', '2026'})
        revised = evidence.validate(text, self.selected([
            'text.02c4973a1307.L10', 'text.02c4973a1307.L13', 'text.02c4973a1307.L116']))
        self.assertEqual(revised['errors'], [])

        bad_date = text.replace('October\u202f31\u202f2026', 'October\u202f30\u202f2026')
        self.assertTrue(evidence.validate(bad_date, self.selected([
            'text.02c4973a1307.L10', 'text.02c4973a1307.L13', 'text.02c4973a1307.L116']))['errors'])
        wrong_q = text.replace('third quarter', 'fourth quarter')
        self.assertTrue(evidence.validate(wrong_q, self.selected([
            'text.02c4973a1307.L10', 'text.02c4973a1307.L13', 'text.02c4973a1307.L116']))['errors'])
        wrong_fy = text.replace('third quarter', 'Q3 FY2028')
        self.assertTrue(evidence.validate(wrong_fy, self.selected([
            'text.02c4973a1307.L10', 'text.02c4973a1307.L13', 'text.02c4973a1307.L116']))['errors'])
        wrong_source_citation = text+' [earnings_release.txt, line 27]'
        self.assertTrue(evidence.validate(wrong_source_citation, self.selected([
            'text.02c4973a1307.L10', 'text.02c4973a1307.L13', 'text.02c4973a1307.L116']))['errors'])

        guidance = ('Veeva provided guidance for fiscal fourth\u2011quarter 2027 revenues of '
                    '$950\u2011$953 million and non-GAAP operating income of about $415 million.')
        ids_without_heading = ['text.02c4973a1307.L27', 'text.02c4973a1307.L28']
        # A line's source-bound context includes its governing heading. The
        # specialist must have that context available; if a context is absent,
        # the same period assertion must remain blocking.
        bundled_without_explicit_heading = evidence.selected_bundles(
            {ref: self.scope[ref] for ref in ids_without_heading}, self.scope)
        self.assertEqual(evidence.validate(guidance, bundled_without_explicit_heading)['errors'], [])
        context_missing = copy.deepcopy(bundled_without_explicit_heading)
        for bundle in context_missing:
            bundle['context'] = []
            bundle['periods'] = [list(evidence.period(bundle['record']['text']))]
        self.assertTrue(evidence.validate(guidance, context_missing)['errors'])
        ids_with_heading = ['text.02c4973a1307.L26', *ids_without_heading]
        self.assertEqual(evidence.period(guidance), ('quarter', 4, '2027'))
        self.assertEqual(evidence.validate(guidance, self.selected(ids_with_heading))['errors'], [])
        for bad in (
            guidance.replace('2027', '2028'),
            guidance.replace('fourth', 'third'),
            guidance.replace('$950', 'EUR 950').replace('$953', 'EUR 953'),
            guidance.replace('revenues', 'operating income', 1),
            guidance.replace('$953', '$954'),
        ):
            with self.subTest(claim=bad):
                self.assertTrue(evidence.validate(bad, self.selected(ids_with_heading))['errors'])
        with self.assertRaises(ValueError):
            evidence.selected_bundles({'text.unsupplied.L26': {'kind': 'text', 'line': 26, 'text': 'FY2027'}}, self.scope)

    @staticmethod
    def block_schema():
        def obj(properties):
            return {'type': 'object', 'properties': properties, 'required': list(properties)}
        block = obj({'text': {'type': 'string'},
                     'evidence_ids': {'type': 'array', 'items': {'type': 'string'}}})
        return obj({'sections': obj({'A': {'type': 'array', 'items': block},
                                    'B': {'type': 'array', 'items': block}}),
                    'limitations': {'type': 'array', 'items': {'type': 'string'}}})

    def test_atomic_mixed_patch_keeps_valid_pair_and_rejects_stale_pair(self):
        original = {'sections': {
            'A': [{'text': 'Original A.', 'evidence_ids': ['e.a']}],
            'B': [{'text': 'Original B.', 'evidence_ids': ['e.b']}],
        }, 'limitations': []}
        paths = ['/sections/A/0/text', '/sections/A/0/evidence_ids', '/sections/B/0/text']
        fields = {path: {'original_sha256': bounded.sha(bounded.at(original, path)), 'issues': []}
                  for path in paths}
        edits = {'/sections/A/0/text': 'Supported A.',
                 '/sections/A/0/evidence_ids': ['e.a'],
                 # This wording needs e.b2; preserving e.b would mismatch the claim.
                 '/sections/B/0/text': 'Supported B.'}

        manager = SimpleNamespace(results={}, enrich=lambda role, result: result)
        def audit(current, role):
            errors = {}
            sections = current.results[role]['sections']
            if sections['A'][0] != {'text': 'Supported A.', 'evidence_ids': ['e.a']}:
                errors['A'] = ['sections["A"][0].text: unsupported A claim/evidence pair']
            if sections['B'][0] != {'text': 'Supported B.', 'evidence_ids': ['e.b2']}:
                errors['B'] = ['sections["B"][0].text: unsupported B claim/evidence pair']
            return errors
        manager.results['Fictional'] = copy.deepcopy(original)
        full_schema = self.block_schema()
        patch_schema = roles.object_schema({path: bounded.field_schema(full_schema, path) for path in paths})
        patch_schema['$defs'] = full_schema.get('$defs', {})
        candidate, _, units, findings, status = workflow._apply_atomic_correction_units(
            manager, 'Fictional', original, edits, fields, patch_schema, full_schema, audit)
        self.assertEqual(status, 'partially_accepted')
        self.assertEqual(candidate['sections']['A'][0], {'text': 'Supported A.', 'evidence_ids': ['e.a']})
        self.assertEqual(candidate['sections']['B'][0], original['sections']['B'][0])
        self.assertEqual(units['/sections/A/0']['status'], 'accepted')
        self.assertEqual(units['/sections/B/0']['status'], 'rejected')
        self.assertIn('B', findings)

    def test_saved_research_patch_replay_accepts_all_valid_atomic_units(self):
        initial = json.loads((SAVED/'research_analyst_1_output.json').read_text(encoding='utf-8'))
        edits = json.loads((SAVED/'research_analyst_2_output.json').read_text(encoding='utf-8'))
        fields = json.loads((SAVED/'research_analyst_correction_audit.json').read_text(encoding='utf-8'))['fields']
        original = bounded.authored(initial)

        class ReplayManager:
            def __init__(self, role_output, scope):
                self.results = {roles.RESEARCH: role_output}
                self.supplied = {roles.RESEARCH: scope}

            def enrich(self, role, result):
                return result

        def audit(current, role):
            errors = {}
            for part, blocks in current.results[role]['sections'].items():
                for index, block in enumerate(blocks):
                    refs = block.get('evidence_ids', [])
                    selected = {ref: self.scope[ref] for ref in refs if ref in self.scope}
                    result = evidence.validate(block.get('text', ''),
                        evidence.selected_bundles(selected, self.scope))
                    if result['errors'] or len(selected) != len(refs):
                        errors.setdefault(part, []).append(
                            f'sections["{part}"][{index}].text: '+('; '.join(result['errors']) or 'invalid evidence ID'))
            return errors

        # Retain the production Research schema but only its original section
        # structure, because this is the exact saved bounded patch.
        full_schema = agent_team.TeamManager.specialist_schema(
            None, roles.RESEARCH, self.scope, list(original['sections']))
        patch_schema = roles.object_schema({path: bounded.field_schema(full_schema, path) for path in fields})
        patch_schema['$defs'] = full_schema.get('$defs', {})
        manager = ReplayManager(copy.deepcopy(original), self.scope)
        candidate, _, units, findings, status = workflow._apply_atomic_correction_units(
            manager, roles.RESEARCH, original, edits, fields, patch_schema, full_schema, audit)
        self.assertEqual(status, 'accepted')
        self.assertEqual(findings, {})
        self.assertTrue(all(unit['status'] == 'accepted' for unit in units.values()))
        self.assertEqual(candidate['sections']['Overview'][0]['evidence_ids'], edits['/sections/Overview/0/evidence_ids'])
        self.assertIn('text.02c4973a1307.L10', candidate['sections'][roles.PARTS[1]][0]['evidence_ids'])
        self.assertIn('text.02c4973a1307.L26', candidate['sections'][roles.PARTS[1]][2]['evidence_ids'])

    def test_latest_saved_q3_claim_replays_with_complementary_period_and_value_lines(self):
        catalog = json.loads((LATEST_SAVED/'evidence_catalog.json').read_text(encoding='utf-8'))['evidence']
        output = json.loads((LATEST_SAVED/'role_outputs.json').read_text(encoding='utf-8'))
        block = output[roles.RESEARCH]['sections'][roles.PARTS[1]][0]
        selected = {ref: catalog[ref] for ref in block['evidence_ids']}
        result = evidence.validate(block['text'], evidence.selected_bundles(selected, catalog))
        self.assertEqual(block['evidence_ids'], ['text.02c4973a1307.L10', 'text.02c4973a1307.L13'])
        self.assertEqual(result['errors'], [], json.dumps(result, ensure_ascii=True))
        date = next(t for t in result['targets'] if t['kind'] == 'calendar_date')
        self.assertEqual(date['source_id'], 'text.02c4973a1307.L10')
        amounts = {t['text']: t for t in result['targets'] if t['kind'] == 'monetary_amount'}
        self.assertEqual(amounts['953.4']['proof']['source_id'], 'text.02c4973a1307.L13')
        self.assertEqual(amounts['953.4']['proof']['meaning']['measure'], 'revenue')
        self.assertEqual(amounts['792.2']['proof']['meaning']['measure'], 'subscription_revenue')
        percentages = {t['text']: t for t in result['targets'] if t['kind'] == 'percentage'}
        self.assertEqual(percentages['18']['proof']['meaning']['measure'], 'revenue')
        self.assertEqual(percentages['16']['proof']['meaning']['measure'], 'subscription_revenue')
        self.assertFalse(result['semantic_approval'])

        for changed in (
            block['text'].replace('October 31, 2026', 'October 30, 2026'),
            block['text'].replace('third quarter', 'fourth quarter', 1),
            block['text'].replace('18%', '19%'),
            block['text'].replace('16%', '17%'),
            block['text'].replace('$953.4', '$954.4'),
            block['text'].replace('third quarter ended', 'third quarter FY2028 ended'),
        ):
            with self.subTest(claim=changed):
                self.assertTrue(evidence.validate(changed, evidence.selected_bundles(selected, catalog))['errors'])
        no_date_id = {'text': block['text'], 'evidence_ids': ['text.02c4973a1307.L13']}
        no_date_scope = {ref: catalog[ref] for ref in no_date_id['evidence_ids']}
        self.assertTrue(evidence.validate(no_date_id['text'], evidence.selected_bundles(no_date_scope, catalog))['errors'])
        wrong_source = {'text': block['text'], 'evidence_ids': ['text.02c4973a1307.L10', 'text.02c4973a1307.L14']}
        wrong_scope = {ref: catalog[ref] for ref in wrong_source['evidence_ids']}
        self.assertTrue(evidence.validate(wrong_source['text'], evidence.selected_bundles(wrong_scope, catalog))['errors'])

    def test_installed_validator_accepts_typed_supported_financial_prose(self):
        run = LATEST_SAVED
        catalog = json.loads((run/'evidence_catalog.json').read_text(encoding='utf-8'))['evidence']
        scope_ids = json.loads((run/'role_evidence_scopes.json').read_text(encoding='utf-8'))[roles.RESEARCH]
        scope = {ref: catalog[ref] for ref in scope_ids}
        text = ('The earnings release identifies the reporting period as the third quarter ended '
                'October 31, 2026. For the third quarter, total revenues were $953.4 million, '
                'up 18% year over year, and subscription revenues were $792.2 million, '
                'up 16% year over year.')
        refs = ['text.02c4973a1307.L10', 'text.02c4973a1307.L13']
        source_texts = {name: (run/name).read_text(encoding='utf-8')
                        for name in ('earnings_release.txt', '10-K.txt', '10-Q.txt')}
        with workflow.installed():
            token = evidence.SOURCE_TEXTS.set(source_texts)
            try:
                self.assertEqual(claims.claim_errors(text, refs, scope), [])
                wrong_value = text.replace('up 16% year over year', 'up 17% year over year')
                self.assertTrue(claims.claim_errors(wrong_value, refs, scope))
            finally:
                evidence.SOURCE_TEXTS.reset(token)

    def test_advisor_thesis_feedback_authorizes_pair_and_surfaces_annual_metric(self):
        catalog = json.loads((LATEST_SAVED/'evidence_catalog.json').read_text(encoding='utf-8'))['evidence']
        scopes_json = json.loads((LATEST_SAVED/'role_evidence_scopes.json').read_text(encoding='utf-8'))
        supplied = {role: {ref: catalog[ref] for ref in refs} for role, refs in scopes_json.items()}
        results = json.loads((LATEST_SAVED/'role_outputs.json').read_text(encoding='utf-8'))
        original_ids = copy.deepcopy(results[roles.ADVISOR]['thesis_evidence_ids'])
        manager = SimpleNamespace(results=results, supplied=supplied)
        saved_findings = json.loads((LATEST_SAVED/'review_required_findings.json').read_text(encoding='utf-8'))
        finding = next(row['explanation'] for row in saved_findings
                       if row['agent'] == roles.ADVISOR and row['field'] == 'thesis')
        with workflow.installed():
            fields = bounded.feedback_fields(manager, roles.ADVISOR, {roles.PARTS[4]: [finding]})
        self.assertIn('/thesis', fields)
        self.assertIn('/thesis_evidence_ids', fields)
        row = fields['/thesis']
        ids_row = fields['/thesis_evidence_ids']
        candidates = {c['evidence_id']: c for c in row['candidate_evidence']}
        self.assertIn('subject.revenue_growth', candidates)
        self.assertEqual(candidates['subject.revenue_growth']['period'], 'FY2026')
        self.assertIn('select eligible supplied ids in thesis_evidence_ids', row['required_correction'].casefold())
        self.assertEqual(ids_row['candidate_evidence_ids'], ['subject.revenue_growth'])
        self.assertEqual(ids_row['candidate_evidence'][0]['evidence_id'], 'subject.revenue_growth')
        self.assertEqual(manager.results[roles.ADVISOR]['thesis_evidence_ids'], original_ids)
        self.assertEqual(workflow._correction_unit('/thesis'), workflow._correction_unit('/thesis_evidence_ids'))

        no_metric_scope = dict(supplied)
        no_metric_scope[roles.ADVISOR] = dict(supplied[roles.ADVISOR])
        no_metric_scope[roles.ADVISOR].pop('subject.revenue_growth')
        no_metric_manager = SimpleNamespace(results=copy.deepcopy(results), supplied=no_metric_scope)
        with workflow.installed():
            no_metric_fields = bounded.feedback_fields(no_metric_manager, roles.ADVISOR,
                {roles.PARTS[4]: [finding]})
        self.assertEqual(no_metric_fields['/thesis']['candidate_evidence'], [])
        self.assertTrue(no_metric_fields['/thesis']['no_supporting_evidence'])

    def test_advisor_thesis_and_evidence_are_accepted_or_rejected_atomically(self):
        catalog = json.loads((LATEST_SAVED/'evidence_catalog.json').read_text(encoding='utf-8'))['evidence']
        scopes_json = json.loads((LATEST_SAVED/'role_evidence_scopes.json').read_text(encoding='utf-8'))
        scope = {ref: catalog[ref] for ref in scopes_json[roles.ADVISOR]}
        original = {
            'thesis': 'Original unsupported FY2026 top-line claim.',
            'thesis_evidence_ids': ['text.02c4973a1307.L14', 'text.02c4973a1307.L23', 'text.3d9e87195af3.L684'],
        }
        blocking = ['thesis: Numeric claim lacks matching selected source value, unit, definition, qualifier or reporting period.',
                    'thesis: Reporting period lacks matching selected source context.']
        fields = {
            '/thesis': {'original_sha256': bounded.sha(original['thesis']), 'issues': blocking},
            '/thesis_evidence_ids': {'original_sha256': bounded.sha(original['thesis_evidence_ids']), 'issues': blocking},
        }
        full_schema = {'type': 'object', 'properties': {
            'thesis': {'type': 'string'},
            'thesis_evidence_ids': {'type': 'array', 'items': {'type': 'string'}},
        }, 'required': ['thesis', 'thesis_evidence_ids']}
        patch_schema = roles.object_schema({path: bounded.field_schema(full_schema, path) for path in fields})
        manager = SimpleNamespace(results={roles.ADVISOR: copy.deepcopy(original)}, supplied={roles.ADVISOR: scope},
                                  enrich=lambda role, value: value)

        def audit(current, role):
            result = current.results[role]
            refs = result['thesis_evidence_ids']
            selected = {ref: scope[ref] for ref in refs if ref in scope}
            check = evidence.validate(result['thesis'], evidence.selected_bundles(selected, scope))
            return {roles.PARTS[4]: ['thesis: '+error for error in check['errors']]} if check['errors'] or len(selected) != len(refs) else {}

        valid = {
            '/thesis': "Veeva's annual revenue grew about 16% in FY2026, with an annual operating margin of 28.7%.",
            '/thesis_evidence_ids': ['subject.revenue_growth', 'subject.operating_margin'],
        }
        accepted, _, accepted_units, errors, status = workflow._apply_atomic_correction_units(
            manager, roles.ADVISOR, original, valid, fields, patch_schema, full_schema, audit)
        self.assertEqual(status, 'accepted')
        self.assertFalse(errors)
        self.assertEqual(accepted['thesis_evidence_ids'], valid['/thesis_evidence_ids'])
        self.assertEqual(accepted_units['/thesis']['status'], 'accepted')

        for invalid in (
            {'/thesis': valid['/thesis'], '/thesis_evidence_ids': original['thesis_evidence_ids']},
            {'/thesis': valid['/thesis'].replace('16%', '26%'), '/thesis_evidence_ids': valid['/thesis_evidence_ids']},
        ):
            with self.subTest(edit=invalid):
                rejected, _, rejected_units, rejected_errors, rejected_status = workflow._apply_atomic_correction_units(
                    manager, roles.ADVISOR, original, invalid, fields, patch_schema, full_schema, audit)
                self.assertEqual(rejected_status, 'rejected', json.dumps({'units': rejected_units, 'errors': rejected_errors}, ensure_ascii=True))
                self.assertTrue(rejected_errors)
                self.assertEqual(rejected['thesis'], original['thesis'])
                self.assertEqual(rejected['thesis_evidence_ids'], original['thesis_evidence_ids'])
                self.assertEqual(rejected_units['/thesis']['status'], 'rejected')

        with self.assertRaises(roles.RoleError):
            workflow._apply_atomic_correction_units(
                manager, roles.ADVISOR, original, {'/thesis': valid['/thesis']}, fields,
                patch_schema, full_schema, audit)


if __name__ == '__main__':
    unittest.main()
