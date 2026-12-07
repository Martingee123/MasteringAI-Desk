"""Focused offline session tests. No instruments, Workspace, or external APIs."""
import json
import io
import unittest
from unittest.mock import patch

import httpx
import lseg.data as ld
from lseg.data._configure import get_config

import lseg_handshake_check as check
from lseg_closes_reader import _quiet_workspace


class HandshakeTests(unittest.TestCase):
    def test_cli_failure_is_nonzero_without_leaking_provider_messages(self):
        for value, expected in ((False, 1), (True, 0)):
            output = io.StringIO()
            with self.subTest(value=value), patch.object(check.sys, "argv", ["check", "--live"]), \
                    patch.object(check.sys, "stdout", output), \
                    patch.object(check, "run", return_value=value):
                self.assertEqual(check.main(), expected)
        output = io.StringIO()
        with patch.object(check.sys, "argv", ["check", "--live"]), \
                patch.object(check.sys, "stdout", output), \
                patch.object(check, "run", side_effect=ValueError("private-key-response")):
            self.assertEqual(check.main(), 1)
        self.assertNotIn("private-key-response", output.getvalue())

    def test_budget_blocks_external_urls_redirect_targets_and_data_endpoints(self):
        budget = check.LocalBudget(9000)
        for url, method in (
            ("http://example.invalid:9000/api/handshake", "POST"),
            ("https://localhost:9000/api/handshake", "POST"),
            ("http://localhost:9060/api/handshake", "POST"),
            ("http://localhost:9000/api/rdp/discovery/search/v1/", "POST"),
            ("http://localhost:9000/api/handshake?private=value", "POST"),
            ("http://private:secret@localhost:9000/api/handshake", "POST"),
            ("http://localhost:9000/api/status", "POST"),
        ):
            with self.subTest(url=url), self.assertRaises(RuntimeError):
                budget.take(url, method)
        self.assertEqual(budget.used, 0)
        for _ in range(6):
            budget.take("http://localhost:9000/api/handshake", "POST")
        with self.assertRaisesRegex(RuntimeError, "BUDGET_EXHAUSTED"):
            budget.take("http://localhost:9000/api/handshake", "POST")
        self.assertEqual(budget.used, 6)

    def _sdk_attempt(self, timeout=False, disable_keepalive=False):
        seen, results = [], []
        sentinel = "private-key-provider-body-token"

        def handler(request):
            seen.append(request)
            if request.url.path == "/api/status":
                return httpx.Response(200, json={"private": sentinel})
            if timeout:
                raise httpx.ReadTimeout(sentinel, request=request)
            return httpx.Response(200, json={"access_token": sentinel})

        def client_factory(*args, **kwargs):
            return httpx.Client(transport=httpx.MockTransport(handler))

        budget = check.LocalBudget(9000)
        with patch("lseg.data._core.session.http_service.get_httpx_client", client_factory), \
                patch.object(check, "dotenv_values", return_value={"LSEG_APP_KEY": sentinel}), \
                _quiet_workspace():
            opened = check.sdk_check(ld, budget, results.append,
                                     disable_keepalive=disable_keepalive)
        self.assertNotIn(sentinel, json.dumps(results))
        self.assertEqual([(r.method, r.url.path) for r in seen],
                         [("GET", "/api/status"), ("POST", "/api/handshake")])
        self.assertEqual(budget.used, 2)
        return opened, seen, results

    def test_real_sdk_status_and_handshake_use_configured_timeout(self):
        opened, seen, results = self._sdk_attempt()
        self.assertTrue(opened)
        timeout = get_config().get_param("http.request-timeout")
        for request in seen:
            self.assertEqual(request.extensions["timeout"]["read"], timeout)
        self.assertEqual(results[-1]["sdk_session"], "OPENED")

    def test_real_sdk_read_timeout_is_reported_without_provider_details(self):
        opened, seen, results = self._sdk_attempt(timeout=True)
        self.assertFalse(opened)
        self.assertEqual(results[1]["exception"], "ReadTimeout")
        self.assertEqual(results[-1]["sdk_session"], "CLOSED")

    def test_optional_keepalive_comparison_restores_supported_config(self):
        before = get_config().get_param("http.max-keepalive-connections")
        opened, _, _ = self._sdk_attempt(disable_keepalive=True)
        self.assertTrue(opened)
        self.assertEqual(get_config().get_param("http.max-keepalive-connections"), before)

    def test_stdlib_redirect_is_not_followed(self):
        self.assertIsNone(check.NoRedirect().redirect_request(
            None, None, 302, "", {}, "https://example.invalid"))


if __name__ == "__main__":
    unittest.main()
