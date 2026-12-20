"""Reuse the analyst workflow parser and the shared manual dispatch safeguards."""

import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/coach-live-eval.yml").read_text()
CONTRACT = runpy.run_path(str(ROOT / "tests/test_live_eval_workflow.py"))


def check_workflow(text):
    document = CONTRACT["parse_workflow"](text)
    (job,) = document["jobs"].values()
    problems = []
    for check in ("trigger", "permissions", "concurrency", "pins"):
        CONTRACT["_check_" + check](document, problems)
    for check in ("environment", "credentials", "run_scripts", "ref_guard"):
        CONTRACT["_check_" + check](job, problems)
    CONTRACT["_check_secret"](text, job, problems)
    assert problems == []
    inputs = document["on"]["workflow_dispatch"]["inputs"]
    cap = inputs["max_run_usd"]
    assert cap["type"] == "string" and cap["required"] is True and "default" not in cap
    ack = inputs["acknowledge_personal_account"]
    assert ack["type"] == "boolean" and ack["required"] is True and ack["default"] is False
    assert inputs["model"]["default"] == "grok-4.7"
    assert inputs["model"]["options"] == ["gpt-6-luna", "gpt-6-sol", "grok-4.7"]
    guard, *_, dry, run, upload = job["steps"]
    assert guard["name"] == "Refuse a ref other than main"
    assert '"$COACH_ACKNOWLEDGE" != "true"' in dry["run"] and "--dry-run" in dry["run"]
    assert "scripts/run_coach_live_eval.py" in run["run"]
    assert '--max-run-usd "$COACH_MAX_RUN_USD"' in run["run"]
    assert "--mode live" in run["run"]
    assert "--acknowledge-personal-account" in run["run"]
    assert "--project work/coach-eval-project/project" in run["run"]
    assert "--tool-backend recorded" not in run["run"]
    assert "--output-dir work/coach-eval" in run["run"]
    assert "stage_live_fixture" in WORKFLOW
    assert "CHESSLAB_XAI_API_KEY is empty" in run["run"]
    assert "CHESSLAB_OPENAI_API_KEY is empty" in run["run"]
    assert upload["uses"].startswith("actions/upload-artifact@") and upload["if"] == "always()"
    assert upload["with"]["path"] == "work/coach-eval/" and upload["with"]["if-no-files-found"]


def test_manual_dispatch():
    check_workflow(WORKFLOW)


@pytest.mark.parametrize(
    "old,new",
    [
        ("on:\n", "on:\n  push:\n"),
        ("contents: read", "contents: write"),
        ("secrets.CHESSLAB_XAI_API_KEY", "secrets.OTHER"),
        ("type: string", 'type: string\n        default: "5"'),
        ("refs/heads/main", "refs/heads/test"),
        ("actions/checkout@", "actions/checkout@v"),
    ],
)
def test_reject_weakened_workflow(old, new):
    with pytest.raises(AssertionError):
        check_workflow(WORKFLOW.replace(old, new, 1))
