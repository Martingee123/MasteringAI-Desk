"""One-request LSEG reader worker; no credentials or provider errors on stdout."""
import json
import sys
from lseg_closes_reader import LSEGClosesReader, LSEGReadError


def main():
    try:
        request = json.load(sys.stdin)
        data = LSEGClosesReader().daily_closes(request["ticker"], request["start"], request["end"])
        result = {"ok": True, "data": data}
    except LSEGReadError as exc:
        result = {"ok": False, "category": exc.category, "phase": exc.phase}
    except Exception:
        result = {"ok": False, "category": "LSEG_WORKER_UNAVAILABLE", "phase": "SESSION"}
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
