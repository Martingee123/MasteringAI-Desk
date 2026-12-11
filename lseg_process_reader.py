"""Run the existing Workspace reader in its dependency-isolated interpreter."""
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent


def isolated_reader():
    configured = os.environ.get("ONE_DESK_LSEG_PYTHON")
    default = ROOT / ".venv-lseg" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if configured:
        return IsolatedLSEGReader(Path(configured))
    return IsolatedLSEGReader(default) if default.is_file() else None


class IsolatedLSEGReader:
    def __init__(self, python):
        self.python = str(python)

    def daily_closes(self, ticker, start_date, end_date):
        from lseg_closes_reader import LSEGReadError
        request = json.dumps({"ticker": ticker, "start": str(start_date), "end": str(end_date)})
        try:
            result = subprocess.run([self.python, "-B", str(ROOT / "lseg_worker.py")], input=request,
                                    capture_output=True, text=True, encoding="utf-8", timeout=120,
                                    cwd=str(ROOT), check=False)
            response = json.loads(result.stdout)
            if result.returncode or not isinstance(response, dict):
                raise ValueError("invalid worker response")
            if response.get("ok") is True and isinstance(response.get("data"), dict):
                return response["data"]
            if response.get("ok") is False:
                category, phase = response.get("category"), response.get("phase")
                if isinstance(category, str) and category.isascii() and category.replace("_", "").isalnum() and len(category) <= 80:
                    raise LSEGReadError(category, phase)
            raise ValueError("invalid worker response")
        except LSEGReadError:
            raise
        except Exception:
            raise LSEGReadError("LSEG_WORKER_UNAVAILABLE", "SESSION") from None
