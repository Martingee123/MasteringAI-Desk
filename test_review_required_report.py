"""Fictional offline tests for diagnostic publication and verified boundaries."""
from contextlib import nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import agent_team
import agent_team_ui as ui
import one_desk
import research_roles as roles
import review_required_report as diagnostic
from qualitative_review import QualitativeReviewError, require_saved_review, REVIEW_UNRESOLVED_MARKER


def fixture(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    review = {'checks': {p: {'passed': True, 'issues': []} for p in roles.PARTS}}
    review['checks'][roles.PARTS[-1]] = {'passed': False, 'issues': [
        {'code': 'unsupported_claim', 'text': 'thesis: Unsupported recommendation; selected evidence does not establish the claim.'}]}
    outputs = {role: {'sections': {p: [] for p in roles.PARTS if roles.OWNERS[p] == role},
                      'limitations': [], 'insight': None} for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR)}
    outputs[roles.ADVISOR].update(recommendation='Buy', thesis='Guaranteed profit from an unsupported forecast.',
                                 reason='Unsupported reason.', reason_evidence_ids=['missing.id'],
                                 thesis_evidence_ids=['subject.revenue.current'], deciding_evidence_id=None, direction='flat')
    accn = '0000000001-26-000001'
    fact = {'val': 110, 'unit': 'USD', 'tag': 'us-gaap:Revenues', 'end': '2026-01-01',
            'start': '2025-01-02', 'accn': accn, 'form': '10-K', 'filing_url': 'fictional://filing'}
    prior = {**fact, 'val': 100, 'end': '2025-01-01', 'start': '2024-01-02'}
    records = {'subject.revenue.' + name: {**row, 'kind': 'xbrl_fact', 'ticker': 'FIC', 'label': 'Revenue', 'source_id': 'filing'}
               for name, row in (('current', fact), ('prior', prior))}
    refs = list(records)
    records['subject.revenue_growth'] = {'kind': 'calculation', 'source_id': 'calculator', 'inputs': refs,
                                        'references': refs, 'value': 0.1, 'unit': 'fraction',
                                        'arithmetic': '110 / 100 - 1', 'definition': 'Current revenue / prior revenue - 1.'}
    files = {'review_final.json': review, 'role_outputs.json': outputs,
             'run.json': {'company': {'ticker': 'FIC', 'name': 'Fictional Devices'}, 'run_time': '2026-02-01T12:00:00-05:00'},
             'facts.json': {'company': {'ticker': 'FIC'}, 'concepts': {'revenue': {'label': 'Revenue', 'current': fact, 'prior': prior}}},
             'evidence_catalog.json': {'sources': {'filing': {'file': 'facts.json'}, 'calculator': {'file': 'metrics.json'}}, 'evidence': records}}
    for name, value in files.items():
        (folder / name).write_text(json.dumps(value), encoding='utf-8')
    (folder / '10-K.txt').write_text('Fictional filing evidence.', encoding='utf-8')
    (folder / 'compiled_report.md').write_text('Filings read: 10-K.txt\n\n' + REVIEW_UNRESOLVED_MARKER, encoding='utf-8')
    return review, outputs, records


class DiagnosticReportTests(unittest.TestCase):
    def test_diagnostic_keeps_checked_data_and_isolates_unsupported_recommendation(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            fixture(folder)
            original = {p.name: p.read_bytes() for p in folder.iterdir()}
            path = diagnostic.publish_diagnostic(folder, 'FIC')
            text = path.read_text(encoding='utf-8')
            self.assertIn('REVIEW_REQUIRED', text)
            self.assertIn('Fictional Devices', text)
            self.assertIn('USD 110.00', text)
            self.assertIn('10.00%', text)
            self.assertIn('110 / 100 - 1', text)
            self.assertIn('No sealed market-price provenance available', text)
            self.assertLess(text.index('## Agent drafts — UNAPPROVED'), text.index('Guaranteed profit'))
            self.assertIn('UNAPPROVED field: recommendation\n\n```text\nBuy', text)
            findings = json.loads((folder / diagnostic.FINDINGS).read_text())
            self.assertEqual(findings[0]['agent'], roles.ADVISOR)
            self.assertEqual(findings[0]['field'], 'thesis')
            self.assertEqual(findings[0]['missing_evidence_ids'], [])
            self.assertEqual(findings[0]['selected_evidence_ids'], ['subject.revenue.current'])
            self.assertIn('missing.id', text)  # Still visible in the evidence lookup.
            self.assertEqual(findings[0]['category'], 'unsupported_claim')
            self.assertTrue(findings[0]['action'])
            self.assertEqual(original, {name: (folder / name).read_bytes() for name in original})
            self.assertFalse((folder / 'verified_report.md').exists())
            self.assertFalse((folder / 'desk_report.md').exists())
            self.assertEqual(diagnostic.validate_diagnostic(path, folder.parent, 'FIC')['diagnostic_report'], text)
            with self.assertRaises(FileExistsError):
                diagnostic.publish_diagnostic(folder, 'FIC')

    def test_bad_deterministic_fact_is_withheld_not_reported_as_verified(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            fixture(folder)
            catalog = diagnostic.read(folder, 'evidence_catalog.json')
            catalog['evidence']['subject.revenue.current']['val'] = 999
            (folder / 'evidence_catalog.json').write_text(json.dumps(catalog))
            text, findings = diagnostic.render_diagnostic(folder, 'FIC')
            self.assertNotIn('USD 999.00', text)
            self.assertTrue(any(f['category'] == 'deterministic_evidence' for f in findings))

    def test_draft_rejected_by_replay_continuation_verifier_worksheet_and_hook(self):
        from desk_continuation import validate_verification
        from desk_verifier import Verifier
        import spinoff_worksheet
        import verify_spinoff_worksheet as numeric
        from qualitative_review import REVIEW_UNRESOLVED_MARKER
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            review, _, _ = fixture(folder)
            path = diagnostic.publish_diagnostic(folder, 'FIC')
            for call in (lambda: require_saved_review(folder), lambda: validate_verification(folder),
                         lambda: one_desk.continuation_prerequisites(folder), lambda: one_desk.replay(folder),
                         lambda: numeric.verify(path),
                         lambda: spinoff_worksheet.run_worksheet(folder, {}, None, None, Mock())):
                with self.subTest(call=call), self.assertRaises((ValueError, one_desk.PartFailure)):
                    call()
            # Even renaming a draft cannot make the independent Verifier accept it.
            with self.assertRaises(QualitativeReviewError):
                Verifier(Mock()).run({'compiled_report': path.read_text(encoding='utf-8')}, folder)
            renamed = folder / 'renamed.md'
            renamed.write_text(REVIEW_UNRESOLVED_MARKER)
            with self.assertRaises(ValueError):
                numeric.verify(renamed)
            for check in review['checks'].values():
                check.update(passed=True, issues=[])
            (folder / 'review_final.json').write_text(json.dumps(review))
            with self.assertRaises(QualitativeReviewError):
                require_saved_review(folder)
            with self.assertRaises(ValueError):
                diagnostic.validate_diagnostic(path, folder.parent, 'FIC')

    def test_actual_final_gate_returns_diagnostic_before_downstream_calls(self):
        from test_qualitative_review_gate import ReviewGateTests
        from desk_evidence import EvidenceCatalog
        calls = []
        class Pipeline:
            def team(self, ticker, folder, _client):
                failed, outputs, records = fixture(folder)
                outputs[roles.ADVISOR]['reason_evidence_ids'] = []
                outputs[roles.ADVISOR]['thesis_evidence_ids'] = []
                manager = ReviewGateTests()._manager(folder, [failed, failed])
                manager.results = outputs
                manager.catalog = EvidenceCatalog.__new__(EvidenceCatalog)
                manager.catalog.records = records
                manager.catalog.sources = diagnostic.read(folder, 'evidence_catalog.json')['sources']
                manager.catalog.research_ids = set()
                manager.catalog.financial_ids = set(records)
                manager.finish()  # Actual bounded revision, save and final rejection.
            def worksheet(self, *_args):
                calls.append('Worksheet')
            def hook(self, *_args):
                calls.append('Numeric Hook')
        class SEC:
            def __init__(self, folder, _agent):
                self.folder = folder
        with tempfile.TemporaryDirectory() as temp, patch.object(one_desk, 'SavedSEC', SEC), \
                patch.object(one_desk, 'reader_snapshot', return_value=nullcontext()), patch.object(agent_team, 'freeze_view'):
            path = one_desk.run('FIC', root=Path(temp), settings={}, pipeline=Pipeline(),
                                now=datetime(2026, 2, 1, tzinfo=timezone.utc))
            self.assertEqual(path.name, diagnostic.REPORT)
            self.assertEqual(calls, [])
            self.assertEqual(diagnostic.read(path.parent, diagnostic.MANIFEST)['status'], 'REVIEW_REQUIRED')

    def test_gui_revalidates_and_exposes_draft_without_verified_fields(self):
        class Process:
            def __init__(self, command, **_kwargs):
                folder = Path(command[6]) / 'FIC_fictional'
                fixture(folder)
                path = diagnostic.publish_diagnostic(folder, 'FIC')
                self.stdout = iter(['[desk] Agent team\n', '[desk] Agent team elapsed seconds: 0.1\n',
                                    'Review required report: ' + str(path) + '\n'])
            def __enter__(self): return self
            def __exit__(self, *_args): pass
            def wait(self): return 0
        with tempfile.TemporaryDirectory() as temp:
            service = ui.RunService(temp, popen=Process)
            job_id = service.submit({'ticker': 'FIC', 'mode': 'analysis'})
            for _ in range(200):
                job = service.snapshot(job_id)
                if job['status'] != 'running': break
                time.sleep(.01)
            self.assertEqual(job['status'], 'review_required', job['error'])
            self.assertTrue(job['report_available'])
            report = service.report(job_id)
            self.assertIn('diagnostic_report', report)
            self.assertNotIn('verified_report', report)
            folder = Path(temp) / 'runs/desk/FIC_fictional'
            (folder / 'role_outputs.json').write_text('{}')
            with self.assertRaises(ui.ReportValidationError):
                service.report(job_id)

    def test_technical_exception_with_saved_rejection_is_not_review_required(self):
        class Pipeline:
            def team(self, ticker, folder, _client):
                fixture(folder)
                raise RuntimeError('Fictional technical failure')
        class SEC:
            def __init__(self, folder, _agent): self.folder = folder
        with tempfile.TemporaryDirectory() as temp, patch.object(one_desk, 'SavedSEC', SEC), \
                patch.object(one_desk, 'reader_snapshot', return_value=nullcontext()):
            with self.assertRaises(one_desk.PartFailure):
                one_desk.run('FIC', root=Path(temp), settings={}, pipeline=Pipeline(),
                             now=datetime(2026, 2, 1, tzinfo=timezone.utc))
            self.assertFalse(list(Path(temp).rglob(diagnostic.REPORT)))

    def test_nonzero_process_stays_failed_even_if_a_draft_path_was_printed(self):
        class Process:
            def __init__(self, command, **_kwargs):
                folder = Path(command[6]) / 'FIC_fictional'
                fixture(folder)
                path = diagnostic.publish_diagnostic(folder, 'FIC')
                self.stdout = iter(['Review required report: ' + str(path) + '\n',
                                    'Error: Agent team: fictional secret detail\n'])
            def __enter__(self): return self
            def __exit__(self, *_args): pass
            def wait(self): return 2
        with tempfile.TemporaryDirectory() as temp:
            service = ui.RunService(temp, popen=Process)
            job_id = service.submit({'ticker': 'FIC', 'mode': 'analysis'})
            for _ in range(200):
                job = service.snapshot(job_id)
                if job['status'] != 'running': break
                time.sleep(.01)
            self.assertEqual(job['status'], 'failed')
            self.assertNotIn('secret detail', job['error'])
            self.assertFalse(job['report_available'])
            with self.assertRaises(ui.ReportValidationError):
                service.report(job_id)

    def test_browser_diagnostic_visibility_and_download(self):
        node = shutil.which('node')
        if not node:
            self.skipTest('Node unavailable for browser fixture')
        result = subprocess.run([node, str(Path(__file__).with_suffix('.js'))], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_display_units_periods_and_unknown_metadata(self):
        self.assertEqual(diagnostic.display_value('215938000000', 'USD'), 'USD 215.94 billion')
        self.assertEqual(diagnostic.display_value('0.6038168363141272', 'fraction'), '60.38%')
        self.assertEqual(diagnostic.display_value('31.726530612244897', 'multiple'), '31.73×')
        self.assertEqual(diagnostic.display_value('4.9', 'USD/shares'), 'USD 4.90 / share')
        self.assertEqual(diagnostic.display_value(None, 'USD'), 'N/A')
        self.assertTrue(diagnostic.period_label({'start': '2025-01-02', 'end': '2026-01-01'}).startswith('Annual:'))
        self.assertTrue(diagnostic.period_label({'start': '2026-01-01', 'end': '2026-03-31'}).startswith('Quarterly:'))
        self.assertIn('Quarterly filing; balance sheet', diagnostic.period_label({'end': '2026-03-31', 'form': '10-Q'}))
        self.assertIn('unknown', diagnostic.period_label({}))

    def test_saved_origins_are_attributed_and_unavailable_origins_stay_unknown(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            review, outputs, records = fixture(folder)
            part = roles.PARTS[-1]
            manager_text = review['checks'][part]['issues'][0]['text']
            python_text = 'reason: Unsupported financial number.'
            unknown_text = 'Unlocated concern without saved origin.'
            model = {'checks': {part: {'issues': [review['checks'][part]['issues'][0]]}}}
            review['model_review'] = model
            review['checks'][part]['issues'] += [python_text, unknown_text]
            (folder / 'strategy_manager_2_output.json').write_text(json.dumps(model))
            (folder / 'strategy_manager_2_input.json').write_text(json.dumps({'context': {'citation_audit': {part: [python_text]}}}))
            origins = diagnostic.finding_origins(folder, review)
            findings = diagnostic.review_findings(review, outputs, records, origins)
            self.assertIn('Manager model', origins[part, manager_text])
            self.assertIn('Deterministic Python', findings[1]['origin'])
            self.assertEqual(findings[1]['field'], 'reason')
            self.assertEqual(findings[1]['missing_evidence_ids'], ['missing.id'])
            self.assertTrue(findings[2]['field'].startswith('Unknown'))
            self.assertTrue(findings[2]['origin'].startswith('Unknown'))

    def test_summary_groups_findings_without_removing_them_or_changing_claims(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            review, outputs, _ = fixture(folder)
            part = roles.PARTS[-1]
            review['checks'][part]['issues'].append({'code': 'unsupported_claim', 'text': 'reason: Unsupported related claim.'})
            (folder / 'review_final.json').write_text(json.dumps(review))
            outputs[roles.ADVISOR]['sections'][roles.PARTS[3]] = [{'text': 'Original <script>claim</script> with ``` markers.', 'evidence_ids': []}]
            (folder / 'role_outputs.json').write_text(json.dumps(outputs))
            before = {p.name: p.read_bytes() for p in folder.iterdir()}
            text, findings = diagnostic.render_diagnostic(folder, 'FIC')
            self.assertIn('**Distinct issue groups:** 1; **original review findings:** 2.', text)
            self.assertEqual(len(findings), 2)
            self.assertEqual(text.count('### Finding '), 2)
            self.assertIn('## Evidence ID to source lookup', text)
            self.assertIn('| missing.id | Unknown | Missing from saved evidence catalog', text)
            self.assertIn('Qualitative APPROVED means only', text)
            self.assertIn('| Future Developments and Strategic Recommendations | Investment Advisor | APPROVED | Not completed |', text)
            for field in ('thesis', 'reason', 'recommendation'):
                self.assertIn(outputs[roles.ADVISOR][field], text)
            self.assertIn(outputs[roles.ADVISOR]['sections'][roles.PARTS[3]][0]['text'], text)
            self.assertEqual(before, {name: (folder/name).read_bytes() for name in before})


if __name__ == '__main__':
    unittest.main()
