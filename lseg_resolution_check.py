"""Opt-in bounded Workspace diagnostic; never prints messages or provider payloads.

Run with --live for one lookup and two resolver checks, at most three requests.
"""
import argparse
import importlib
import json
from pathlib import Path
import traceback


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if not args.live:
        parser.error("Live Workspace access requires explicit --live and user approval")
    import lseg.data as ld
    from lseg.data.delivery._data._connection import HttpSessionConnection
    import lseg_closes_reader as reader_module
    count = 0
    original_send = HttpSessionConnection.send

    def bounded_send(self, request, session, *args, **kwargs):
        nonlocal count
        if count >= 3:
            raise RuntimeError("APPROVED_REQUEST_BUDGET_EXHAUSTED")
        count += 1
        # Disable SDK automatic retries, including for failed requests.
        kwargs["auto_retry"] = False
        return original_send(self, request, session, *args, **kwargs)

    HttpSessionConnection.send = bounded_send
    from lseg.data._core.session import Session
    original_http_request = Session.http_request
    transport = []

    def safe_http_request(self, request, *args, **kwargs):
        try:
            response = original_http_request(self, request, *args, **kwargs)
            transport.append({"status": response.status_code})
            return response
        except Exception as exc:
            transport.append({"error": type(exc).__name__})
            raise

    Session.http_request = safe_http_request
    reader = reader_module.LSEGClosesReader()
    session = None
    try:
        session = reader._open(ld)
        print(json.dumps({"session": "OPENED", "budget": 3}), flush=True)
        for line in ("lookup", "resolve NVDA", "resolve CRM"):
            command = line.strip()
            if command == "quit":
                break
            try:
                with reader_module._quiet_workspace():
                    if command == "lookup":
                        frame = ld.content.search.lookup.Definition(
                            view="EquityQuotes", terms="NVDA", scope="TickerSymbol",
                            select="TickerSymbol,RIC,PrimaryRIC,ExchangeName,DocumentTitle"
                        ).get_data().data.df
                        result = {"rows": len(frame), "required_columns": all(
                            c in frame.columns for c in ("TickerSymbol", "RIC", "PrimaryRIC"))}
                    elif command == "search":
                        frame = ld.discovery.search(view=ld.discovery.Views.EQUITY_QUOTES,
                            filter="TickerSymbol eq 'NVDA'", top=100,
                            select="TickerSymbol,RIC,PrimaryRIC,ExchangeName,DocumentTitle")
                        result = {"rows": len(frame)}
                    elif command in {"resolve NVDA", "resolve CRM"}:
                        reader_module = importlib.reload(reader_module)
                        reader = reader_module.LSEGClosesReader()
                        result = {"instrument": reader._resolve(ld, command.split()[1])}
                    else:
                        result = {"command": "UNSUPPORTED"}
                print(json.dumps({"result": result, "requests_used": count}), flush=True)
            except Exception as exc:
                safe_error(exc, count)
            if count >= 3:
                break
    except Exception as exc:
        safe_error(exc, count)
    finally:
        with reader_module._quiet_workspace():
            ld.close_session()
        print(json.dumps({"requests_used": count, "closed": True}), flush=True)
        print(json.dumps({"transport": transport}), flush=True)


def safe_error(exc, count):
    # Code locations only: no traceback locals, source lines, exception messages,
    # URL strings, headers, credentials, or response data.
    original = exc.__context__ if exc.__context__ is not None else exc
    locations = [{"file": Path(f.filename).name, "function": f.name, "line": f.lineno}
                 for f in traceback.extract_tb(original.__traceback__)]
    print(json.dumps({"error": type(exc).__name__,
        "category": getattr(exc, "category", None),
        "phase": getattr(exc, "phase", None),
        "original_type": type(original).__name__,
        "locations": locations, "requests_used": count}), flush=True)


if __name__ == "__main__":
    main()
