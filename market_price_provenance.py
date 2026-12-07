"""Pure validation for the frozen, selected pre-filing market-price input."""

from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

SCHEMA = "team9.market-price.v1"
EASTERN = ZoneInfo("America/New_York")
LSEG_SOURCE = "LSEG Workspace Historical Pricing"
LSEG_FIELD = "TR.ClosePrice(Adjusted=0)"


def canonical_bytes(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def record_hash(record):
    payload = {key: value for key, value in record.items() if key != "record_sha256"}
    return hashlib.sha256(canonical_bytes(payload)).hexdigest()


def seal(record):
    result = dict(record)
    result["schema"] = SCHEMA
    result["record_sha256"] = record_hash(result)
    return result


def _stamp(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.replace(tzinfo=EASTERN) if parsed.tzinfo is None else parsed.astimezone(EASTERN)


def _decimal(value):
    if isinstance(value, bool) or value is None:
        raise ValueError("invalid selected price")
    try:
        number = Decimal(str(value).replace(",", ""))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("invalid selected price") from None
    if not number.is_finite() or number <= 0:
        raise ValueError("invalid selected price")
    return number


def _validate_observations(record, cutoff):
    observations = record.get("observations")
    if not isinstance(observations, list) or not observations:
        raise ValueError("selected price observations are missing")
    rows = {}
    for item in observations:
        if not isinstance(item, dict) or set(item) != {"date", "close"}:
            raise ValueError("invalid saved close observation")
        day = datetime.fromisoformat(item["date"]).date()
        value = _decimal(item["close"])
        if day.isoformat() != item["date"]:
            raise ValueError("invalid saved close date")
        if day in rows and rows[day] != value:
            raise ValueError("conflicting saved close observations")
        rows[day] = value
    selected = datetime.fromisoformat(record["date"]).date()
    eligible = [day for day in rows if datetime.combine(day, time(16), EASTERN) < cutoff]
    if not eligible or max(eligible) != selected or rows[selected] != _decimal(record["price"]):
        raise ValueError("selected close is not the latest saved eligible observation")
    if (cutoff.date() - selected).days > 4:
        raise ValueError("selected close is stale")
    expected_time = datetime.combine(selected, time(16), EASTERN).isoformat()
    if record.get("observed_at") != expected_time:
        raise ValueError("selected close timestamp does not match its session date")


def validate_record(folder, *, required=False):
    """Check saved price, input, run and SEC acceptance metadata agree exactly."""
    folder = Path(folder)
    path = folder / "market_price.json"
    if not path.is_file():
        if required:
            raise ValueError("Saved market-price provenance is missing.")
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        run = json.loads((folder / "run.json").read_text(encoding="utf-8"))
        inputs = json.loads((folder / "input_facts.json").read_text(encoding="utf-8"))
        filing = json.loads((folder / "filing_time.json").read_text(encoding="utf-8"))
        facts = json.loads((folder / "facts.json").read_text(encoding="utf-8"))
        if not isinstance(record, dict) or record.get("schema") != SCHEMA:
            raise ValueError("unknown market-price provenance schema")
        if record_hash(record) != record.get("record_sha256"):
            raise ValueError("market-price provenance hash mismatch")
        ticker = run.get("company", {}).get("ticker")
        if not ticker or record.get("ticker") != ticker or inputs.get("ticker") != ticker:
            raise ValueError("market-price ticker differs from saved issuer")
        accepted = filing.get("accepted")
        effective = filing.get("effective_filing_time")
        if record.get("accepted_time") != accepted or record.get("filing_time") != effective:
            raise ValueError("market-price filing time differs from saved SEC acceptance")
        if record.get("accession") != filing.get("accession"):
            raise ValueError("market-price SEC accession differs from saved filing provenance")
        if (inputs.get("market_price_sha256") != record["record_sha256"] or
                run.get("market_price_sha256") != record["record_sha256"] or
                inputs.get("source") != record.get("source") or
                run.get("price_source") != record.get("source")):
            raise ValueError("market-price source/hash differs from saved input and run metadata")
        for record_key, input_key, run_key in (
                ("instrument", "instrument", "price_instrument"),
                ("date", "date", "price_date"),
                ("observed_at", "observed_at", "price_observed_at"),
                ("field", "field", "price_field"),
                ("adjustment", "adjustment", "price_adjustment")):
            if (record.get(record_key) != inputs.get(input_key) or
                    run.get(run_key) != record.get(record_key)):
                raise ValueError("market-price provenance differs from saved input/run metadata")
        if (inputs.get("accession") != record.get("accession") or
                inputs.get("accepted") != accepted or inputs.get("effective_filing_time") != effective):
            raise ValueError("market-price filing provenance differs from saved valuation input")
        if record.get("status") == "available":
            cutoff = _stamp(effective)
            price = _decimal(record.get("price"))
            currency = str(record.get("currency", "")).upper()
            if not re.fullmatch(r"[A-Z]{3}", currency) or currency != str(facts.get("currency", "")).upper():
                raise ValueError("market-price currency is missing or incompatible with issuer facts")
            if record.get("source") == LSEG_SOURCE:
                if record.get("field") != LSEG_FIELD or record.get("adjustment") != "unadjusted":
                    raise ValueError("unsupported LSEG close field or adjustment basis")
                if not record.get("instrument") or not re.fullmatch(r"[A-Z0-9][A-Z0-9._^=-]{0,31}", record["instrument"], re.I):
                    raise ValueError("invalid LSEG instrument reference")
            elif record.get("source") == "CLOSES_FILE":
                if record.get("field") != "Price Close" or record.get("adjustment") != "workbook source definition":
                    raise ValueError("unsupported CLOSES_FILE price definition")
            else:
                raise ValueError("unsupported market-price source")
            _validate_observations(record, cutoff)
            if not cutoff > datetime.fromisoformat(record["observed_at"]):
                raise ValueError("market price is not strictly before filing acceptance")
            if inputs.get("price") is None or _decimal(inputs["price"]) != price:
                raise ValueError("market price differs from Financial Analyst input")
            if inputs.get("currency") != currency or run.get("price_currency") != currency:
                raise ValueError("market-price input currency differs from saved selection")
            if run.get("price") is None or _decimal(run["price"]) != price:
                raise ValueError("market price differs from saved run input")
        elif record.get("status") == "not available":
            if record.get("price") is not None or inputs.get("price") is not None or run.get("price") is not None:
                raise ValueError("unavailable market price has a numeric value")
            if record.get("source") != "not available" or record.get("observations") != []:
                raise ValueError("unavailable market-price record contains a source or observations")
        else:
            raise ValueError("unknown market-price status")
        return record
    except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError,
            InvalidOperation, OverflowError) as exc:
        raise ValueError("Saved market-price provenance is incomplete or invalid.") from None
