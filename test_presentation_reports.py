"""Offline presentation contracts using a wholly fictional production run."""
import copy
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pypdf import PdfReader

import agent_team_ui as ui
import presentation_reports as reports
from presentation_pdf import export_pdf, Font, font_path
import test_one_desk_end_to_end as fixtures


class PresentationStagingTests(unittest.TestCase):
    def test_staging_cleanup_on_export_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(RuntimeError, 'fictional export failure'):
                with reports.presentation_staging(temp) as staging:
                    (staging/'partial.pdf').write_bytes(b'fictional')
                    raise RuntimeError('fictional export failure')
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_published_directory_survives_staging_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            destination = Path(temp)/'published'
            with reports.presentation_staging(temp) as staging:
                (staging/'report.pdf').write_bytes(b'fictional')
                staging.rename(destination)
            self.assertEqual((destination/'report.pdf').read_bytes(), b'fictional')
            self.assertEqual(list(Path(temp).iterdir()), [destination])

    @unittest.skipUnless(os.name == 'nt', 'Windows NTFS inheritance regression')
    def test_windows_export_inherits_parent_user_permissions_after_publish(self):
        # Normal mkdir directly under the system temp parent, not within a
        # mode-0700 TemporaryDirectory. No ACLs are edited by this test.
        with reports.presentation_staging(tempfile.gettempdir()) as root:
            destination = root/'published'
            with reports.presentation_staging(root) as staging:
                (staging/'fictional.pdf').write_bytes(b'%PDF fictional permission test')
                staging.rename(destination)
            literal = str(destination).replace("'", "''")
            parent = str(root).replace("'", "''")
            script = f"""
$parent = Get-Acl -LiteralPath '{parent}'
$folder = Get-Acl -LiteralPath '{literal}'
$pdf = Get-Acl -LiteralPath '{literal}\\fictional.pdf'
@{{Protected=$folder.AreAccessRulesProtected;
  ParentSids=@($parent.Access | Where-Object {{($_.InheritanceFlags -band 1) -and $_.IdentityReference.Value -ne 'CREATOR OWNER'}} | ForEach-Object {{$_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value}});
  FolderSids=@($folder.Access | ForEach-Object {{$_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value}});
  FileSids=@($pdf.Access | ForEach-Object {{$_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value}})
}} | ConvertTo-Json -Compress
"""
            result = json.loads(subprocess.check_output(
                ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script], encoding='utf-8'))
            self.assertFalse(result['Protected'])
            eligible = set(result['ParentSids'])-{'S-1-3-0'}
            self.assertTrue(eligible)
            self.assertTrue(eligible <= set(result['FolderSids']))
            self.assertTrue(eligible <= set(result['FileSids']))


class PresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        helper = fixtures.ProductionEndToEndTests()
        cls.result = helper.execute(cls.root)
        if cls.result.error:
            raise cls.result.error
        cls.folder = cls.result.folder
        cls.before = reports.inventory(cls.folder)
        cls.output = reports.generate(cls.folder, cls.root/'presentations')
        cls.data = reports.read(cls.output, 'presentation_data.json')
        cls.service, cls.job, _ = helper.gui(cls.root, cls.result)

    @classmethod
    def tearDownClass(cls):
        try:
            if reports.inventory(cls.folder) != cls.before:
                raise AssertionError('Presentation modified frozen fictional source files')
        finally:
            cls.temporary.cleanup()

    def test_exact_inputs_and_original_claims_preserved(self):
        saved = self.data['saved']
        for key, name in [('facts','facts.json'), ('metrics','metrics.json'), ('price','market_price.json'),
                          ('roles','role_outputs.json'), ('review','review_final.json')]:
            self.assertEqual(saved[key], reports.read(self.folder, name))
        appendix = (self.output/'technical_appendix.md').read_text(encoding='utf-8')
        self.assertIn((self.folder/'verified_report.md').read_text(encoding='utf-8'), appendix)
        self.assertIn((self.folder/saved['worksheet_name']).read_text(encoding='utf-8'), appendix)
        for role in saved['roles'].values():
            self.assertIn(role['insight']['text'], appendix)
            for blocks in role['sections'].values():
                for block in blocks:
                    self.assertIn(block['text'], appendix)
                    for key in block['evidence_ids']:
                        self.assertIn(key, appendix)
        self.assertEqual(reports.inventory(self.folder), self.before)

    def test_disclosures_structure_citations_and_no_financial_recalculation(self):
        data = copy.deepcopy(self.data['saved'])
        data['metrics']['free_cash_flow'] = {'value':None, 'unit':'USD',
            'reason':'Missing exact-period fictional PP&E-only input; broader purchases not substituted.'}
        data['worksheet']['facts']['capital_spending']['definition'] = 'broader productive-asset purchases; not PP&E-only'
        executive, verification, appendix, dashboard = reports.render(data, 'FICT_explicitly_fictional')
        for heading in ['Executive Summary','Company Overview','Financial Performance','Financial Health',
                        'Valuation','Market Positioning','Future Developments','Investment Recommendation','Sources and Limitations']:
            self.assertIn(heading, executive)
        for text in ['12%', 'LOW', 'not the unavailable deterministic FCF', 'neither a trailing-twelve-month nor a forward P/E',
                     'broader productive-asset purchases', 'annual diluted EPS',
                     data['price']['observed_at'], data['price']['field']]:
            self.assertIn(text, executive)
        self.assertIn('Missing exact-period fictional', appendix)
        self.assertIn('not guarantees', verification)
        for role in data['roles'].values():
            self.assertIn(role['insight']['text'], executive)
            for key in role.get('limitations', []):
                self.assertIn(key, appendix)
        self.assertEqual(dashboard['recommendation'], data['view']['original_view']['recommendation'])
        self.assertEqual(dashboard['price'], data['price'])
        self.assertEqual(len(dashboard['financial_health']), 5)

    def test_pdf_searchable_unicode_pages_and_geometry(self):
        manifest = reports.read(self.output, 'presentation_manifest.json')
        faces = {False:Font(font_path()),True:Font(font_path(bold=True))}
        for name in ['executive_report', 'verification_report']:
            pdf = PdfReader(self.output/(name+'.pdf'))
            self.assertEqual(len(pdf.pages), manifest['pdf_pages'][name])
            text = '\n'.join(page.extract_text() for page in pdf.pages)
            self.assertIn('Fictional Integration Devices', text)
            self.assertIn('COMPLETED', text)
            if name == 'executive_report':
                self.assertIn('12%', text)
            for page in pdf.pages:
                self.assertEqual((float(page.mediabox.width), float(page.mediabox.height)), (612,792))
                def visitor(text, cm, tm, font, size):
                    if text.strip():
                        self.assertGreaterEqual(tm[4], 50)
                        self.assertGreaterEqual(tm[5], 28)
                        self.assertLessEqual(tm[5], 760)
                        face = faces['Bold' in str(font.get('/BaseFont',''))]
                        for line in text.strip().splitlines():
                            self.assertLessEqual(tm[4]+face.width(line,size),559)
                page.extract_text(visitor_text=visitor)
        with tempfile.TemporaryDirectory() as temp:
            pdf = Path(temp)/'unicode.pdf'
            export_pdf('# Fictional Unicode\n\nSupply\u2011chain · USD 6.1\u202fbillion [10-K.txt, line 42].', pdf, 'Fictional Unicode')
            self.assertIn('Supply\u2011chain', PdfReader(pdf).pages[0].extract_text())
            self.assertIn('[10-K.txt, line 42].', PdfReader(pdf).pages[0].extract_text())

    def test_available_fcf_and_unavailable_worksheet_are_not_fabricated(self):
        executive = (self.output/'executive_report.md').read_text(encoding='utf-8')
        self.assertEqual(self.data['saved']['metrics']['free_cash_flow']['value'], 22_000_000)
        self.assertIn('USD 22.00m', executive)
        self.assertNotIn('Deterministic FCF remains N/A', executive)
        self.assertIn('| Low case | 12% | N/A |', executive)
        self.assertIn('| Mid case | 10% | N/A |', executive)

    def test_source_notes_remove_only_opaque_ids_and_preserve_price_language(self):
        data = copy.deepcopy(self.data['saved'])
        block = data['roles']['Financial Analyst']['sections']['Valuation Insights'][0]
        block['text'] = 'The price-to-earnings multiple (subject.pe) is the saved price / earnings calculation.'
        data['catalog']['evidence']['price'] = {'kind':'price', 'value':13, 'source_id':'market_price.json'}
        executive, _, appendix, dashboard = reports.render(data,'FICT_fictional')
        self.assertIn('The price-to-earnings multiple is the saved price / earnings calculation.',executive)
        self.assertNotIn('subject.pe',executive)
        self.assertIn('subject.pe',appendix)
        self.assertTrue(dashboard['charts']['annual'])
        self.assertTrue(dashboard['source_notes'])

    def test_editorial_labels_status_and_original_machine_timestamps(self):
        executive=(self.output/'executive_report.md').read_text(encoding='utf-8')
        verification=(self.output/'verification_report.md').read_text(encoding='utf-8')
        self.assertIn('Hold | Saved Advisor recommendation',executive)
        self.assertIn("saved Advisor's judgment",executive)
        self.assertEqual(executive.count('<!-- section-gap -->'),2)
        self.assertIn('historical LSEG reference close',executive)
        self.assertIn('exact original timestamps, fractional seconds and timezone data',verification)
        self.assertEqual(self.data['saved']['price'],reports.read(self.folder,'market_price.json'))
        sizes=[]
        def visitor(text,cm,tm,font,size):
            if 'COMPLETED' in text:sizes.append(size)
        PdfReader(self.output/'verification_report.pdf').pages[0].extract_text(visitor_text=visitor)
        self.assertIn(17,sizes)

    def test_hash_binding_and_no_output_under_frozen_run(self):
        reports.validate(self.output, self.folder)
        with self.assertRaises(ValueError):
            reports.generate(self.folder, self.folder/'new')
        self.assertEqual(reports.generate(self.folder, self.root/'presentations'), self.output)
        with tempfile.TemporaryDirectory() as temp:
            altered = Path(temp)/'copy'
            shutil.copytree(self.output, altered)
            (altered/'executive_report.pdf').write_bytes(b'not the verified derivative')
            with self.assertRaisesRegex(ValueError, 'artifact'):
                reports.validate(altered, self.folder)

    def test_changed_fictional_source_invalidates_existing_downloads(self):
        path = self.folder/'facts.json'
        original = path.read_bytes()
        try:
            path.write_bytes(original+b' ')
            with self.assertRaises(ValueError):
                reports.validate(self.output, self.folder)
            with self.assertRaises(ui.ReportValidationError):
                self.service.presentation(self.job, artifact='executive_report.pdf')
        finally:
            path.write_bytes(original)

    def test_gui_saved_access_download_routes_and_originals(self):
        service = self.service
        saved = service.saved_reports()
        self.assertEqual(len(saved), 1)
        key = saved[0]['id']
        self.assertEqual(service.saved_report(key), service.report(self.job))
        payload = service.presentation(key, saved=True)
        self.assertEqual(payload['status'], 'COMPLETED')
        self.assertEqual(payload['dashboard']['company'], fixtures.ISSUER)
        dashboard = service.dashboard(key, saved=True)
        self.assertEqual(dashboard, payload['dashboard'])
        self.assertEqual(dashboard['status'], 'COMPLETED')
        self.assertEqual(len(dashboard['indicators']), 5)
        self.assertEqual(len(dashboard['financial_health']), 5)
        self.assertEqual(dashboard['recommendation'], self.data['saved']['view']['original_view']['recommendation'])
        self.assertEqual(dashboard['price'], self.data['saved']['price'])
        self.assertTrue(all('Not reached' != item['value'] for item in dashboard['verification_details']))
        self.assertEqual(len(dashboard['qualitative_sections']), 5)
        handler = object.__new__(ui.Handler)
        handler.server = SimpleNamespace(service=service, server_port=8501)
        handler.headers = {'Host':'127.0.0.1:8501'}
        for name in reports.ARTIFACTS:
            captured = []
            handler.path = f'/api/saved-reports/{key}/downloads/{name}'
            handler.send = lambda *args, **kwargs: captured.append((args, kwargs))
            handler.do_GET()
            args, kwargs = captured[0]
            self.assertEqual(args[0], 200)
            self.assertEqual(kwargs['filename'], name)
            self.assertEqual(args[1], (self.output/name).read_bytes())
        with self.assertRaises(ui.ReportValidationError):
            service.presentation(key, saved=True, artifact='../facts.json')
        headers = {}
        handler.send_response = lambda status: None
        handler.send_header = lambda name,value: headers.update({name:value})
        handler.end_headers = lambda: None
        handler.wfile = io.BytesIO()
        ui.Handler.send(handler, 200, b'%PDF', 'application/pdf', filename='executive_report.pdf')
        self.assertEqual(headers['Content-Disposition'], 'attachment; filename="executive_report.pdf"')

    def test_review_required_and_technical_failure_never_presented_verified(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            helper = fixtures.ProductionEndToEndTests()
            result = helper.execute(root, 'qualitative')
            service, job, status = helper.gui(root, result)
            self.assertEqual(status['status'], 'review_required')
            self.assertEqual(service.report(job)['status'], 'REVIEW_REQUIRED')
            saved = service.saved_reports()
            self.assertEqual(saved[0]['status'], 'review_required')
            self.assertEqual(service.saved_report(saved[0]['id'])['status'], 'REVIEW_REQUIRED')
            with self.assertRaises(ui.ReportValidationError):
                service.presentation(job)
            with self.assertRaises(ui.ReportValidationError):
                service.presentation(saved[0]['id'], saved=True, artifact='executive_report.pdf')
            self.assertFalse((root/'presentations').exists())
        with patch.object(self.service, '_private', {self.job:self.service._private[self.job]}), \
                patch.dict(self.service._jobs[self.job], status='failed'):
            with self.assertRaises(ui.ReportValidationError):
                self.service.presentation(self.job)


if __name__ == '__main__':
    unittest.main()
