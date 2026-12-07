"""Read-only dashboard contracts; fictional data, no provider transport."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

import agent_team_ui as ui
from dashboard_views import dashboard_data
import presentation_reports as reports
import test_review_required_report as drafts


class DashboardTests(unittest.TestCase):
    def test_missing_values_are_na_and_no_comparison_is_invented(self):
        view = dashboard_data({})
        self.assertEqual(len(view['indicators']), 5)
        self.assertTrue(all(row['value'] == 'N/A' for row in view['indicators']))
        self.assertEqual(len(view['financial_health']), 5)
        self.assertTrue(all(not chart['series'] for chart in view['charts']['annual'] + view['charts']['health']))
        self.assertIsNone(view['price'])

    def test_annual_charts_require_saved_matching_periods_and_currency(self):
        prior = {'start':'2024-01-01','end':'2024-12-31'}
        current = {'start':'2025-01-01','end':'2025-12-31'}
        facts = {'current_period':current,'prior_period':prior,'concepts':{
            key:{'current':{**current,'unit':'USD','val':120_000_000},
                 'prior':{**prior,'unit':'USD','val':100_000_000}} for key in ['revenue','operating_income']}}
        original = copy.deepcopy(facts)
        view = dashboard_data({'facts':facts})
        self.assertEqual([p['value'] for p in view['charts']['annual'][0]['series']], [100_000_000,120_000_000])
        self.assertEqual(facts,original)
        facts['concepts']['revenue']['prior']['unit'] = 'EUR'
        facts['concepts']['operating_income']['prior']['end'] = '2024-09-30'
        self.assertTrue(all(not c['series'] for c in dashboard_data({'facts':facts})['charts']['annual']))

    def test_diagnostic_dashboard_is_checked_read_only_and_has_no_advisor_judgment(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); folder = root/'runs'/'desk'/'FIC_fictional'
            drafts.fixture(folder)
            drafts.diagnostic.publish_diagnostic(folder,'FIC')
            before = reports.inventory(folder)
            service = ui.RunService(root=root)
            key = service.saved_reports()[0]['id']
            view = service.dashboard(key,saved=True)
            self.assertEqual(view['status'],'REVIEW_REQUIRED')
            self.assertIsNone(view['recommendation'])
            self.assertIsNone(view['thesis'])
            self.assertEqual(view['indicators'][0]['value'],'USD 110.00')
            self.assertTrue(all(c['value']=='Not reached' for c in view['verification_details'][1:]))
            self.assertEqual(reports.inventory(folder),before)
            self.assertFalse((root/'presentations').exists())
            with self.assertRaises(ui.ReportValidationError):
                service.presentation(key,saved=True,artifact='executive_report.pdf')
            # Changes to a frozen source invalidate access, rather than being
            # silently accepted by the new dashboard endpoint.
            with (folder/'facts.json').open('a') as handle: handle.write(' ')
            with self.assertRaises(ui.ReportValidationError): service.dashboard(key,saved=True)

    def test_health_charts_preserve_definitions_periods_and_missing_values(self):
        cur={'value':0.3,'unit':'fraction','formula':'annual operating income / annual revenue',
             'period':{'start':'2025-01-01','end':'2025-12-31'}}
        prev={**cur,'value':0.25,'period':{'start':'2024-01-01','end':'2024-12-31'}}
        data={'health':{'metrics':{'operating_margin':{'current':cur,'previous':prev}}}}
        chart=next(c for c in dashboard_data(data)['charts']['health'] if c['title']=='Operating margin')
        self.assertEqual(chart['divisor'],0.01)
        self.assertEqual([v['value'] for v in chart['series']],[0.25,0.3])
        for change in [{'formula':'a different definition'},{'unit':'USD'},
                       {'period':{'start':'2024-07-01','end':'2024-09-30'}},{'value':None}]:
            with self.subTest(change=change):
                invalid=copy.deepcopy(data)
                invalid['health']['metrics']['operating_margin']['previous'].update(change)
                result=next(c for c in dashboard_data(invalid)['charts']['health'] if c['title']=='Operating margin')
                self.assertFalse(result['series'])

    def test_invalid_catalog_value_is_withheld(self):
        from dashboard_views import diagnostic_dashboard
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp); drafts.fixture(folder)
            catalog = drafts.diagnostic.read(folder,'evidence_catalog.json')
            catalog['evidence']['subject.revenue.current']['val'] = 999
            (folder/'evidence_catalog.json').write_text(json.dumps(catalog))
            view = diagnostic_dashboard(folder)
            self.assertEqual(view['indicators'][0]['value'],'N/A')

    def test_dashboard_route_is_read_only_and_uses_existing_validation(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        service = Mock(); service.dashboard.return_value = {'status':'REVIEW_REQUIRED'}
        handler = object.__new__(ui.Handler)
        handler.server = SimpleNamespace(service=service,server_port=8501)
        handler.path = '/api/saved-reports/'+'a'*32+'/dashboard'
        handler.headers = {'Host':'127.0.0.1:8501'}
        handler.send = Mock()
        handler.do_GET()
        service.dashboard.assert_called_once_with('a'*32,saved=True)
        handler.send.assert_called_once_with(200,{'status':'REVIEW_REQUIRED'})


if __name__ == '__main__': unittest.main()
