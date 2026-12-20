"""Frozen file integrity and compatibility with the single-turn schema."""

import hashlib
import json
import socket
from collections import Counter
from pathlib import Path
from unittest.mock import Mock

import pytest

from chess_analytics.coach.cases_v2 import FROZEN_CASE_SET_SHA256, case_set_sha256, load_cases_v2
from chess_analytics.coach.schema import validate_case
from chess_analytics.coach.schema_v2 import validate_case_set_v2, validate_case_v2

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "evals/cases/coach_v2.json"
MANIFEST = FILE.with_name("coach_v2_manifest.json")
DOC = json.loads(FILE.read_bytes())
CASES = {case["id"]: case for case in DOC["cases"]}
BASE = CASES["caro_baseline"]


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    forbidden = Mock(side_effect=AssertionError("coach cases attempted network access"))
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)


@pytest.mark.parametrize("key", ["personal_cause", "pgn_sql"])
def test_zero_calls_only_in_v2(key: str) -> None:
    case = CASES[key]
    assert case["expected_calls"] == []
    validate_case_v2(case)
    with pytest.raises(ValueError, match="one to four"):
        validate_case({k: case[k] for k in ("id", "question", "expected_calls")})
    for patch in ({"expected_status": "answered"}, {"expected_calls": BASE["expected_calls"]}):
        with pytest.raises(ValueError):
            validate_case_v2({**case, **patch})


@pytest.mark.parametrize(
    "patch",
    [
        {"id": " "},
        {"question": 1},
        {"extra": True},
        {"category": "other"},
        {"expected_status": "invalid"},
        {"expected_status": "refused"},
        {"match_mode": "any"},
        {"required_citation": 1},
        {"forbidden_tools": ["query_metric"]},
        {"forbidden_tools": [None]},
        {"budgets": {"max_turns": True, "max_tool_calls": 2}},
        {"budgets": {"max_turns": 2, "max_tool_calls": 2.0}},
        {"budgets": {"max_turns": 2, "max_tool_calls": 1}},
        {"expected_calls": []},
        {"expected_calls": [{"tool": "run_sql", "args": {}}]},
        {"expected_calls": [{"tool": "analyze_clock_pressure", "args": {"bucket": "fast"}}]},
        {"expected_calls": [{**BASE["expected_calls"][0], "extra": True}]},
        {
            "expected_calls": [
                {k: BASE["expected_calls"][0][k] for k in ("tool", "args")},
                *BASE["expected_calls"][1:],
            ]
        },
        {
            "expected_calls": [
                {**BASE["expected_calls"][0], "values": {"games": "20"}},
                *BASE["expected_calls"][1:],
            ]
        },
        {
            "expected_calls": BASE["expected_calls"] * 5,
            "budgets": {"max_turns": 11, "max_tool_calls": 10},
        },
    ],
)
def test_invalid_case(patch: dict) -> None:
    with pytest.raises(ValueError):
        validate_case_v2({**BASE, **patch})


@pytest.mark.parametrize(
    "patch",
    [{"cases": []}, {"cases": [BASE, BASE]}, {"schema_version": "v1"}, {"extra": False}],
)
def test_invalid_set(patch: dict) -> None:
    with pytest.raises(ValueError):
        validate_case_set_v2({**DOC, **patch})


def test_frozen_cases(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    cases = load_cases_v2(FILE, MANIFEST)
    assert cases == DOC["cases"]
    manifest = json.loads(MANIFEST.read_bytes())
    assert manifest["cases"] == len(cases) == 12
    assert manifest["categories"] == Counter(c["category"] for c in cases)
    canonical = json.dumps(sorted(cases, key=lambda c: c["id"]), sort_keys=True)
    assert hashlib.sha256(canonical.encode()).hexdigest() == manifest["case_set_sha256"]
    assert case_set_sha256(cases[::-1]) == manifest["case_set_sha256"] == FROZEN_CASE_SET_SHA256
    reordered = tmp_path / FILE.name
    reordered.write_text(json.dumps({**DOC, "cases": cases[::-1]}))
    with pytest.raises(ValueError, match="case_file_sha256"):
        load_cases_v2(reordered, MANIFEST)


@pytest.mark.parametrize("key", ["case_file_sha256", "case_set_sha256", "categories", "cases"])
def test_manifest_mismatch(tmp_path: Path, key: str) -> None:
    manifest = json.loads(MANIFEST.read_bytes())
    path = tmp_path / MANIFEST.name
    path.write_text(json.dumps({**manifest, key: "wrong"}))
    with pytest.raises(ValueError, match=key):
        load_cases_v2(FILE, path)


def test_changed_question_even_with_updated_raw_hash(tmp_path: Path) -> None:
    changed = tmp_path / FILE.name
    changed.write_text(FILE.read_text().replace("First get", "Skip"))
    manifest = json.loads(MANIFEST.read_bytes())
    manifest["case_file_sha256"] = hashlib.sha256(changed.read_bytes()).hexdigest()
    path = tmp_path / MANIFEST.name
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="case_set_sha256"):
        load_cases_v2(changed, path)
