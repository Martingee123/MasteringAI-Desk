"""Offline reproduction of the saved Advisor correction RoleError."""
import hashlib
import json
from pathlib import Path
import unittest

import agent_team
import course_workflow as workflow
import fresh_coordinator as bounded
import research_roles as roles


ROOT = Path(__file__).parent
RUN = ROOT/'runs/desk/VEEV_2026-12-06_14-24-42_511655'


class AdvisorCorrectionRoleErrorTests(unittest.TestCase):
    def test_saved_correction_does_not_fail_on_transient_scope_enum(self):
        """A later authorized unit may repair an earlier stale source ID."""
        before = {
            name: hashlib.sha256((RUN/name).read_bytes()).hexdigest()
            for name in ('investment_advisor_1_output.json',
                         'investment_advisor_2_input.json',
                         'investment_advisor_2_output.json',
                         'investment_advisor_correction_audit.json')
        }
        manager = roles.StrategyManager(RUN, None)
        original = json.loads((RUN/'investment_advisor_1_output.json').read_text(encoding='utf-8'))
        request = json.loads((RUN/'investment_advisor_2_input.json').read_text(encoding='utf-8'))
        edits = json.loads((RUN/'investment_advisor_2_output.json').read_text(encoding='utf-8'))
        raw_scope = request['context']['supplied_evidence']
        self.assertTrue(all(ref in manager.catalog.records for ref in raw_scope))
        manager.supplied[roles.ADVISOR] = {
            ref: manager.catalog.records[ref] for ref in raw_scope
        }
        manager.results[roles.ADVISOR] = original
        fields = request['context']['field_feedback']
        schema = agent_team.TeamManager.specialist_schema(
            manager, roles.ADVISOR, manager.supplied[roles.ADVISOR],
            [part for part in roles.PARTS if roles.OWNERS[part] == roles.ADVISOR])

        # The predecessor has a line-13 citation outside the correction-time
        # scope. The authorized paired edits replace that citation with line 14.
        self.assertIn('text.02c4973a1307.L13', original['insight']['evidence_ids'])
        self.assertEqual(edits['/insight/evidence_ids'], ['text.02c4973a1307.L50'])
        with workflow.installed():
            with workflow.evidence_context(manager):
                result = workflow._apply_atomic_correction_units(
                    manager, roles.ADVISOR, original, edits, fields,
                    request['expected_output'], schema,
                    lambda current, role: bounded.audit(current, role))

        candidate, _, units, findings, status = result
        self.assertEqual(status, 'rejected')
        self.assertTrue(units)
        # This saved response still has substantive audit failures. The
        # technical repair must not turn it into approved content.
        self.assertEqual(candidate, original)
        self.assertTrue(findings)
        after = {
            name: hashlib.sha256((RUN/name).read_bytes()).hexdigest()
            for name in before
        }
        self.assertEqual(after, before)

    def test_future_audits_store_safe_phase_and_error_category(self):
        exc = roles.RoleError('Model response has an invalid enum value.')
        self.assertEqual(workflow._correction_error_category(exc, 'atomic_correction_integration'),
                         'schema_enum_mismatch')
        self.assertEqual(workflow._correction_error_category(RuntimeError('sensitive payload'), 'model_request'),
                         'correction_request_error')


if __name__ == '__main__':
    unittest.main()
