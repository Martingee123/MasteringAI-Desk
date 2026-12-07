"""Offline tests for the mandatory final qualitative-review gate."""

import json
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import agent_team
import one_desk
import research_roles as roles
from qualitative_review import QualitativeReviewError, require_review, require_saved_review


def passing_review():
    return {"checks": {part: {"passed": True, "issues": []} for part in roles.PARTS}}


class EmptyCatalog:
    records = {}
    sources = {}

    def snapshot(self):
        return {"records": {}, "sources": {}}

    def select(self, _keys):
        return {}


class ReviewGateTests(unittest.TestCase):
    class FictionalSEC:
        def __init__(self, folder, _user_agent):
            self.folder = Path(folder)

        def relocate(self, folder):
            self.folder = Path(folder)

    def test_all_mandatory_reviews_passing_are_accepted(self):
        self.assertTrue(require_review(passing_review()))

    def test_complete_five_section_review_matches_schema_and_rejects_a_failed_section(self):
        manager = agent_team.TeamManager.__new__(agent_team.TeamManager)
        review = passing_review()
        for part in (roles.PARTS[1], roles.PARTS[2], roles.PARTS[4]):
            review['checks'][part].update(insight_present=True, insight_not_headline_restatement=True)
        roles.validate_shape(review, manager.review_schema())
        self.assertTrue(require_review(review))
        review['checks'][roles.PARTS[0]].update(passed=False, issues=[
            {'code': 'unsupported_claim', 'text': 'Fictional claim lacks support.'}])
        roles.validate_shape(review, manager.review_schema())
        with self.assertRaises(QualitativeReviewError):
            require_review(review)

    def test_verify_only_rejects_failed_review_before_verifier_or_output_creation(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            review = passing_review()
            review['checks'][roles.PARTS[0]] = {'passed': False, 'issues': ['Fictional unsupported claim.']}
            (folder / 'review_final.json').write_text(json.dumps(review), encoding='utf-8')
            with patch.object(agent_team, 'Verifier') as verifier, \
                    patch.object(agent_team, 'fresh_folder') as new_output, \
                    self.assertRaises(QualitativeReviewError):
                agent_team.verify_only(folder, 'unused-offline-key')
            verifier.assert_not_called()
            new_output.assert_not_called()

    def test_upstream_revision_reconciles_both_advisor_parts_once_before_final_review(self):
        initial = passing_review()
        initial['checks'][roles.PARTS[0]] = {'passed': False, 'issues': ['Unsupported fictional growth claim.']}
        with tempfile.TemporaryDirectory() as temp:
            manager = self._manager(Path(temp), [initial, passing_review()])
            manager.compile_report = Mock(return_value='fictional report')
            with patch.object(agent_team, 'freeze_view'):
                self.assertEqual(manager.finish(), 'fictional report')
            self.assertEqual(manager.specialist.call_count, 2)
            first, second = manager.specialist.call_args_list
            self.assertEqual(first.args, (roles.RESEARCH, {roles.PARTS[0]: ['Unsupported fictional growth claim.']}))
            self.assertEqual(second.args[0], roles.ADVISOR)
            self.assertEqual(set(second.args[1]), {roles.PARTS[3], roles.PARTS[4]})
            self.assertEqual(manager.review.call_count, 2)

    def test_upstream_and_advisor_findings_share_one_revision_without_mutating_review(self):
        initial = passing_review()
        initial['checks'][roles.PARTS[2]] = {'passed': False, 'issues': ['Fictional financial definition mismatch.']}
        initial['checks'][roles.PARTS[4]] = {'passed': False, 'issues': ['Fictional deciding reason mismatch.']}
        with tempfile.TemporaryDirectory() as temp:
            manager = self._manager(Path(temp), [initial, passing_review()])
            manager.compile_report = Mock(return_value='fictional report')
            with patch.object(agent_team, 'freeze_view'):
                manager.finish()
            calls = manager.specialist.call_args_list
            self.assertEqual([call.args[0] for call in calls], [roles.FINANCIAL, roles.ADVISOR])
            self.assertIn('Fictional deciding reason mismatch.', calls[1].args[1][roles.PARTS[4]])
            self.assertEqual(initial['checks'][roles.PARTS[4]]['issues'], ['Fictional deciding reason mismatch.'])

    def test_one_mandatory_review_failure_is_rejected(self):
        review = passing_review()
        review["checks"][roles.PARTS[1]] = {"passed": False, "issues": ["fictional issue"]}
        with self.assertRaisesRegex(QualitativeReviewError, roles.PARTS[1]):
            require_review(review)

    def test_missing_and_incomplete_review_results_are_rejected(self):
        missing = passing_review()
        del missing["checks"][roles.PARTS[0]]
        with self.assertRaisesRegex(QualitativeReviewError, roles.PARTS[0]):
            require_review(missing)
        incomplete = passing_review()
        incomplete["checks"][roles.PARTS[2]] = {"passed": True}
        with self.assertRaisesRegex(QualitativeReviewError, roles.PARTS[2]):
            require_review(incomplete)

    def _manager(self, folder, review_sequence):
        manager = agent_team.TeamManager.__new__(agent_team.TeamManager)
        manager.output = folder
        manager.run = {"company": {"ticker": "TST"}}
        manager.sources = {}
        manager.catalog = EmptyCatalog()
        manager.supplied = {role: {} for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR)}
        shared_sections = {part: [] for part in roles.PARTS}
        manager.results = {
            role: {"sections": dict(shared_sections), "limitations": [], "insight": None}
            for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR)
        }
        manager.results[roles.ADVISOR].update({
            "recommendation": "Buy", "thesis": "Fictional thesis", "reason": "Fictional reason",
            "reason_evidence_ids": [], "deciding_evidence_id": None, "direction": "flat",
        })
        manager.review = Mock(side_effect=review_sequence)
        manager.specialist = Mock()
        return manager

    def test_failed_buy_is_saved_as_unapproved_without_losing_agent_outputs(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            original = {"fictional": "advisor output", "recommendation": "Buy"}
            manager = self._manager(folder, [passing_review(), passing_review()])
            manager.results[roles.ADVISOR].update(original)
            failed = passing_review()
            failed["checks"][roles.PARTS[-1]] = {"passed": False, "issues": ["unsupported recommendation"]}
            manager.review = Mock(side_effect=[failed, failed])

            def freeze(path, _advisor):
                (Path(path) / "view.json").write_text("{}", encoding="utf-8")

            with patch.object(agent_team, "freeze_view", side_effect=freeze):
                with self.assertRaises(roles.RoleError):
                    manager.finish()

            self.assertEqual(json.loads((folder / "review_final.json").read_text(encoding="utf-8")), failed)
            saved_roles = json.loads((folder / "role_outputs.json").read_text(encoding="utf-8"))
            self.assertEqual(saved_roles[roles.ADVISOR]["fictional"], "advisor output")
            report = (folder / "compiled_report.md").read_text(encoding="utf-8")
            self.assertIn("Submitted recommendation (NOT APPROVED): Buy", report)
            self.assertNotIn("\nRecommendation: Buy", report)
            self.assertFalse((folder / "verified_report.md").exists())
            self.assertFalse((folder / "desk_manifest.json").exists())

            # Changing only the saved review cannot turn its unresolved draft
            # into an accepted report.
            (folder / "review_final.json").write_text(json.dumps(passing_review()), encoding="utf-8")
            with self.assertRaises(QualitativeReviewError):
                require_saved_review(folder)

    def test_passing_review_allows_normal_report_compilation(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            manager = self._manager(folder, [passing_review()])

            def freeze(path, _advisor):
                (Path(path) / "view.json").write_text("{}", encoding="utf-8")

            with patch.object(agent_team, "freeze_view", side_effect=freeze):
                report = manager.finish()
            self.assertTrue(report.is_file())
            self.assertIn("Recommendation: Buy", report.read_text(encoding="utf-8"))

    def test_replay_rejects_failed_review_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            failed = passing_review()
            failed["checks"][roles.PARTS[0]] = {"passed": False, "issues": ["fictional"]}
            (folder / "review_final.json").write_text(json.dumps(failed), encoding="utf-8")
            (folder / "desk_manifest.json").write_text('{"status":"completed"}', encoding="utf-8")
            with self.assertRaises(one_desk.PartFailure):
                one_desk.replay(folder)

    def test_completed_manifest_binds_the_saved_review_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            review_path = folder / "review_final.json"
            review_path.write_text(json.dumps(passing_review()), encoding="utf-8")
            import hashlib
            expected = hashlib.sha256(review_path.read_bytes()).hexdigest()
            (folder / "desk_manifest.json").write_text(json.dumps({
                "status": "completed", "evidence": {"review_final.json": expected}
            }), encoding="utf-8")
            self.assertTrue(require_saved_review(folder))
            review_path.write_text(json.dumps(passing_review(), sort_keys=True), encoding="utf-8")
            with self.assertRaises(QualitativeReviewError):
                require_saved_review(folder)

    def test_malformed_completed_manifest_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "review_final.json").write_text(json.dumps(passing_review()), encoding="utf-8")
            (folder / "desk_manifest.json").write_text("[]", encoding="utf-8")
            with self.assertRaises(QualitativeReviewError):
                require_saved_review(folder)

    def test_continue_and_finalize_reject_before_any_work(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "review_final.json").write_text(json.dumps(passing_review()), encoding="utf-8")
            del_review = passing_review()
            del_review["checks"].pop(roles.PARTS[-1])
            (folder / "review_final.json").write_text(json.dumps(del_review), encoding="utf-8")
            with self.assertRaises(QualitativeReviewError):
                one_desk.continuation_prerequisites(folder)
            with self.assertRaises(one_desk.PartFailure):
                one_desk.finalize_run(folder)
            self.assertFalse((folder / "desk_report.md").exists())
            self.assertFalse(list(folder.glob("spinoff_worksheet_*.md")))

    def test_resume_cannot_return_a_saved_report_with_failed_review(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "seven_steps_output.json").write_text(
                json.dumps({"steps": list(range(1, 8))}), encoding="utf-8")
            (folder / "verified_report.md").write_text("fictional", encoding="utf-8")
            review = passing_review()
            review["checks"][roles.PARTS[-1]] = {"passed": False, "issues": ["fictional"]}
            (folder / "review_final.json").write_text(json.dumps(review), encoding="utf-8")
            with self.assertRaises(QualitativeReviewError):
                agent_team.resume_saved(folder, "unused")

    def test_fictional_one_desk_pipeline_reaches_final_report_in_fixed_order(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = []

            class FictionalPipeline:
                def team(self, ticker, folder, _client):
                    calls.append('Agent team')
                    (folder / 'filings.json').write_text(json.dumps({
                        '10-K': {'accessionNumber': '0000000001-26-000001', 'form': '10-K',
                                 'document_url': 'fictional://annual'}
                    }), encoding='utf-8')
                    (folder / '10-K.txt').write_text('Fictional filing evidence.\n', encoding='utf-8')
                    (folder / 'review_final.json').write_text(json.dumps(passing_review()), encoding='utf-8')
                    require_saved_review(folder)
                    (folder / 'verified_report.md').write_text('Fictional verified report.\n', encoding='utf-8')
                    return folder / 'verified_report.md'

                def worksheet(self, folder, _client, _now):
                    calls.append('Worksheet')
                    path = folder / 'spinoff_worksheet_fictional.md'
                    path.write_text('# Fictional worksheet\n\n## View and Conviction\n\nFictional view.\n', encoding='utf-8')
                    return path

                def team_hook(self, _folder):
                    calls.append('Verified report check')

                def hook(self, path, _folder):
                    calls.append('Numeric hook: ' + Path(path).name)

            with patch.object(one_desk, 'SavedSEC', self.FictionalSEC), \
                    patch.object(one_desk, 'reader_snapshot', return_value=nullcontext()):
                final = one_desk.run('FIC', root=Path(temp) / 'runs' / 'desk',
                                     settings={}, pipeline=FictionalPipeline(),
                                     now=datetime(2026, 12, 2, tzinfo=timezone.utc))
            report = final.read_text(encoding='utf-8')
            manifest = json.loads((final.parent / 'desk_manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(calls, ['Agent team', 'Worksheet', 'Verified report check',
                                     'Numeric hook: spinoff_worksheet_fictional.md',
                                     'Numeric hook: desk_report.md'])
            self.assertEqual(manifest['status'], 'completed')
            self.assertTrue(report.startswith('Filings read: 10-K.txt (10-K 0000000001-26-000001)'))
            self.assertIn('Fictional verified report.', report)
            self.assertIn('## View and Conviction', report)

    def test_fictional_failed_review_stops_before_worksheet_and_final_report(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = []

            class RejectedPipeline:
                def team(self, _ticker, folder, _client):
                    calls.append('Agent team')
                    failed = passing_review()
                    failed['checks'][roles.PARTS[-1]] = {'passed': False, 'issues': ['unsupported recommendation']}
                    (folder / 'review_final.json').write_text(json.dumps(failed), encoding='utf-8')
                    require_saved_review(folder)
                    raise AssertionError('failed review unexpectedly passed')

                def worksheet(self, *_args):
                    calls.append('Worksheet')
                    raise AssertionError('worksheet must not run after a failed review')

            with patch.object(one_desk, 'SavedSEC', self.FictionalSEC), \
                    patch.object(one_desk, 'reader_snapshot', return_value=nullcontext()):
                with self.assertRaises(one_desk.PartFailure):
                    one_desk.run('FIC', root=Path(temp) / 'runs' / 'desk', settings={},
                                 pipeline=RejectedPipeline(),
                                 now=datetime(2026, 12, 2, tzinfo=timezone.utc))
            self.assertEqual(calls, ['Agent team'])
            run_folders = list((Path(temp) / 'runs' / 'desk').iterdir())
            self.assertEqual(len(run_folders), 1)
            self.assertTrue((run_folders[0] / 'review_final.json').is_file())
            self.assertFalse((run_folders[0] / 'desk_report.md').exists())


if __name__ == "__main__":
    unittest.main()
