"""Build a credential-free, allowlisted static documentation site from tracked sources."""

import argparse
import csv
import gzip
import hashlib
import html
import json
import math
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from decimal import Decimal
from functools import partial
from html.parser import HTMLParser
from itertools import combinations, pairwise
from pathlib import Path
from random import Random
from typing import NamedTuple
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

import chess
import chess.svg
import markdown
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from chess_analytics import cascade_report, opening_explorer
from chess_analytics.analyst import move_quality as mq
from chess_analytics.analyst.live_stats import exact_sign_test, wilson_interval
from chess_analytics.analyst.move_quality_live import _compare_cp_loss, _comparisons
from chess_analytics.dashboard_export import CUBE, EXTRACT, export_dashboard
from chess_analytics.eval_report import build_page, discover_receipts, load_cases
from chess_analytics.retrieval import (
    build_index,
    check_ablation_gate,
    connect,
    evaluate_benchmark,
    load_qrels,
)
from chess_analytics.trace import Span, read_trace_jsonl, summarize_trace, validate_trace

TEMPLATES = Path(__file__).resolve().parent / "templates"
ENV = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=False, undefined=StrictUndefined)


def render(template_name: str, **context: object) -> str:
    text = ENV.get_template(template_name).render(**context)
    return text[:-1] if text.endswith("\n") else text


REPO_URL = "https://github.com/jfkbot/chess-analytics-lab/blob/main/"
SITE_URL = "https://jfkbot.github.io/chess-analytics-lab/"
RETRIEVAL_QRELS = Path("evals/retrieval/qrels_v1.json")
MOVE_QUALITY_RECEIPT = Path("reports/move-quality-full-v1.json.gz")
MOVE_QUALITY_SHA256 = "7b807da39a00fa8536f9f53889b91f585eb8dc31e912e5132457f37469488822"
MOVE_QUALITY_DOC = "MOVE_QUALITY_RESULTS.md"
PAGES = {
    "HOME.md": "index.html",
    "CLASSIFIER_COMPARISON.md": "comparison.html",
    "ARCHITECTURE.md": "architecture.html",
    "METRICS.md": "metrics.html",
    "DATA_DICTIONARY.md": "metrics.html",
    "DEMO.md": "demo.html",
    "GAME_IMPORT.md": "import-games.html",
    "TRANSPOSITIONS.md": "transpositions.html",
    "TRANSPOSITION_LEARNING.md": "opening-learning.html",
    MOVE_QUALITY_DOC: "move-quality.html",
}
REPORTS = (
    "decisions-development.json",
    "decisions-historical-test.json",
    "decisions-historical-e2e.json",
    "decisions-fresh-pass-1.json",
    "decisions-fresh-pass-2.json",
    "decisions-fresh-pass-3.json",
    "decisions-fresh-rules.json",
    "decisions-development-policy.json",
    "decisions-checkpoint.json",
    "M8-routing-rules-test.json",
    "M8-jev-pass-1.json",
    "M8-jev-pass-2.json",
    "M8-analyst-pass-1.json",
    "M8-e2e-checkpoint.json",
)
ASSETS = {
    "dashboard-core.mjs": "site/assets/dashboard-core.mjs",
    "dashboard-ui.mjs": "site/assets/dashboard-ui.mjs",
    "dashboard.css": "site/assets/dashboard.css",
    "game-import-core.mjs": "site/assets/game-import-core.mjs",
    "game-import-worker.mjs": "site/assets/game-import-worker.mjs",
    "game-import-ui.js": "site/assets/game-import-ui.js",
    "vendor/chess-1.4.0.mjs": "site/assets/vendor/chess-1.4.0.mjs",
    "vendor/LICENSE.chess-js.txt": "site/assets/vendor/LICENSE.chess-js.txt",
    "vendor/chess-js-provenance.json": "site/assets/vendor/chess-js-provenance.json",
    "import-example.pgn": "tests/fixtures/imports/authored-games.pgn",
    "site.css": "site/assets/site.css",
    "site.js": "site/assets/site.js",
    "opening-explorer.mjs": "site/assets/opening-explorer.mjs",
    "opening-explorer.css": "site/assets/opening-explorer.css",
    "position-explorer.js": "site/assets/position-explorer.js",
    "position-charts.js": "site/assets/position-charts.js",
    "favicon.svg": "site/assets/favicon.svg",
    "social-preview.png": "site/assets/social-preview.png",
    "demo-overview.png": "site/assets/demo-overview.png",
    "demo-analyst.png": "site/assets/demo-analyst.png",
    "fonts/inter-latin-wght-normal.woff2": (
        "src/chess_analytics/dashboard/static/fonts/inter-latin-wght-normal.woff2"
    ),
    "fonts/LICENSE.inter.txt": "src/chess_analytics/dashboard/static/fonts/LICENSE.inter.txt",
    "fonts/provenance.json": "site/assets/fonts/provenance.json",
}
PRIMARY_NAV = (
    ("Home", "index.html"),
    ("Dashboard", "dashboard.html"),
    ("Architecture", "architecture.html"),
    ("AI analysis", "comparison.html"),
    ("Portfolio", "portfolio.html"),
)
MORE_NAV = (
    ("Analyze games", "import-games.html"),
    ("Transpositions", "transpositions.html"),
    ("Opening explorer", "opening-explorer.html"),
    ("Opening learning", "opening-learning.html"),
    ("Metrics & data", "metrics.html"),
    ("Run the demo", "demo.html"),
    ("Live model evaluation", "live-eval.html"),
    ("Live move-quality evaluation", "move-quality.html"),
    ("Trace Explorer", "trace-explorer.html"),
    ("Retrieval benchmark", "retrieval.html"),
)


# Presentation aliases keyed by the full source label so changed Mermaid copy
# falls back to that copy instead of silently retaining an obsolete description.
PORTFOLIO_STAGES = {
    "Lichess archive / synthetic PGN": ("Source PGN", "Lichess archives or synthetic games"),
    "ingest: caps, parse, dedup, quarantine": ("Ingest", "Cap, parse, deduplicate, quarantine"),
    "warehouse: immutable DuckDB / Parquet": (
        "Warehouse snapshots",
        "Immutable DuckDB + Parquet",
    ),
    "dbt marts + MetricFlow": ("dbt marts + MetricFlow", "Contracts and governed metrics"),
    "corpus: sampled moves, openings, clock": ("Corpus", "Sampled moves, openings, clocks"),
    "Streamlit / Pages extract": ("Streamlit + Pages", "Dashboards and static extracts"),
    "analyst + coach tools": ("Analyst + coach tools", "Checked analytics and coach tools"),
    "offline gate + live-eval receipts": (
        "Evals + receipts",
        "Offline gate and live-eval evidence",
    ),
}


def portfolio_architecture(match):
    """Render source nodes and edges as compact, responsive stages."""
    source = html.unescape(match[1])
    labels = dict(re.findall(r"^\s*(\w+)\[([^\]]+)\]", source, re.MULTILINE))
    edges = []
    for line in source.splitlines():
        if "-->" in line:
            chain = [node.strip() for node in line.split("-->")]
            edges.extend(pairwise(chain))
    for start, end in edges:
        labels.setdefault(start, start)
        labels.setdefault(end, end)
    stages = []
    for index, (key, label) in enumerate(labels.items(), 1):
        incoming = [start for start, end in edges if end == key]
        title, description = PORTFOLIO_STAGES.get(label, (label, label))
        next_key = list(labels)[index] if index < len(labels) else None
        stages.append(
            {
                "key": html.escape(key, quote=True),
                "label": html.escape(title),
                "description": html.escape(description),
                "number": f"{index:02}",
                "incoming": html.escape(", ".join(labels[node] for node in incoming)),
                "connect_next": (key, next_key) in edges,
            }
        )
    return render("portfolio_architecture.html.j2", stages=stages)


def portfolio_timeline(heading, body):
    """Render the maintained Feature timeline table as a static milestone rail."""
    table = re.search(r"<table>.*?</table>", body, flags=re.DOTALL)
    if table is None:
        raise ValueError("Feature timeline requires a Markdown table")
    items = []
    for row in re.findall(r"<tr>(.*?)</tr>", table.group(0), flags=re.DOTALL):
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, flags=re.DOTALL)
        if len(cells) != 3:
            raise ValueError("Feature timeline rows must contain Stage, Milestone, and Outcome")
        stage, title, outcome = (cell.strip() for cell in cells)
        if stage in {"When", "Stage"}:
            continue
        items.append(
            {
                "stage": html.escape(html.unescape(re.sub(r"<[^>]+>", "", stage))),
                "title": html.escape(html.unescape(re.sub(r"<[^>]+>", "", title))),
                "outcome": outcome,
            }
        )
    if not items:
        raise ValueError("Feature timeline table has no milestone rows")
    sources = ""
    source_match = re.search(r'<div class="portfolio-sources">.*?</div>', body, flags=re.DOTALL)
    if source_match:
        sources = source_match.group(0)
    return render(
        "portfolio_timeline.html.j2",
        heading=heading,
        items=items,
        sources=sources,
    )


def portfolio_page(content):
    """Add presentation to converted root Markdown without duplicating its copy."""
    content = re.sub(
        r'<pre><code class="language-mermaid">(.*?)</code></pre>',
        portfolio_architecture,
        content,
        flags=re.DOTALL,
    )

    def sources(match):
        # Keep punctuation and parenthetical notes attached to their source chip.
        chips = re.sub(
            r'(<a href="[^"]+">.*?</a>)(.*?)(?=,\s*<a |$)',
            r'<span class="portfolio-source">\1\2</span>',
            match[1].rstrip("."),
            flags=re.DOTALL,
        )
        chips = re.sub(r"</span>,\s*", "</span> ", chips)
        return (
            '<div class="portfolio-sources"><span class="portfolio-source-label">Where:</span>'
            + chips
            + "</div>"
        )

    content = re.sub(r"<p>Where:\s*(.*?)</p>", sources, content, flags=re.DOTALL)
    content = re.sub(
        r"<p>(<strong>Next\b.*?)</p>",
        r'<p class="portfolio-next">\1</p>',
        content,
        flags=re.DOTALL,
    )
    content = re.sub(
        r"<li>(<strong>Next\b.*?)</li>",
        r'<li class="portfolio-next">\1</li>',
        content,
        flags=re.DOTALL,
    )
    # The shell owns the title; keep the source title's anchor for incoming links.
    content = re.sub(
        r"<h2([^>]*)>(.*?)</h2>",
        r'<div class="portfolio-source-title"\1>\2</div>',
        content,
        count=1,
    )
    parts = re.split(r"(<h2\b[^>]*>.*?</h2>)", content, flags=re.DOTALL)
    intro = re.sub(r"<p>", '<p class="portfolio-lead">', parts[0], count=1)
    # Give the first sentence the lead role; preserve the rest, including the credit.
    intro = re.sub(
        r'(<p class="portfolio-lead">.*?\.)(\s+)(.*?)</p>',
        r'\1</p><p class="portfolio-summary">\3</p>',
        intro,
        count=1,
        flags=re.DOTALL,
    )
    cards = []
    architecture = ""
    timeline = ""
    for heading, body in zip(parts[1::2], parts[2::2], strict=True):
        title = re.sub(r"<[^>]+>", "", heading)
        if title == "Live":
            links = []
            for item in re.findall(r"<li>(.*?)</li>", body, re.DOTALL):
                label, url = item.rsplit(": ", 1)
                short_label = label.split(" (")[0]
                links.append(
                    '<a class="portfolio-live-pill" '
                    f'href="{html.escape(html.unescape(url.strip()), quote=True)}" '
                    f'title="{html.escape(label, quote=True)}">{short_label}'
                    '<span aria-hidden="true"> ↗</span></a>'
                )
            intro += (
                '<nav id="live" class="portfolio-live" aria-label="Live project links">'
                + "".join(links)
                + "</nav>"
            )
        elif title == "Architecture":
            architecture = (
                '<section class="portfolio-card portfolio-architecture">'
                + heading
                + body
                + "</section>"
            )
        elif title == "Feature timeline":
            timeline = portfolio_timeline(heading, body)
        else:
            wide = " portfolio-card-wide" if title in {"Decisions", "Run it locally"} else ""
            cards.append(f'<section class="portfolio-card{wide}">{heading}{body}</section>')
    return render(
        "portfolio.html.j2",
        intro=intro,
        architecture=architecture,
        timeline=timeline,
        cards="".join(cards),
    )


def digest(data):
    return hashlib.sha256(data).hexdigest()


NUMERIC_COLUMNS = {
    "Correct routes": "number",
    "Correct final answers": "number",
    "Gross API cost per run": "currency",
    "Gross total": "currency",
    "Accepted games": "number",
    "Retained games": "number",
    "Training games": "number",
}


def aligned_table(table):
    """Declare alignment by column; annotations cannot change a cell's role."""
    headers = re.findall(r"<th(?:\s[^>]*)?>(.*?)</th>", table, re.DOTALL)
    roles = [NUMERIC_COLUMNS.get(re.sub(r"<[^>]+>", "", h), "text") for h in headers]

    def row_layout(match):
        index = 0

        def cell_layout(cell):
            nonlocal index
            tag, attrs, value = cell.groups()
            role = roles[index] if index < len(roles) else "text"
            index += 1
            if tag == "th":
                attrs += ' scope="col"'
            if role != "text":
                attrs += ' class="number"'
            if role == "currency" and tag == "td":
                amount = re.fullmatch(r"\$(\d+(?:\.\d+)?)(?:\s*\((simulated)\))?", value.strip())
                if amount is None:
                    raise ValueError(f"Unrecognized currency cell: {value}")
                decimal = Decimal(amount[1])
                precision = max(9, len(amount[1].partition(".")[2]))
                value = f'<span class="cell-value">${decimal:.{precision}f}</span>'
                if amount[2]:
                    value += '<small class="cell-note">Simulated</small>'
            return f"<{tag}{attrs}>{value}</{tag}>"

        row = re.sub(r"<(th|td)([^>]*)>(.*?)</\1>", cell_layout, match[1], flags=re.DOTALL)
        return f"<tr>{row}</tr>"

    return re.sub(r"<tr>(.*?)</tr>", row_layout, table, flags=re.DOTALL)


def research_cards(content):
    """Present the maintained research comparison as readable source cards."""

    def replace(match):
        table = match.group(0)
        headers = re.findall(r"<th(?:\s[^>]*)?>(.*?)</th>", table, re.DOTALL)
        if headers != [
            "Primary source",
            "Finding relevant to the design",
            "Interpretation for this project",
        ]:
            return table
        cards = []
        for row in re.findall(r"<tr>(.*?)</tr>", table, re.DOTALL):
            cells = re.findall(r"<td(?:\s[^>]*)?>(.*?)</td>", row, re.DOTALL)
            if not cells:
                continue
            if len(cells) != 3:
                raise ValueError("Research comparison must contain three cells per source")
            source, finding, interpretation = cells
            cards.append(
                render(
                    "research_card.html.j2",
                    source=source,
                    finding=finding,
                    interpretation=interpretation,
                )
            )
        return render("research_cards.html.j2", cards="".join(cards))

    return re.sub(r"<table>.*?</table>", replace, content, flags=re.DOTALL)


def md(repo, name, *, after_summary=""):
    # The portfolio is maintained at the repository root, not duplicated in docs.
    source = repo / name if name == "PORTFOLIO.md" else repo / "docs" / name
    text = source.read_text()
    text = re.sub(r"^\*\*HTML version:\*\*.*\n", "", text, flags=re.MULTILINE)
    if name == MOVE_QUALITY_DOC:
        text = re.sub(r"^# [^\n]+\n", "", text, count=1)
        # The site uses the same SVGs inline so they inherit the report's font and colors.
        text = re.sub(rf"{MQ_CHARTS_BEGIN}.*?(?={MQ_SUMMARY_END})", "", text, flags=re.S)

    def link(match):
        label, dest = match.groups()
        parsed = urlsplit(dest)
        if parsed.scheme or dest.startswith("#"):
            return match.group(0)
        target = (source.parent / unquote(parsed.path)).resolve()
        if not target.is_relative_to(repo.resolve()) or not target.exists():
            raise ValueError(f"Missing or outside-repository Markdown target in {name}: {dest}")
        relative = target.relative_to(repo.resolve()).as_posix()
        page = PAGES.get(target.name) if target.parent == repo.resolve() / "docs" else None
        if relative == "reports/decisions-routing-comparison.html":
            page = "reports/decisions-routing-comparison.html"
        url = page or REPO_URL + relative
        if parsed.fragment:
            url += "#" + parsed.fragment
        return f"[{label}]({url})"

    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", link, text)
    engine = markdown.Markdown(extensions=["fenced_code", "tables", "toc"])
    content = engine.convert(text)
    if name == "TRANSPOSITION_LEARNING.md":
        content = research_cards(content)

    def table_layout(match):
        return render(
            "scroll_table.html.j2",
            table=aligned_table(match.group(0)),
            focusable=name == MOVE_QUALITY_DOC,
        )

    content = re.sub(r"<table>.*?</table>", table_layout, content, flags=re.DOTALL)
    content = re.sub(r"<(/?)h1([ >])", r"<\1h2\2", content)
    if name == "PORTFOLIO.md":
        return portfolio_page(content)
    toc = re.sub(r'^<div class="toc">\s*|\s*</div>\s*$', "", vars(engine)["toc"])
    toc_tokens = vars(engine)["toc_tokens"]
    contents = (
        render("toc.html.j2", toc=toc)
        if len(toc_tokens) > 1 or any(t["children"] for t in toc_tokens)
        else ""
    )
    if name == MOVE_QUALITY_DOC:
        findings, _, details = content.partition(MQ_SUMMARY_END)
        return render(
            "article.html.j2",
            contents="",
            content=(
                f'<section class="mq-findings" aria-labelledby="key-findings">{findings}</section>'
                + after_summary
                + contents
                + details
            ),
        )
    return render("article.html.j2", contents=contents, content=content)


def shell(title, active, intro, body, commit):
    canonical = SITE_URL + ("" if active == "index.html" else active)
    page_title = title if active == "index.html" else title + " · Chess Analytics Lab"
    return render(
        "shell.html.j2",
        description=html.escape(intro, quote=True),
        page_title=html.escape(page_title),
        og_title=html.escape(page_title, quote=True),
        heading=html.escape(title),
        intro=intro,
        canonical=canonical,
        active=active,
        commit=commit,
        primary_nav=PRIMARY_NAV,
        more_nav=MORE_NAV,
        more_current=any(path == active for _, path in MORE_NAV),
        body=body,
        site_url=SITE_URL,
        repo_url=REPO_URL,
    )


def architecture():
    stages = (
        (
            "ingest",
            "Bounded ingestion",
            "src/chess_analytics/ingest/pipeline.py",
            "Read a pinned archive or fixture; preserve exclusions, quarantine and source hashes.",
        ),
        (
            "publish",
            "Checked snapshots",
            "src/chess_analytics/warehouse/snapshots.py",
            "Validate immutable Parquet/DuckDB output before replacing its current pointer.",
        ),
        (
            "marts",
            "Optional marts",
            "src/chess_analytics/marts/pipeline.py",
            "Transform a copy through dbt; record lineage, validation and recovery.",
        ),
        (
            "metrics",
            "Opening & clock metrics",
            "src/chess_analytics/dashboard/analysis.py",
            "Apply explicit cohorts, denominators, missingness and observed-prefix caveats.",
        ),
        (
            "analyst",
            "Checked analyst",
            "src/chess_analytics/analyst/tools.py",
            "Allowlisted read-only actions compute values and bind evidence IDs to the snapshot.",
        ),
        (
            "evaluate",
            "Independent scoring",
            "src/chess_analytics/analyst/evaluation.py",
            "Compare responses with frozen references and retain failures, repetitions and costs.",
        ),
    )
    return render(
        "architecture.html.j2",
        repo_url=REPO_URL,
        stages=[
            {"key": key, "name": name, "name_lower": name.lower(), "path": path, "desc": desc}
            for key, name, path, desc in stages
        ],
    )


def opening_corpus(repo):
    report = json.loads((repo / "reports/opening-corpus.json").read_text())
    counts = report["counts"]
    sources = report["training_sources"]
    if sum(report["rating_bands"].values()) != counts["training_games"]:
        raise ValueError("opening corpus rating bands do not reconcile")
    if sum(source["games"] for source in sources) != counts["training_games"]:
        raise ValueError("opening corpus source summaries do not reconcile")
    public = sum(source["games"] for source in sources if source["cohort"] == "rated_public")
    stats = (
        ("Unique retained games", f"{counts['unique_retained_games']:,}", "Fixtures excluded"),
        (
            "Both players 1000+",
            f"{counts['both_at_least_1000']:,}",
            "Includes ratings exactly 1000",
        ),
        ("Opening corpus", f"{counts['training_games']:,}", "Completed games; at least ten moves"),
    )
    return render(
        "opening_corpus.html.j2",
        stats=stats,
        elite_games=f"{counts['elite_training_games']:,}",
        public_games=f"{public:,}",
        all_games=f"{counts['training_games']:,}",
        sources=sources,
    )


def validate_position(identifier, position, expected):
    key = position["position_key"]
    if not re.fullmatch(r"[0-9a-f]{24}", identifier) or digest(key.encode())[:24] != identifier:
        raise ValueError("Opening position identifier changed")
    board = chess.Board(key + " 0 1")
    if not board.is_valid() or board.turn != chess.WHITE:
        raise ValueError("Opening position is not a valid White decision")
    if " ".join(board.fen(en_passant="legal").split()[:4]) != key:
        raise ValueError("Opening position is not canonical")
    games = position["games"]
    if not 1 <= games <= expected or position["frequency"] != games / expected:
        raise ValueError("Opening position frequency does not reconcile")
    if not 0 <= position["acyclic_routes"] <= games:
        raise ValueError("Opening route count exceeds position games")
    if not 0 <= position["loop_prefix_games"] <= games:
        raise ValueError("Opening loop count exceeds position games")
    if not 0 <= position["next_move_games"] <= games:
        raise ValueError("Opening continuation denominator exceeds position games")
    acyclic = games - position["loop_prefix_games"]
    dominant = max((route["games"] for route in position["routes"]), default=0)
    alternative = 1 - dominant / acyclic if acyclic else None
    if (
        position["acyclic_games"] != acyclic
        or position["dominant_route_games"] != dominant
        or position["alternative_route_share"] != alternative
        or position["other_acyclic_route_games"]
        != acyclic - sum(route["games"] for route in position["routes"])
    ):
        raise ValueError("Opening alternative-route denominator differs")
    if not 0 <= position["other_acyclic_route_games"] <= acyclic:
        raise ValueError("Opening route remainder differs")
    for field in (
        "distinct_recorded_families",
        "distinct_recorded_ecos",
        "unknown_family_games",
        "white_g3_played_games",
    ):
        if not 0 <= position[field] <= games:
            raise ValueError("Opening label or g3 count exceeds games")
    for route in position["routes"]:
        replay = chess.Board()
        for uci in route["uci"].split():
            move = chess.Move.from_uci(uci)
            if move not in replay.legal_moves:
                raise ValueError("Opening route is illegal")
            replay.push(move)
        if " ".join(replay.fen(en_passant="legal").split()[:4]) != key:
            raise ValueError("Opening route endpoint differs")
        if route["share"] != route["games"] / games:
            raise ValueError("Opening route share differs")
    for move in position["continuations"]:
        parsed = chess.Move.from_uci(move["uci"])
        if parsed not in board.legal_moves or board.san(parsed) != move["san"]:
            raise ValueError("Opening continuation is illegal or mislabeled")
        if move["share_of_position_games"] != move["games"] / games:
            raise ValueError("Opening continuation share differs")


def validate_ranking(kind, ranking, view, expected, limit):
    ranked = [view["positions"][key] for key in ranking["ids"]]
    if len(ranked) > limit or len(set(ranking["ids"])) != len(ranked):
        raise ValueError("Opening ranking is unbounded or duplicated")
    if any(p["games"] < 2 or (kind == "transposing" and p["acyclic_routes"] < 2) for p in ranked):
        raise ValueError("Opening ranking contains an ineligible position")
    if [p["games"] for p in ranked] != sorted((p["games"] for p in ranked), reverse=True):
        raise ValueError("Opening ranking is not ordered by game frequency")
    c10, c20 = ranking["top_10_game_coverage"], ranking["top_20_game_coverage"]
    if not 0 <= c10 <= c20 <= expected:
        raise ValueError("Opening union coverage exceeds denominator")
    for count, rows in ((c10, ranked[:10]), (c20, ranked)):
        if rows and not max(p["games"] for p in rows) <= count <= sum(p["games"] for p in rows):
            raise ValueError("Opening union coverage is inconsistent")
    curve = ranking["coverage_curve"]
    if len(curve) != len(ranked):
        raise ValueError("Opening coverage curve length differs")
    previous = 0
    for n, (point, position) in enumerate(zip(curve, ranked, strict=True), 1):
        if (
            point["n"] != n
            or not previous <= point["games"] <= expected
            or point["additional_games"] != point["games"] - previous
            or not 0 <= point["additional_games"] <= position["games"]
            or point["share"] != point["games"] / expected
            or point["games"] < max(p["games"] for p in ranked[:n])
        ):
            raise ValueError("Opening coverage curve does not reconcile")
        previous = point["games"]
    if curve and (c10 != curve[min(10, len(curve)) - 1]["games"] or c20 != previous):
        raise ValueError("Opening coverage endpoints differ")


def checked_positions(repo):
    """Validate compact publication against its checked corpus and build receipt."""
    source = repo / "reports/opening-positions.json"
    if not source.is_file():
        raise ValueError(
            "reports/opening-positions.json is absent. Restore the pinned publication "
            "with scripts/materialize_opening_positions.py, or regenerate it from the "
            "local visit snapshot with scripts/summarize_opening_positions.py."
        )
    data = json.loads(source.read_text())
    corpus = json.loads((repo / "reports/opening-corpus.json").read_text())
    contract = json.loads((repo / "contracts/opening_positions.json").read_text())
    plan = json.loads((repo / "config/opening-positions.json").read_text())
    checkpoint = json.loads((repo / "reports/opening-positions-checkpoint.json").read_text())
    if data["kind"] != "observed_white_opening_positions" or data["plan"] != plan:
        raise ValueError("Opening position kind or plan changed")
    if data["corpus_snapshot_id"] != corpus["snapshot_id"]:
        raise ValueError("Opening position corpus identity changed")
    if data["training_sources"] != corpus["training_sources"]:
        raise ValueError("Opening position sources differ from checked corpus")
    if set(data["cohorts"]) != set(plan["cohorts"]):
        raise ValueError("Opening position cohorts differ from plan")
    for cohort, details in data["cohorts"].items():
        denominator = sum(s["games"] for s in corpus["training_sources"] if s["cohort"] == cohort)
        families = {row["family"]: row["games"] for row in details["opening_families"]}
        if details["denominator_games"] != denominator or sum(families.values()) != denominator:
            raise ValueError("Opening position denominator does not reconcile")
        for name, view in details["views"].items():
            lens = view.get("lens")
            expected = (
                view["denominator_games"]
                if lens
                else denominator
                if name == "all"
                else families[name]
            )
            if lens and (
                name not in {"d4-g3", "d4-g3-catalan", "d4-g3-kings-indian"}
                or not 1 <= expected <= denominator
                or view["family"] is not None
            ):
                raise ValueError("Opening lens definition or denominator differs")
            if lens and any(
                lens[field] != value for field, value in contract["public_lenses"][name].items()
            ):
                raise ValueError("Opening lens moves differ from contract")
            if view["denominator_games"] != expected:
                raise ValueError("Opening family denominator does not reconcile")
            for identifier, position in view["positions"].items():
                validate_position(identifier, position, expected)
            for kind, ranking in view["rankings"].items():
                validate_ranking(
                    kind, ranking, view, expected, plan["published_positions_per_view"]
                )
    for name, expected_hash in checkpoint["files"].items():
        # The receipt keeps the lock hash from publication. Later documentation
        # dependencies may edit uv.lock without regenerating the rankings.
        if name == "uv.lock":
            continue
        if digest((repo / name).read_bytes()) != expected_hash:
            raise ValueError("Opening position publication hash changed: " + name)
    return data


def opening_positions(repo, output, positions):
    directory = output / "assets/opening-positions"
    directory.mkdir()
    by_id = {
        identifier: position
        for cohort in positions["cohorts"].values()
        for view in cohort["views"].values()
        for identifier, position in view["positions"].items()
    }
    for identifier, position in by_id.items():
        board = chess.Board(position["position_key"] + " 0 1")
        (directory / (identifier + ".svg")).write_text(
            chess.svg.board(
                board, size=420, colors={"square light": "#eaf1eb", "square dark": "#789b8d"}
            )
        )
    shutil.copy2(repo / "reports/opening-positions.json", output / "assets/opening-positions.json")
    elite = positions["cohorts"]["elite_reference"]["views"]["all"]
    ranked = elite["rankings"]["transposing"]
    first = elite["positions"][ranked["ids"][0]]
    preview = []
    for index, key in enumerate(ranked["ids"], 1):
        position = elite["positions"][key]
        preview.append(
            {
                "index": index,
                "san": html.escape(position["routes"][0]["san"]),
                "games": f"{position['games']:,}",
                "frequency": f"{position['frequency']:.2%}",
                "routes": f"{position['acyclic_routes']:,}",
                "share": f"{position['alternative_route_share']:.2%}",
            }
        )
    coverage = ranked["top_20_game_coverage"]
    denominator = elite["denominator_games"]
    return render(
        "opening_positions.html.j2",
        repo_url=REPO_URL,
        preview=preview,
        denominator_games=f"{denominator:,}",
        public_games=f"{positions['cohorts']['rated_public']['denominator_games']:,}",
        coverage_games=f"{coverage:,}",
        coverage_share=f"{coverage / denominator:.1%}",
        first_id=first["id"],
        first_games=f"{first['games']:,}",
    )


def game_import(repo, output, positions):
    """Publish only checked public reference examples; imported records stay on the device."""
    vendor = repo / "site/assets/vendor"
    record = (vendor / "chess-js-provenance.json").read_bytes()
    if digest(record) != "959fb4b699ac88ed67f16bb793ba15ab081a024c43243eb27b05332ad640337c":
        raise ValueError("Vendored chess provenance changed")
    provenance = json.loads(record)
    if set(provenance["files"]) != {"chess-1.4.0.mjs", "LICENSE.chess-js.txt"}:
        raise ValueError("Unexpected vendored chess assets")
    for name, expected in provenance["files"].items():
        if digest((vendor / name).read_bytes()) != expected:
            raise ValueError("Vendored chess library hash changed")
    reference = {"corpus_snapshot_id": positions["corpus_snapshot_id"], "cohorts": {}}
    for name, cohort in positions["cohorts"].items():
        reference["cohorts"][name] = {
            "views": {
                key: {
                    "label": (
                        view["lens"]["label"]
                        if view.get("lens")
                        else "All openings"
                        if key == "all"
                        else key
                    ),
                    "rankings": {kind: rank["ids"] for kind, rank in view["rankings"].items()},
                    "positions": {
                        identifier: {
                            "position_key": position["position_key"],
                            "routes": [{"uci": route["uci"]} for route in position["routes"]],
                        }
                        for identifier, position in view["positions"].items()
                    },
                }
                for key, view in cohort["views"].items()
            }
        }
    pieces = output / "assets/pieces"
    pieces.mkdir()
    for symbol in "PNBRQKpnbrqk":
        name = ("w" if symbol.isupper() else "b") + symbol.upper() + ".svg"
        (pieces / name).write_text(chess.svg.piece(chess.Piece.from_symbol(symbol), size=45))
    example = {
        "name": "authored-games.pgn",
        "text": (repo / "tests/fixtures/imports/authored-games.pgn").read_text(),
    }
    encoded_reference = json.dumps(reference, separators=(",", ":")).replace("<", "\\u003c")
    encoded_example = json.dumps(example).replace("<", "\\u003c")
    return render(
        "game_import.html.j2",
        position_counts=range(1, 21),
        reference=encoded_reference,
        example=encoded_example,
    )


def transposition_example():
    """Replay two legal illustrative routes; retain full FEN and opening identity."""
    routes = []
    for name, line, moves in (
        ("Knight first", "1.d4 Nf6 2.c4 e6 3.Nf3 d5", "d4 Nf6 c4 e6 Nf3 d5"),
        ("Center first", "1.d4 d5 2.c4 e6 3.Nf3 Nf6", "d4 d5 c4 e6 Nf3 Nf6"),
    ):
        board = chess.Board()
        states = []
        for ply, san in enumerate([None, *moves.split()]):
            lastmove = board.push_san(san) if san is not None else None
            states.append(
                {
                    "ply": ply,
                    "san": san,
                    "full_fen": board.fen(),
                    "position_key": " ".join(board.fen(en_passant="legal").split()[:4]),
                    "to_move": "White" if board.turn == chess.WHITE else "Black",
                    "svg": chess.svg.board(
                        board,
                        lastmove=lastmove,
                        size=400,
                        colors={"square light": "#eaf1eb", "square dark": "#789b8d"},
                    ),
                }
            )
        routes.append({"name": name, "line": line, "states": states})
    if routes[0]["states"][-1]["position_key"] != routes[1]["states"][-1]["position_key"]:
        raise ValueError("Illustrative routes no longer transpose")
    return {"kind": "illustrative_legal_routes_not_observed_training_results", "routes": routes}


def scope_svg_ids(svg, scope):
    """Prefix fragment ids so each board resolves <use> targets inside itself.

    python-chess repeats the same piece ids on every board. A later board's
    href="#white-pawn" would otherwise bind to the first board, including one
    hidden with display:none, and the visible pieces would disappear.
    """
    identifiers = sorted(set(re.findall(r'\bid="([^"]+)"', svg)), key=len, reverse=True)
    for identifier in identifiers:
        scoped = f"{scope}-{identifier}"
        svg = svg.replace(f'id="{identifier}"', f'id="{scoped}"')
        svg = svg.replace(f'href="#{identifier}"', f'href="#{scoped}"')
        svg = svg.replace(f'xlink:href="#{identifier}"', f'xlink:href="#{scoped}"')
        svg = svg.replace(f"url(#{identifier})", f"url(#{scoped})")
    return svg


def opening_board_markup(example):
    """Embed every route and ply. The shared final position of route 0 stays visible."""
    frames = []
    for route_index, route in enumerate(example["routes"]):
        for state in route["states"]:
            scope = f"opening-{route_index}-{state['ply']}"
            svg = scope_svg_ids(state["svg"], scope)
            visible = route_index == 0 and state is route["states"][-1]
            hidden = "" if visible else " hidden"
            frames.append(
                f'<div class="opening-frame" data-route="{route_index}" '
                f'data-ply="{state["ply"]}"{hidden}>{svg}</div>'
            )
    return "".join(frames)


def opening_client_data(example):
    """State the widget still needs, without the SVG markup the page already contains."""
    payload = {
        "kind": example["kind"],
        "routes": [
            {
                "name": route["name"],
                "line": route["line"],
                "states": [
                    {key: value for key, value in state.items() if key != "svg"}
                    for state in route["states"]
                ],
            }
            for route in example["routes"]
        ],
    }
    return json.dumps(payload).replace("<", "\\u003c")


def transpositions():
    example = transposition_example()
    return render(
        "transpositions.html.j2",
        boards=opening_board_markup(example),
        data=opening_client_data(example),
    )


def routing(repo):
    records = {n: json.loads((repo / "reports" / n).read_text()) for n in REPORTS}
    for name, expected in records["decisions-checkpoint.json"]["files"].items():
        if digest((repo / "reports" / name).read_bytes()) != expected:
            raise ValueError("Frozen comparison report hash changed: " + name)
    old_manifest = json.loads((repo / "evals/cases/jev_routing_v1_manifest.json").read_text())
    old = repo / "evals/cases/jev_routing_v1.tsv"
    fresh_manifest = json.loads(
        (repo / "evals/cases/decisions_routing_v1_manifest.json").read_text()
    )
    fresh = repo / "evals/cases/decisions_routing_v1.json"
    for path, manifest in ((old, old_manifest), (fresh, fresh_manifest)):
        if digest(path.read_bytes()) != manifest["case_sha256"]:
            raise ValueError("Frozen route case hash changed")
    with old.open() as handle:
        historical = [r for r in csv.DictReader(handle, delimiter="\t") if r["split"] == "test"]
    cohorts = {"historical": historical, "fresh": json.loads(fresh.read_text())}
    data = {}
    for cohort, rows in cohorts.items():
        report = records[
            "decisions-historical-test.json"
            if cohort == "historical"
            else "decisions-fresh-pass-1.json"
        ]
        decisions = {r["id"]: r for r in report["predictions"]}
        rules_report = records[
            "M8-routing-rules-test.json" if cohort == "historical" else "decisions-fresh-rules.json"
        ]
        rules = {
            r["id"]: r["route"] for r in rules_report.get("scoring", rules_report)["predictions"]
        }
        jev = [
            {r["id"]: r["route"] for r in records[f"M8-jev-pass-{i}.json"]["predictions"]}
            for i in (1, 2)
        ]
        if set(decisions) != {r["id"] for r in rows}:
            raise ValueError("Comparison question identities differ")
        data[cohort] = [
            dict(
                id=r["id"],
                question=r["question"],
                expected=r["label"],
                rules=rules[r["id"]],
                jev1=jev[0].get(r["id"]) if cohort == "historical" else None,
                jev2=jev[1].get(r["id"]) if cohort == "historical" else None,
                decisions=decisions[r["id"]]["route"],
                probability=decisions[r["id"]]["probabilities"].get(decisions[r["id"]]["route"], 0),
            )
            for r in rows
        ]
    threshold = records["decisions-development-policy.json"]["threshold"]
    encoded = json.dumps(data).replace("<", "\\u003c")
    thresholds = [
        {"value": f"{value}", "label": f"{value:.2f}", "selected": value == threshold}
        for value in (0.0, 0.5, 0.7, 0.85, 0.95)
    ]
    return render(
        "routing.html.j2",
        threshold=f"{threshold:.2f}",
        thresholds=thresholds,
        encoded=encoded,
    )


def cascade(report: dict) -> str:
    points = report["sweep"]
    baseline = report["all_frontier"]
    cohorts = ("overall", "answerable", "boundary")
    tradeoffs = ("overall", "gross_usd_per_1000", "escalation_rate")
    frontier = [p for p in points if p["pareto_optimal"]]
    best = min(
        frontier,
        key=lambda p: (-p["overall"]["accuracy"], p["gross_usd_per_1000"], p["escalation_rate"]),
    )
    band = [
        f"{p['threshold']:.2f}" for p in frontier if all(p[key] == best[key] for key in tradeoffs)
    ]
    columns = {
        **{key: key.title() for key in cohorts},
        "cost": "Gross USD / 1,000",
        "tier1": "Tier 1 share",
        "escalation": "Tier 2 escalated",
        "latency": "Mean latency (s)",
        "pareto": "Pareto",
    }
    rows = []
    positions = defaultdict(list)
    for p in points:
        reference = p["threshold"] == baseline["threshold"]
        threshold = f"{p['threshold']:.2f}"
        cost, accuracy = p["gross_usd_per_1000"], p["overall"]["accuracy"]
        flag = "yes" if p["pareto_optimal"] else "no"
        cells = {key: f"{p[key]['passed']}/{p[key]['total']}" for key in cohorts}
        cells.update(
            cost=f"${cost:.8f}",
            tier1=f"{p['tiers']['tier1']['fraction']:.3%}",
            escalation=f"{p['escalation_rate']:.3%}",
            latency=f"{p['mean_latency_seconds']:.3f}",
            pareto=flag,
        )
        rows.append({"threshold": threshold, "reference": reference, "cells": cells})
        kind = "reference" if reference else "pareto" if p["pareto_optimal"] else "dominated"
        positions[cost, accuracy, kind].append(threshold)

    cost_steps = max(1, math.ceil(max(p["gross_usd_per_1000"] for p in points) / 0.02))
    accuracy_floor = min(39, int(min(p["overall"]["accuracy"] for p in points) * 40))

    def x(cost: float) -> str:
        return f"{62 + 330 * cost / (0.02 * cost_steps):.2f}"

    def y(accuracy: float) -> str:
        return f"{37 + 134 * (1 - accuracy) * 40 / (40 - accuracy_floor):.2f}"

    return render(
        "cascade.html.j2",
        kind=report["kind"],
        provenance=report["provenance"],
        rows=rows,
        columns=columns,
        selected=rows[points.index(best)],
        baseline=next(row for row in rows if row["reference"]),
        band=band[0] if len(band) == 1 else f"{band[0]}–{band[-1]}",
        x_ticks=[(x(i * 0.02), f"${i * 0.02:.2f}") for i in range(cost_steps + 1)],
        y_ticks=[(y(i / 40), f"{i * 2.5:g}%") for i in range(accuracy_floor, 41)],
        marks=[
            (x(cost), y(accuracy), kind, thresholds, f"{accuracy:.3%}", f"${cost:.8f}")
            for (cost, accuracy, kind), thresholds in positions.items()
        ],
    )


def definitions(repo):
    cards = []
    contract_files = (
        "game_draw_rate.json",
        "opening_usage.json",
        "opening_player_score.json",
        "opening_adjusted_score.json",
        "opening_positions.json",
        "imported_games.json",
        "clock_pressure_error_proxy.json",
        "evaluation_coverage.json",
    )
    for name in contract_files:
        obj = json.loads((repo / "contracts" / name).read_text())
        title = obj.get("id", name.removesuffix(".json"))
        cards.append(
            render(
                "contract_card.html.j2",
                repo_url=REPO_URL,
                name=name,
                title=html.escape(title),
                body=html.escape(json.dumps(obj, indent=2)),
            )
        )
    for name in ("tables.json", "m3_tables.json"):
        for key, fields in json.loads((repo / "contracts" / name).read_text()).items():
            if not isinstance(fields, dict):
                continue
            cards.append(
                render(
                    "schema_card.html.j2",
                    repo_url=REPO_URL,
                    name=name,
                    key=key,
                    fields=[
                        (html.escape(column), html.escape(kind)) for column, kind in fields.items()
                    ],
                )
            )
    return render("definitions.html.j2", count=len(cards), cards="".join(cards))


class SiteLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs = []
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key in ("href", "src") and value:
                self.refs.append(value)
            if key == "id" and value:
                self.ids.add(value)


def target_anchors(path, github=False):
    text = path.read_text()
    if path.suffix == ".md":
        text = markdown.markdown(text, extensions=["fenced_code", "tables", "toc"])
    parser = SiteLinks()
    parser.feed(text)
    if github and path.suffix == ".md":
        # GitHub removes punctuation from heading anchors; repeated headings get suffixes.
        used = set()
        for heading in re.findall(r"<h[1-6][^>]*>(.*?)</h[1-6]>", text, re.DOTALL):
            plain = html.unescape(re.sub(r"<[^>]+>", "", heading)).lower()
            slug = re.sub(r"[^\w\- ]", "", plain).replace(" ", "-")
            anchor, index = slug, 0
            while anchor in used:
                index += 1
                anchor = f"{slug}-{index}"
            used.add(anchor)
        return used | parser.ids
    return parser.ids


def validate_site(output, repo=None):
    checked = 0
    anchors = {}
    for path in output.rglob("*.html"):
        parser = SiteLinks()
        parser.feed(path.read_text())
        for ref in parser.refs:
            url = urlsplit(ref)
            github = repo is not None and ref.startswith(REPO_URL)
            if github and repo is not None:
                target = (repo / unquote(url.path.split("/blob/main/", 1)[1])).resolve()
                root = repo.resolve()
            elif ref.startswith(SITE_URL):
                relative = unquote(url.path.removeprefix("/chess-analytics-lab/"))
                target = (output / relative).resolve()
                root = output.resolve()
            elif not url.scheme and not url.netloc:
                target = (path.parent / unquote(url.path)).resolve() if url.path else path
                root = output.resolve()
            else:
                continue
            if not target.is_relative_to(root) or not target.exists():
                raise ValueError(f"Broken generated link in {path.name}: {ref}")
            if target.is_dir() and not github:
                target /= "index.html"
                if not target.exists():
                    raise ValueError(f"Broken generated link in {path.name}: {ref}")
            if url.fragment:
                fragment = unquote(url.fragment)
                line_anchor = re.fullmatch(r"L(\d+)(?:-L(\d+))?", fragment)
                if github and line_anchor:
                    start = int(line_anchor.group(1))
                    end = int(line_anchor.group(2) or start)
                    line_count = len(target.read_text().splitlines())
                    if not 1 <= start <= end <= line_count:
                        raise ValueError(f"Broken generated anchor in {path.name}: {ref}")
                else:
                    cache_key = (target, github)
                    if cache_key not in anchors:
                        anchors[cache_key] = target_anchors(target, github)
                    if fragment not in anchors[cache_key]:
                        raise ValueError(f"Broken generated anchor in {path.name}: {ref}")
            checked += 1
    return checked


def elite_compression_sparkline(series):
    """Plot Elite endpoint compression on a fixed 0–0.50 axis."""
    plies = [row["ply"] for row in series]
    values = [row["endpoint_compression"] for row in series]
    if plies != list(range(6, 21, 2)):
        raise ValueError("Elite compression plies differ from the published 6–20 series")
    if any(not isinstance(value, (int, float)) or not 0 <= value <= 0.5 for value in values):
        raise ValueError("Elite endpoint compression is outside the 0–0.50 axis")
    left, right, baseline, top = 8, 232, 88, 8
    step = (right - left) / (len(values) - 1)
    coords = []
    for index, value in enumerate(values):
        x = left + index * step
        y = baseline - (value / 0.5) * (baseline - top)
        coords.append((round(x, 2), round(y, 2)))
    peak = max(range(len(values)), key=lambda index: values[index])
    points = " ".join(f"{x:.2f},{y:.2f}" for x, y in coords)
    polygon = f"{points} {coords[-1][0]:.2f},{baseline:.2f} {coords[0][0]:.2f},{baseline:.2f}"
    label = (
        f"How much move orders converge in Elite games, from ply {plies[0]} to {plies[-1]}. "
        "At each ply (one side's move), the score is one minus the ratio of distinct "
        "positions to distinct move orders without repetitions. "
        f"The series is {', '.join(f'{value:.3f}' for value in values)}. "
        "The vertical axis runs from 0 to 0.50."
    )
    return {
        "points": points,
        "polygon": polygon,
        "peak_x": f"{coords[peak][0]:.2f}",
        "peak_y": f"{coords[peak][1]:.2f}",
        "label": label,
        "first_ply": plies[0],
        "last_ply": plies[-1],
    }


def historical_route_score(repo):
    """Return the Decisions classifier's score on the historical test questions."""
    checkpoint = json.loads((repo / "reports/decisions-checkpoint.json").read_text())
    runs = [
        item
        for item in checkpoint["runs"]
        if item["report"] == "decisions-historical-test.json" and item["split"] == "test"
    ]
    if len(runs) != 1:
        raise ValueError("Decisions historical test route score is missing")
    run = runs[0]
    report_path = repo / "reports" / run["report"]
    if digest(report_path.read_bytes()) != checkpoint["files"][run["report"]]:
        raise ValueError("Frozen comparison report hash changed: " + run["report"])
    scoring = json.loads(report_path.read_text())["scoring"]
    if scoring.get("kind") != "decisions_routing_scoring":
        raise ValueError("Decisions historical score is not a routing score")
    if (scoring["correct"], scoring["cases"]) != (run["correct"], run["cases"]):
        raise ValueError("Decisions historical route score does not reconcile")
    if not 0 <= scoring["correct"] <= scoring["cases"] or scoring["cases"] <= 0:
        raise ValueError("Decisions historical route score is outside its case count")
    return scoring["correct"], scoring["cases"]


def _count_pair(arm, passed_key, total_key):
    passed, total = arm[passed_key], arm[total_key]
    if isinstance(passed, bool) or isinstance(total, bool):
        raise ValueError("Final-answer counts must be integers")
    if not isinstance(passed, int) or not isinstance(total, int):
        raise ValueError("Final-answer counts must be integers")
    if total <= 0 or not 0 <= passed <= total:
        raise ValueError("Final-answer score is outside its case count")
    return passed, total


def retained_answer_accuracy(repo, arm_name="baseline"):
    """Return retained final-answer counts for one named arm."""
    checkpoint = json.loads((repo / "reports/decisions-checkpoint.json").read_text())
    comparison = checkpoint["retained_final_answer_comparison"]
    if comparison.get("source") != "M8-e2e-checkpoint.json":
        raise ValueError("Retained final-answer comparison source is missing")
    paired = json.loads((repo / "reports/M8-e2e-checkpoint.json").read_text())
    if paired["arms"] != comparison["arms"]:
        raise ValueError("Final-answer checkpoints do not reconcile")
    if arm_name not in comparison["arms"]:
        raise ValueError("Final-answer arm is missing: " + arm_name)
    arm = comparison["arms"][arm_name]
    answerable_passed, answerable_total = _count_pair(arm, "answerable_passed", "answerable_total")
    decline_passed, decline_total = _count_pair(arm, "boundary_passed", "boundary_total")
    labels = {
        "baseline": "direct analyst (baseline)",
        "gated": "Jev gate (gated)",
    }
    if arm_name not in labels:
        raise ValueError("Final-answer arm is missing: " + arm_name)
    return {
        "arm": arm_name,
        "arm_label": labels[arm_name],
        "answerable_passed": answerable_passed,
        "answerable_total": answerable_total,
        "decline_passed": decline_passed,
        "decline_total": decline_total,
        "answer_total": answerable_total + decline_total,
    }


def homepage_preview(repo, positions):
    """Four homepage cards. Counts come from checked reports, not from literals."""
    corpus = json.loads((repo / "reports/opening-corpus.json").read_text())["counts"]
    elite = positions["cohorts"]["elite_reference"]
    view = elite["views"]["all"]
    if "transposing_positions" not in view or view["denominator_games"] <= 0:
        raise ValueError("Elite all-view transposition count is missing")
    if view["transposing_positions"] > view["denominator_games"]:
        raise ValueError("Elite transposing positions exceed the Elite denominator")
    correct, cases = historical_route_score(repo)
    answers = retained_answer_accuracy(repo)
    return render(
        "preview_cards.html.j2",
        training_games=f"{corpus['training_games']:,}",
        transposing_positions=f"{view['transposing_positions']:,}",
        elite_games=f"{view['denominator_games']:,}",
        routes_correct=correct,
        routes_total=cases,
        routes_percent=f"{100 * correct / cases:.1f}",
        route_bar=round(240 * correct / cases),
        answer_arm=answers["arm"],
        answer_arm_label=answers["arm_label"],
        answerable_passed=answers["answerable_passed"],
        answerable_total=answers["answerable_total"],
        decline_passed=answers["decline_passed"],
        decline_total=answers["decline_total"],
        answer_total=answers["answer_total"],
        answerable_bar=f"{100 * answers['answerable_passed'] / answers['answerable_total']:.1f}",
        decline_bar=f"{100 * answers['decline_passed'] / answers['decline_total']:.1f}",
        spark=elite_compression_sparkline(elite["compression_by_ply"]),
    )


def homepage_results(repo):
    corpus = json.loads((repo / "reports/opening-corpus.json").read_text())["counts"]
    paired = json.loads((repo / "reports/M8-e2e-checkpoint.json").read_text())
    checkpoint = json.loads((repo / "reports/decisions-checkpoint.json").read_text())
    if paired["arms"] != checkpoint["retained_final_answer_comparison"]["arms"]:
        raise ValueError("Final-answer checkpoints do not reconcile")
    baseline, gated = paired["arms"]["baseline"], paired["arms"]["gated"]
    fixture = json.loads((repo / "tests/fixtures/portfolio_expected.json").read_text())
    return render(
        "homepage_results.html.j2",
        repo_url=REPO_URL,
        training_games=f"{corpus['training_games']:,}",
        baseline_passed=baseline["passed"],
        baseline_total=baseline["total"],
        gated_passed=gated["passed"],
        gated_total=gated["total"],
        accepted=fixture["accepted"],
    )


DBT_DOCS_PLACEHOLDER = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>dbt docs</title>
</head>
<body>
<p>This local build has not generated the dbt catalog.
The documentation workflow replaces this page with
<code>dbt docs generate</code> output from the tiny fixture.</p>
</body>
</html>
"""


def live_eval(repo):
    """Render the receipt report. Receipt filenames are discovered, not listed."""
    case_path = repo / "evals/cases/analyst_live_v1.json"
    receipts = discover_receipts(repo / "reports")
    view = build_page(
        receipts,
        load_cases(case_path),
        strict=True,
        case_file=case_path.relative_to(repo).as_posix(),
    )
    body = render("live_eval.html.j2", view=view, repo_url=REPO_URL)
    return view.title, view.description, body


MQ_NAMES = {
    "gpt-6.3-astra": ("Astra", "GPT-6.3-Astra"),
    "anthropic/claude-opus-5.6": ("Opus", "Claude Opus 5.6"),
    "google/gemini-4-argon": ("Argon", "Gemini 4 Argon"),
    "gpt-6.2-sol": ("Sol", "GPT-6.2-Sol"),
    "anthropic/claude-sonnet-5.6": ("Sonnet", "Claude Sonnet 5.6"),
    "google/gemini-4-neon": ("Neon", "Gemini 4 Neon"),
}
MQ_ARMS = ("no_engine", "with_engine")
MQ_ARGON = "google/gemini-4-argon"
MQ_OPUS = "anthropic/claude-opus-5.6"
MQ_ALPHA = 0.05
# ADR 0138 lists the fresh-pilot IDs. The full receipt records only the original pilot IDs.
MQ_FRESH_PILOT_IDS = {
    "mq_003",
    "mq_004",
    "mq_013",
    "mq_024",
    "mq_035",
    "mq_046",
    "mq_057",
    "mq_068",
    "mq_080",
    "mq_091",
}
MQ_SUMMARY_BEGIN = "<!-- BEGIN GENERATED MOVE-QUALITY SUMMARY -->"
MQ_SUMMARY_END = "<!-- END GENERATED MOVE-QUALITY SUMMARY -->"
MQ_CHARTS_BEGIN = "<!-- GENERATED MOVE-QUALITY CHARTS -->"
MQ_BEGIN = "<!-- BEGIN GENERATED MOVE-QUALITY RESULTS -->"
MQ_END = "<!-- END GENERATED MOVE-QUALITY RESULTS -->"
MQ_CHARTS = {
    "move-quality-accuracy-by-model.svg": (
        "Accuracy by model",
        "Accuracy by model and engine access on unexposed_90, "
        "with Wilson 95% confidence intervals.",
    ),
    "move-quality-cost-vs-accuracy.svg": (
        "Cost vs accuracy",
        "No-engine unexposed_90 accuracy with Wilson 95% confidence intervals "
        "versus cost per correct across all 100 cases.",
    ),
}


class MoveQualityHeadline(NamedTuple):
    cases: set[str]
    rows: dict
    correct: dict[tuple[str, str], int]
    ranked: list[str]
    grouped: list[str]
    costs: dict[str, float | None]


def move_quality_receipt(repo: Path) -> bytes:
    raw = gzip.decompress((repo / MOVE_QUALITY_RECEIPT).read_bytes())
    if digest(raw) != MOVE_QUALITY_SHA256:
        raise ValueError("Move-quality receipt SHA-256 mismatch")
    return raw


def markdown_table(headers: str, rows: list[list[str]]) -> str:
    def line(cells: list[str]) -> str:
        return "| " + " | ".join(cells) + " |"

    columns = headers.split(" | ")
    return "\n".join([line(columns), line(["---"] * len(columns)), *(line(row) for row in rows)])


def cp_cell(mean: float | None, ci: list[float] | None) -> str:
    if mean is None or ci is None:
        return "n/a"
    return f"{mean:.1f} [{ci[0]:.1f}, {ci[1]:.1f}]"


def mean_cp_ci(losses: list[int]) -> list[float] | None:
    if not losses:
        return None
    rng = Random(20261018)
    n = len(losses)
    means = sorted(sum(rng.choices(losses, k=n)) / n for _ in range(2000))
    return [means[math.floor(1999 * 0.025)], means[math.ceil(1999 * 0.975)]]


def mq_failures(model: dict, arm: str) -> dict:
    return {
        cid: failure
        for batch in model["batches"]
        if batch["arm"] == arm
        for cid, failure in (batch.get("failures") or {}).items()
    }


def mq_metrics(receipt: dict, model: dict, arm: str, rows: dict) -> list[str]:
    metrics = mq.summarize(receipt, {"arm": arm}, list(rows.values()), True)
    wilson = metrics["in_tolerance_wilson"]
    losses = [
        min(row["cp_loss"], mq.CLIP_CP)
        for _, row in sorted(rows.items())
        if row["question_type"] == "best_move"
        and row["answered"]
        and row["legal"]
        and row["cp_loss"] is not None
    ]
    failures = {cid: failure for cid, failure in mq_failures(model, arm).items() if cid in rows}
    counts = Counter(failures.values())
    explicit = sum(row["refused"] and cid not in failures for cid, row in rows.items())
    refused = metrics["refusal_wilson"]["successes"]
    invalid = [counts.pop(key, 0) for key in ("invalid_answer", "invalid_tool_call")]
    truncated = counts.pop("truncated_max_tokens", 0)
    return [
        f"{metrics['correct']}/{metrics['cases']}",
        f"{metrics['in_tolerance_rate']:.1%} ({wilson['lower']:.1%}–{wilson['upper']:.1%})",
        cp_cell(metrics["average_centipawn_loss"], mean_cp_ci(losses)),
        str(metrics["average_centipawn_loss_n"]),
        *map(str, invalid),
        f"{refused} ({explicit})",
        str(truncated),
        str(sum(counts.values())),
    ]


def mq_accuracy_pair(left: dict, right: dict) -> dict:
    return exact_sign_test(
        {cid: [row["in_tolerance"]] for cid, row in left.items()},
        {cid: [row["in_tolerance"]] for cid, row in right.items()},
    )


def mq_pair(left: dict, right: dict) -> list[str]:
    pair = mq_accuracy_pair(left, right)
    loss = _compare_cp_loss(left, right)
    return [
        f"{pair['favor_left']} / {pair['favor_right']}",
        f"{pair['p_value']:.4g}",
        cp_cell(loss["mean_left_minus_right"], loss["ci95"]),
        str(loss["pairs"]),
    ]


def mq_scope_rows(models: dict, cases: set[str]) -> dict:
    return {
        (name, arm): {r["case_id"]: r for r in model["arms"][arm]["rows"] if r["case_id"] in cases}
        for name, model in models.items()
        for arm in MQ_ARMS
    }


def mq_scope(receipt: dict, cases: set[str], stored_pairs: str | None) -> list[str]:
    models = receipt["models"]
    pairs = _comparisons(models, cases)
    if stored_pairs and pairs != receipt[stored_pairs]:
        raise ValueError(f"Move-quality comparisons disagree with {stored_pairs}")
    matrix = {(tuple(pair["left"]), tuple(pair["right"])) for pair in pairs}
    rows = mq_scope_rows(models, cases)
    metrics, lifts = [], []
    for name, model in models.items():
        label = MQ_NAMES[name][0]
        for arm in MQ_ARMS:
            metrics.append([label, arm, *mq_metrics(receipt, model, arm, rows[name, arm])])
        without, with_engine = (rows[name, arm] for arm in MQ_ARMS)
        diff = sum(r["correct"] for r in with_engine.values()) - sum(
            r["correct"] for r in without.values()
        )
        lifts.append([label, f"{100 * diff / len(cases):+.1f} pp", *mq_pair(with_engine, without)])
    comparisons = [
        [
            arm,
            f"{MQ_NAMES[left][0]} vs {MQ_NAMES[right][0]}",
            *mq_pair(rows[left, arm], rows[right, arm]),
            "Yes" if ((left, arm), (right, arm)) in matrix else "Supplementary",
        ]
        for arm in MQ_ARMS
        for left, right in combinations(models, 2)
    ]
    return [
        markdown_table(
            "Model | Arm | Correct | Accuracy (Wilson 95%) | Mean cp loss [95% CI] | n "
            "| Invalid answers | Invalid tool calls | Refusals (explicit) | Truncations | Other",
            metrics,
        ),
        "### Engine lift",
        markdown_table(
            "Model | Accuracy change | Only engine / only no-engine correct | Exact p "
            "| Paired cp (engine minus no engine) [95% CI] | Pairs",
            lifts,
        ),
        "### Model pairs",
        markdown_table(
            "Arm | Left vs right | Left-only / right-only correct | Exact p "
            "| Paired cp (left minus right) [95% CI] | Pairs | Runner matrix",
            comparisons,
        ),
    ]


def mq_name_list(models: list[str]) -> str:
    names = [MQ_NAMES[name][0] for name in models]
    if len(names) < 2:
        return "".join(names)
    comma = "," if len(names) > 2 else ""
    return f"{', '.join(names[:-1])}{comma} and {names[-1]}"


def cost_per_correct(cost: float, correct: int) -> float | None:
    return cost / correct if correct else None


def cost_per_correct_cell(value: float | None) -> str:
    return f"${value:.6f}" if value is not None else "n/a"


def mq_miss_summary(name: str, model: dict, rows: dict) -> str:
    total = invalid = explicit = 0
    for arm in MQ_ARMS:
        failures = mq_failures(model, arm)
        for cid, row in rows[name, arm].items():
            if not row["correct"]:
                total += 1
                invalid += failures.get(cid) == "invalid_answer"
                explicit += row["refused"] and cid not in failures
    label = MQ_NAMES[name][0]
    if not total:
        return f"{label} answered every case correctly in both arms."
    if not (invalid or explicit):
        return f"None of {label}'s {total} misses were answer-format errors or explicit refusals."
    majority = invalid + explicit > total / 2
    subject = f"Most of {label}'s misses" if majority else f"{label}'s misses"
    verb = "were" if majority else "included"
    return (
        f"{subject} across both arms {verb} answer-format errors or explicit refusals "
        f"({invalid} format errors and {explicit} explicit refusals out of {total} misses)."
    )


def mq_arm_price(model: dict, arm: str) -> tuple[str, float, float]:
    entries = (batch["pricing"] for batch in model["batches"] if batch["arm"] == arm)
    prices = {
        (price["price_tier"], price["input_usd_per_million"], price["output_usd_per_million"])
        for price in entries
    }
    if len(prices) != 1:
        raise ValueError(f"Expected one rate for {model['model_id']} {arm} in the receipt")
    return prices.pop()


def mq_headline(receipt: dict) -> MoveQualityHeadline:
    cases = set(receipt["case_ids"]) - set(receipt["exposed_pilot_ids"])
    models = receipt["models"]
    rows = mq_scope_rows(models, cases)
    correct = {key: sum(row["correct"] for row in scored.values()) for key, scored in rows.items()}
    no_engine = MQ_ARMS[0]
    ranked = sorted(models, key=lambda name: correct[name, no_engine], reverse=True)
    grouped = sorted(ranked, key=lambda name: ("top", "mid").index(models[name]["tier"]))
    costs = {}
    for name in ranked:
        arm = models[name]["arms"][no_engine]
        costs[name] = cost_per_correct(arm["cost_usd"], arm["all_cases"]["correct"])
    return MoveQualityHeadline(cases, rows, correct, ranked, grouped, costs)


def mq_summary(receipt: dict, headline: MoveQualityHeadline) -> list[str]:
    models = receipt["models"]
    cases, rows, correct, ranked, grouped, costs = headline
    no_engine, with_engine = MQ_ARMS
    prices = {
        (name, arm): mq_arm_price(model, arm) for name, model in models.items() for arm in MQ_ARMS
    }

    def price_cell(name: str) -> str:
        entries = []
        for arm in MQ_ARMS:
            tier, incoming, outgoing = prices[name, arm]
            label = {"batch": "Batch", "sync": "Standard"}[tier]
            entries.append(f"${incoming:g}/${outgoing:g} {label}")
        return "<br>".join(dict.fromkeys(entries))

    leaders = ranked[:5]
    comparisons = {
        (left, right): mq_accuracy_pair(rows[left, no_engine], rows[right, no_engine])["p_value"]
        for left, right in combinations(ranked, 2)
    }
    leader_p = [comparisons[pair] for pair in combinations(leaders, 2)]
    losses = Counter(right for (_, right), p in comparisons.items() if p <= MQ_ALPHA)
    if leader_p and min(leader_p) > MQ_ALPHA:
        accuracy = (
            f"Without the engine, the {len(leaders)} highest-scoring models "
            f"({mq_name_list(leaders)}) had no significant pairwise differences at {MQ_ALPHA:g} "
            f"(smallest unadjusted pairwise p = {min(leader_p):.4f})."
        )
    else:
        significant = sum(p <= MQ_ALPHA for p in leader_p)
        accuracy = (
            f"Without the engine, {significant} of {len(leader_p)} comparisons among the "
            f"{len(leaders)} highest-scoring models were significant at the {MQ_ALPHA:g} threshold."
        )
    if len(losses) == 1:
        name, count = next(iter(losses.items()))
        peers = "every other model" if count == len(ranked) - 1 else "another model"
        accuracy += f" Only {MQ_NAMES[name][0]} scored significantly below {peers}."
    elif losses:
        names = mq_name_list([name for name in ranked if name in losses])
        accuracy += f" {names} each scored significantly below another model."
    gap = 100 * (correct[MQ_OPUS, no_engine] - correct[MQ_ARGON, no_engine]) / len(cases)
    tier = models[MQ_ARGON]["tier"]
    if gap > 0 and tier == models[MQ_OPUS]["tier"]:
        match = (
            "price-matched " if prices[MQ_OPUS, no_engine] == prices[MQ_ARGON, no_engine] else ""
        )
        accuracy += (
            f" In the {tier} tier, Argon trailed {match}Opus by {gap:.1f} percentage points."
        )

    lowest = min((cost for cost in costs.values() if cost is not None), default=None)
    value = "Cost per correct is unavailable when there are no correct answers."
    if lowest is not None:
        cheapest = [name for name in ranked if costs[name] == lowest]
        matched = all(
            p > MQ_ALPHA
            for (left, right), p in comparisons.items()
            if (left in leaders and right in cheapest) or (left in cheapest and right in leaders)
        )
        performance = " matched the leaders and" if matched and len(leaders) > 1 else ""
        tier = f"{models[cheapest[0]]['tier'].capitalize()}-tier " if len(cheapest) == 1 else ""
        value = (
            f"{tier}{mq_name_list(cheapest)}{performance} had the lowest cost per correct "
            f"without the engine ({cost_per_correct_cell(lowest)})."
        )

    changes = {name: correct[name, with_engine] - correct[name, no_engine] for name in ranked}
    improved = sum(change > 0 for change in changes.values())
    model_count = len(changes)
    improved_count = (
        f"all {model_count}" if improved == model_count else f"{improved} of {model_count}"
    )
    lift = f"The engine improved {improved_count} models."
    significant_changes = []
    for name in sorted(ranked, key=lambda name: abs(changes[name]), reverse=True):
        p = mq_accuracy_pair(rows[name, with_engine], rows[name, no_engine])["p_value"]
        if p <= MQ_ALPHA:
            p_display = f"{p:.3f}" if p >= 0.001 else f"{p:.3g}"
            significant_changes.append(
                f"{MQ_NAMES[name][0]} ({100 * changes[name] / len(cases):+.1f} pp, p={p_display})"
            )
    if len(significant_changes) > 1:
        earlier, last = ", ".join(significant_changes[:-1]), significant_changes[-1]
        lift += f" The only significant changes were for {earlier} and {last}."
    elif significant_changes:
        lift += f" The only significant change was for {significant_changes[0]}."
    else:
        lift += " No change reached statistical significance."
    smallest = min(changes, key=lambda name: abs(changes[name]))
    change = changes[smallest]
    amount = f"{100 * change / len(cases):+.1f} pp"
    if abs(change) <= 1:
        lift += f" {MQ_NAMES[smallest][0]} barely changed ({amount})."
    else:
        lift += f" {MQ_NAMES[smallest][0]} had the smallest change ({amount})."

    fresh = len(cases & MQ_FRESH_PILOT_IDS)
    fresh_total = len(MQ_FRESH_PILOT_IDS)
    count = f"the {fresh}" if fresh == fresh_total else f"{fresh} of the {fresh_total}"
    return [
        "## Key findings",
        "Accuracy uses the `unexposed_90` scope. Cost per correct divides the no-engine arm's "
        f"actual spend by its correct answers across all {len(receipt['case_ids'])} cases.",
        "Prices are USD per million input/output tokens. Google's with-engine arms used "
        "synchronous Standard rates. All no-engine arms and the other with-engine arms used Batch.",
        "The tiers are matched by price within each provider's lineup and are not each provider's "
        "flagship ([ADR 0136](adr/0136-live-move-quality-run-plan.md#matrix-and-prices)).",
        markdown_table(
            "Model | Tier | No engine | With engine | Price | Cost per correct",
            [
                [
                    MQ_NAMES[name][1],
                    models[name]["tier"].capitalize(),
                    f"{correct[name, no_engine]}/{len(cases)}",
                    f"{correct[name, with_engine]}/{len(cases)}",
                    price_cell(name),
                    cost_per_correct_cell(costs[name]),
                ]
                for name in grouped
            ],
        ),
        "\n".join(
            f"- {finding}"
            for finding in (
                accuracy,
                value,
                lift,
                mq_miss_summary(MQ_ARGON, models[MQ_ARGON], rows),
            )
        ),
        f"The `unexposed_90` scope still includes {count} fresh-pilot cases.",
    ]


def mq_generated_block(doc: str, begin: str, end: str, sections: list[str]) -> str:
    before, start, rest = doc.partition(begin)
    _, stop, after = rest.partition(end)
    if not start or not stop:
        raise ValueError(f"Move-quality marker missing for {begin}")
    return before + begin + "\n\n" + "\n\n".join(sections) + "\n\n" + end + after


def move_quality_document(
    doc: str, receipt: dict, headline: MoveQualityHeadline | None = None
) -> str:
    if not (receipt["kind"] == "live" and receipt["complete"] and not receipt["pilot"]):
        raise ValueError("Expected a complete full live move-quality receipt")
    all_cases = set(receipt["case_ids"])
    exposed = set(receipt["exposed_pilot_ids"])
    if headline is None:
        headline = mq_headline(receipt)
    chart_images = [
        f"![{title}](images/{name})\n\n*{caption}*" for name, (title, caption) in MQ_CHARTS.items()
    ]
    doc = mq_generated_block(
        doc,
        MQ_SUMMARY_BEGIN,
        MQ_SUMMARY_END,
        [*mq_summary(receipt, headline), MQ_CHARTS_BEGIN, *chart_images],
    )
    argon = receipt["models"][MQ_ARGON]["arms"]
    without, with_engine = (argon[arm]["average_centipawn_loss_n"] for arm in MQ_ARMS)
    sections = [
        "Centipawn loss (cp) is conditional on scorable best-move answers. "
        f"{MQ_NAMES[MQ_ARGON][0]}'s headline means use only {without} scored answers "
        f"without engine access and {with_engine} with access. "
        "Each table gives the eligible sample size. `n/a` marks an unavailable estimate."
    ]
    for heading, cases, stored_pairs in (
        ("unexposed_90 (headline)", headline.cases, "paired_sign_tests"),
        ("all_100", all_cases, "paired_sign_tests_all_cases"),
        ("exposed_10", exposed, None),
    ):
        sections.extend([f"## {heading}", *mq_scope(receipt, cases, stored_pairs)])

    def cost_cell(cost: float, correct: int) -> str:
        per_correct = cost_per_correct_cell(cost_per_correct(cost, correct))
        return f"${cost:.6f} / {per_correct}"

    costs = []
    for name, model in receipt["models"].items():
        row = [MQ_NAMES[name][1]]
        correct_total = 0
        for arm in MQ_ARMS:
            metrics = model["arms"][arm]
            correct = metrics["all_cases"]["correct"]
            correct_total += correct
            tier = {"batch": "Batch", "sync": "Standard"}[metrics["price_tier"]]
            row.append(f"{cost_cell(metrics['cost_usd'], correct)} ({tier})")
        costs.append([*row, cost_cell(model["actual_usd"], correct_total)])
    providers = receipt["providers"]
    budget = ", ".join(
        f"{label} ${providers[key]['actual_usd']} (cap ${providers[key]['cap_usd']:g})"
        for key, label in (("openai", "OpenAI"), ("openrouter", "OpenRouter"))
    )
    sections.extend(
        [
            "## Costs, all 100",
            f"Spend was {budget}. Values below are spend / cost per correct answer in USD.",
            markdown_table("Model | No engine | With engine | Both arms", costs),
        ]
    )
    return mq_generated_block(doc, MQ_BEGIN, MQ_END, sections)


MQ_PLOT_COLORS = {
    "card": "#f8f3e8",
    "ink": "#211d19",
    "muted": "#5e5346",
    "line": "#d4c5ae",
    "accent": "#913f1c",
    "success": "#42603a",
}
MQ_PLOT_WIDTH = 356
MQ_PLOT_HEIGHT = 398


class MoveQualityEstimate(NamedTuple):
    rate: float
    lower: float
    upper: float

    def label(self) -> str:
        return f"{self.rate:.1%} ({self.lower:.1%}–{self.upper:.1%})"


def mq_svg_element(parent, tag, **attrs):
    return ET.SubElement(
        parent,
        tag,
        {key.rstrip("_").replace("_", "-"): str(value) for key, value in attrs.items()},
    )


def mq_svg_text(parent, x, y, text, *, size=14, weight=500, anchor="start", color="ink"):
    mq_svg_element(
        parent,
        "text",
        x=x,
        y=y,
        class_=f"plot-{color}",
        fill=MQ_PLOT_COLORS[color],
        font_size=size,
        font_weight=weight,
        text_anchor=anchor,
    ).text = text


def mq_svg_line(parent, x1, y1, x2, y2, color="line", width=1):
    mq_svg_element(
        parent,
        "line",
        x1=f"{x1:.2f}",
        y1=f"{y1:.2f}",
        x2=f"{x2:.2f}",
        y2=f"{y2:.2f}",
        class_=f"plot-{color}",
        stroke=MQ_PLOT_COLORS[color],
        stroke_width=width,
    )


def mq_svg_marker(parent, x, y, color, *, diamond):
    r = 5.5
    if diamond:
        points = ((x, y - r), (x + r, y), (x, y + r), (x - r, y))
        mq_svg_element(
            parent,
            "polygon",
            points=" ".join(f"{px:.2f},{py:.2f}" for px, py in points),
            class_=f"plot-{color}",
            fill=MQ_PLOT_COLORS[color],
        )
    else:
        mq_svg_element(
            parent,
            "circle",
            cx=f"{x:.2f}",
            cy=f"{y:.2f}",
            r=4.5,
            class_=f"plot-{color} plot-open",
            fill=MQ_PLOT_COLORS["card"],
            stroke=MQ_PLOT_COLORS[color],
            stroke_width=2,
        )


def mq_svg_frame(filename: str, description: str):
    title, _ = MQ_CHARTS[filename]
    slug = Path(filename).stem
    title_id, desc_id = f"{slug}-title", f"{slug}-desc"
    svg = ET.Element(
        "svg",
        {
            "xmlns": "http://www.w3.org/2000/svg",
            "class": "mq-plot",
            "width": str(MQ_PLOT_WIDTH),
            "height": str(MQ_PLOT_HEIGHT),
            "viewBox": f"0 0 {MQ_PLOT_WIDTH} {MQ_PLOT_HEIGHT}",
            "role": "img",
            "aria-labelledby": title_id,
            "aria-describedby": desc_id,
            "font-family": "Inter, system-ui, sans-serif",
        },
    )
    mq_svg_element(svg, "title", id=title_id).text = title
    mq_svg_element(svg, "desc", id=desc_id).text = description
    mq_svg_element(
        svg,
        "rect",
        width=MQ_PLOT_WIDTH,
        height=MQ_PLOT_HEIGHT,
        class_="plot-card",
        fill=MQ_PLOT_COLORS["card"],
    )
    mq_svg_text(svg, 16, 32, title, size=21, weight=650)
    return svg


def mq_accuracy_svg(filename, models, headline, estimates):
    arms = (("no_engine", "No engine", "accent", -7), ("with_engine", "With engine", "success", 7))
    descriptions = []
    for name in headline.grouped:
        tier, label = models[name]["tier"], MQ_NAMES[name][0]
        results = ", ".join(
            f"{arm_label.lower()} {estimates[name, arm].label()}" for arm, arm_label, _, _ in arms
        )
        descriptions.append(f"{label}, {tier} tier, {results}.")
    svg = mq_svg_frame(filename, MQ_CHARTS[filename][1] + " " + " ".join(descriptions))
    for legend_x, (_, label, color, offset) in zip((22, 133), arms, strict=True):
        mq_svg_marker(svg, legend_x, 57, color, diamond=offset > 0)
        mq_svg_text(svg, legend_x + 12, 62, label)

    # Include room beyond the lowest and highest intervals in the frozen receipt.
    def x(rate):
        return 72 + (rate - 0.28) / (1.02 - 0.28) * 266

    for percent in range(30, 101, 10):
        tick = x(percent / 100)
        mq_svg_line(svg, tick, 105, tick, 214)
        mq_svg_line(svg, tick, 241, tick, 354)
        mq_svg_text(svg, f"{tick:.2f}", 374, f"{percent}%", size=13, anchor="middle", color="muted")
    mq_svg_line(svg, 72, 354, 338, 354, "muted")
    mq_svg_text(svg, 205, 391, "Accuracy", size=13, weight=600, anchor="middle")
    for tier, heading_y in (("top", 96), ("mid", 232)):
        mq_svg_text(svg, 16, heading_y, f"{tier.capitalize()} tier", weight=650)
        names = (name for name in headline.grouped if models[name]["tier"] == tier)
        for index, name in enumerate(names):
            label = MQ_NAMES[name][0]
            y = heading_y + 26 + index * 38
            row = mq_svg_element(svg, "g", data_model=label)
            mq_svg_text(row, 16, y + 5, label, weight=600)
            left, right = (x(estimates[name, arm].rate) for arm, _, _, _ in arms)
            mq_svg_line(row, left, y - 7, right, y + 7, "muted", 1.5)
            for arm, arm_label, color, offset in arms:
                estimate = estimates[name, arm]
                arm_y = y + offset
                group = mq_svg_element(row, "g", data_arm=arm)
                mq_svg_element(
                    group, "title"
                ).text = f"{label}, {arm_label.lower()} {estimate.label()}"
                low, high = x(estimate.lower), x(estimate.upper)
                mq_svg_line(group, low, arm_y, high, arm_y, color, 1.5)
                for cap in (low, high):
                    mq_svg_line(group, cap, arm_y - 3, cap, arm_y + 3, color, 1.5)
                mq_svg_marker(group, x(estimate.rate), arm_y, color, diamond=offset > 0)
    return svg


def mq_cost_svg(filename, models, headline, estimates):
    no_engine = MQ_ARMS[0]
    descriptions = []
    points = []
    for name in headline.grouped:
        label, tier = MQ_NAMES[name][0], models[name]["tier"]
        cost = headline.costs[name]
        if cost is None or cost <= 0:
            raise ValueError(f"Expected positive no-engine cost per correct for {label}")
        estimate = estimates[name, no_engine]
        summary = f"{label}, {tier} tier, {cost_per_correct_cell(cost)}, {estimate.label()}."
        descriptions.append(summary)
        points.append((label, tier, cost, estimate, summary))
    svg = mq_svg_frame(filename, MQ_CHARTS[filename][1] + " " + " ".join(descriptions))
    for legend_x, label, color, diamond in (
        (22, "Top tier", "accent", True),
        (112, "Mid tier", "success", False),
    ):
        mq_svg_marker(svg, legend_x, 57, color, diamond=diamond)
        mq_svg_text(svg, legend_x + 12, 62, label)

    # A log axis spreads out the low-cost cluster without moving the marks off their data.
    def x(cost):
        return 56 + math.log(cost / 0.002) / math.log(0.024 / 0.002) * 273

    def y(rate):
        return 354 - (rate - 0.28) / (0.97 - 0.28) * 255

    mq_svg_text(svg, 16, 89, "Accuracy without engine", size=13, weight=600)
    for percent in range(30, 91, 10):
        tick = y(percent / 100)
        mq_svg_line(svg, 56, tick, 329, tick)
        mq_svg_text(svg, 48, f"{tick + 4:.2f}", f"{percent}%", size=13, anchor="end", color="muted")
    for cost in (0.002, 0.004, 0.008, 0.014, 0.024):
        tick = x(cost)
        mq_svg_line(svg, tick, 354, tick, 359, "muted")
        mq_svg_text(
            svg, f"{tick:.2f}", 374, f"${cost:.3f}", size=13, anchor="middle", color="muted"
        )
    mq_svg_line(svg, 56, 354, 329, 354, "muted")
    mq_svg_text(
        svg, 192, 391, "Cost per correct (USD, log scale)", size=13, weight=600, anchor="middle"
    )

    # Hand-place the labels that need extra room in this six-model receipt.
    label_offsets = {"Astra": (10, -5), "Neon": (-10, 5), "Sonnet": (-15, 51)}
    for label, tier, cost, estimate, summary in points:
        px, py = x(cost), y(estimate.rate)
        group = mq_svg_element(svg, "g", data_model=label)
        mq_svg_element(group, "title").text = summary
        diamond = tier == "top"
        color = "accent" if diamond else "success"
        low, high = y(estimate.lower), y(estimate.upper)
        mq_svg_line(group, px, low, px, high, color, 1.5)
        for cap in (low, high):
            mq_svg_line(group, px - 3, cap, px + 3, cap, color, 1.5)
        dx, dy = label_offsets.get(label, (10, 5))
        anchor = "end" if dx < 0 else "start"
        if label == "Sonnet":
            anchor = "middle"
            mq_svg_line(group, px, py, px + dx, py + dy - 17, "muted")
        mq_svg_marker(group, px, py, color, diamond=diamond)
        mq_svg_text(group, f"{px + dx:.2f}", f"{py + dy:.2f}", label, weight=600, anchor=anchor)
    return svg


def move_quality_charts(receipt: dict, headline: MoveQualityHeadline) -> dict[str, bytes]:
    estimates = {}
    for key, correct in headline.correct.items():
        trials = len(headline.cases)
        ci = wilson_interval(correct, trials)
        estimates[key] = MoveQualityEstimate(correct / trials, ci["lower"], ci["upper"])
    charts = {}
    for filename, plot in zip(MQ_CHARTS, (mq_accuracy_svg, mq_cost_svg), strict=True):
        svg = plot(filename, receipt["models"], headline, estimates)
        ET.indent(svg, space="  ")
        charts[filename] = ET.tostring(svg, encoding="utf-8") + b"\n"
    return charts


def move_quality_page(repo: Path, raw: bytes) -> tuple[str, dict[str, bytes]]:
    receipt = json.loads(raw)
    headline = mq_headline(receipt)
    doc = (repo / "docs" / MOVE_QUALITY_DOC).read_text()
    if move_quality_document(doc, receipt, headline) != doc:
        raise ValueError("Stale move-quality results. Run build_docs_site.py --write-move-quality")
    charts = move_quality_charts(receipt, headline)
    for name, svg in charts.items():
        path = repo / "docs/images" / name
        if path.is_symlink() or not path.is_file() or path.read_bytes() != svg:
            raise ValueError(
                f"Stale or missing move-quality chart: docs/images/{name}. "
                "Run build_docs_site.py --write-move-quality"
            )
    figures = render(
        "move_quality_charts.html.j2",
        charts=[(name, svg.decode(), MQ_CHARTS[name][1]) for name, svg in charts.items()],
    )
    cards = [
        {
            "name": MQ_NAMES[name][1],
            "arms": [
                (
                    label,
                    f"{model['arms'][arm]['in_tolerance_rate']:.1%}",
                    f"${model['arms'][arm]['cost_usd']:.6f}",
                )
                for arm, label in zip(MQ_ARMS, ("No engine", "With engine"), strict=True)
            ],
        }
        for name, model in receipt["models"].items()
    ]
    scorecards = render(
        "move_quality.html.j2", cards=cards, receipt=MOVE_QUALITY_RECEIPT.with_suffix("").as_posix()
    )
    return md(repo, MOVE_QUALITY_DOC, after_summary=figures + scorecards), charts


def trace_sources(repo: Path) -> list[Path]:
    for directory in ("reports/coach/traces", "tests/fixtures/traces"):
        paths = sorted(path for path in (repo / directory).glob("*.jsonl") if path.is_file())
        if paths:
            return paths
    return []


def trace_waterfall(spans: list[Span], elapsed: int | float):
    children: dict[str | None, list[Span]] = defaultdict(list)
    for span in sorted(spans, key=lambda span: (span.start_ms, span.span_id)):
        children[span.parent_span_id].append(span)
    start = min(span.start_ms for span in spans)
    pending = [(span, 0) for span in reversed(children[None])]
    while pending:
        span, depth = pending.pop()
        duration = span.end_ms - span.start_ms
        offset = (span.start_ms - start) / elapsed * 100 if elapsed else 0
        width = duration / elapsed * 100 if elapsed else 0
        yield span, depth, f"{duration:.9g}", f"{offset:.6f}%", f"{width:.6f}%"
        pending.extend((child, depth + 1) for child in reversed(children[span.span_id]))


def trace_explorer(repo: Path) -> tuple[str, list[Path]]:
    sources = trace_sources(repo)
    groups: dict[str, list[Span]] = defaultdict(list)
    files: dict[str, list[Path]] = defaultdict(list)
    empty = []
    root = repo.resolve()
    for path in sources:
        relative = path.relative_to(repo)
        if path.resolve() != root / relative:
            raise ValueError(f"Refusing symlink trace source: {relative}")
        try:
            spans = read_trace_jsonl(path)
        except (OSError, ValueError) as exc:
            raise ValueError(f"Invalid trace source {relative}: {exc}") from exc
        if not spans:
            empty.append(relative)
            continue
        trace_id = spans[0].trace_id
        groups[trace_id].extend(spans)
        files[trace_id].append(relative)

    traces = []
    for trace_id, spans in groups.items():
        if len(files[trace_id]) > 1:
            try:
                validate_trace(spans)
            except ValueError as exc:
                names = ", ".join(map(str, files[trace_id]))
                raise ValueError(f"Invalid trace {trace_id} in {names}: {exc}") from exc
        summary = summarize_trace(spans)
        totals = summary["overall"]
        models = {
            model
            for span in spans
            if isinstance(model := span.attributes.get("model.label"), str) and model.strip()
        }
        traces.append(
            dict(
                id=trace_id,
                model=", ".join(sorted(models)) or "Unlabelled model",
                sources=files[trace_id],
                cases=summary["cases"],
                stats=(
                    ("Spans", totals["span_count"]),
                    ("Elapsed", f"{totals['total_ms']:.9g} ms"),
                    ("LLM calls", sum(span.kind == "llm" for span in spans)),
                    ("Tool calls", totals["tool_calls"]),
                    ("Input tokens", totals["input_tokens"]),
                    ("Output tokens", totals["output_tokens"]),
                    ("Cost (USD)", f"${totals['cost_usd']:.9g}"),
                    ("Errors", totals["error_count"]),
                ),
                rows=trace_waterfall(spans, totals["total_ms"]),
            )
        )
    return render(
        "trace_explorer.html.j2",
        traces=traces,
        empty=empty,
        compact_json=partial(json.dumps, separators=(",", ":"), sort_keys=True),
    ), sources


def retrieval_page(repo: Path) -> tuple[str, list[Path]]:
    qrels_path = repo / RETRIEVAL_QRELS
    with connect() as conn:
        build_index(conn, repo)
        report = evaluate_benchmark(conn, load_qrels(qrels_path))
        corpus = conn.execute("SELECT DISTINCT source_path FROM retrieval_chunks").fetchall()
    gate = check_ablation_gate(report)
    metrics = report["metrics"]
    bm25_leads = all(
        metrics[split]["bm25"][metric] > metrics[split]["hybrid"][metric]
        for split in ("dev", "test")
        for metric in ("recall_at_10", "ndcg_at_10")
    )
    body = render(
        "retrieval.html.j2",
        corpus_docs=report["corpus_docs"],
        corpus_chunks=report["corpus_chunks"],
        query_counts=report["query_counts"],
        qrels_sha256=report["qrels_sha256"],
        benchmark=RETRIEVAL_QRELS.as_posix(),
        metrics=metrics,
        gate=gate,
        bm25_leads=bm25_leads,
    )
    return body, [qrels_path, *(repo / path for (path,) in corpus)]


def build(repo, output):
    repo, output = repo.resolve(), output.resolve()
    if output == repo or (output.is_relative_to(repo) and not output.is_relative_to(repo / "work")):
        raise ValueError("Use an ignored work output directory or a separate temporary directory")
    replace_output = output.exists() and any(output.iterdir())
    if replace_output and not (output / ".site-output").is_file():
        raise ValueError("Refusing to replace a directory that is not a generated site")
    move_quality_raw = move_quality_receipt(repo)
    move_quality_body, move_quality_svgs = move_quality_page(repo, move_quality_raw)
    if replace_output:
        shutil.rmtree(output)
    output.mkdir(parents=True, exist_ok=True)
    (output / ".site-output").write_text("Generated static site; safe to rebuild.\n")
    (output / ".nojekyll").touch()
    (output / "dbt-docs").mkdir()
    (output / "dbt-docs" / "index.html").write_text(DBT_DOCS_PLACEHOLDER)
    (output / "assets").mkdir()
    for name, svg in move_quality_svgs.items():
        (output / "assets" / name).write_bytes(svg)
    shutil.copy2(repo / "site/assets/favicon.ico", output / "favicon.ico")
    for name, source in ASSETS.items():
        asset = repo / source
        if not asset.exists() and name not in ("demo-overview.png", "demo-analyst.png"):
            raise ValueError(f"Missing required public asset: {name}")
        if asset.exists():
            if asset.is_symlink():
                raise ValueError(f"Refusing symlink asset: {name}")
            (output / "assets" / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(asset, output / "assets" / name)
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=repo, text=True
        ).strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        commit = "local export"
    positions = checked_positions(repo)
    explorer_sources = opening_explorer.publish(repo, output / "assets", positions)
    # Rendering these sections validates the evidence used on the homepage.
    corpus_html = opening_corpus(repo)
    routing_html = routing(repo)
    cascade_results = cascade_report.generate(repo)
    home = render(
        "home_cards.html.j2",
        cards=[
            {
                "page": "comparison.html",
                "title": "Read the measured results",
                "desc": (
                    "Compare how rules and AI classifiers handled the same questions. "
                    "Explore their errors and confidence thresholds."
                ),
                "extra": "Recorded model runs and offline replay",
            },
            {
                "page": "architecture.html",
                "title": "Follow the pipeline",
                "desc": "See how game records become checked statistics and AI answers.",
                "extra": "Six stages with code links",
            },
            {
                "page": "metrics.html",
                "title": "Understand the definitions",
                "desc": (
                    "Look up data definitions and see which games qualify and which have "
                    "enough data to count."
                ),
                "extra": "Coverage and missing data",
            },
            {
                "page": "transpositions.html",
                "title": "Explore positions across move orders",
                "desc": (
                    "See how often the same positions recur and which move orders reach them "
                    "in different sets of public games."
                ),
                "extra": "Position rankings, charts and fianchetto filters",
            },
            {
                "page": "opening-learning.html",
                "title": "Design lessons around positions",
                "desc": "Replay an illustrative transposition and inspect the learning proposal.",
                "extra": "Lesson design and evaluation plan",
            },
            {
                "page": "demo.html",
                "title": "Run it yourself",
                "desc": (
                    "Build tiny synthetic data, explore the dashboard and replay a checked answer."
                ),
                "extra": "No API key; no real archive download",
            },
        ],
    )
    demo_images = ""
    for name, caption in (
        (
            "demo-overview.png",
            "Actual local dashboard on the authored synthetic fixture: four accepted games.",
        ),
        (
            "demo-analyst.png",
            "Actual fixture replay in the local analyst view; the plan was authored in advance.",
        ),
    ):
        if (repo / "site/assets" / name).exists():
            demo_images += render("demo_figure.html.j2", name=name, caption=caption)
    dashboard_sources = export_dashboard(repo, output / "assets", commit)
    live_title, live_description, live_body = live_eval(repo)
    trace_body, trace_paths = trace_explorer(repo)
    retrieval_body, retrieval_sources = retrieval_page(repo)
    learning_html = md(repo, "TRANSPOSITION_LEARNING.md")
    bodies = {
        "dashboard.html": (
            "Explore the published games",
            "Filter games, opening positions and clock pressure "
            "with explicit population boundaries.",
            render(
                "dashboard.html.j2",
                cube=dashboard_sources[CUBE],
                extract=dashboard_sources[EXTRACT],
            ),
        ),
        "index.html": (
            "Chess Analytics Lab",
            (
                "Explore chess openings and clock pressure in selected public games. See how "
                "the data is built and how the AI analyst's answers are checked."
            ),
            homepage_preview(repo, positions)
            + render("index_links.html.j2")
            + homepage_results(repo)
            + home
            + md(repo, "HOME.md"),
        ),
        "architecture.html": (
            "From game records to checked answers",
            "Explore the pipeline, its boundaries, and the code responsible for each stage.",
            architecture() + md(repo, "ARCHITECTURE.md"),
        ),
        "metrics.html": (
            "Make every denominator explicit",
            (
                "Search contracts and table schemas, then inspect how definitions "
                "handle missing values."
            ),
            definitions(repo) + md(repo, "METRICS.md") + md(repo, "DATA_DICTIONARY.md"),
        ),
        "demo.html": (
            "Run the lab on tiny synthetic games",
            (
                "A step-by-step local walkthrough with known answers and fixture r"
                "eplay. Installation may download dependencies once."
            ),
            demo_images + md(repo, "DEMO.md"),
        ),
        "comparison.html": (
            "Compare routes. Then compare answers.",
            (
                "Shared questions, recorded costs and clear evidence boundaries fo"
                "r rules, Jev and OpenAI Decisions."
            ),
            md(repo, "CLASSIFIER_COMPARISON.md")
            + routing_html
            + cascade(cascade_results)
            + render("report_link.html.j2"),
        ),
        "opening-explorer.html": (
            "Opening position explorer",
            "Play a move to find named lines that pass through the board and see how often "
            "the position appeared in retained games.",
            render("opening_explorer.html.j2", source_commit=opening_explorer.COMMIT),
        ),
        "transpositions.html": (
            "Opening positions, across move orders",
            "Explore recurring boards, route diversity and study-set coverage "
            "in two public cohorts.",
            render("transpositions_banner.html.j2")
            + opening_positions(repo, output, positions)
            + corpus_html
            + md(repo, "TRANSPOSITIONS.md")
            + render("moved_lab.html.j2"),
        ),
        "import-games.html": (
            "Bring your games. Find familiar positions.",
            "Import Chess.com or Lichess PGN files locally and compare your White games "
            "with a bounded public study set.",
            game_import(repo, output, positions) + md(repo, "GAME_IMPORT.md"),
        ),
        "opening-learning.html": (
            "Learn the position. Recognize every route.",
            "An illustrative walkthrough, lesson design and evaluation plan "
            "for learning through transpositions.",
            render("learning_banner.html.j2") + transpositions() + learning_html,
        ),
        "live-eval.html": (live_title, live_description, live_body),
        "move-quality.html": (
            "Full move-quality live evaluation",
            "Six models answered a frozen set of chess positions with and without engine access.",
            move_quality_body,
        ),
        "trace-explorer.html": (
            "Trace & Eval Explorer",
            "Inspect coach evaluation timelines, tool evidence and errors from recorded traces.",
            trace_body,
        ),
        "retrieval.html": (
            "Retrieval benchmark",
            "Compare BM25, hashed vectors and Hybrid RRF on the lab's docs and contracts.",
            retrieval_body,
        ),
        "portfolio.html": (
            "Portfolio overview",
            "The lab's data and analytics engineering surfaces, tools, and evaluation evidence.",
            md(repo, "PORTFOLIO.md"),
        ),
    }
    # Keep previously published learning-guide fragments useful after the page split.
    legacy = SiteLinks()
    legacy.feed(learning_html)
    current = SiteLinks()
    current.feed(bodies["transpositions.html"][2])
    aliases = "".join(
        render(
            "legacy_anchor.html.j2",
            anchor=html.escape(anchor),
            label=html.escape(anchor.replace("-", " ")),
        )
        for anchor in sorted(legacy.ids - current.ids)
    )
    title, intro, body = bodies["transpositions.html"]
    bodies["transpositions.html"] = (
        title,
        intro,
        body + render("legacy_details.html.j2", aliases=aliases),
    )
    (output / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(
            "<url><loc>" + SITE_URL + ("" if name == "index.html" else name) + "</loc></url>"
            for name in sorted(bodies)
        )
        + "</urlset>\n"
    )
    for name, (title, intro, body) in bodies.items():
        (output / name).write_text(shell(title, name, intro, body, commit))
    (output / "reports").mkdir()
    (output / MOVE_QUALITY_RECEIPT.with_suffix("")).write_bytes(move_quality_raw)
    report = Path("reports/decisions-routing-comparison.html")
    # Preserve the standalone report verbatim except for its bare tables.
    published = re.sub(
        r'(?<!<div class="scroll">)<table>.*?</table>',
        lambda match: render("scroll_table.html.j2", table=match.group()),
        (repo / report).read_bytes().decode(),
        flags=re.DOTALL,
    )
    (output / report).write_bytes(published.encode())
    source_files = {
        repo / "PORTFOLIO.md",
        repo / "scripts/build_docs_site.py",
        repo / "pyproject.toml",
        repo / "uv.lock",
        repo / report,
        repo / "evals/cases/jev_routing_v1.tsv",
        repo / "evals/cases/jev_routing_v1_manifest.json",
        repo / "evals/cases/decisions_routing_v1.json",
        repo / "evals/cases/decisions_routing_v1_manifest.json",
    }
    source_files.update(repo / "docs" / name for name in PAGES)
    source_files.update((repo / "scripts/templates").glob("*.html.j2"))
    source_files.update(repo / "reports" / name for name in REPORTS)
    source_files.add(repo / "reports/opening-corpus.json")
    source_files.update(
        repo / name
        for name in (
            "reports/opening-positions.json",
            "reports/opening-positions-checkpoint.json",
            "config/opening-positions.json",
            "scripts/build_opening_positions.py",
            "scripts/summarize_opening_positions.py",
        )
    )
    source_files.add(repo / "tests/fixtures/portfolio_expected.json")
    source_files.add(repo / "src/chess_analytics/eval_report.py")
    source_files.add(repo / "src/chess_analytics/dashboard_export.py")
    source_files.add(repo / "src/chess_analytics/dashboard_cube.py")
    source_files.add(repo / "evals/cases/analyst_live_v1.json")
    source_files.update(discover_receipts(repo / "reports"))
    source_files.add(repo / MOVE_QUALITY_RECEIPT)
    source_files.update(repo / "docs/images" / name for name in move_quality_svgs)
    source_files.update(
        repo / "src/chess_analytics/analyst" / name
        for name in ("move_quality.py", "move_quality_live.py", "live_stats.py")
    )
    source_files.add(repo / "src/chess_analytics/opening_explorer.py")
    source_files.update(explorer_sources)
    source_files.update(trace_paths)
    source_files.update(retrieval_sources)
    source_files.update(
        repo / f"src/chess_analytics/retrieval/{name}.py" for name in ("corpus", "eval", "index")
    )
    provenance = cascade_results["provenance"]
    tier1, tier2 = provenance["tier1"], provenance["tier2"]
    source_files.update(
        repo / name
        for name in (
            provenance["case_file"],
            tier1["file"],
            tier1["reference"],
            tier1["source"],
            tier2["file"],
        )
    )
    source_files.update(
        repo / "src/chess_analytics" / name
        for name in ("cascade_policy.py", "cascade_replay.py", "cascade_report.py")
    )
    source_files.add(repo / "src/chess_analytics/trace.py")
    source_files.add(repo / "site/assets/favicon.ico")
    source_files.update((repo / "contracts").glob("*.json"))
    source_files.update(
        repo / source for name, source in ASSETS.items() if (output / "assets" / name).is_file()
    )
    manifest = {
        "kind": "static_documentation_build_no_live_requests",
        "source_revision": commit,
        "pages": sorted(bodies),
        "local_links_checked": 0,
        "sources": {
            p.relative_to(repo).as_posix(): digest(p.read_bytes()) for p in sorted(source_files)
        },
        "outputs": {
            p.relative_to(output).as_posix(): digest(p.read_bytes())
            for p in sorted(output.rglob("*"))
            if p.is_file()
        },
        "live_requests": 0,
        "data_downloads": 0,
    }
    manifest["sources"].update(dashboard_sources)
    (output / "site-build.json").write_text(json.dumps(manifest, indent=2) + "\n")
    manifest["local_links_checked"] = validate_site(output, repo)
    (output / "site-build.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, default=Path("work/docs-site"))
    parser.add_argument(
        "--write-move-quality",
        action="store_true",
        help="Regenerate move-quality summary, tables, and SVG charts",
    )
    args = parser.parse_args()
    if args.write_move_quality:
        path = args.project / "docs" / MOVE_QUALITY_DOC
        receipt = json.loads(move_quality_receipt(args.project))
        headline = mq_headline(receipt)
        doc = move_quality_document(path.read_text(), receipt, headline)
        charts = move_quality_charts(receipt, headline)
        images = path.parent / "images"
        images.mkdir(exist_ok=True)
        for name, svg in charts.items():
            (images / name).write_bytes(svg)
        path.write_text(doc)
        return
    manifest = build(args.project, args.output)
    print(
        json.dumps(
            {k: manifest[k] for k in ("kind", "pages", "local_links_checked", "live_requests")}
        )
    )


if __name__ == "__main__":
    main()
