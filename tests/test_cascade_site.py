"""Static cascade publication checks against the offline replay."""

import importlib.util
import re
from pathlib import Path

import pytest

from chess_analytics import cascade_report

pytest.importorskip("markdown", reason="Documentation build uses the optional docs extra")
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("docs_site", ROOT / "scripts/build_docs_site.py")
site = importlib.util.module_from_spec(spec)
spec.loader.exec_module(site)


@pytest.fixture(scope="module")
def published(tmp_path_factory):
    output = tmp_path_factory.mktemp("cascade-site") / "output"
    manifest = site.build(ROOT, output)
    page = (output / "comparison.html").read_text()
    start = page.index('<section id="local-frontier-cascade"')
    assert (
        page.index('id="routing-data"')
        < page.index("</section>", page.index('id="routing-data"'))
        < start
    )
    section = page[start : page.index("</section>", start)]
    return output, manifest, section


def test_cascade_sweep_matches_replay(published):
    _, manifest, section = published
    report = cascade_report.generate(ROOT)
    assert '<h2 id="cascade-heading">Local vs frontier cascade</h2>' in section
    assert (
        '<div class="scroll" tabindex="0" role="region" aria-labelledby="cascade-sweep-heading">'
        in section
    )
    assert '<div id="cascade-picker" hidden>' in section
    assert "<svg" in section and "Cascade Pareto scatter" in section
    assert 'class="cascade-mark reference"' in section
    assert not re.search(r"#[0-9a-f]{3,8}\b|\brgba?\(", section, re.IGNORECASE)
    thresholds = [
        threshold
        for group in re.findall(r'data-thresholds="([^"]+)"', section)
        for threshold in group.split()
    ]
    points = report["sweep"]
    assert sorted(thresholds) == [f"{point['threshold']:.2f}" for point in points]
    for point in points:
        threshold = f"{point['threshold']:.2f}"
        assert f'<option value="{threshold}"' in section
        row = re.search(rf'<tr id="cascade-row-{re.escape(threshold)}">(.*?)</tr>', section, re.S)
        assert row
        scores = [
            f"{point[key]['passed']}/{point[key]['total']}"
            for key in ("overall", "answerable", "boundary")
        ]
        pareto = "yes" if point["threshold"] <= 0.50 else "no"
        assert point["pareto_optimal"] is (pareto == "yes")
        assert re.findall(r"<td>([^<]+)</td>", row[1]) == [
            *scores,
            f"${point['gross_usd_per_1000']:.8f}",
            f"{point['tiers']['tier1']['fraction']:.3%}",
            f"{point['escalation_rate']:.3%}",
            f"{point['mean_latency_seconds']:.3f}",
            pareto,
        ]
    assert "Pareto thresholds 0.40–0.50" in section
    assert "31/32 passed" in section and "30/32" in section
    assert "$0.01856531 per 1,000" in section and "$0.07582188 per 1,000" in section
    assert "1.01 (all-frontier)" in section

    provenance = report["provenance"]
    for label in (
        "replay",
        "synthetic_live_eval_100",
        "historical_m8",
        provenance["sweep_accuracy"],
        provenance["rubric"],
        provenance["case_file"],
        provenance["case_sha256"],
    ):
        assert label in section
    assert manifest["sources"][provenance["case_file"]] == provenance["case_sha256"]
    for tier in (provenance["tier1"], provenance["tier2"]):
        for key in ("kind", "scoring_dataset", "dataset_id", "file", "sha256"):
            assert str(tier[key]) in section
        assert manifest["sources"][tier["file"]] == tier["sha256"]


def test_cascade_build_is_deterministic(published, tmp_path):
    first, manifest, _ = published
    second = tmp_path / "second"
    assert site.build(ROOT, second) == manifest
    assert (first / "comparison.html").read_bytes() == (second / "comparison.html").read_bytes()
