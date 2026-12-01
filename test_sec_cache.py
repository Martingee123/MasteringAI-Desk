"""Offline tests for persistent SEC accession caching and refresh boundaries."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import equity_desk
from one_desk import SavedSEC
from sec_cache import CacheIntegrityError, PersistentSECCache


class FakeResponse:
    def __init__(self, content):
        self.status_code = 200
        self.content = content
        self.url = "https://www.sec.gov/"


class FakeTransport:
    def __init__(self, responses=None, failure=None):
        self.responses = list(responses or [])
        self.failure = failure
        self.calls = []
        self.archive = None

    def get(self, url):
        self.calls.append(url)
        if self.failure:
            raise self.failure
        return FakeResponse(self.responses.pop(0))


def run_client(folder, cache, transport):
    folder.mkdir(parents=True)
    return SavedSEC(folder, "fictional offline user agent", cache=cache, transport=transport)


class PersistentSECCacheTests(unittest.TestCase):
    def setUp(self):
        self.network_guard = patch(
            "requests.sessions.Session.request",
            side_effect=AssertionError("Offline cache tests must not open a network connection"),
        )
        self.network_guard.start()

    def tearDown(self):
        self.network_guard.stop()

    def test_first_fetch_persists_and_materializes_run_evidence(self):
        url = "https://www.sec.gov/Archives/edgar/data/123/000000012326000001/report.htm"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = PersistentSECCache(root / ".cache" / "sec")
            transport = FakeTransport([b"fictional filing bytes"])
            client = run_client(root / "run-one", cache, transport)

            response = client.get(url)

            self.assertEqual(response.content, b"fictional filing bytes")
            self.assertEqual(transport.calls, [url])
            self.assertEqual(cache.load(url), b"fictional filing bytes")
            run_blob = next((root / "run-one" / "sec_sources").glob("*.bin"))
            run_meta = json.loads(run_blob.with_suffix(".json").read_text(encoding="utf-8"))
            self.assertEqual(run_meta["url"], url)
            self.assertEqual(run_meta["sha256"], hashlib.sha256(response.content).hexdigest())

    def test_second_run_reuses_validated_accession_and_keeps_local_copy(self):
        url = "https://www.sec.gov/Archives/edgar/data/123/000000012326000001/report.htm"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = PersistentSECCache(root / ".cache" / "sec")
            first_transport = FakeTransport([b"same immutable bytes"])
            run_client(root / "run-one", cache, first_transport).get(url)
            second_transport = FakeTransport()

            response = run_client(root / "run-two", cache, second_transport).get(url)

            self.assertEqual(response.content, b"same immutable bytes")
            self.assertEqual(second_transport.calls, [])
            self.assertTrue(list((root / "run-two" / "sec_sources").glob("*.bin")))

    def test_dynamic_submissions_and_companyfacts_refresh_on_each_run(self):
        urls = (
            "https://data.sec.gov/submissions/CIK0000000123.json",
            "https://data.sec.gov/api/xbrl/companyfacts/CIK0000000123.json",
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = PersistentSECCache(root / ".cache" / "sec")
            for index, url in enumerate(urls):
                first = FakeTransport([f"first-{index}".encode()])
                second = FakeTransport([f"second-{index}".encode()])
                run_client(root / f"run-a-{index}", cache, first).get(url)
                result = run_client(root / f"run-b-{index}", cache, second).get(url)
                self.assertEqual(result.content, f"second-{index}".encode())
                self.assertEqual(first.calls, [url])
                self.assertEqual(second.calls, [url])
                self.assertIsNone(cache.load(url))

    def test_only_new_accession_is_fetched_and_amendment_is_separate(self):
        original = "https://www.sec.gov/Archives/edgar/data/123/000000012326000001/report.htm"
        amendment = "https://www.sec.gov/Archives/edgar/data/123/000000012326000002/report.htm"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = PersistentSECCache(root / ".cache" / "sec")
            first = FakeTransport([b"original filing", b"amended filing"])
            first_client = run_client(root / "run-one", cache, first)
            first_client.get(original)
            first_client.get(amendment)

            second = FakeTransport([b"new filing"])
            second_client = run_client(root / "run-two", cache, second)
            self.assertEqual(second_client.get(original).content, b"original filing")
            self.assertEqual(second_client.get(amendment).content, b"amended filing")
            self.assertEqual(second.calls, [])

            new_accession = "https://www.sec.gov/Archives/edgar/data/123/000000012326000003/report.htm"
            third = FakeTransport([b"new accession"])
            run_client(root / "run-three", cache, third).get(new_accession)
            self.assertEqual(third.calls, [new_accession])
            metadata = json.loads(cache._entry_path(original).read_text(encoding="utf-8"))
            amended_metadata = json.loads(cache._entry_path(amendment).read_text(encoding="utf-8"))
            self.assertNotEqual(metadata["identity"]["accession"], amended_metadata["identity"]["accession"])
            self.assertNotEqual(metadata["object"], amended_metadata["object"])

    def test_submission_selection_saves_amendments_as_distinct_accessions(self):
        rows = [
            {"accessionNumber": "0000001232-26-000001", "form": "10-K", "filingDate": "2026-03-01", "reportDate": "2025-12-31", "primaryDocument": "annual.htm", "items": ""},
            {"accessionNumber": "0000001232-26-000002", "form": "10-K/A", "filingDate": "2026-03-10", "reportDate": "2025-12-31", "primaryDocument": "annual-amend.htm", "items": ""},
            {"accessionNumber": "0000001232-26-000007", "form": "10-K/A", "filingDate": "2026-03-20", "reportDate": "2025-12-31", "primaryDocument": "annual-amend-2.htm", "items": ""},
            {"accessionNumber": "0000001232-26-000003", "form": "10-Q", "filingDate": "2026-05-01", "reportDate": "2026-03-31", "primaryDocument": "quarter.htm", "items": ""},
            {"accessionNumber": "0000001232-26-000004", "form": "10-Q/A", "filingDate": "2026-05-10", "reportDate": "2026-03-31", "primaryDocument": "quarter-amend.htm", "items": ""},
            {"accessionNumber": "0000001232-26-000005", "form": "8-K", "filingDate": "2026-05-15", "reportDate": "2026-03-31", "primaryDocument": "release.htm", "items": "2.02"},
            {"accessionNumber": "0000001232-26-000006", "form": "8-K/A", "filingDate": "2026-05-20", "reportDate": "2026-03-31", "primaryDocument": "release-amend.htm", "items": "2.02"},
        ]
        columns = {key: [row[key] for row in rows] for key in rows[0]}

        class Client:
            def json(self, _url):
                return {"filings": {"recent": columns, "files": []}}

            def text(self, _url):
                return "Item 2.02 Results of Operations and Financial Condition"

        def metadata(_client, _company, filing):
            return {**filing, "accepted": "2026-05-20T12:00:00Z", "accepted_source": "fictional-index",
                    "documents": [], "document_url": "https://www.sec.gov/fictional"}

        with tempfile.TemporaryDirectory() as tmp, patch.object(equity_desk, "index_metadata", side_effect=metadata):
            selected = equity_desk.select_filings(Client(), {"cik": "0000001232"}, Path(tmp))

        self.assertEqual(selected["10-K"]["accessionNumber"], rows[0]["accessionNumber"])
        self.assertEqual(selected["10-Q"]["accessionNumber"], rows[3]["accessionNumber"])
        amendments = {row["accessionNumber"] for row in selected["amendments"]}
        self.assertEqual(amendments, {row["accessionNumber"] for row in rows if row["form"].endswith("/A")})

    def test_amended_document_is_saved_separately_from_original(self):
        class Client:
            def get(self, _url):
                return FakeResponse(b"<html><body>fictional amendment</body></html>")

            def text(self, _url):
                return "<html><body>fictional amendment</body></html>"

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            selected = {
                "10-K": {
                    "accessionNumber": "0000001232-26-000001",
                    "document_url": "https://www.sec.gov/original",
                    "documents": [],
                },
                "amendments": [{
                    "accessionNumber": "0000001232-26-000002",
                    "form": "10-K/A",
                    "document_url": "https://www.sec.gov/amendment",
                    "documents": [],
                }],
            }

            equity_desk.download_documents(Client(), selected, output)

            saved = selected["amendments"][0]["saved_primary"]
            self.assertEqual(saved, "amendments/10-K_A_0000001232_26_000002.txt")
            self.assertTrue((output / saved).is_file())
            self.assertTrue((output / "10-K.txt").is_file())
            self.assertEqual((output / "10-K.txt").read_text(encoding="utf-8"),
                             (output / saved).read_text(encoding="utf-8"))

    def test_corrupt_content_is_rejected_without_using_transport(self):
        url = "https://www.sec.gov/Archives/edgar/data/123/000000012326000001/report.htm"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = PersistentSECCache(root / ".cache" / "sec")
            cache.store(url, b"trusted original")
            meta = json.loads(cache._entry_path(url).read_text(encoding="utf-8"))
            (cache.objects / meta["object"]).write_bytes(b"tampered")
            transport = FakeTransport([b"must not be used"])

            with self.assertRaises(CacheIntegrityError):
                run_client(root / "run", cache, transport).get(url)
            self.assertEqual(transport.calls, [])

    def test_future_dated_cache_entry_is_rejected(self):
        url = "https://www.sec.gov/Archives/edgar/data/123/000000012326000001/report.htm"
        with tempfile.TemporaryDirectory() as tmp:
            cache = PersistentSECCache(Path(tmp) / ".cache" / "sec")
            cache.store(url, b"bytes")
            entry = cache._entry_path(url)
            metadata = json.loads(entry.read_text(encoding="utf-8"))
            metadata["stored_at"] = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
            entry.write_text(json.dumps(metadata), encoding="utf-8")
            with self.assertRaises(CacheIntegrityError):
                cache.load(url)

    def test_failed_fetch_does_not_create_a_cache_entry(self):
        url = "https://www.sec.gov/Archives/edgar/data/123/000000012326000001/report.htm"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = PersistentSECCache(root / ".cache" / "sec")
            transport = FakeTransport(failure=RuntimeError("fictional offline transport failure"))
            client = run_client(root / "run", cache, transport)
            with self.assertRaisesRegex(RuntimeError, "offline transport failure"):
                client.get(url)
            self.assertIsNone(cache.load(url))


if __name__ == "__main__":
    unittest.main()
