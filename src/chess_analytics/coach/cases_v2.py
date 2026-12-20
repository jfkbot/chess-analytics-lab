"""Frozen coach cases. Default paths require a source checkout."""

import hashlib
import json
from collections import Counter
from pathlib import Path

from chess_analytics.coach.schema_v2 import validate_case_set_v2

_ROOT = Path(__file__).resolve().parents[3]
_FILE = "evals/cases/coach_v2.json"
_MANIFEST = "evals/cases/coach_v2_manifest.json"
_CANONICAL = "sha256 of json.dumps(cases sorted by id, sort_keys=True) utf-8"
FROZEN_CASE_SET_SHA256 = "0ddb2623ee4bb4054810a89da126fdddde73670e9f24791c5e9e334212cf8fd0"


def case_set_sha256(cases: list[dict]) -> str:
    canonical = json.dumps(sorted(cases, key=lambda case: case["id"]), sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def frozen_case_set_sha256() -> str:
    """Return the pinned frozen v2 case-set hash."""
    return FROZEN_CASE_SET_SHA256


def load_cases_v2(
    cases_path: Path = _ROOT / _FILE,
    manifest_path: Path = _ROOT / _MANIFEST,
) -> list[dict]:
    """Verify the raw file and the order-independent case set before use."""
    raw = cases_path.read_bytes()
    manifest = json.loads(manifest_path.read_bytes())
    if (
        not isinstance(manifest, dict)
        or manifest.get("case_file_sha256") != hashlib.sha256(raw).hexdigest()
    ):
        raise ValueError("coach case_file_sha256 mismatch")
    doc = json.loads(raw)
    validate_case_set_v2(doc)
    cases = doc["cases"]
    expected = {
        "case_set": "coach_v2",
        "case_file": _FILE,
        "canonicalization": _CANONICAL,
        "case_set_sha256": case_set_sha256(cases),
        "cases": len(cases),
        "categories": dict(Counter(case["category"] for case in cases)),
    }
    for key, value in expected.items():
        if manifest.get(key) != value:
            raise ValueError(f"coach manifest {key} mismatch")
    return cases
