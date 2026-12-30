"""Run locally: streamlit run src/chess_analytics/dashboard/dashboard.py."""

import json
import logging
import os
from pathlib import Path

import duckdb
import streamlit as st  # pyright: ignore[reportMissingImports]

from chess_analytics.analyst.core import execute_plan, replay
from chess_analytics.dashboard.analysis import (
    BUCKETS,
    clock_analysis,
    coverage,
    current_snapshot_with_manifest,
    dashboard_mart,
    opening_catalog,
    opening_comparison,
)

PROJECT = Path(os.environ.get("CHESSLAB_PROJECT", Path(__file__).resolve().parents[3])).resolve()
st.set_page_config(page_title="Chess Analytics Lab", layout="wide")
st.title("Chess Analytics Lab")


# Key by project and publication ID. The checked path and manifest belong to this rerun.
@st.cache_data(show_spinner=False)
def load_coverage(project, snapshot_id, _snapshot, _manifest):
    return coverage(project, _snapshot, manifest=_manifest)


@st.cache_data(show_spinner=False)
def load_catalog(project, snapshot_id, _snapshot, _manifest, mart):
    return opening_catalog(project, _snapshot, manifest=_manifest, mart=mart)


@st.cache_data(show_spinner=False)
def load_clocks(project, snapshot_id, _snapshot, _manifest, mart):
    return clock_analysis(project, _snapshot, manifest=_manifest, mart=mart)


@st.cache_data(show_spinner="Comparing openings…", max_entries=64)
def load_comparison(project, snapshot_id, _snapshot, _manifest, mart, color, band, base, increment):
    return opening_comparison(
        project,
        _snapshot,
        color=color,
        rating_min=band[0],
        rating_max_exclusive=band[1],
        base_seconds=base,
        increment_seconds=increment,
        manifest=_manifest,
        mart=mart,
    )


def load_view(loader, *filters, moves=False):
    # A publication or rollback changes the cache key even on the same snapshot.
    mart = dashboard_mart(PROJECT, snapshot, manifest, moves=moves)
    args = PROJECT, snapshot.name, snapshot, manifest
    if mart:
        try:
            return loader(*args, mart, *filters), "dbt mart"
        except duckdb.Error:
            logging.warning("Dashboard mart query failed. Using the analytical snapshot.")
    return loader(*args, None, *filters), "analytical snapshot"


try:
    snapshot, manifest = current_snapshot_with_manifest(PROJECT)
    cover = load_coverage(PROJECT, snapshot.name, snapshot, manifest)
except (OSError, ValueError) as exc:
    st.error(f"Checked analytical snapshot unavailable: {exc}")
    st.stop()

date = cover["observed_dates"]
fixture = cover["source_kind"] == "synthetic_test_fixture"
st.caption(
    f"Snapshot {snapshot.name} · observed UTC {date['first_utc_date']} to "
    f"{date['last_utc_date']} · "
    f"{'synthetic test fixture' if fixture else 'ordered archive prefix; partial source'} · "
    f"{cover['source_counts']['accepted']:,} accepted games · "
    f"{cover['selection']['selected_games']:,} selected move games"
)
if fixture:
    st.warning("Synthetic games for demonstration only. These are not observations of players.")
page = st.sidebar.radio(
    "View",
    [
        "Overview and coverage",
        "Opening comparisons",
        "Clock pressure",
        "Data quality",
        "AI analyst",
        "Evaluation results",
    ],
)

if page == "Overview and coverage":
    catalog, source = load_view(load_catalog)
    st.subheader("Observed games and openings")
    st.metric("Complete PGNs", f"{cover['source_counts']['seen']:,}")
    st.metric("Accepted games", f"{cover['source_counts']['accepted']:,}")
    st.metric("Known-opening eligible games", f"{catalog[0]['denominator'] if catalog else 0:,}")
    st.bar_chart({row["family"]: row["value"] for row in catalog})
    st.caption(
        f"Opening shares from the {source} use known-opening completed eligible games. "
        "Source tags only."
    )
    if fixture:
        st.info("The opening counts are hand-checkable fixture values, not population estimates.")
    else:
        st.warning("This ordered prefix covers only its observed dates, not a whole month.")
elif page == "Opening comparisons":
    st.subheader("Opening score comparison")
    color = st.selectbox("Player color", ["black", "white"])
    band = st.selectbox("Rating band", [(1400, 1600), (1200, 1400), (1600, 1800)])
    base = st.selectbox("Exact base seconds", [60, 180, 300])
    increment = st.selectbox("Exact increment seconds", [0, 2, 3])
    comp, source = load_view(load_comparison, color, band, base, increment)
    for family, result in comp["families"].items():
        raw = result["raw"]
        st.write(
            f"**{family}**: {raw['wins']} wins, {raw['draws']} draws, "
            f"{raw['losses']} losses / {raw['eligible_player_games']} games; "
            f"score rate {raw['score_rate']:.1%}"
            if raw["score_rate"] is not None
            else f"**{family}**: no eligible games"
        )
        if result["low_support"]:
            st.warning(f"{family}: fewer than 100 games; low support.")
        st.write(
            "Adjusted score rate and player-cluster interval:",
            result["adjusted_score_rate"],
            result["adjusted_95pct_cluster_bootstrap_interval"],
        )
    st.caption(
        f"Raw scores from the {source}. Common opponent-rating-difference weights. "
        "Observed association only."
    )
    st.json(comp["filters"])
elif page == "Clock pressure":
    try:
        clocks, source = load_view(load_clocks, moves=True)
    except (OSError, ValueError) as exc:
        st.error(f"Checked analytical snapshot unavailable: {exc}")
        st.stop()
    st.subheader("Exploratory >=200 cp deterioration proxy")
    selected = st.selectbox("Pre-turn clock bucket", BUCKETS)
    row = next(x for x in clocks["buckets"] if x["bucket"] == selected)
    st.write(
        f"{row['proxy_errors']:,} proxy errors / {row['evaluable_moves']:,} "
        f"evaluable moves = {row['error_proxy_rate']:.1%}"
        if row["error_proxy_rate"] is not None
        else "No evaluable moves"
    )
    if row["eligible_moves"]:
        st.write(
            f"Evaluation coverage: {row['evaluable_moves']:,} / {row['eligible_moves']:,} "
            f"eligible moves = {row['evaluation_coverage']:.1%}"
        )
    else:
        st.write("Evaluation coverage: no eligible moves in this bucket")
    st.dataframe([r for r in clocks["strata"] if r["bucket"] == selected], hide_index=True)
    st.warning(
        f"Clock counts from the {source}. Sparse, selected evaluations cannot establish causation."
    )
elif page == "Data quality":
    st.json(cover)
    st.write("Missingness and partial-source status are recorded in the published manifests.")
elif page == "AI analyst":
    st.subheader("Checked analyst — offline")
    mode = st.radio("Input mode", ["Fixture replay", "Typed plan"])
    if mode == "Fixture replay":
        paths = sorted((PROJECT / "evals/replay_plans").glob("*.json"))
        selected_plan = st.selectbox("Recorded fixture plan", paths, format_func=lambda p: p.stem)
        record = json.loads(selected_plan.read_text())
        st.write(record["question"])
        if st.button("Run replay"):
            st.json(replay(PROJECT, record["question"], selected_plan))
    else:
        question = st.text_input("Question", "What share of games used the Sicilian Defense tag?")
        default = {
            "status": "answered",
            "interpretation": "descriptive_observed_prefix",
            "actions": [
                {
                    "tool": "query_metric",
                    "args": {
                        "metric_id": "opening_usage",
                        "filters": {"family": "Sicilian Defense"},
                    },
                }
            ],
        }
        plan_text = st.text_area(
            "Typed reviewed-tool plan (JSON)", json.dumps(default, indent=2), height=180
        )
        if st.button("Run typed plan"):
            try:
                st.json(execute_plan(PROJECT, question, json.loads(plan_text)))
            except (ValueError, OSError) as exc:
                st.error(str(exc))
    st.caption("Evidence IDs refer to this snapshot. Fixture plans are not model responses.")
    st.info(
        "Live provider calls remain disabled pending personal configuration and a spending cap."
    )
else:
    if fixture:
        path = PROJECT / "reports/portfolio-demo.json"
        if path.exists():
            demo = json.loads(path.read_text())
            st.subheader("Synthetic fixture replay")
            st.json(demo["analyst"])
        st.caption("This panel contains fixture plans and checked values, not model responses.")
    st.subheader("Historical evaluation evidence")
    path = PROJECT / "reports/M5-both-harness.json"
    if path.exists():
        report = json.loads(path.read_text())
        st.metric("Fixture replay checks passed", f"{report['passed']} / {report['total']}")
        st.dataframe(
            [{"category": key, **value} for key, value in report["category"].items()],
            hide_index=True,
        )
        st.caption(f"Case set SHA256: {report['case_set_sha256']}")
    st.caption("M5 is a replay/scorer harness check, not model accuracy.")
    checkpoint = PROJECT / "reports/M7-December-Sol-v12-checkpoint.json"
    if checkpoint.exists():
        live = json.loads(checkpoint.read_text())
        st.metric("M7 frozen live cases", "/".join(str(n) for n in live["scored_per_repeat"]))
        st.caption(
            f"Three repetitions of the same 50-case December 1 prefix holdout; "
            f"{live['gross_cost_usd']:.6f} USD gross for the complete runs. "
            "Earlier stopped and failed runs are retained in docs/M7-DECEMBER.md. "
            "This is a fixed-case checkpoint, not population accuracy."
        )
