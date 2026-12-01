"""Validated persistent cache for immutable SEC accession documents.

Dynamic SEC resources such as submissions metadata, Company Facts, and quarterly
index files are deliberately never served from this cache. Accession-addressed
filing documents are immutable; their exact URL and content hash identify the
object reused across One Desk runs.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit


SCHEMA_VERSION = 1
POLICY = "immutable-sec-accession-v1"
ACCESSION_PATH = re.compile(
    r"^/Archives/edgar/data/(?P<cik>\d{1,10})/(?P<digits>\d{18})/(?P<document>[^?#]+)$",
    re.IGNORECASE,
)
SHA256 = re.compile(r"^[a-f0-9]{64}$")
SEC_HOSTS = {"www.sec.gov", "sec.gov"}


class CacheIntegrityError(ValueError):
    """A persistent cache entry exists but cannot be trusted."""


def accession_identity(url):
    """Return (CIK, dashed accession) only for immutable filing documents."""
    try:
        parsed = urlsplit(url)
    except (TypeError, ValueError):
        return None
    if (parsed.scheme != "https" or parsed.hostname not in SEC_HOSTS
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        return None
    match = ACCESSION_PATH.fullmatch(parsed.path)
    if match is None:
        return None
    digits = match.group("digits")
    accession = f"{digits[:10]}-{digits[10:12]}-{digits[12:]}"
    return str(int(match.group("cik"))), accession


def _atomic_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
                mode="wb", dir=path.parent, prefix=".sec-cache-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class PersistentSECCache:
    """Cross-run content cache limited to exact accession-addressed SEC files."""

    def __init__(self, root, *, clock=None):
        self.root = Path(root)
        self.entries = self.root / "entries"
        self.objects = self.root / "objects"
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    @staticmethod
    def eligible(url):
        return accession_identity(url) is not None

    def _entry_path(self, url):
        key = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.entries / (key + ".json")

    def load(self, url, *, with_metadata=False):
        """Return validated bytes, or None on a cache miss.

        Corrupt, future-dated, unsupported-policy, and stale-schema entries fail
        closed. The caller must not fall back to their contents.
        """
        identity = accession_identity(url)
        if identity is None:
            return None
        path = self._entry_path(url)
        if not path.exists():
            return None
        try:
            metadata = json.loads(path.read_text(encoding="utf-8"))
            if (metadata.get("schema") != SCHEMA_VERSION or metadata.get("policy") != POLICY
                    or metadata.get("url") != url or metadata.get("identity") != {
                        "cik": identity[0], "accession": identity[1]}):
                raise ValueError("cache metadata does not match this immutable SEC source")
            digest = metadata.get("sha256")
            if not isinstance(digest, str) or not SHA256.fullmatch(digest):
                raise ValueError("cache content hash is invalid")
            stored_at = datetime.fromisoformat(metadata["stored_at"])
            if stored_at.tzinfo is None or stored_at > self.clock():
                raise ValueError("cache timestamp is missing a timezone or is in the future")
            object_name = metadata.get("object")
            if object_name != digest + ".bin":
                raise ValueError("cache object reference does not match its content hash")
            blob = self.objects / object_name
            if blob.resolve().parent != self.objects.resolve() or not blob.is_file():
                raise ValueError("cache content object is missing or unsafe")
            content = blob.read_bytes()
            if hashlib.sha256(content).hexdigest() != digest:
                raise ValueError("cache content hash mismatch")
            return (content, metadata) if with_metadata else content
        except CacheIntegrityError:
            raise
        except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise CacheIntegrityError(f"Untrusted SEC cache entry for {url}: {exc}") from exc

    def store(self, url, content):
        identity = accession_identity(url)
        if identity is None:
            return False
        content = bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        object_path = self.objects / (digest + ".bin")
        if object_path.exists():
            existing = object_path.read_bytes()
            if hashlib.sha256(existing).hexdigest() != digest:
                raise CacheIntegrityError("Existing content-addressed SEC object is corrupt: " + digest)
        else:
            _atomic_write(object_path, content)
        metadata = {
            "schema": SCHEMA_VERSION,
            "policy": POLICY,
            "url": url,
            "identity": {"cik": identity[0], "accession": identity[1]},
            "sha256": digest,
            "object": object_path.name,
            "stored_at": self.clock().astimezone(timezone.utc).isoformat(),
            "freshness": "immutable accession resource; dynamic SEC endpoints are never served here",
        }
        raw = (json.dumps(metadata, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        _atomic_write(self._entry_path(url), raw)
        return True
