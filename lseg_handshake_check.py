"""Opt-in, handshake-only Desktop diagnostic. No instrument or data APIs.

At most six local HTTP requests, no retries, using the configured SDK timeout.
Only allowlisted metadata is reported; provider bodies and keys stay private.
"""

import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import logging
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from dotenv import dotenv_values


class LocalBudget:
    def __init__(self, port, limit=6):
        self.port, self.limit, self.used = port, limit, 0

    def take(self, url, method):
        target = urlsplit(str(url))
        if (target.scheme != "http" or target.hostname not in {"localhost", "127.0.0.1"}
                or target.port != self.port or target.username or target.password
                or target.query or target.fragment
                or (method.upper(), target.path) not in {
                    ("GET", "/api/status"), ("POST", "/api/handshake")}):
            raise RuntimeError("NONLOCAL_OR_UNAPPROVED_REQUEST_BLOCKED")
        if self.used >= self.limit:
            raise RuntimeError("LOCAL_REQUEST_BUDGET_EXHAUSTED")
        self.used += 1


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def safe_exception(exc):
    """No exception messages, request URLs, frame locals, or response bodies."""
    locations = []
    tb = exc.__traceback__
    while tb is not None:
        locations.append({"file": Path(tb.tb_frame.f_code.co_filename).name,
                          "function": tb.tb_frame.f_code.co_name, "line": tb.tb_lineno})
        tb = tb.tb_next
    return {"exception": type(exc).__name__, "locations": locations}


def sdk_check(ld, budget, emit, *, disable_keepalive=False):
    from lseg.data._core.session import Session
    from lseg.data._configure import get_config

    config = get_config()
    keepalive = config.get_param("http.max-keepalive-connections")
    original = Session.http_request

    def observed(session, request):
        budget.take(request.url, str(request.method))
        request.auto_retry = False
        started = time.monotonic()
        result = {"stage": urlsplit(str(request.url)).path,
                  "timeout_seconds": request.timeout}
        try:
            response = original(session, request)
            result["status"] = response.status_code
            return response
        except Exception as exc:
            result.update(safe_exception(exc))
            raise
        finally:
            result["elapsed_seconds"] = round(time.monotonic() - started, 3)
            emit(result)

    key = dotenv_values(Path(__file__).with_name(".env")).get("LSEG_APP_KEY")
    if not isinstance(key, str) or not key.strip():
        raise RuntimeError("APP_KEY_CONFIGURATION")
    try:
        if disable_keepalive:
            config.set_param("http.max-keepalive-connections", 0)
        with patch.object(Session, "http_request", observed):
            session = ld.open_session(name="desktop.workspace", app_key=key.strip())
        opened = getattr(session.open_state, "value", None) == "Opened"
        emit({"sdk_session": "OPENED" if opened else "CLOSED",
              "keepalive_disabled": disable_keepalive})
        return opened
    finally:
        ld.close_session()
        if disable_keepalive:
            config.set_param("http.max-keepalive-connections", keepalive)


def direct_check(ld, budget, timeout, emit, *, stdlib=False):
    import httpx

    key = dotenv_values(Path(__file__).with_name(".env")).get("LSEG_APP_KEY")
    if not isinstance(key, str) or not key.strip():
        raise RuntimeError("APP_KEY_CONFIGURATION")
    body = {"AppKey": key.strip(), "AppScope": "trapi", "ApiVersion": "1",
            "LibraryName": "RDP Python Library", "LibraryVersion": ld.__version__}
    host = "127.0.0.1" if stdlib else "localhost"
    url = f"http://{host}:{budget.port}/api/handshake"
    result = {"client": "stdlib_direct_ipv4" if stdlib else "httpx_direct",
              "timeout_seconds": timeout}
    started = time.monotonic()
    budget.take(url, "POST")
    try:
        headers = {"Content-Type": "application/json", "x-tr-applicationid": key.strip(),
                   "Accept": "application/json"}
        if stdlib:
            request = Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=timeout) as response:
                result["status"] = response.status
                payload = json.loads(response.read())
        else:
            # Direct loopback comparison; TLS verification remains at its default.
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=timeout) as client:
                response = client.post(url, headers=headers, json=body)
                result["status"] = response.status_code
                payload = response.json() if response.status_code == 200 else None
        result["token_present"] = isinstance(payload, dict) and bool(payload.get("access_token"))
        return result.get("status") == 200 and result["token_present"]
    except Exception as exc:
        result.update(safe_exception(exc))
        return False
    finally:
        result["elapsed_seconds"] = round(time.monotonic() - started, 3)
        emit(result)


def run(emit):
    import lseg.data as ld
    from lseg.data._configure import get_config

    config = get_config()
    proxy_file = Path(os.environ["APPDATA"]) / "Refinitiv" / "Data API Proxy" / ".portInUse"
    advertised = proxy_file.read_text().strip()
    if not advertised.isdigit() or not 1 <= int(advertised) <= 65535:
        raise RuntimeError("INVALID_ADVERTISED_PROXY_PORT")
    configured = urlsplit(config.get_param("sessions.desktop.workspace.base-url"))
    port = int(advertised)
    if configured.scheme != "http" or configured.hostname != "localhost" or configured.port != port:
        raise RuntimeError("DESKTOP_PROXY_CONFIGURATION_MISMATCH")
    budget = LocalBudget(port)
    timeout = config.get_param("http.request-timeout")
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
        raise RuntimeError("FINITE_POSITIVE_TIMEOUT_REQUIRED")
    emit({"sdk_version": ld.__version__, "configured_port_matches_advertised": True,
          "port": port, "timeout_seconds": timeout, "maximum_local_requests": budget.limit})
    ready = False
    if sdk_check(ld, budget, emit):
        # Verify an independently reopened session, without data requests.
        ready = sdk_check(ld, budget, emit)
    else:
        direct = direct_check(ld, budget, timeout, emit)
        independent = direct_check(ld, budget, timeout, emit, stdlib=True)
        if direct or independent:
            sdk_check(ld, budget, emit, disable_keepalive=True)
    emit({"local_requests_used": budget.used, "data_requests": 0,
          "unchanged_sdk_sessions_verified": ready})
    return ready


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Requires bounded live authorization")
    args = parser.parse_args()
    if not args.live:
        parser.error("Explicit --live and user authorization are required")
    output = sys.stdout
    import httpx
    original_send = httpx.Client.send

    def no_redirect_send(client, request, **kwargs):
        kwargs["follow_redirects"] = False
        return original_send(client, request, **kwargs)
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), \
                patch.object(httpx.Client, "send", no_redirect_send):
            def emit(result):
                # The caller's stream is outside the SDK output redirection.
                output.write(json.dumps(result) + "\n")
                output.flush()
            ready = run(emit)
    except Exception as exc:
        output.write(json.dumps(safe_exception(exc)) + "\n")
        output.flush()
        return 1
    finally:
        logging.disable(previous)
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
