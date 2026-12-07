"""Small, fail-closed LSEG Workspace reader for unadjusted daily closing prices.

The module imports the LSEG package lazily. It never logs credentials or raw
responses; callers receive normalized observations with instrument, field,
currency, date, and source metadata.
"""

from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import io
import logging
import math
import os
from pathlib import Path
import re
import time
from zoneinfo import ZoneInfo

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent
FIELD = "TR.ClosePrice(Adjusted=0)"
SOURCE = "LSEG Workspace Historical Pricing"
UNAVAILABLE = "not available"
_RIC = re.compile(r"[A-Z0-9][A-Z0-9._^=-]{0,31}\Z", re.I)
_PHASES = {"CONFIGURATION", "SESSION", "RIC_RESOLUTION", "CURRENCY", "HISTORICAL_CLOSE", "RESPONSE_VALIDATION"}
_TRANSIENT_HTTP_STATUS = {408, 425, 429, 500, 502, 503, 504}
_HISTORY_ATTEMPTS = 2
_HISTORY_RETRY_DELAY_SECONDS = 0.1


@contextmanager
def _quiet_workspace():
    """Prevent SDK stdout, stderr, and logger messages from exposing request data."""
    previous_disable = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            yield
    finally:
        logging.disable(previous_disable)


class LSEGReadError(RuntimeError):
    """Sanitized phase and category from a Workspace read.

    Provider exception text is deliberately discarded. Callers may persist
    only ``phase`` and ``category``; neither can contain response or account
    data.
    """

    def __init__(self, category, phase=None, original_exception=None):
        self.category = category
        self.phase = phase if phase in _PHASES else None
        self.exception_class = _safe_diagnostic_name(
            type(original_exception).__name__ if original_exception is not None else None
        )
        self.exception_module = _safe_diagnostic_module(
            type(original_exception).__module__ if original_exception is not None else None
        )
        self.http_status = _http_status(original_exception) if original_exception is not None else None
        super().__init__(category)


def _safe_diagnostic_name(value):
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", value):
        return value
    return None


def _safe_diagnostic_module(value):
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]{0,159}", value):
        return value
    return None


def _category(exc, phase):
    phase = str(phase).upper()
    message = (type(exc).__name__ + " " + str(exc)).casefold()
    if any(term in message for term in ("entitlement", "permission denied", "not authorized", "forbidden", "403")):
        return "MISSING_DATA_ENTITLEMENT"
    if any(term in message for term in ("app key", "appkey", "credential", "authentication", "unauthorized")):
        return "APP_KEY_CONFIGURATION"
    if any(term in message for term in ("unsupported field", "invalid field", "field not found", "invalid ric", "unknown instrument")):
        return "UNSUPPORTED_INSTRUMENT_OR_FIELD"
    if any(term in message for term in ("invalid response", "invalid data", "malformed response")):
        return "INVALID_RESPONSE_DATA"
    if phase == "SESSION":
        return "DESKTOP_SESSION_UNAVAILABLE"
    return "LIBRARY_OR_REQUEST_ISSUE"


def _http_status(exc):
    """Return a plausible numeric HTTP status without reading exception text."""
    if exc is None:
        return None
    candidates = []
    for name in ("status_code", "code"):
        try:
            candidates.append(getattr(exc, name, None))
        except Exception:
            candidates.append(None)
    try:
        response = getattr(exc, "response", None)
    except Exception:
        response = None
    if response is not None:
        for name in ("status_code", "status"):
            try:
                candidates.append(getattr(response, name, None))
            except Exception:
                candidates.append(None)
    for value in candidates:
        # bool is an int subclass, but is never a meaningful status here.
        if type(value) is int and 100 <= value <= 599:
            return value
    return None


def _discovery_category(exc):
    """Classify a discovery failure using exception type and status only.

    Provider messages can contain request/account details and are deliberately
    ignored. This classification does not retry discovery or alter selection.
    """
    try:
        from lseg.data.errors import ScopeError
        if isinstance(exc, ScopeError):
            return "ENTITLEMENT_PERMISSION_FAILURE"
    except ImportError:
        pass

    try:
        import httpx
        if isinstance(exc, httpx.TimeoutException):
            return "TIMEOUT"
        if isinstance(exc, httpx.NetworkError):
            return "NETWORK_CONNECTION_FAILURE"
    except ImportError:
        pass
    if isinstance(exc, TimeoutError):
        return "TIMEOUT"
    if isinstance(exc, ConnectionError):
        return "NETWORK_CONNECTION_FAILURE"

    status = _http_status(exc)
    if status in {401, 407}:
        return "AUTHENTICATION_FAILURE"
    if status == 403:
        return "ENTITLEMENT_PERMISSION_FAILURE"
    if status == 408:
        return "TIMEOUT"
    if status == 429:
        return "RATE_LIMITING"
    if status is not None and 500 <= status <= 599:
        return "SERVER_SIDE_ERROR"
    if status in {400, 404, 405, 406, 410, 422}:
        return "INVALID_REQUEST_OR_UNSUPPORTED_PROPERTY"
    return "UNKNOWN_LIBRARY_ERROR"


def _retryable_request_failure(exc):
    """Recognize only explicit transport failures and transient HTTP statuses.

    LSEG's LDError.code is populated from the HTTP status code by its response
    parser. Its error message is never used to decide whether to retry.
    Validation errors occur outside the request retry block.
    """
    if _category(exc, "HISTORICAL_CLOSE") in {
        "APP_KEY_CONFIGURATION", "MISSING_DATA_ENTITLEMENT",
        "UNSUPPORTED_INSTRUMENT_OR_FIELD", "INVALID_RESPONSE_DATA",
    }:
        return False

    try:
        import httpx
        if isinstance(exc, (httpx.TimeoutException, httpx.NetworkError)):
            return True
        if isinstance(exc, httpx.HTTPStatusError):
            return getattr(getattr(exc, "response", None), "status_code", None) in _TRANSIENT_HTTP_STATUS
    except ImportError:
        pass

    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True

    try:
        from lseg.data.errors import LDError
    except ImportError:
        return False
    return isinstance(exc, LDError) and type(getattr(exc, "code", None)) is int \
        and exc.code in _TRANSIENT_HTTP_STATUS


def _date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _positive_price(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = Decimal(str(value).replace(",", ""))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() and result > 0 else None


def _truth(value):
    return value is True or str(value).strip().casefold() in {"true", "1", "yes"}


def _is_primary(value, ric):
    """Discovery may express PrimaryRIC as the primary RIC value itself."""
    return _truth(value) or (
        isinstance(value, str) and value.strip().casefold() == ric.strip().casefold()
    )


def _disable_sdk_retries(ld):
    """Disable implicit SDK retries while retaining our bounded history retry."""
    try:
        config = ld.get_config()
        config.set_param("http.auto-retry", {
            "number-of-retries": 0,
            "on-errors": [],
            "backoff-factor": 0,
        })
        global_retry = config.get_dict("http.auto-retry")

        # lseg-data 2.1.1 defaults the Data Grid provider's optional
        # auto-retry setting to False. Change it only if the installed
        # configuration already defines that setting; do not create an
        # unsupported key in the SDK config.
        datagrid = config.get_dict("apis.data.datagrid")
        if "auto-retry" in datagrid:
            config.set_param("apis.data.datagrid.auto-retry", False)
        datagrid = config.get_dict("apis.data.datagrid")
        if (int(global_retry.get("number-of-retries", -1)) != 0
                or global_retry.get("on-errors") != []
                or global_retry.get("backoff-factor") != 0
                or datagrid.get("auto-retry", False) is not False):
            raise ValueError("SDK retries remain enabled")
    except Exception as exc:
        raise LSEGReadError("RETRY_CONFIGURATION_UNAVAILABLE", "CONFIGURATION", exc) from None


class LSEGClosesReader:
    """Fetch daily closing series for an exact, uniquely resolved ticker."""

    def __init__(self, app_key=None, library=None, now=None):
        if app_key is None:
            app_key = dotenv_values(ROOT / ".env").get("LSEG_APP_KEY")
        if not isinstance(app_key, str) or not app_key.strip():
            raise LSEGReadError("APP_KEY_CONFIGURATION", "SESSION")
        self._app_key = app_key.strip()
        self._library = library
        self._now = now or (lambda: datetime.now(timezone.utc))

    def _ld(self):
        if self._library is None:
            try:
                import lseg.data as ld
                self._library = ld
            except Exception as exc:
                raise LSEGReadError(_category(exc, "SESSION"), "SESSION", exc) from None
        return self._library

    def _open(self, ld):
        try:
            with _quiet_workspace():
                session = ld.open_session(name="desktop.workspace", app_key=self._app_key)
        except Exception as exc:
            raise LSEGReadError(_category(exc, "SESSION"), "SESSION", exc) from None
        state = getattr(session, "open_state", None)
        # SDK OpenState is an Enum: str(OpenState.Closed) is
        # "OpenState.Closed", not "Closed". Pending is not usable either.
        state_value = getattr(state, "value", state)
        if state is not None and str(state_value).strip().casefold() != "opened":
            try:
                with _quiet_workspace():
                    ld.close_session()
            except Exception:
                pass
            raise LSEGReadError("DESKTOP_SESSION_UNAVAILABLE", "SESSION")
        return session

    @staticmethod
    def _column(frame, name):
        wanted = name.casefold().replace("_", " ").strip()
        for column in frame.columns:
            actual = str(column).casefold().replace("_", " ").strip()
            if actual == wanted:
                return column
        return None

    def _resolve(self, ld, ticker):
        requested = str(ticker).strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,19}", requested):
            raise LSEGReadError("INVALID_TICKER")
        try:
            with _quiet_workspace():
                # Use the SDK's documented exact Search/Lookup endpoint. Unlike
                # discovery.search this resolves the supplied symbol in a
                # declared symbology scope and uses the lookup response parser.
                matches = ld.content.search.lookup.Definition(
                    view="EquityQuotes",
                    terms=requested,
                    scope="TickerSymbol",
                    select="TickerSymbol,RIC,PrimaryRIC,ExchangeName,DocumentTitle",
                ).get_data().data.df
        except Exception as exc:
            # Keep only safe exception metadata on the public wrapper. The raw
            # SDK message remains suppressed from rendered tracebacks/reports.
            raise LSEGReadError(_discovery_category(exc), "RIC_RESOLUTION", exc) from None
        ticker_col = self._column(matches, "TickerSymbol")
        ric_col = self._column(matches, "RIC")
        primary_col = self._column(matches, "PrimaryRIC")
        if ticker_col is None or ric_col is None or primary_col is None:
            raise LSEGReadError("INSTRUMENT_MAPPING_UNAVAILABLE", "RESPONSE_VALIDATION")
        candidates = {
            str(row[ric_col]).strip().upper()
            for _, row in matches.iterrows()
            if str(row[ticker_col]).strip().upper() == requested
            and _is_primary(row[primary_col], str(row[ric_col]).strip())
            and _RIC.fullmatch(str(row[ric_col]).strip())
        }
        if len(candidates) != 1:
            raise LSEGReadError(
                "AMBIGUOUS_INSTRUMENT_MAPPING" if candidates else "INSTRUMENT_MAPPING_UNAVAILABLE",
                "RESPONSE_VALIDATION",
            )
        return next(iter(candidates))

    def _currency(self, ld, ric):
        try:
            with _quiet_workspace():
                frame = ld.get_data(universe=[ric], fields=["CURRENCY"])
        except Exception as exc:
            raise LSEGReadError(_category(exc, "CURRENCY"), "CURRENCY", exc) from None
        col = self._column(frame, "CURRENCY")
        if col is None or len(frame.index) != 1:
            raise LSEGReadError("CURRENCY_UNAVAILABLE", "RESPONSE_VALIDATION")
        value = str(frame.iloc[0][col]).strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", value):
            raise LSEGReadError("CURRENCY_UNAVAILABLE", "RESPONSE_VALIDATION")
        instrument_col = self._column(frame, "Instrument")
        if instrument_col is not None and str(frame.iloc[0][instrument_col]).strip().upper() != ric:
            raise LSEGReadError("INSTRUMENT_MISMATCH", "RESPONSE_VALIDATION")
        return value

    def _history(self, ld, ric, start, end):
        for attempt in range(_HISTORY_ATTEMPTS):
            try:
                with _quiet_workspace():
                    frame = ld.get_data(
                        universe=[ric],
                        fields=["TR.ClosePrice.date", FIELD],
                        parameters={"SDate": start.isoformat(), "EDate": end.isoformat(), "Frq": "D"},
                    )
                break
            except Exception as exc:
                retryable = _retryable_request_failure(exc)
                if retryable and attempt + 1 < _HISTORY_ATTEMPTS:
                    time.sleep(_HISTORY_RETRY_DELAY_SECONDS)
                    continue
                category = "TRANSIENT_REQUEST_FAILURE" if retryable else _category(exc, "HISTORICAL_CLOSE")
                raise LSEGReadError(category, "HISTORICAL_CLOSE", exc) from None
        date_col = self._column(frame, "Date")
        price_col = self._column(frame, "Close Price") or self._column(frame, FIELD)
        instrument_col = self._column(frame, "Instrument")
        if date_col is None or price_col is None:
            raise LSEGReadError("CLOSING_PRICE_FIELD_UNAVAILABLE", "RESPONSE_VALIDATION")
        found = {}
        for _, row in frame.iterrows():
            if instrument_col is not None and str(row[instrument_col]).strip().upper() != ric:
                raise LSEGReadError("INSTRUMENT_MISMATCH", "RESPONSE_VALIDATION")
            try:
                day = _date(row[date_col])
            except (TypeError, ValueError, OverflowError):
                raise LSEGReadError("INVALID_PRICE_DATE", "RESPONSE_VALIDATION") from None
            price = _positive_price(row[price_col])
            if not start <= day <= end:
                continue
            if price is None:
                raise LSEGReadError("INVALID_PRICE", "RESPONSE_VALIDATION")
            value = str(price)
            if day in found and found[day] != value:
                raise LSEGReadError("CONFLICTING_DAILY_PRICE", "RESPONSE_VALIDATION")
            found[day] = value
        if not found:
            return []
        return [{"date": day.isoformat(), "close": found[day]} for day in sorted(found)]

    def daily_closes(self, ticker, start_date, end_date):
        start, end = _date(start_date), _date(end_date)
        if start > end:
            raise LSEGReadError("INVALID_DATE_RANGE", "RESPONSE_VALIDATION")
        ld = self._ld()
        _disable_sdk_retries(ld)
        session = self._open(ld)
        try:
            try:
                ric = self._resolve(ld, ticker)
            except LSEGReadError:
                raise
            except Exception:
                raise LSEGReadError("INVALID_INSTRUMENT_RESPONSE", "RESPONSE_VALIDATION") from None
            try:
                currency = self._currency(ld, ric)
            except LSEGReadError:
                raise
            except Exception:
                raise LSEGReadError("INVALID_CURRENCY_RESPONSE", "RESPONSE_VALIDATION") from None
            try:
                rows = self._history(ld, ric, start, end)
            except LSEGReadError:
                raise
            except Exception:
                raise LSEGReadError("INVALID_HISTORICAL_RESPONSE", "RESPONSE_VALIDATION") from None
            stamp = self._now()
            if stamp.tzinfo is None:
                raise LSEGReadError("INVALID_RETRIEVAL_TIMESTAMP", "RESPONSE_VALIDATION")
            retrieved_at = stamp.astimezone(timezone.utc).isoformat()
            return {
                "ticker": str(ticker).strip().upper(), "instrument": ric,
                "currency": currency, "source": SOURCE, "field": FIELD,
                "adjustment": "unadjusted", "start_date": start.isoformat(),
                "end_date": end.isoformat(), "retrieved_at": retrieved_at,
                "observations": rows,
            }
        finally:
            try:
                with _quiet_workspace():
                    ld.close_session()
            except Exception:
                pass


def observation_time(day):
    """The Lab 09 contract assigns daily closes a 16:00 Eastern timestamp."""
    return datetime.combine(_date(day), datetime.min.time().replace(hour=16),
                            ZoneInfo("America/New_York")).isoformat()
