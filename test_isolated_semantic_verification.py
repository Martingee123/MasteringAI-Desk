"""Offline preflight and one-request boundary tests; never invoke a live model."""
import copy
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch

import isolated_semantic_verification as audit


class IsolatedPreflightTests(unittest.TestCase):
    def setUp(self):
        self.ids = ['number_' + str(i) for i in range(20)]
        self.schema = {'properties': {'checks': {'required': self.ids}}}
        self.request = {'task': 'Fictional audit', 'context': {}, 'expected_output': self.schema}

    def invoke(self, client, **changes):
        request = dict(self.request, **changes)
        return client.call('Verifier', request['task'], request['context'], request['expected_output'])

    def test_offline_blocks_dns_and_connections(self):
        with audit.offline():
            with self.assertRaises(RuntimeError):
                socket.getaddrinfo('example.invalid', 443)
            with socket.socket() as connection:
                with self.assertRaises(RuntimeError):
                    connection.connect(('127.0.0.1', 1))

    def test_no_execution_without_confirmation(self):
        with patch.object(audit, 'validate') as validate:
            with self.assertRaises(ValueError):
                audit.execute('unused')
            validate.assert_not_called()

    def test_multi_batch_duplicate_and_wrong_count_rejected(self):
        for batches in ([self.ids, self.ids], [self.ids[:-1]], [['x'] * 20]):
            client = audit.PlanningClient()
            with self.assertRaises(ValueError):
                client.prepare_verifier_batches(batches)

    def test_planning_stops_at_model_boundary_without_verdict(self):
        client = audit.PlanningClient()
        client.prepare_verifier_batches([self.ids])
        with self.assertRaises(audit.PlanningComplete):
            self.invoke(client)
        self.assertEqual(client.request, self.request)

    def test_only_one_exact_verifier_request_and_no_other_roles(self):
        with tempfile.TemporaryDirectory() as temp:
            delegate = Mock()
            client = audit.OneRequestClient(delegate, self.request, temp)
            client.prepare_verifier_batches([self.ids])
            with self.assertRaises(ValueError):
                client.call('Strategy Manager', **{'task': 'x', 'context': {}, 'schema': self.schema})
            delegate.call.assert_not_called()
            self.invoke(client)
            self.assertTrue((Path(temp) / 'request_consumed.json').is_file())
            with self.assertRaises(ValueError):
                self.invoke(client)
            self.assertEqual(delegate.call.call_count, 1)

    def test_changed_request_never_reaches_transport(self):
        with tempfile.TemporaryDirectory() as temp:
            delegate = Mock()
            client = audit.OneRequestClient(delegate, self.request, temp)
            client.prepare_verifier_batches([self.ids])
            with self.assertRaises(ValueError):
                self.invoke(client, task='Changed target')
            delegate.call.assert_not_called()
            self.assertFalse((Path(temp) / 'request_consumed.json').exists())

    def test_transport_exception_and_negative_reply_never_restore_budget(self):
        for failure in (False, True):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temp:
                delegate = Mock()
                if failure:
                    delegate.call.side_effect = TimeoutError('Fictional transport failure')
                else:
                    delegate.call.return_value = {'checks': {'fictional': {'supported': False}}}
                client = audit.OneRequestClient(delegate, self.request, temp)
                client.prepare_verifier_batches([self.ids])
                if failure:
                    with self.assertRaises(TimeoutError):
                        self.invoke(client)
                else:
                    self.assertFalse(self.invoke(client)['checks']['fictional']['supported'])
                self.assertTrue((Path(temp) / 'request_consumed.json').exists())
                # Even a newly constructed guard cannot reuse a consumed attempt.
                second = audit.OneRequestClient(delegate, self.request, temp)
                second.prepare_verifier_batches([self.ids])
                with self.assertRaises(FileExistsError):
                    self.invoke(second)
                self.assertEqual(delegate.call.call_count, 1)

    def test_preflight_temporary_files_cleaned_on_failure(self):
        from desk_verifier import Verifier
        real_temp = tempfile.TemporaryDirectory
        folders = []
        def track(*args, **kwargs):
            value = real_temp(*args, **kwargs)
            folders.append(Path(value.name))
            return value
        with patch.object(audit.tempfile, 'TemporaryDirectory', side_effect=track), \
                patch.object(Verifier, 'run', side_effect=ValueError('Fictional planning failure')):
            with self.assertRaises(ValueError):
                audit.plan({}, audit.TOKEN)
        self.assertTrue(folders)
        self.assertTrue(all(not folder.exists() for folder in folders))

    def test_saved_approved_source_preflight_real_production_components(self):
        if not audit.SOURCE.exists():
            self.skipTest('Saved VEEV contract unavailable')
        with audit.offline():
            before = audit.inventory(audit.SOURCE)
            sources = audit.validate_source(audit.SOURCE)
            persona = (audit.ROOT / 'roles/verifier.txt').read_text(encoding='utf-8')
            request, checks, batches = audit.plan(copy.deepcopy(sources), persona)
            self.assertEqual(len(checks), 52)
            self.assertTrue(all(c['mark'] == 'correct' for c in checks))
            self.assertEqual(len(batches['batches']), 1)
            self.assertEqual(len(batches['expected_ids']), 20)
            self.assertIn(audit.TOKEN, persona)
            import json
            targets = json.loads(request['task'].split('Code checks: ', 1)[1])
            for key in ('number_2', 'number_4', 'number_5', 'number_7', 'number_8', 'number_9'):
                target = next(row for row in targets if row['id'] == key)
                self.assertIn('meaning', target['source_binding']['target'])
                self.assertIn('sha256', target['source_binding']['quotation'])
            self.assertEqual(audit.inventory(audit.SOURCE), before)


if __name__ == '__main__':
    unittest.main()
