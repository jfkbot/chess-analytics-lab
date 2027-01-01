"""Build a standalone Vega-Lite specification from a scored v2 holdout."""

from __future__ import annotations


def _chart(title, rows, mark, **encoding):
    return {
        "title": title,
        "data": {"values": rows},
        "mark": mark,
        "encoding": encoding,
    }


def _nominal(field, **options):
    return {"field": field, "type": "nominal", **options}


def _number(field, **options):
    return {"field": field, "type": "quantitative", **options}


def _accuracy():
    return _number("accuracy", axis={"format": "%"}, scale={"domain": [0, 1]})


def charts(scorecard: dict) -> dict:
    first = {}
    bands = []
    failures = []
    for config, arms in scorecard["arms"].items():
        model = scorecard["configurations"][config]
        for arm, passes in arms.items():
            main = passes[1]
            base = {"configuration": config, "arm": arm, **model}
            failures.extend(
                {**base, "failure": name, **row, "submitted": main["submitted"]}
                for name, row in main["failure_rates"].items()
                if row["rate"] is not None
            )
            if not main["complete"]:
                continue
            first[config, arm] = {
                **base,
                "accuracy": main["accuracy"],
                "lower": main["wilson_95"]["lower"],
                "upper": main["wilson_95"]["upper"],
                "gross_usd": main["gross_usd"],
            }
            if model["effort"] == "low":
                bands.extend(
                    {**base, "band": band, "accuracy": row["accuracy"]}
                    for band, row in main["bands"].items()
                )
    frontier = {(row["configuration"], row["arm"]) for row in scorecard["cost_accuracy_frontier"]}
    cost = [
        {**row, "frontier": key in frontier}
        for key, row in first.items()
        if row["gross_usd"] is not None
    ]
    matched = []
    for name, match in scorecard["price_matches"].items():
        group = [name, *match["closed_models"]]
        if not match["closed_models"] or not all(
            (f"{key}/low", "no_engine") in first for key in group
        ):
            continue
        matched.extend({**first[f"{key}/low", "no_engine"], "matched_to": name} for key in group)
    effort = [row for row in first.values() if row["catalog_id"] == "openai/gpt-6-luna:batch"]
    slopes = [
        row
        for (config, _), row in first.items()
        if row["effort"] == "low"
        and all(
            (config, side) in first
            for side in (
                "no_engine",
                "with_engine",
            )
        )
    ]
    cost_axis = _number("gross_usd", title="First-pass gross spend (USD)")
    arm = _nominal("arm", sort=["no_engine", "with_engine"])
    model = _nominal("catalog_id", title="Model")
    return {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "title": f"Move-quality v2 · {scorecard['kind']} · {scorecard['scope']}",
        "vconcat": [
            {
                "title": "Cost and accuracy",
                "data": {"values": cost},
                "layer": [
                    {
                        "mark": {"type": "rule", "opacity": 0.45},
                        "encoding": {
                            "x": cost_axis,
                            "y": _number("lower", title="Accuracy", axis={"format": "%"}),
                            "y2": {"field": "upper"},
                            "color": arm,
                        },
                    },
                    {
                        "mark": {"type": "point", "filled": True, "tooltip": True},
                        "encoding": {
                            "x": cost_axis,
                            "y": _accuracy(),
                            "color": arm,
                            "shape": _nominal("frontier", title="Pareto frontier"),
                        },
                    },
                ],
            },
            _chart(
                "Accuracy by difficulty band",
                bands,
                {"type": "rect", "tooltip": True},
                x=_nominal("band", title="Band"),
                y=model,
                column=_nominal("tier"),
                row=arm,
                color=_number("accuracy", legend={"format": "%"}, scale={"domain": [0, 1]}),
            ),
            _chart(
                "Open and closed models at matched prices",
                matched,
                {"type": "point", "filled": True, "tooltip": True},
                x=_accuracy(),
                y=model,
                row=_nominal("matched_to", title="Open model"),
            ),
            _chart(
                "Luna reasoning effort",
                effort,
                {"type": "line", "point": True, "tooltip": True},
                x=_nominal("effort", sort=["low", "medium", "high"]),
                y=_accuracy(),
                color=arm,
            ),
            _chart(
                "Engine lift by tier · Google arms use different transports",
                slopes,
                {"type": "line", "point": True, "tooltip": True},
                x=arm,
                y=_accuracy(),
                column=_nominal("tier"),
                color=model,
            ),
            _chart(
                "Reliability by submitted case",
                failures,
                {"type": "bar", "tooltip": True},
                x=_number("rate", axis={"format": "%"}),
                y=_nominal("failure"),
                row=_nominal("configuration"),
                column=arm,
            ),
        ],
    }
