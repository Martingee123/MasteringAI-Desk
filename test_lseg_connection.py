"""One-off LSEG Workspace Desktop session and NVDA history smoke test."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
import io
import logging
import os
from pathlib import Path


INSTRUMENT = "NVDA.O"
OBSERVATIONS = 10


def _error_category(exc, phase):
    text = (type(exc).__name__ + " " + str(exc)).lower()
    if any(term in text for term in ("entitlement", "permission denied", "not authorized", "forbidden", "403")):
        return "MISSING_DATA_ENTITLEMENT"
    if any(term in text for term in ("universe is not found", "invalid ric", "unknown instrument",
                                     "unsupported field", "invalid field", "field not found")):
        return "UNSUPPORTED_INSTRUMENT_OR_FIELD"
    if any(term in text for term in ("app key", "appkey", "credential", "authentication", "unauthorized")):
        return "APP_KEY_CONFIGURATION"
    if phase == "session":
        return "DESKTOP_SESSION_UNAVAILABLE"
    if any(term in text for term in ("connection refused", "connection reset", "timed out",
                                     "localhost", "desktop session is closed")):
        return "DESKTOP_SESSION_UNAVAILABLE"
    return "LIBRARY_CONFIGURATION_ISSUE"


def _print_history(frame):
    if "TRDPRC_1" not in frame.columns:
        raise ValueError("unsupported field response")
    currency_column = next(
        (column for column in frame.columns
         if str(column).strip().upper() in {"CURRENCY", "CURRENCY_CODE"}),
        None)
    rows = frame.tail(OBSERVATIONS)
    for observation_date, row in rows.iterrows():
        value = row["TRDPRC_1"]
        if value is None or str(value).strip().lower() in {"", "nan", "<na>", "none"}:
            continue
        if hasattr(observation_date, "strftime"):
            shown_date = observation_date.strftime("%Y-%m-%d")
        else:
            shown_date = str(observation_date)[:10]
        print(f"Observation date: {shown_date}")
        print(f"Closing price: {value}")
        if currency_column is not None:
            currency = row[currency_column]
            if currency is not None and str(currency).strip().lower() not in {"", "nan", "<na>", "none"}:
                print(f"Currency: {currency}")
    print(f"Number of observations: {sum(1 for _, row in rows.iterrows() if str(row['TRDPRC_1']).strip().lower() not in {'', 'nan', '<na>', 'none'})}")


def main():
    logging.disable(logging.CRITICAL)
    session_open = False
    phase = "configuration"
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().with_name(".env"))
        app_key = os.getenv("LSEG_APP_KEY")
        if not app_key or not app_key.strip():
            raise ValueError("LSEG_APP_KEY is not configured")

        import lseg.data as ld

        phase = "session"
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            session = ld.open_session(name="desktop.workspace", app_key=app_key.strip())
        state = getattr(session, "open_state", None)
        if state is not None and str(state).strip().lower() in {"closed", "false"}:
            raise RuntimeError("desktop session is closed")
        session_open = True
        print("Connection status: PASS")
        print(f"Instrument: {INSTRUMENT}")

        phase = "historical pricing request"
        end_date = date.today() - timedelta(days=1)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            history = ld.get_history(
                universe=INSTRUMENT,
                fields=["TRDPRC_1"],
                interval="daily",
                end=end_date.isoformat(),
                count=OBSERVATIONS,
            )
        if history is None or history.empty:
            print("Error category: NO_HISTORICAL_DATA")
            return 1
        _print_history(history)
        return 0
    except Exception as exc:
        print(f"Connection status: {'PASS' if session_open else 'FAIL'}")
        print(f"Instrument: {INSTRUMENT}")
        print(f"Error category: {_error_category(exc, phase)}")
        return 1
    finally:
        try:
            import lseg.data as ld
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                ld.close_session()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
