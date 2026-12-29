"""Anonymous HTTPS acquisition of whole shards at one pinned dataset revision."""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from http.client import HTTPResponse
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPSHandler, OpenerDirector

from chess_analytics.common import guard_disk, read_json

from .source import MAPPING_VERSION

DATASET = "Lichess/standard-chess-games"
REVISION = "de4e636eddf568a9394cc01fb0b9e1da04a6babf"
PIN = {"dataset": DATASET, "revision": REVISION, "mapping_version": MAPPING_VERSION}
DISK_BUDGET = 5_000_000_000
Transport = Callable[[str], HTTPResponse]


def partition(month: str) -> str:
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month) or not "2013-01" <= month <= "2025-09":
        raise ValueError(f"expected YYYY-MM from 2013-01 through 2025-09, got {month!r}")
    return f"year={month[:4]}/month={month[5:]}"


def _entries(data) -> list[dict]:
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise ValueError("expected a JSON list of shard entries")
    return data


def _shard(entry: dict) -> dict:
    path, sha, size = entry.get("path"), entry.get("lfs_sha256"), entry.get("bytes")
    match = re.fullmatch(r"data/year=([0-9]{4})/month=([0-9]{2})/[\w.-]+\.parquet", str(path))
    if not match:
        raise ValueError(f"invalid shard path: {path}")
    month = "-".join(match.groups())
    partition(month)
    for key, expected in PIN.items():
        if entry.get(key) != expected or type(entry[key]) is not type(expected):
            raise ValueError(f"unsupported {key} for {path}")
    if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError(f"invalid LFS SHA-256 for {path}")
    if type(size) is not int or size <= 0:
        raise ValueError(f"invalid byte size for {path}")
    return {**PIN, "month": month, "path": path, "lfs_sha256": sha, "bytes": size}


def _ordered(shards: list[dict], month: str) -> list[dict]:
    if not shards or any(s["month"] != month for s in shards):
        raise ValueError(f"empty or mismatched shard list for {month}")
    if len({s["path"] for s in shards}) != len(shards):
        raise ValueError(f"duplicate shard path for {month}")
    return sorted(shards, key=lambda s: s["path"])


def read_manifest(path: Path, months: list[str]) -> dict[str, list[dict]]:
    shards = [_shard(entry) for entry in _entries(read_json(path))]
    return {m: _ordered([s for s in shards if s["month"] == m], m) for m in months}


def _open(url: str) -> HTTPResponse:
    # Only the HTTPS handler. No automatic redirects, environment proxies or auth.
    opener = OpenerDirector()
    opener.add_handler(HTTPSHandler())
    return opener.open(url, timeout=60)


@dataclass
class Remote:
    """The injectable transport performs one GET without following redirects."""

    allow_network: bool = False
    transport: Transport | None = None
    remaining_bytes: int | None = None

    def _get(self, url: str, *, download: bool = False) -> tuple[HTTPResponse, str]:
        if not self.allow_network:
            raise ValueError("network disabled, pass --allow-network to enable anonymous HTTPS")
        if self.remaining_bytes is not None and self.remaining_bytes <= 0:
            raise ValueError("total download byte cap exhausted")
        visited = set()
        for hop in range(6):
            parsed = urlsplit(url)
            host = parsed.hostname or ""
            allowed = host == "huggingface.co" or (
                download and hop and re.fullmatch(r"(?:[a-z0-9-]+\.)*(?:huggingface|hf)\.co", host)
            )
            if (
                parsed.scheme != "https"
                or not allowed
                or parsed.netloc.lower() not in (host, f"{host}:443")
            ):
                raise ValueError("expected an allowed anonymous Hugging Face HTTPS URL")
            if url in visited:
                raise ValueError("redirect loop")
            visited.add(url)
            response = (self.transport or _open)(url)
            if response.status == 200:
                return response, url
            with response:
                location = response.headers.get("Location")
                if response.status not in (301, 302, 303, 307, 308) or not location:
                    raise ValueError(f"expected HTTP 200, got {response.status}")
                url = urljoin(url, location)
        raise ValueError("too many redirects")

    def discover(self, month: str) -> list[dict]:
        url = (
            f"https://huggingface.co/api/datasets/{DATASET}/tree/{REVISION}/data/{partition(month)}"
        )
        shards, pages = [], set()
        while url:
            if url in pages or len(pages) >= 100:
                raise ValueError("invalid tree pagination")
            pages.add(url)
            response, final_url = self._get(url)
            with response:
                limit = 8_000_000
                if self.remaining_bytes is not None:
                    limit = min(limit, self.remaining_bytes)
                body = response.read(limit + 1)
                if len(body) > limit:
                    raise ValueError("tree response exceeds download byte cap")
                if self.remaining_bytes is not None:
                    self.remaining_bytes -= len(body)
                link = response.headers.get("Link", "")
            for item in _entries(json.loads(body)):
                path = item.get("path")
                if not isinstance(path, str) or item.get("type") not in ("file", "directory"):
                    raise ValueError("malformed tree entry")
                if item["type"] == "file" and path.endswith(".parquet"):
                    lfs = item.get("lfs")
                    if not isinstance(lfs, dict):
                        raise ValueError(f"missing LFS metadata for {path}")
                    size = lfs.get("size", item.get("size"))
                    shards.append(
                        _shard({**PIN, "path": path, "lfs_sha256": lfs.get("oid"), "bytes": size})
                    )
            match = re.search(r'<([^>]+)>[^,<>]*;\s*rel\s*=\s*"?next\b', link, re.I)
            url = urljoin(final_url, match[1]) if match else ""
        return _ordered(shards, month)

    def download(
        self,
        shard: dict,
        target: Path,
        *,
        max_bytes: int | None = None,
        root: Path | None = None,
        disk_budget_bytes: int = DISK_BUDGET,
    ) -> None:
        """Publish only a complete, verified source, independent of Content-Length."""
        shard = _shard(shard)
        size = shard["bytes"]
        if any(cap is not None and size > cap for cap in (max_bytes, self.remaining_bytes)):
            raise ValueError("shard exceeds download byte cap")
        url = f"https://huggingface.co/datasets/{DATASET}/resolve/{REVISION}/{shard['path']}"
        sha, written = hashlib.sha256(), 0
        response, _ = self._get(url, download=True)
        with (
            response,
            NamedTemporaryFile(
                dir=target.parent, suffix=".part", buffering=0, delete_on_close=False
            ) as out,
        ):
            while chunk := response.read(min(1 << 20, size - written + 1)):
                written += len(chunk)
                if written > size:
                    raise ValueError("source byte cap exceeded")
                guard_disk(root or target.parent, disk_budget_bytes, len(chunk))
                out.write(chunk)
                guard_disk(root or target.parent, disk_budget_bytes)
                sha.update(chunk)
            out.close()
            part = Path(out.name)
            if (
                written != size
                or part.stat().st_size != size
                or sha.hexdigest() != shard["lfs_sha256"]
            ):
                raise ValueError(f"source size or SHA-256 mismatch: {shard['path']}")
            part.replace(target)
            if self.remaining_bytes is not None:
                self.remaining_bytes -= written
