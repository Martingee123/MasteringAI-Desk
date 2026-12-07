"""Fictional, offline dependency-cache adversarial tests. No saved files edited."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent_team_ui as ui
import optimized_agent_team_ui as fast
import presentation_reports as reports


class ValidationCacheTests(unittest.TestCase):
    def setUp(self):
        fast.install()
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.manifest=self.root/'manifest.json'
        self.source=self.root/'source.txt'
        self.artifact=self.root/'presentation.pdf'
        self.manifest.write_text('{"status":"completed"}')
        self.source.write_text('fictional supported evidence')
        self.artifact.write_bytes(b'fictional PDF')
        self.cache=fast.ValidationCache()
        self.calls=0

    def validate(self):
        self.calls+=1
        if json.loads(self.manifest.read_text())['status']!='completed':
            raise ValueError('Not completed')
        if self.source.read_text()!='fictional supported evidence':
            raise ValueError('Invalid source')
        if self.artifact.read_bytes()!=b'fictional PDF':
            raise ValueError('Corrupt presentation')
        if (self.root/'unapproved.json').exists():
            raise ValueError('Unapproved')
        if len(list(self.root.glob('*.json')))!=1:
            raise ValueError('Unexpected manifest')
        return {'status':'COMPLETED','facts':[123,None]}

    def test_cold_and_warm_cache_preserve_results_without_mutable_aliases(self):
        first=self.cache.call(self.validate)
        first['facts'][0]=999
        second=self.cache.call(self.validate)
        self.assertEqual(second,{'status':'COMPLETED','facts':[123,None]})
        self.assertEqual(self.calls,1)
        self.assertEqual(self.cache.hits,1)

    def test_changed_source_even_same_size_and_mtime_fails_closed(self):
        self.cache.call(self.validate)
        old=self.source.stat()
        self.source.write_text('fictional UNsupported facts')
        os.utime(self.source,ns=(old.st_atime_ns,old.st_mtime_ns))
        with self.assertRaisesRegex(ValueError,'Invalid source'):
            self.cache.call(self.validate)

    def test_renderer_version_invalidates(self):
        self.cache.call(self.validate)
        with patch.object(reports,'VERSION',reports.VERSION+1):
            self.cache.call(self.validate)
        self.assertEqual(self.calls,2)

    def test_invalid_manifest_and_corrupted_artifact_never_serve_completed(self):
        for path,value,error in [(self.manifest,'{"status":"failed"}','Not completed'),
                                 (self.artifact,'corrupted PDF','Corrupt presentation')]:
            with self.subTest(error=error):
                old=path.read_bytes()
                self.cache.call(self.validate)
                path.write_text(value)
                with self.assertRaisesRegex(ValueError,error):
                    self.cache.call(self.validate)
                path.write_bytes(old)

    def test_new_disqualifying_marker_and_directory_membership_invalidate(self):
        self.cache.call(self.validate)
        marker=self.root/'unapproved.json'
        marker.write_text('{}')
        with self.assertRaisesRegex(ValueError,'Unapproved'):
            self.cache.call(self.validate)
        marker.unlink()
        self.cache.call(self.validate)
        (self.root/'extra.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'Unexpected manifest'):
            self.cache.call(self.validate)

    def test_missing_source_invalidates(self):
        self.cache.call(self.validate)
        self.source.unlink()
        with self.assertRaises(FileNotFoundError):
            self.cache.call(self.validate)

    def test_concurrent_requests_share_only_successful_proof(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            values=list(pool.map(lambda _:self.cache.call(self.validate),range(8)))
        self.assertTrue(all(v['status']=='COMPLETED' for v in values))
        self.assertEqual(self.calls,1)

    def test_changed_dependency_during_validation_is_rejected(self):
        def unstable():
            self.source.read_text()
            with fast.OPEN(self.source,'w') as stream:
                stream.write('changed during validation')
            return 'COMPLETED'
        with self.assertRaisesRegex(ui.ReportValidationError,'changed during validation'):
            self.cache.call(unstable)
        self.assertEqual(len(self.cache.entries),0)

    def test_bounded_cache(self):
        cache=fast.ValidationCache(max_entries=2)
        for number in range(3):
            cache.call(lambda value:value,number)
        self.assertEqual(len(cache.entries),2)

    def test_review_required_not_promoted_and_failed_not_listed(self):
        folder=self.root/'runs/desk/FICT_saved'
        folder.mkdir(parents=True)
        manifest=folder/'review_required_manifest.json'
        manifest.write_text(json.dumps({'ticker':'FICT','status':'review_required'}))
        service=fast.RunService(root=self.root)
        key=service.saved_reports()[0]['id']
        with patch.object(ui,'validate_review_required_run',return_value={'status':'REVIEW_REQUIRED'}) as validate:
            for _ in range(2):
                self.assertEqual(service.saved_report(key)['status'],'REVIEW_REQUIRED')
            self.assertEqual(validate.call_count,2)
        with self.assertRaises(ui.ReportValidationError):
            service.presentation(key,saved=True)
        manifest.write_text(json.dumps({'ticker':'FICT','status':'failed'}))
        self.assertEqual(service.saved_reports(),[])
        with self.assertRaises(ui.ReportValidationError):
            service.saved_report(key)


class ProductionPresentationCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_presentation_reports import PresentationTests
        cls.fixture=type('FictionalCacheFixture',(PresentationTests,),{})
        cls.fixture.setUpClass()
        cls.service=fast.RunService(root=cls.fixture.root)
        cls.key=cls.service.saved_reports()[0]['id']

    @classmethod
    def tearDownClass(cls):
        cls.fixture.tearDownClass()

    def test_real_completed_workflow_warm_downloads_and_concurrent_requests(self):
        expected=self.service.saved_report(self.key)
        payload=self.service.presentation(self.key,saved=True)
        self.assertEqual(payload['status'],'COMPLETED')
        with ThreadPoolExecutor(max_workers=3) as pool:
            values=list(pool.map(lambda _:self.service.saved_report(self.key),range(3)))
        self.assertTrue(all(value==expected for value in values))
        for name in ('executive_report.pdf','verification_report.pdf'):
            content,mime=self.service.presentation(self.key,saved=True,artifact=name)
            self.assertEqual(content,(self.fixture.output/name).read_bytes())
            self.assertEqual(mime,'application/pdf')
        self.assertGreater(self.service.validation_cache.hits,0)

    def test_corrupted_presentation_rejected_after_cache_warmed(self):
        self.service.presentation(self.key,saved=True)
        path=self.fixture.output/'executive_report.pdf'
        original=path.read_bytes()
        try:
            path.write_bytes(b'corrupt fictional PDF')
            with self.assertRaises(ui.ReportValidationError):
                self.service.presentation(self.key,saved=True,artifact=path.name)
        finally:
            path.write_bytes(original)

    def test_changed_completed_source_never_uses_old_proof(self):
        self.service.saved_report(self.key)
        path=self.fixture.folder/'metrics.json'
        original=path.read_bytes()
        try:
            path.write_bytes(original+b' ')
            with self.assertRaises(ui.ReportValidationError):
                self.service.saved_report(self.key)
        finally:
            path.write_bytes(original)


if __name__=='__main__':
    unittest.main()
