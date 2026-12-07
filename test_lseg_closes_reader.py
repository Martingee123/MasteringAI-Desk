"""Offline tests for the LSEG close reader and frozen valuation input."""

from datetime import datetime, timezone
from pathlib import Path
import json
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
import pandas as pd
from lseg.data.errors import EndpointError, LDError, ScopeError

import closes_reader
import agent_team
import agent_team_ui
import one_desk
from desk_verifier import Verifier, fact_records
from lseg_closes_reader import FIELD, LSEGClosesReader, LSEGReadError
from market_price_provenance import record_hash, seal, validate_record
from verify_spinoff_worksheet import Audit, Failure


class _Discovery:
    def __init__(self, frame):
        self.frame = frame
        self.calls = []
        self.error = None

    def lookup(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(data=SimpleNamespace(df=self.frame))


class _LookupDefinition:
    def __init__(self, discovery, **kwargs):
        self.discovery = discovery
        self.kwargs = kwargs

    def get_data(self):
        return self.discovery.lookup(**self.kwargs)


class _RetryConfig:
    """Strict offline model of lseg-data 2.1.1's declared config paths."""

    def __init__(self, *, datagrid_retry_defined=False):
        datagrid = {"auto-retry": True} if datagrid_retry_defined else {}
        self.values = {
            "http.auto-retry": {
                "number-of-retries": 6, "on-errors": [429], "backoff-factor": 1,
            },
            "apis.data.datagrid": datagrid,
        }

    def set_param(self, key, value):
        if key not in self.values and key != "apis.data.datagrid.auto-retry":
            raise ValueError(f"'{key}' is not defined in config")
        if key == "apis.data.datagrid.auto-retry":
            if "auto-retry" not in self.values["apis.data.datagrid"]:
                raise ValueError(f"'{key}' is not defined in config")
            self.values["apis.data.datagrid"]["auto-retry"] = value
        else:
            self.values[key] = value

    def get_dict(self, key):
        return self.values[key]


class _Library:
    def __init__(self, mapping=None, currency="USD", prices=None, open_error=None):
        self.discovery = _Discovery(mapping if mapping is not None else pd.DataFrame([
            {"TickerSymbol": "FIC", "RIC": "FIC.O", "PrimaryRIC": True},
        ]))
        self.content = SimpleNamespace(search=SimpleNamespace(lookup=SimpleNamespace(
            Definition=lambda **kwargs: _LookupDefinition(self.discovery, **kwargs))))
        self.currency = currency
        self.prices = prices if prices is not None else pd.DataFrame([
            {"Instrument": "FIC.O", "Date": "2026-11-19", "Close Price": 12.5},
            {"Instrument": "FIC.O", "Date": "2026-11-20", "Close Price": 13.0},
        ])
        self.open_error = open_error
        self.config = _RetryConfig()
        self.open_args = None
        self.get_calls = []
        self.closed = 0

    def open_session(self, **kwargs):
        self.open_args = kwargs
        if self.open_error:
            raise self.open_error
        return object()

    def get_config(self):
        return self.config

    def get_data(self, universe, fields, parameters=None):
        self.get_calls.append((universe, fields, parameters))
        if fields == ["CURRENCY"]:
            return pd.DataFrame([{"Instrument": universe[0], "CURRENCY": self.currency}])
        return self.prices

    def close_session(self):
        self.closed += 1


class _FlakyHistoryLibrary(_Library):
    def __init__(self, failures, error_factory, **kwargs):
        super().__init__(**kwargs)
        self.failures = failures
        self.error_factory = error_factory
        self.history_calls = 0

    def get_data(self, universe, fields, parameters=None):
        self.get_calls.append((universe, fields, parameters))
        if fields == ["CURRENCY"]:
            return pd.DataFrame([{"Instrument": universe[0], "CURRENCY": self.currency}])
        self.history_calls += 1
        if self.history_calls <= self.failures:
            raise self.error_factory()
        return self.prices


class ReaderTests(unittest.TestCase):
    def test_sdk_retry_policy_matches_verified_isolated_client_contract(self):
        library = _Library()
        LSEGClosesReader("fictional-key", library=library).daily_closes(
            "FIC", "2026-11-19", "2026-11-20")
        self.assertEqual(library.config.get_dict("http.auto-retry"), {
            "number-of-retries": 0, "on-errors": [], "backoff-factor": 0,
        })
        self.assertIs(library.config.get_dict("apis.data.datagrid").get("auto-retry", False), False)

    def test_defined_datagrid_retry_switch_is_disabled(self):
        library = _Library()
        library.config = _RetryConfig(datagrid_retry_defined=True)
        LSEGClosesReader("fictional-key", library=library).daily_closes(
            "FIC", "2026-11-19", "2026-11-20")
        self.assertIs(library.config.get_dict("apis.data.datagrid")["auto-retry"], False)

    def test_retry_configuration_failure_stops_before_workspace_request(self):
        library = _Library()

        class UnsupportedRetryConfig:
            def set_param(self, key, value):
                raise ValueError("fictional config failure")

            def get_dict(self, key):
                return {}

        library.get_config = lambda: UnsupportedRetryConfig()
        with self.assertRaises(LSEGReadError) as caught:
            LSEGClosesReader("fictional-key", library=library).daily_closes(
                "FIC", "2026-11-19", "2026-11-20")
        self.assertEqual((caught.exception.phase, caught.exception.category),
                         ("CONFIGURATION", "RETRY_CONFIGURATION_UNAVAILABLE"))
        self.assertEqual(library.discovery.calls, [])
        self.assertEqual(library.get_calls, [])
        self.assertIsNone(library.open_args)

    def test_both_real_sdk_discovery_paths_raise_value_error_on_closed_desktop(self):
        from lseg.data.content import search
        from lseg.data.session import desktop

        session = desktop.Definition(app_key="fictional-key").get_session()
        definitions = (
            search.Definition(view=search.Views.EQUITY_QUOTES, query="FIC"),
            search.lookup.Definition(view=search.Views.EQUITY_QUOTES, terms="FIC",
                                     scope="TickerSymbol", select="RIC"),
        )
        for definition in definitions:
            with self.subTest(definition=type(definition).__module__), \
                 self.assertRaisesRegex(ValueError, "Session is not opened"):
                definition.get_data(session=session)

    def test_real_sdk_closed_and_pending_states_stop_before_discovery(self):
        from lseg.data import OpenState

        for state in (OpenState.Closed, OpenState.Pending):
            library = _Library()
            library.open_session = lambda **kwargs: SimpleNamespace(open_state=state)
            with self.subTest(state=state), self.assertRaises(LSEGReadError) as caught:
                LSEGClosesReader("fictional-key", library=library).daily_closes(
                    "FIC", "2026-11-19", "2026-11-20")
            self.assertEqual(caught.exception.phase, "SESSION")
            self.assertEqual(library.discovery.calls, [])
            self.assertEqual(library.get_calls, [])
            self.assertEqual(library.closed, 1)

    def test_installed_sdk_search_and_lookup_response_conversion(self):
        from lseg.data.content.search._data_provider import (
            discovery_lookup_build_df, discovery_search_build_df,
        )

        row = {"TickerSymbol": "FIC", "RIC": "FIC.O", "PrimaryRIC": "FIC.O",
               "ExchangeName": "Fictional exchange", "DocumentTitle": "Fictional"}
        for builder, raw in (
            (discovery_search_build_df, {"Hits": [row]}),
            (discovery_lookup_build_df, {"Matches": {"FIC": row}}),
        ):
            library = _Library(mapping=builder(raw))
            with self.subTest(builder=builder.__name__):
                self.assertEqual(LSEGClosesReader("fictional-key", library=library)
                                 ._resolve(library, "FIC"), "FIC.O")

    def test_uses_documented_exact_ticker_lookup_definition(self):
        from lseg.data.content import search

        definition = search.lookup.Definition(
            view="EquityQuotes",
            terms="FIC",
            scope="TickerSymbol",
            select="TickerSymbol,RIC,PrimaryRIC,ExchangeName,DocumentTitle",
        )
        self.assertEqual(definition._kwargs["view"], "EquityQuotes")
        self.assertEqual(definition._kwargs["terms"], "FIC")
        self.assertEqual(definition._kwargs["scope"], "TickerSymbol")
        self.assertEqual(
            definition._kwargs["select"],
            "TickerSymbol,RIC,PrimaryRIC,ExchangeName,DocumentTitle",
        )

    def test_reads_documented_unadjusted_close_and_currency(self):
        library = _Library()
        reader = LSEGClosesReader("fictional-key", library=library,
                                  now=lambda: datetime(2026, 11, 24, tzinfo=timezone.utc))
        result = reader.daily_closes("FIC", "2026-11-19", "2026-11-20")
        self.assertEqual(result["source"], "LSEG Workspace Historical Pricing")
        self.assertEqual(result["field"], FIELD)
        self.assertEqual(result["adjustment"], "unadjusted")
        self.assertEqual(result["currency"], "USD")
        self.assertEqual(result["instrument"], "FIC.O")
        self.assertEqual(result["observations"], [
            {"date": "2026-11-19", "close": "12.5"},
            {"date": "2026-11-20", "close": "13.0"},
        ])
        self.assertEqual(library.get_calls[1][1], ["TR.ClosePrice.date", FIELD])
        self.assertEqual(library.get_calls[1][2]["Frq"], "D")
        self.assertEqual(library.discovery.calls[0], {
            "view": "EquityQuotes",
            "terms": "FIC",
            "scope": "TickerSymbol",
            "select": "TickerSymbol,RIC,PrimaryRIC,ExchangeName,DocumentTitle",
        })
        self.assertEqual(library.closed, 1)

    def test_primary_ric_reference_value_is_accepted(self):
        mapping = pd.DataFrame([
            {"TickerSymbol": "FIC", "RIC": "FIC.O", "PrimaryRIC": "FIC.O"},
            {"TickerSymbol": "FIC", "RIC": "FIC.TO", "PrimaryRIC": "FIC.O"},
        ])
        library = _Library(mapping=mapping)
        result = LSEGClosesReader("fictional-key", library=library).daily_closes(
            "FIC", "2026-11-19", "2026-11-20")
        self.assertEqual(result["instrument"], "FIC.O")

    def test_missing_key_and_desktop_failure_are_sanitized(self):
        with self.assertRaises(LSEGReadError) as missing:
            LSEGClosesReader("")
        self.assertEqual(missing.exception.category, "APP_KEY_CONFIGURATION")
        library = _Library(open_error=RuntimeError("private desktop detail"))
        with self.assertRaises(LSEGReadError) as unavailable:
            LSEGClosesReader("fictional-key", library=library).daily_closes(
                "FIC", "2026-11-19", "2026-11-20")
        self.assertEqual(unavailable.exception.category, "DESKTOP_SESSION_UNAVAILABLE")
        self.assertEqual(unavailable.exception.phase, "SESSION")
        self.assertNotIn("private", str(unavailable.exception))

    def test_each_reader_failure_has_sanitized_phase_diagnostics(self):
        secret_text = "fictional-token raw-response account-9981"

        cases = []
        cases.append(("SESSION", _Library(open_error=RuntimeError(secret_text))))

        mapping_error = _Library()
        mapping_error.discovery.error = RuntimeError(secret_text)
        cases.append(("RIC_RESOLUTION", mapping_error))

        class CurrencyError(_Library):
            def get_data(self, universe, fields, parameters=None):
                if fields == ["CURRENCY"]:
                    raise RuntimeError(secret_text)
                return super().get_data(universe, fields, parameters)
        cases.append(("CURRENCY", CurrencyError()))

        class HistoryError(_Library):
            def get_data(self, universe, fields, parameters=None):
                if fields != ["CURRENCY"]:
                    raise RuntimeError(secret_text)
                return super().get_data(universe, fields, parameters)
        cases.append(("HISTORICAL_CLOSE", HistoryError()))

        malformed = _Library(prices=pd.DataFrame([{"unexpected": secret_text}]))
        cases.append(("RESPONSE_VALIDATION", malformed))

        for expected_phase, library in cases:
            with self.subTest(phase=expected_phase):
                with self.assertRaises(LSEGReadError) as caught:
                    LSEGClosesReader("fictional-key", library=library).daily_closes(
                        "FIC", "2026-11-19", "2026-11-20")
                self.assertEqual(caught.exception.phase, expected_phase)
                rendered = str(caught.exception)
                self.assertNotIn("fictional-token", rendered)
                self.assertNotIn("raw-response", rendered)
                self.assertNotIn("account-9981", rendered)

    def test_ric_resolution_failures_are_not_retried_or_used_as_prices(self):
        class FailingDiscovery:
            def __init__(self, error):
                self.error, self.calls = error, 0
            def lookup(self, **kwargs):
                self.calls += 1
                raise self.error

        cases = (
            (httpx.ConnectError("credential-like fictional detail"), "NETWORK_CONNECTION_FAILURE"),
            (LDError(code=400, message="private unsupported-field detail"),
             "INVALID_REQUEST_OR_UNSUPPORTED_PROPERTY"),
        )
        for error, category in cases:
            with self.subTest(category=category):
                library = _Library()
                discovery = FailingDiscovery(error)
                library.discovery = discovery
                library.content.search.lookup.Definition = lambda **kwargs: _LookupDefinition(discovery, **kwargs)
                reader = LSEGClosesReader("fictional-key", library=library)
                with patch.object(closes_reader, "_rows", return_value=[]), \
                     patch.object(closes_reader, "instrument_currency", return_value=closes_reader.NOT_AVAILABLE), \
                     patch.object(closes_reader, "resolve_export_instrument", return_value=closes_reader.NOT_AVAILABLE):
                    selected = closes_reader.select_filing_close(
                        "FIC", "2026-11-20T22:00:00+00:00", "USD", lseg_reader=reader)
                self.assertEqual(discovery.calls, 1)
                self.assertEqual(selected["status"], "not available")
                self.assertIsNone(selected["price"])
                self.assertEqual(selected["source"], "not available")
                self.assertEqual(selected["fallback_attempts"][0]["phase"], "RIC_RESOLUTION")
                self.assertEqual(selected["fallback_attempts"][0]["category"], category)
                self.assertNotIn("fictional detail", json.dumps(selected["fallback_attempts"]))

    def test_ric_discovery_failures_use_sanitized_type_and_status_categories(self):
        class FailingDiscovery:
            def __init__(self, error):
                self.error, self.calls = error, 0
            def lookup(self, **kwargs):
                self.calls += 1
                raise self.error

        sentinel = "private-token response-body account-detail"
        cases = (
            (httpx.ConnectTimeout(sentinel), "TIMEOUT"),
            (httpx.ConnectError(sentinel), "NETWORK_CONNECTION_FAILURE"),
            (LDError(code=401, message=sentinel), "AUTHENTICATION_FAILURE"),
            (LDError(code=403, message=sentinel), "ENTITLEMENT_PERMISSION_FAILURE"),
            (LDError(code=429, message=sentinel), "RATE_LIMITING"),
            (LDError(code=503, message=sentinel), "SERVER_SIDE_ERROR"),
            (LDError(code=422, message=sentinel), "INVALID_REQUEST_OR_UNSUPPORTED_PROPERTY"),
            (ScopeError([{"fictional_scope"}], set(), sentinel, "search"),
             "ENTITLEMENT_PERMISSION_FAILURE"),
            (EndpointError(message=sentinel), "UNKNOWN_LIBRARY_ERROR"),
            (RuntimeError(sentinel), "UNKNOWN_LIBRARY_ERROR"),
        )
        for error, expected in cases:
            with self.subTest(category=expected):
                library = _Library()
                discovery = FailingDiscovery(error)
                library.discovery = discovery
                library.content.search.lookup.Definition = lambda **kwargs: _LookupDefinition(discovery, **kwargs)
                reader = LSEGClosesReader("fictional-key", library=library)
                with self.assertRaises(LSEGReadError) as caught:
                    reader.daily_closes("FIC", "2026-11-19", "2026-11-20")
                self.assertEqual(discovery.calls, 1)
                self.assertEqual(caught.exception.phase, "RIC_RESOLUTION")
                self.assertEqual(caught.exception.category, expected)
                self.assertEqual(caught.exception.exception_class, type(error).__name__)
                self.assertEqual(caught.exception.exception_module, type(error).__module__)
                expected_status = error.code if isinstance(error, LDError) else None
                self.assertEqual(caught.exception.http_status, expected_status)
                self.assertIs(type(caught.exception.__context__), type(error))
                self.assertTrue(caught.exception.__suppress_context__)
                self.assertNotIn(sentinel, str(caught.exception))

                # The same sanitized category is the only discovery detail
                # and safe exception metadata are copied into the unavailable
                # price record; provider messages are never included.
                with patch.object(closes_reader, "_rows", return_value=[]), \
                     patch.object(closes_reader, "instrument_currency", return_value=closes_reader.NOT_AVAILABLE), \
                     patch.object(closes_reader, "resolve_export_instrument", return_value=closes_reader.NOT_AVAILABLE):
                    selected = closes_reader.select_filing_close(
                        "FIC", "2026-11-20T22:00:00+00:00", "USD", lseg_reader=reader)
                self.assertEqual(discovery.calls, 2)  # one request per independent invocation
                attempt = selected["fallback_attempts"][0]
                self.assertEqual(attempt["phase"], "RIC_RESOLUTION")
                self.assertEqual(attempt["category"], expected)
                self.assertEqual(attempt["exception_class"], type(error).__name__)
                self.assertEqual(attempt["exception_module"], type(error).__module__)
                self.assertEqual(attempt.get("http_status"), expected_status)
                self.assertNotIn(sentinel, json.dumps(selected))

    def test_discovery_value_error_keeps_original_safe_diagnostics(self):
        sentinel = "fictional private response detail"
        library = _Library()
        original = ValueError(sentinel)
        library.discovery.error = original
        reader = LSEGClosesReader("fictional-key", library=library)

        with self.assertRaises(LSEGReadError) as caught:
            reader._resolve(library, "FIC")

        wrapped = caught.exception
        self.assertEqual((wrapped.phase, wrapped.category),
                         ("RIC_RESOLUTION", "UNKNOWN_LIBRARY_ERROR"))
        self.assertEqual(wrapped.exception_class, "ValueError")
        self.assertEqual(wrapped.exception_module, "builtins")
        self.assertIsNone(wrapped.http_status)
        self.assertIs(wrapped.__context__, original)
        self.assertTrue(wrapped.__suppress_context__)
        self.assertEqual(str(wrapped), "UNKNOWN_LIBRARY_ERROR")
        self.assertNotIn(sentinel, repr(wrapped))

    def test_malformed_discovery_result_is_response_validation_not_sdk_exception(self):
        library = _Library(mapping=pd.DataFrame([{"unexpected": "fictional"}]))
        reader = LSEGClosesReader("fictional-key", library=library)

        with self.assertRaises(LSEGReadError) as caught:
            reader._resolve(library, "FIC")

        self.assertEqual(caught.exception.phase, "RESPONSE_VALIDATION")
        self.assertEqual(caught.exception.category, "INSTRUMENT_MAPPING_UNAVAILABLE")
        self.assertIsNone(caught.exception.exception_class)
        self.assertIsNone(caught.exception.exception_module)
        self.assertIsNone(caught.exception.http_status)

    def test_closed_session_and_malformed_currency_are_classified(self):
        class ClosedSession(_Library):
            def open_session(self, **kwargs):
                class Session:
                    open_state = "closed"
                return Session()

        with self.assertRaises(LSEGReadError) as closed:
            LSEGClosesReader("fictional-key", library=ClosedSession()).daily_closes(
                "FIC", "2026-11-19", "2026-11-20")
        self.assertEqual((closed.exception.phase, closed.exception.category),
                         ("SESSION", "DESKTOP_SESSION_UNAVAILABLE"))

        with self.assertRaises(LSEGReadError) as currency:
            LSEGClosesReader("fictional-key", library=_Library(currency="USD raw-response")).daily_closes(
                "FIC", "2026-11-19", "2026-11-20")
        self.assertEqual(currency.exception.phase, "RESPONSE_VALIDATION")
        self.assertNotIn("raw-response", str(currency.exception))

    def test_one_transient_history_failure_retries_once_then_succeeds(self):
        library = _FlakyHistoryLibrary(1, lambda: httpx.ConnectError("fictional transport failure"))
        reader = LSEGClosesReader("fictional-key", library=library)
        result = reader.daily_closes("FIC", "2026-11-19", "2026-11-20")
        self.assertEqual(library.history_calls, 2)
        self.assertEqual([row["close"] for row in result["observations"]], ["12.5", "13.0"])
        self.assertEqual(result["field"], FIELD)

    def test_documented_transient_http_status_is_retried_once(self):
        library = _FlakyHistoryLibrary(1, lambda: LDError(code=503, message="fictional service unavailable"))
        with patch("lseg_closes_reader.time.sleep"):
            result = LSEGClosesReader("fictional-key", library=library).daily_closes(
                "FIC", "2026-11-19", "2026-11-20")
        self.assertEqual(library.history_calls, 2)
        self.assertEqual(len(result["observations"]), 2)

    def test_two_transient_history_failures_stop_after_two_total_attempts(self):
        library = _FlakyHistoryLibrary(2, lambda: httpx.ReadTimeout("fictional timeout"))
        reader = LSEGClosesReader("fictional-key", library=library)
        with patch("lseg_closes_reader.time.sleep"):
            with self.assertRaises(LSEGReadError) as caught:
                reader.daily_closes("FIC", "2026-11-19", "2026-11-20")
        self.assertEqual(library.history_calls, 2)
        self.assertEqual(caught.exception.phase, "HISTORICAL_CLOSE")
        self.assertEqual(caught.exception.category, "TRANSIENT_REQUEST_FAILURE")
        self.assertNotIn("fictional timeout", str(caught.exception))

    def test_authentication_and_entitlement_failures_are_not_retried(self):
        for error, expected in (
            (LDError(code=401, message="unauthorized"), "APP_KEY_CONFIGURATION"),
            (LDError(code=403, message="forbidden"), "MISSING_DATA_ENTITLEMENT"),
            (LDError(code=400, message="unsupported field"), "UNSUPPORTED_INSTRUMENT_OR_FIELD"),
            (LDError(code=500, message="invalid response data"), "INVALID_RESPONSE_DATA"),
        ):
            with self.subTest(expected=expected):
                library = _FlakyHistoryLibrary(2, lambda error=error: error)
                with self.assertRaises(LSEGReadError) as caught:
                    LSEGClosesReader("fictional-key", library=library).daily_closes(
                        "FIC", "2026-11-19", "2026-11-20")
                self.assertEqual(library.history_calls, 1)
                self.assertEqual(caught.exception.category, expected)
                self.assertEqual(caught.exception.phase, "HISTORICAL_CLOSE")

    def test_invalid_history_response_is_not_retried(self):
        library = _Library(prices=pd.DataFrame([{"unrecognized": "fictional"}]))
        with self.assertRaises(LSEGReadError) as caught:
            LSEGClosesReader("fictional-key", library=library).daily_closes(
                "FIC", "2026-11-19", "2026-11-20")
        self.assertEqual(caught.exception.phase, "RESPONSE_VALIDATION")
        self.assertEqual(caught.exception.category, "CLOSING_PRICE_FIELD_UNAVAILABLE")
        self.assertEqual(len(library.get_calls), 2)  # currency request plus one history request

    def test_ambiguous_mapping_and_bad_prices_fail_closed(self):
        ambiguous = pd.DataFrame([
            {"TickerSymbol": "FIC", "RIC": "FIC.O", "PrimaryRIC": True},
            {"TickerSymbol": "FIC", "RIC": "FIC.N", "PrimaryRIC": True},
        ])
        with self.assertRaises(LSEGReadError) as caught:
            LSEGClosesReader("fictional-key", library=_Library(mapping=ambiguous)).daily_closes(
                "FIC", "2026-11-19", "2026-11-20")
        self.assertEqual(caught.exception.category, "AMBIGUOUS_INSTRUMENT_MAPPING")
        bad = _Library(prices=pd.DataFrame([
            {"Instrument": "FIC.O", "Date": "2026-11-20", "Close Price": "NaN"},
        ]))
        with self.assertRaises(LSEGReadError) as invalid:
            LSEGClosesReader("fictional-key", library=bad).daily_closes(
                "FIC", "2026-11-19", "2026-11-20")
        self.assertEqual(invalid.exception.category, "INVALID_PRICE")


class _SeriesReader:
    def __init__(self, observations, currency="USD"):
        self.observations = observations
        self.currency = currency
        self.calls = []

    def daily_closes(self, ticker, start, end):
        self.calls.append((ticker, start, end))
        return {"ticker": ticker, "instrument": "FIC.O", "currency": self.currency,
                "source": "LSEG Workspace Historical Pricing", "field": FIELD,
                "adjustment": "unadjusted", "start_date": start.isoformat(),
                "end_date": end.isoformat(), "retrieved_at": "2026-12-01T12:00:00+00:00",
                "observations": self.observations}


class SelectionTests(unittest.TestCase):
    def test_before_during_and_after_market_cutoffs(self):
        rows = [{"date": f"2026-11-{day}", "close": str(day)} for day in (19, 20)]
        before = closes_reader.select_filing_close(
            "FIC", "2026-11-20T19:30:00+00:00", "USD", lseg_reader=_SeriesReader(rows))
        during = closes_reader.select_filing_close(
            "FIC", "2026-11-20T20:30:00+00:00", "USD", lseg_reader=_SeriesReader(rows))
        after = closes_reader.select_filing_close(
            "FIC", "2026-11-20T21:10:00+00:00", "USD", lseg_reader=_SeriesReader(rows))
        self.assertEqual(before["date"], "2026-11-19")
        self.assertEqual(during["date"], "2026-11-19")
        self.assertEqual(after["date"], "2026-11-20")

    def test_weekend_holiday_and_dst_use_eastern_session_cutoff(self):
        weekend = closes_reader.select_filing_close(
            "FIC", "2026-11-21T15:00:00-05:00", "USD",
            lseg_reader=_SeriesReader([{"date": "2026-11-20", "close": "20"}]))
        thanksgiving_friday = closes_reader.select_filing_close(
            "FIC", "2026-11-27T15:00:00-05:00", "USD",
            lseg_reader=_SeriesReader([{"date": "2026-11-25", "close": "25"}]))
        dst = closes_reader.select_filing_close(
            "FIC", "2026-03-09T19:30:00+00:00", "USD",
            lseg_reader=_SeriesReader([{"date": "2026-03-06", "close": "6"},
                                       {"date": "2026-03-09", "close": "9"}]))
        self.assertEqual(weekend["date"], "2026-11-20")
        self.assertEqual(thanksgiving_friday["date"], "2026-11-25")
        self.assertEqual(dst["date"], "2026-03-06")
        self.assertIn("-05:00", weekend["observed_at"])
        # The selected Friday predates Sunday's DST transition; the timestamp
        # must use that session's offset, not Monday's rejected observation.
        self.assertEqual(dst["observed_at"], "2026-03-06T16:00:00-05:00")

    def test_close_file_fallback_requires_explicit_currency_and_fresh_row(self):
        with patch.object(closes_reader, "_rows", return_value=[
                {"date": "2026-11-20", "close": 42.0}]), \
             patch.object(closes_reader, "instrument_currency", return_value="USD"), \
             patch.object(closes_reader, "resolve_export_instrument", return_value="FIC"):
            result = closes_reader.select_filing_close(
                "FIC", "2026-11-20T22:00:00+00:00", "USD",
                lseg_reader=_FailingReader())
        self.assertEqual(result["source"], "CLOSES_FILE")
        self.assertEqual(result["price"], "42.0")
        with patch.object(closes_reader, "_rows", return_value=[
                {"date": "2026-11-13", "close": 42.0}]), \
             patch.object(closes_reader, "instrument_currency", return_value="USD"), \
             patch.object(closes_reader, "resolve_export_instrument", return_value="FIC"):
            stale = closes_reader.select_filing_close(
                "FIC", "2026-11-20T22:00:00+00:00", "USD",
                lseg_reader=_FailingReader())
        self.assertEqual(stale["status"], "not available")

    def test_unavailable_lseg_attempt_preserves_only_sanitized_phase_and_category(self):
        class FailedAtCurrency:
            def daily_closes(self, ticker, start, end):
                raise LSEGReadError("LIBRARY_OR_REQUEST_ISSUE", "CURRENCY")

        with patch.object(closes_reader, "_rows", return_value=[]):
            result = closes_reader.select_filing_close(
                "FIC", "2026-11-20T22:00:00+00:00", "USD", lseg_reader=FailedAtCurrency())
        lseg_attempt = result["fallback_attempts"][0]
        self.assertEqual(lseg_attempt["phase"], "CURRENCY")
        self.assertEqual(lseg_attempt["category"], "LIBRARY_OR_REQUEST_ISSUE")
        self.assertNotIn("raw", json.dumps(lseg_attempt).casefold())

    def test_retry_selection_freezes_one_consistent_price_record(self):
        library = _FlakyHistoryLibrary(1, lambda: httpx.ConnectError("fictional transport failure"))
        with patch("lseg_closes_reader.time.sleep"):
            selected = closes_reader.select_filing_close(
                "FIC", "2026-11-20T22:00:00+00:00", "USD",
                lseg_reader=LSEGClosesReader("fictional-key", library=library),
            )
        self.assertEqual(library.history_calls, 2)
        self.assertEqual(selected["status"], "available")
        self.assertEqual(selected["price"], "13.0")
        self.assertEqual(selected["date"], "2026-11-20")
        self.assertEqual(selected["currency"], "USD")
        self.assertEqual(selected["field"], FIELD)
        self.assertEqual(selected["adjustment"], "unadjusted")
        self.assertLess(selected["observed_at"], selected["filing_time"])
        dates = [row["date"] for row in selected["observations"]]
        self.assertEqual(len(dates), len(set(dates)))
        frozen = seal(selected)
        self.assertEqual(record_hash(frozen), frozen["record_sha256"])
        self.assertEqual(frozen["price"], selected["price"])

    def test_timing_rejection_does_not_retry_the_successful_close_request(self):
        library = _FlakyHistoryLibrary(0, lambda: httpx.ConnectError("unused"))
        with patch.object(closes_reader, "_rows", return_value=[]):
            selected = closes_reader.select_filing_close(
                "FIC", "2026-11-19T19:00:00+00:00", "USD",
                lseg_reader=LSEGClosesReader("fictional-key", library=library),
            )
        self.assertEqual(selected["status"], "not available")
        self.assertEqual(library.history_calls, 1)

    def test_gui_standard_and_live_modes_keep_the_existing_cli_contract(self):
        standard = agent_team_ui.command_for({"ticker": "FIC", "mode": "analysis"})
        live = agent_team_ui.command_for({"ticker": "FIC", "mode": "live"})
        self.assertEqual(standard[-3:], ["FIC", "--output-root", str(agent_team_ui.ROOT / "runs/desk")])
        self.assertEqual(live[-3:], ["FIC", "--output-root", str(agent_team_ui.ROOT / "runs/live")])


class _FailingReader:
    def daily_closes(self, ticker, start, end):
        raise LSEGReadError("DESKTOP_SESSION_UNAVAILABLE")


class ProvenanceTests(unittest.TestCase):
    def _write_run(self, folder):
        cutoff = "2026-11-20T21:00:00-05:00"
        raw = {
            "status": "available", "ticker": "FIC", "price": "42.5", "currency": "USD",
            "instrument": "FIC.O", "date": "2026-11-20",
            "observed_at": "2026-11-20T16:00:00-05:00", "filing_time": cutoff,
            "accession": "0000000000-26-000001",
            "accepted_time": cutoff, "source": "LSEG Workspace Historical Pricing",
            "field": FIELD, "adjustment": "unadjusted", "retrieved_at": "2026-11-21T12:00:00+00:00",
            "requested_start": "2026-11-06", "requested_end": "2026-11-20",
            "observations": [{"date": "2026-11-19", "close": "41"},
                              {"date": "2026-11-20", "close": "42.5"}],
        }
        record = seal(raw)
        filing = {"accepted": cutoff, "effective_filing_time": cutoff,
                  "accession": "0000000000-26-000001"}
        run = {"company": {"ticker": "FIC"}, "price": 42.5, "price_source": record["source"],
               "price_currency": "USD", "price_instrument": record["instrument"],
               "price_date": record["date"], "price_observed_at": record["observed_at"],
               "price_field": record["field"], "price_adjustment": record["adjustment"],
               "market_price_sha256": record["record_sha256"]}
        inputs = {"ticker": "FIC", "price": 42.5, "currency": "USD",
                  "source": record["source"], "instrument": record["instrument"],
                  "date": record["date"], "observed_at": record["observed_at"],
                  "field": record["field"], "adjustment": record["adjustment"],
                  "accession": record["accession"], "accepted": cutoff,
                  "effective_filing_time": cutoff,
                  "run_time": "2026-11-21T12:00:00+00:00",
                  "market_price_sha256": record["record_sha256"]}
        facts = {"currency": "USD"}
        for name, value in (("market_price.json", record), ("filing_time.json", filing),
                            ("run.json", run), ("input_facts.json", inputs), ("facts.json", facts)):
            (folder / name).write_text(json.dumps(value), encoding="utf-8")
        return record

    def test_valid_frozen_record_and_tampering_rejection(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            record = self._write_run(folder)
            checked = validate_record(folder, required=True)
            self.assertEqual(checked["record_sha256"], record["record_sha256"])
            path = folder / "market_price.json"
            changed = json.loads(path.read_text(encoding="utf-8"))
            changed["price"] = "43"
            path.write_text(json.dumps(changed), encoding="utf-8")
            with self.assertRaises(ValueError):
                validate_record(folder, required=True)

    def test_wrong_filing_time_or_missing_price_reference_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            self._write_run(folder)
            filing_path = folder / "filing_time.json"
            filing = json.loads(filing_path.read_text(encoding="utf-8"))
            filing["accepted"] = "2026-11-20T22:00:00-05:00"
            filing_path.write_text(json.dumps(filing), encoding="utf-8")
            with self.assertRaises(ValueError):
                validate_record(folder, required=True)
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                validate_record(temp, required=True)

    def test_filing_valuation_freezes_selected_price_for_analyst_input(self):
        cutoff = "2026-11-20T21:00:00-05:00"
        selected = {
            "status": "available", "ticker": "FIC", "price": "42.5", "currency": "USD",
            "instrument": "FIC.O", "date": "2026-11-20",
            "observed_at": "2026-11-20T16:00:00-05:00", "filing_time": cutoff,
            "accepted_time": cutoff, "source": "LSEG Workspace Historical Pricing",
            "field": FIELD, "adjustment": "unadjusted", "retrieved_at": "2026-11-21T12:00:00+00:00",
            "requested_start": "2026-11-06", "requested_end": "2026-11-20",
            "observations": [{"date": "2026-11-20", "close": "42.5"}],
            "fallback_attempts": [],
        }
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "run.json").write_text(json.dumps({"run_time": "2026-11-21T12:00:00+00:00",
                "company": {"ticker": "FIC"}}), encoding="utf-8")
            (folder / "facts.json").write_text(json.dumps({"currency": "USD"}), encoding="utf-8")
            (folder / "filings.json").write_text(json.dumps({"8-K": {"accepted": cutoff,
                "accepted_source": "fictional", "accessionNumber": "0000000000-26-000001"}}), encoding="utf-8")
            with patch.object(agent_team, "select_filing_close", return_value=selected):
                result = agent_team.filing_valuation(folder, "FIC")
            self.assertEqual(result["price"], 42.5)
            inputs = json.loads((folder / "input_facts.json").read_text(encoding="utf-8"))
            run = json.loads((folder / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(inputs["market_price_sha256"], run["market_price_sha256"])
            self.assertEqual(inputs["price"], 42.5)
            self.assertEqual(validate_record(folder, required=True)["date"], "2026-11-20")

    def test_verifier_rejects_altered_price_source_or_timing(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            self._write_run(folder)
            saved = {"facts.json": {"company": {"ticker": "FIC"}, "currency": "USD"},
                     "input_facts.json": json.loads((folder / "input_facts.json").read_text(encoding="utf-8"))}
            canonical = fact_records(saved)["price"]
            payload = {"record": {"kind": "user_input", "val": canonical["val"],
                        "unit": canonical["unit"], "price_source": canonical["source"],
                        "instrument": canonical["instrument"], "date": canonical["date"],
                        "observed_at": canonical["observed_at"], "field": canonical["field"],
                        "adjustment": canonical["adjustment"],
                        "market_price_sha256": canonical["market_price_sha256"],
                        "filing_accession": canonical["filing_accession"],
                        "accepted_at": canonical["accepted_at"],
                        "effective_filing_time": canonical["effective_filing_time"]}}
            verifier = Verifier(None)
            _, checks = verifier.check_record(payload, "price $42.5", {"saved_facts": saved})
            self.assertEqual(checks[0]["mark"], "correct")
            payload["record"]["date"] = "2026-11-19"
            _, checks = verifier.check_record(payload, "price $42.5", {"saved_facts": saved})
            self.assertEqual(checks[0]["mark"], "unsupported")

    def test_worksheet_continuation_reuses_frozen_price_without_lseg(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            self._write_run(folder)
            (folder / "registry.json").write_text("{}", encoding="utf-8")
            (folder / "spinoff_worksheet.txt").write_text("fictional rules", encoding="utf-8")
            (folder / "investment_advisor.txt").write_text("fictional persona", encoding="utf-8")
            with patch("spinoff_worksheet.run_worksheet", side_effect=lambda *a, **kw: kw["selected_price"]) as worksheet, \
                 patch.object(LSEGClosesReader, "daily_closes", side_effect=AssertionError("unexpected LSEG request")):
                selected = one_desk.Pipeline({"API_KEY": "offline"}).worksheet(
                    folder, None, datetime(2026, 11, 21, tzinfo=timezone.utc))
            self.assertEqual(selected["record_sha256"], validate_record(folder, required=True)["record_sha256"])
            worksheet.assert_called_once()

    def test_replay_does_not_call_lseg_reader(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            report = b"fictional completed desk report\n"
            (folder / "desk_report.md").write_bytes(report)
            (folder / "desk_manifest.json").write_text(
                json.dumps({"status": "completed", "worksheet": "worksheet.md"}), encoding="utf-8")
            with patch("qualitative_review.require_saved_review"), \
                 patch("verify_spinoff_worksheet.verify"), \
                 patch.object(one_desk, "compose", return_value=report), \
                 patch.object(LSEGClosesReader, "daily_closes",
                              side_effect=AssertionError("replay must not make LSEG requests")) as request:
                reproduced = one_desk.replay(folder)
            self.assertEqual(reproduced, folder / "desk_report.md")
            request.assert_not_called()

    def test_numeric_hook_accepts_only_the_frozen_lseg_price_provenance(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            record = self._write_run(folder)
            (folder / "spinoff_worksheet.txt").write_text("fictional worksheet rules", encoding="utf-8")
            line = (f"Price: $42.5 USD | filing LSEG Workspace | section Instrument FIC.O; field {FIELD}; "
                    f"adjustment unadjusted; market_price.json SHA256 {record['record_sha256']}; "
                    f"SEC filing accession {record['accession']}; accepted {record['accepted_time']} "
                    f"| date {record['date']}")
            (folder / "worksheet.md").write_text(line, encoding="utf-8")
            audit = Audit(folder / "worksheet.md")
            audit.text = line
            audit.line = 1
            audit.price()
            audit.text = line.replace("$42.5", "$43")
            with self.assertRaises(Failure):
                audit.price()


class ValuationOrderingTests(unittest.TestCase):
    CUTOFF = "2026-11-20T21:00:00-05:00"
    ACCESSION = "0000000000-26-000001"

    def _selected_price(self):
        return {
            "status": "available", "ticker": "FIC", "price": "42.5", "currency": "USD",
            "instrument": "FIC.O", "date": "2026-11-20",
            "observed_at": "2026-11-20T16:00:00-05:00", "filing_time": self.CUTOFF,
            "accepted_time": self.CUTOFF, "accession": self.ACCESSION,
            "source": "LSEG Workspace Historical Pricing", "field": FIELD,
            "adjustment": "unadjusted", "retrieved_at": "2026-11-21T12:00:00+00:00",
            "requested_start": "2026-11-06", "requested_end": "2026-11-20",
            "observations": [{"date": "2026-11-19", "close": "41"},
                              {"date": "2026-11-20", "close": "42.5"}],
            "fallback_attempts": [],
        }

    def _flow(self, folder):
        flow = agent_team.DeskFlow({"API_KEY": "fictional-offline-key"},
                                   run_folder=folder, sec_client=object())
        flow.state.ticker = "FIC"
        flow.state.peers = []
        return flow

    def _write_step_inputs(self, folder, *, include_facts):
        (folder / "run.json").write_text(json.dumps({
            "run_time": "2026-11-21T12:00:00+00:00", "company": {"ticker": "FIC"},
            "price": None,
        }), encoding="utf-8")
        (folder / "filings.json").write_text(json.dumps({"8-K": {
            "accepted": self.CUTOFF, "accepted_source": "fictional SEC index",
            "accessionNumber": self.ACCESSION,
        }}), encoding="utf-8")
        if include_facts:
            (folder / "facts.json").write_text(json.dumps({
                "company": {"ticker": "FIC"}, "currency": "USD",
            }), encoding="utf-8")

    def test_price_is_selected_once_after_step_four_before_step_five(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            selections = []

            def fake_steps(args, _settings, on_step):
                (folder / "run.json").write_text(json.dumps({
                    "run_time": "2026-11-21T12:00:00+00:00",
                    "company": {"ticker": "FIC"}, "price": None,
                }), encoding="utf-8")
                for step in range(1, 8):
                    on_step(step, "input", {"ticker": "FIC", "peers": [],
                                             "price": args.price, "description": f"step {step}"})
                    if step == 2:
                        self._write_step_inputs(folder, include_facts=False)
                    if step == 4:
                        self._write_step_inputs(folder, include_facts=True)
                    on_step(step, "output", {"run_folder": str(folder), "artifacts": []})
                    if step == 2:
                        self.assertFalse((folder / "facts.json").exists())
                        self.assertEqual(selections, [])
                        self.assertTrue((folder / "step_2_output.json").is_file())
                        self.assertFalse((folder / "market_price.json").exists())
                    if step == 4:
                        self.assertTrue((folder / "facts.json").is_file())
                        self.assertEqual(len(selections), 1)
                        self.assertTrue((folder / "market_price.json").is_file())
                        self.assertEqual(validate_record(folder, required=True)["price"], "42.5")
                    if step == 5:
                        self.assertEqual(args.price, 42.5)
                        saved_step_input = json.loads((folder / "step_5_input.json").read_text())
                        self.assertEqual(saved_step_input["price"], 42.5)
                return folder

            with patch.object(agent_team, "select_filing_close",
                              side_effect=lambda *a, **kw: (selections.append((a, kw)) or self._selected_price())) as select, \
                 patch.object(agent_team.desk, "run_seven_steps", side_effect=fake_steps), \
                 patch.object(agent_team, "NodeClient"), \
                 patch.object(agent_team, "TeamManager") as manager:
                self._flow(folder).seven_steps()
            self.assertEqual(select.call_count, 1)
            manager.assert_called_once()
            self.assertEqual(json.loads((folder / "seven_steps_input.json").read_text())["price"], 42.5)

    def test_missing_step_four_facts_stops_before_price_or_analyst_setup(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)

            def fake_steps(args, _settings, on_step):
                (folder / "run.json").write_text(json.dumps({
                    "run_time": "2026-11-21T12:00:00+00:00",
                    "company": {"ticker": "FIC"}, "price": None,
                }), encoding="utf-8")
                for step in range(1, 5):
                    on_step(step, "input", {"ticker": "FIC", "peers": [],
                                             "price": args.price, "description": f"step {step}"})
                    if step == 2:
                        self._write_step_inputs(folder, include_facts=False)
                    on_step(step, "output", {"run_folder": str(folder), "artifacts": []})
                return folder

            with patch.object(agent_team, "select_filing_close") as select, \
                 patch.object(agent_team.desk, "run_seven_steps", side_effect=fake_steps), \
                 patch.object(agent_team, "NodeClient"), \
                 patch.object(agent_team, "TeamManager") as manager:
                with self.assertRaises(FileNotFoundError):
                    self._flow(folder).seven_steps()
            select.assert_not_called()
            manager.assert_not_called()


if __name__ == "__main__":
    unittest.main()
