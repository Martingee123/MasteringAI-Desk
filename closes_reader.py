"""Read official daily closes from the configured export, without writing to it.

Dates are inclusive for daily_closes; last_close_before uses a strict cutoff.
Instrument values are matched to the requested ticker, ignoring case and spaces.
No ticker aliases or company-specific mappings are inferred.
daily_closes_for_ticker separately resolves a unique regular-way Instrument
equal to the SEC ticker or that ticker plus a dot-delimited vendor suffix.
"""

import argparse
from datetime import date, datetime, time
import json
import math
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent
NOT_AVAILABLE = "not available"


def _eastern(value):
    stamp = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    eastern = ZoneInfo("America/New_York")
    return stamp.replace(tzinfo=eastern) if stamp.tzinfo is None else stamp.astimezone(eastern)


def _date(value):
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def _export_rows(include_volume=False, include_currency=False):
    # Lazy import lets the rest of the team run even without the Excel dependency.
    from openpyxl import load_workbook

    configured = dotenv_values(ROOT / ".env").get("CLOSES_FILE")
    if not configured:
        return
    path = Path(configured)
    if not path.is_absolute():
        path = ROOT / path
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        for sheet in workbook.worksheets:
            rows = sheet.iter_rows(values_only=True)
            columns = None
            # Allow title rows before the actual export header.
            for row in rows:
                header = {str(cell).strip().casefold(): i for i, cell in enumerate(row) if cell is not None}
                if {"instrument", "date", "price close"} <= header.keys():
                    columns = header
                    break
            if columns is None:
                continue
            for row in rows:
                header = {str(cell).strip().casefold(): i for i, cell in enumerate(row) if cell is not None}
                if {"instrument", "date", "price close"} <= header.keys():
                    # Each Workspace Lite block has its own column map. Later
                    # blocks can add Volume even when the first block lacks it.
                    columns = header
                    continue
                if max(columns[key] for key in ("instrument", "date", "price close")) >= len(row):
                    continue
                record = (str(row[columns["instrument"]]).strip(),
                          row[columns["date"]], row[columns["price close"]])
                if include_volume:
                    index = columns.get('volume')
                    record += (row[index] if index is not None and index < len(row) else None,)
                if include_currency:
                    index = columns.get('currency')
                    record += (row[index] if index is not None and index < len(row) else None,)
                yield record
    finally:
        workbook.close()


def _rows(ticker):
    found = {}
    wanted = ticker.strip().upper()
    for instrument, raw_day, raw in _export_rows():
        if instrument.upper() != wanted:
            continue
        try:
            day = _date(raw_day)
            if isinstance(raw, bool):
                continue
            close = float(raw)
            if not math.isfinite(close) or close <= 0:
                continue
        except (ValueError, TypeError, OverflowError):
            continue
        # Conflicting duplicate observations are not an authoritative close.
        if day in found and found[day] != close:
            found[day] = None
        else:
            found[day] = close
    return [{"date": day.isoformat(), "close": close}
            for day, close in sorted(found.items()) if close is not None]


def _when_issued(instrument):
    # Check both a ticker and the stem before a vendor suffix (.K, .O, etc.).
    return ('when' in instrument.casefold() or
            bool(re.search(r'(?:WI|W)(?:\.[A-Z]+)?$', instrument, re.I)))


def resolve_export_instrument(ticker):
    """Resolve only a sole exact ticker or ticker.<letters> in Instrument.

    Inspect the whole export, regardless of date/price availability: an exact
    match never wins over another plausible instrument. No prefix matching,
    issuer aliases, suffix preferences, or when-issued identifiers are allowed.
    Return the export's spelling for price provenance, or 'not available'.
    """
    try:
        wanted = ticker.strip()
        if not wanted or _when_issued(wanted):
            return NOT_AVAILABLE
        pattern = re.compile(re.escape(wanted) + r'(?:\.[A-Z]+)?', re.I)
        matches = {instrument for instrument, _, _ in _export_rows()
                   if pattern.fullmatch(instrument) and not _when_issued(instrument)}
        return next(iter(matches)) if len(matches) == 1 else NOT_AVAILABLE
    except Exception:
        return NOT_AVAILABLE


def daily_closes_for_ticker(ticker, start_date, end_date):
    """Resolve an SEC ticker, then read exact Instrument closes with provenance."""
    instrument = resolve_export_instrument(ticker)
    if instrument == NOT_AVAILABLE:
        return NOT_AVAILABLE
    rows = daily_closes(instrument, start_date, end_date)
    if not isinstance(rows, list):
        return NOT_AVAILABLE
    return [dict(row, instrument=instrument) for row in rows]


def daily_closes(ticker, start_date, end_date):
    """Return [{date: YYYY-MM-DD, close: number}, ...], or 'not available'."""
    try:
        start, end = _date(start_date), _date(end_date)
        rows = [row for row in _rows(ticker) if start <= _date(row["date"]) <= end]
        return rows or NOT_AVAILABLE
    except Exception:
        # Export/dependency/format failures must not prevent a team run.
        return NOT_AVAILABLE


def daily_close_volumes_for_ticker(ticker, start_date, end_date):
    """Read exact resolved Instrument closes and Volume; never infer volume.

    Missing/conflicting volumes remain None, so a caller cannot silently compute
    liquidity from just the rows whose volume happened to be available.
    The existing closes-only APIs keep their original return shapes.
    """
    try:
        instrument = resolve_export_instrument(ticker)
        if instrument == NOT_AVAILABLE:
            return NOT_AVAILABLE
        start, end = _date(start_date), _date(end_date)
        found = {}
        for name, raw_day, raw_close, raw_volume in _export_rows(include_volume=True):
            if name.upper() != instrument.upper():
                continue
            try:
                day, close = _date(raw_day), float(raw_close)
                if isinstance(raw_close, bool) or not start <= day <= end or not math.isfinite(close) or close <= 0:
                    continue
            except (ValueError, TypeError, OverflowError):
                continue
            try:
                volume = float(raw_volume)
                if isinstance(raw_volume, bool) or not math.isfinite(volume) or volume < 0:
                    volume = None
            except (ValueError, TypeError, OverflowError):
                volume = None
            record = {'date': day.isoformat(), 'close': close, 'volume': volume, 'instrument': instrument}
            if day not in found:
                found[day] = record
            elif found[day] is not None:
                if found[day]['close'] != close:
                    found[day] = None
                elif found[day]['volume'] != volume:
                    found[day]['volume'] = None
        return [row for _, row in sorted(found.items()) if row is not None] or NOT_AVAILABLE
    except Exception:
        return NOT_AVAILABLE


def daily_close_volumes(ticker, start_date, end_date):
    """Return resolved Instrument closes and volumes, preserving missing values."""
    return daily_close_volumes_for_ticker(ticker, start_date, end_date)


def instrument_currency(ticker):
    """Return an explicit, unambiguous Currency column value, never infer FX."""
    try:
        instrument = resolve_export_instrument(ticker)
        if instrument == NOT_AVAILABLE:
            return NOT_AVAILABLE
        values = {str(currency).strip().upper() for name, _, _, currency in _export_rows(include_currency=True)
                  if name.upper() == instrument.upper()}
        return next(iter(values)) if len(values) == 1 and re.fullmatch(r'[A-Z]{3}', next(iter(values))) else NOT_AVAILABLE
    except Exception:
        return NOT_AVAILABLE


def last_close_before(ticker, filed):
    """Return one close (float) strictly before an Eastern timestamp, or 'not available'.

    Every exported trading date is observed at 16:00 America/New_York, including
    dates on which an exchange may actually have closed early, per this contract.
    """
    try:
        cutoff = _eastern(filed)
        eastern = cutoff.tzinfo
        eligible = [row for row in _rows(ticker)
                    if datetime.combine(_date(row["date"]), time(16), eastern) < cutoff]
        return eligible[-1]["close"] if eligible else NOT_AVAILABLE
    except Exception:
        return NOT_AVAILABLE


def _price_observation_time(day):
    return datetime.combine(_date(day), time(16), ZoneInfo("America/New_York"))


def select_filing_close(ticker, filed, expected_currency=None, *, lseg_reader=None):
    """Select a provenance-bearing LSEG close, with CLOSES_FILE as explicit fallback.

    A close is eligible only when its contract timestamp (16:00 America/New_York)
    is strictly earlier than SEC's accepted/effective filing time. The persisted
    result contains normalized observations, never a raw API response.
    """
    from datetime import timedelta, timezone
    from decimal import Decimal
    if not filed:
        return {"status": NOT_AVAILABLE, "ticker": str(ticker).strip().upper(),
                "price": None, "currency": NOT_AVAILABLE, "instrument": NOT_AVAILABLE,
                "date": None, "observed_at": None, "filing_time": None,
                "accepted_time": None, "source": NOT_AVAILABLE, "field": NOT_AVAILABLE,
                "adjustment": NOT_AVAILABLE, "retrieved_at": datetime.now(timezone.utc).isoformat(),
                "requested_start": None, "requested_end": None, "observations": [],
                "fallback_attempts": [{"source": "SEC", "status": "unavailable",
                                        "category": "ACCEPTED_TIMESTAMP_UNAVAILABLE"}]}
    cutoff = _eastern(filed)
    expected = str(expected_currency or "").strip().upper()
    attempts = []
    reader = lseg_reader
    if reader is None:
        try:
            from lseg_process_reader import isolated_reader
            reader = isolated_reader()
            if reader is None:
                from lseg_closes_reader import LSEGClosesReader
                reader = LSEGClosesReader()
        except Exception as exc:
            category = getattr(exc, "category", "LSEG_CONFIGURATION_UNAVAILABLE")
            attempts.append({"source": "LSEG", "status": "unavailable", "category": category,
                             "phase": getattr(exc, "phase", None) or "SESSION"})
    if reader is not None:
        try:
            start = cutoff.date() - timedelta(days=14)
            series = reader.daily_closes(ticker, start, cutoff.date())
            currency = str(series.get("currency", "")).strip().upper()
            if (not re.fullmatch(r"[A-Z]{3}", currency) or
                    (expected and currency != expected)):
                raise ValueError("CURRENCY_MISMATCH")
            eligible = []
            observations = series.get("observations")
            if not isinstance(observations, list):
                raise ValueError("INVALID_OBSERVATIONS")
            for row in observations:
                day = _date(row["date"])
                price = Decimal(str(row["close"]))
                observed_at = _price_observation_time(day)
                if not price.is_finite() or price <= 0:
                    raise ValueError("INVALID_PRICE")
                if observed_at < cutoff:
                    eligible.append((day, price, row))
            if not eligible:
                raise ValueError("NO_PRE_FILING_CLOSE")
            day, price, _selected = max(eligible, key=lambda item: item[0])
            observed_at = _price_observation_time(day)
            # A close more than four calendar days old cannot safely represent
            # the last completed session when a recent session may be missing.
            if (cutoff.date() - day).days > 4:
                raise ValueError("STALE_CLOSE")
            record = {
                "status": "available", "ticker": series["ticker"],
                "price": str(price), "currency": currency,
                "instrument": series["instrument"], "date": day.isoformat(),
                "observed_at": observed_at.isoformat(), "filing_time": cutoff.isoformat(),
                "accepted_time": filed, "source": series["source"],
                "field": series["field"], "adjustment": series["adjustment"],
                "retrieved_at": series["retrieved_at"],
                "requested_start": series["start_date"], "requested_end": series["end_date"],
                "observations": series["observations"], "fallback_attempts": attempts,
            }
            return record
        except Exception as exc:
            category = getattr(exc, "category", str(exc) if str(exc) in {
                "CURRENCY_MISMATCH", "INVALID_OBSERVATIONS", "INVALID_PRICE",
                "NO_PRE_FILING_CLOSE", "STALE_CLOSE"} else "LSEG_PRICE_UNAVAILABLE")
            phase = getattr(exc, "phase", None) or "RESPONSE_VALIDATION"
            attempt = {"source": "LSEG", "status": "unavailable", "category": category,
                       "phase": phase}
            # These fields are allowlisted, sanitized diagnostics from the
            # reader; provider messages and exception objects are never saved.
            for key in ("exception_class", "exception_module", "http_status"):
                value = getattr(exc, key, None)
                if value is not None:
                    attempt[key] = value
            attempts.append(attempt)

    # Preserve the original workbook reader as a deterministic fallback. It is
    # usable for valuation only when its exported currency is explicit.
    try:
        rows = _rows(ticker)
        eligible = [(row, _price_observation_time(row["date"])) for row in rows
                    if _price_observation_time(row["date"]) < cutoff]
        if eligible:
            row, observed_at = max(eligible, key=lambda item: item[0]["date"])
            currency = instrument_currency(ticker)
            if (currency != NOT_AVAILABLE and (not expected or currency == expected)
                    and (cutoff.date() - date.fromisoformat(row["date"])).days <= 4):
                record = {
                    "status": "available", "ticker": str(ticker).strip().upper(),
                    "price": str(row["close"]), "currency": currency,
                    "instrument": resolve_export_instrument(ticker), "date": row["date"],
                    "observed_at": observed_at.isoformat(), "filing_time": cutoff.isoformat(),
                    "accepted_time": filed, "source": "CLOSES_FILE",
                    "field": "Price Close", "adjustment": "workbook source definition",
                    "retrieved_at": datetime.now(timezone.utc).isoformat(),
                    "requested_start": "CLOSES_FILE export", "requested_end": "CLOSES_FILE export",
                    "observations": [{"date": item["date"], "close": str(item["close"])}
                                     for item, stamp in eligible],
                    "fallback_attempts": attempts,
                }
                return record
            attempts.append({"source": "CLOSES_FILE", "status": "unavailable",
                             "category": "CURRENCY_UNAVAILABLE_OR_MISMATCH"})
    except Exception:
        attempts.append({"source": "CLOSES_FILE", "status": "unavailable", "category": "READ_FAILED"})
    return {
        "status": NOT_AVAILABLE, "ticker": str(ticker).strip().upper(),
        "price": None, "currency": NOT_AVAILABLE, "instrument": NOT_AVAILABLE,
        "date": None, "observed_at": None, "filing_time": cutoff.isoformat(),
        "accepted_time": filed, "source": NOT_AVAILABLE, "field": NOT_AVAILABLE,
        "adjustment": NOT_AVAILABLE, "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "observations": [], "fallback_attempts": attempts,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticker")
    parser.add_argument("--filed", required=True, help="YYYY-MM-DDTHH:MM:SS Eastern")
    args = parser.parse_args()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", args.filed):
        parser.error("--filed must use YYYY-MM-DDTHH:MM:SS Eastern")
    try:
        datetime.fromisoformat(args.filed)
    except ValueError:
        parser.error("--filed must be a valid date and time")
    print(json.dumps(last_close_before(args.ticker, args.filed)))
