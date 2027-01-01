"""Publication checks: bounded output, preserved evidence and fail-closed source drift."""

import gzip
import hashlib
import importlib.util
import json
import math
import re
import runpy
import shutil
import struct
import sys
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import pytest

from chess_analytics.retrieval import (
    build_index,
    check_ablation_gate,
    connect,
    evaluate_benchmark,
    load_qrels,
)

pytest.importorskip("markdown", reason="Documentation build uses the optional docs extra")
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("docs_site", ROOT / "scripts/build_docs_site.py")
assert spec is not None and spec.loader is not None
site = importlib.util.module_from_spec(spec)
spec.loader.exec_module(site)


class NavigationParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_header = False
        self.nav_depth = 0
        self.landmarks = []
        self.in_more = False
        self.disclosures = []
        self.summaries = []
        self.links = []
        self.names = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "header" and attributes.get("id") == "site-navigation":
            self.in_header = True
        if self.in_header and tag == "nav":
            self.nav_depth += 1
            self.landmarks.append(attributes.get("aria-label"))
        if self.nav_depth and tag == "details":
            self.in_more = True
            self.disclosures.append(attributes)
        if self.nav_depth and tag == "summary":
            assert self.in_more
            self.summaries.append(attributes)
        if self.nav_depth and tag == "a":
            self.links.append((self.in_more, attributes))

    def handle_data(self, data):
        if self.nav_depth and data.strip():
            self.names.append(data.strip())

    def handle_endtag(self, tag):
        if tag == "details" and self.nav_depth:
            self.in_more = False
        if tag == "nav" and self.nav_depth:
            self.nav_depth -= 1
        if tag == "header" and self.in_header:
            self.in_header = False


def _media_block(css: str, header: str) -> str:
    match = re.search(header, css)
    assert match is not None, header
    depth = 1
    index = match.end()
    while index < len(css) and depth:
        depth += (css[index] == "{") - (css[index] == "}")
        index += 1
    return css[match.end() : index - 1]


def test_header_fits_desktop_and_keeps_menu_inside_phone_viewport():
    css = (ROOT / "site/assets/site.css").read_text()
    script = (ROOT / "site/assets/site.js").read_text()
    assert "matchMedia" not in script
    assert "position: sticky" in css and ".nav-list {\n  display: flex;" in css
    compact = _media_block(css, r"@media\s*\(\s*max-width:\s*960px\s*\)\s*\{")
    phone = _media_block(css, r"@media\s*\(\s*max-width:\s*600px\s*\)\s*\{")
    assert "position: static" in compact
    assert re.search(r"\.nav-list\s*{[^}]*repeat\(3, minmax\(0, 1fr\)\)", phone)
    menu = css.split(".nav-more-links {\n  position: absolute;", 1)[1].split("}", 1)[0]
    assert "right: 0;" in menu and "width: min(17rem, calc(100vw - 32px));" in menu
    assert "max-height:" in menu and "overflow-y: auto;" in menu
    header = css.split(".topbar {", 1)[1].split("\nmain {", 1)[0]
    assert "overflow-x:" not in header
    assert "min-height: 44px;" in header
    assert ".nav-more summary:focus-visible" in header
    assert ".nav-primary [aria-current]" in header


def _scorecard_media(css: str) -> list[tuple[int, str, int]]:
    """Media blocks that style the scorecard row, in source order."""
    found = []
    pattern = r"@media\s*\(\s*max-width:\s*(\d+)px\s*\)\s*\{"
    for match in re.finditer(pattern, css):
        body = _media_block(css[match.start() :], pattern)
        if ".ev-cards" in body:
            found.append((match.start(), body, int(match.group(1))))
    return found


def _scorecard_columns(viewport: int, cards: int) -> int:
    """Column count implied by the scorecard caps. Five cards still use the four-up cap."""
    if viewport <= 600:
        return 1
    if cards >= 4 and viewport <= 1199:
        return 2
    if cards >= 3 and viewport <= 900:
        return 2
    return min(max(cards, 1), 4)


def test_scorecard_rows_use_equal_tracks():
    """Model cards share fr tracks. Caps keep a 56px rate inside the card."""
    css = (ROOT / "site/assets/site.css").read_text()
    template = (ROOT / "scripts/templates/live_eval.html.j2").read_text()
    assert template.count('class="ev-cards"') == 3
    cards = css[css.index(".ev-cards {") : css.index("}", css.index(".ev-cards {"))]
    assert "--ev-card-columns: 1;" in cards
    assert "grid-template-columns: repeat(var(--ev-card-columns), minmax(0, 1fr));" in cards
    assert "gap: 20px;" in cards
    for count in (2, 3, 4):
        marker = f".ev-cards:has(> .ev-card:nth-child({count})) {{"
        rule = css[css.index(marker) : css.index("}", css.index(marker))]
        assert f"--ev-card-columns: {count};" in rule
    media = _scorecard_media(css)
    assert [width for _, _, width in media] == [1199, 900, 600]
    wide, mid, phone = (body for _, body, _ in media)
    assert ".ev-cards:has(> .ev-card:nth-child(4))" in wide
    assert "--ev-card-columns: 2;" in wide
    assert "nth-child(3)" not in wide
    assert ".ev-cards:has(> .ev-card:nth-child(3))" in mid
    assert ".ev-cards:has(> .ev-card:nth-child(4))" in mid
    assert "--ev-card-columns: 2;" in mid
    assert ".ev-cards," in phone
    assert "--ev-card-columns: 1;" in phone
    for count in (2, 3, 4):
        assert f":has(> .ev-card:nth-child({count}))" in phone
    # 205px of 56px ink, 52px of card padding and the 1px border, on each side of the rate.
    minimum_track = 260
    big = css[css.index(".ev-big {") : css.index("}", css.index(".ev-big {"))]
    assert "font-size: 56px;" in big
    assert ".page-live-eval main {\n  max-width: 1200px;" in css
    narrow_page = _media_block(css, r"@media\s*\(\s*max-width:\s*750px\s*\)\s*\{")
    assert "padding: 28px 18px;" in narrow_page
    for viewport in (390, 601, 700, 800, 900, 1024, 1199, 1280):
        pad = 18 if viewport <= 750 else 28
        content = min(viewport, 1200) - 2 * pad
        for count in (1, 2, 3, 4, 5):
            columns = _scorecard_columns(viewport, count)
            track = (content - 20 * (columns - 1)) / columns
            assert track >= minimum_track, (viewport, count, columns, track)
    card = css[css.index(".ev-card {") : css.index("}", css.index(".ev-card {"))]
    assert "min-width: 0;" in card
    name = css[css.index(".ev-name {") : css.index("}", css.index(".ev-name {"))]
    stat = css[css.index(".ev-stat {") : css.index("}", css.index(".ev-stat {"))]
    assert "overflow-wrap: anywhere;" in name
    assert "display: block;" in stat and "width: 100%;" in stat
    assert "min-width: 0;" in stat and "overflow-wrap: anywhere;" in stat
    assert "text-wrap: pretty;" in stat
    assert ".ev-big small" not in css
    sweep_name = css[
        css.index("#effort-sweep .ev-name,") : css.index("}", css.index("#effort-sweep .ev-name,"))
    ]
    assert "white-space: nowrap;" in sweep_name
    sweep_pad = css[
        css.index("#effort-sweep .ev-name {") : css.index(
            "}", css.index("#effort-sweep .ev-name {")
        )
    ]
    assert "padding-right: 0;" in sweep_pad


def test_case_id_cells_do_not_break_mid_value():
    """Case ids in both live-eval case tables stay on one line."""
    css = (ROOT / "site/assets/site.css").read_text()
    marker = '.ev-cases th[scope="row"],'
    rule = css[css.index(marker) : css.index("}", css.index(marker))]
    assert "white-space: nowrap;" in rule
    assert "overflow-wrap: normal;" in rule
    assert "word-break: normal;" in rule
    assert '.ev-cases th[scope="row"] code' in rule


def test_materialized_positions_match_the_publication_checkpoint():
    checkpoint = json.loads((ROOT / "reports/opening-positions-checkpoint.json").read_text())
    target = ROOT / "reports/opening-positions.json"
    assert target.is_file(), "run scripts/materialize_opening_positions.py before docs tests"
    assert (
        hashlib.sha256(target.read_bytes()).hexdigest()
        == checkpoint["files"]["reports/opening-positions.json"]
    )


class TableParser(HTMLParser):
    void = (
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    )

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.parents = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            assert self.parents and "scroll" in self.parents[-1], (self.page, self.getpos())
        if tag not in self.void:
            self.parents.append((dict(attrs).get("class") or "").split())

    def handle_endtag(self, tag):
        if tag not in self.void:
            self.parents.pop()


@pytest.fixture(scope="module")
def built_site(tmp_path_factory):
    output = tmp_path_factory.mktemp("docs-site") / "output"
    return output, site.build(ROOT, output)


def test_published_text_uses_current_account(built_site):
    output, _ = built_site
    stale_references = []
    for path in sorted(output.rglob("*")):
        if not path.is_file():
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # Binary assets
        if "jfk-ssa" in content.casefold():
            stale_references.append(path.relative_to(output).as_posix())
    assert not stale_references, stale_references


def test_social_preview_footer_and_png():
    generator = runpy.run_path(ROOT / "scripts/build_social_preview.py")
    assert generator["FOOTER"] == "jfkbot / github.com/jfkbot/chess-analytics-lab"

    png = ROOT / "site/assets/social-preview.png"
    assert png.stat().st_size < 300_000
    with png.open("rb") as stream:
        assert stream.read(16) == b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        assert struct.unpack(">II", stream.read(8)) == (1200, 630)


def test_site_publishes_guides(built_site):
    output, result = built_site
    assert len(result["pages"]) == 15
    assert "portfolio.html" in result["pages"]
    assert "dashboard.html" in result["pages"]
    sources = result["sources"]
    cube_source = sources["data/public/dashboard_cube.parquet"]
    extract_source = sources["data/public/dashboard_extract.json"]
    assert cube_source["row_count"] == sum(cube_source["grain_counts"].values())
    assert "mart_id" not in cube_source and "build" not in cube_source
    assert extract_source["game_draw_rate_mart_id"]
    assert extract_source["build"]["source_snapshot_id"]
    generated = output / "assets/dashboard.json"
    assert result["outputs"]["assets/dashboard.json"] == site.digest(generated.read_bytes())
    dashboard = (output / "dashboard.html").read_text()
    filters = re.search(r"<fieldset disabled>(.*?)</fieldset>", dashboard, re.S)
    assert filters is not None
    for name in ("start", "end", "time_control", "color", "rating_band", "opening_family"):
        assert f'name="{name}"' in filters[1]
    assert '<button type="reset">' in filters[1]
    assert "3,669 of 99,117 eligible games ended in a draw (3.70%)" in dashboard
    assert "Cube provenance" in dashboard and "Extract provenance" in dashboard
    assert "do not establish cube-wide lineage" in dashboard
    assert 'href="site-build.json"' in dashboard
    assert result["sources"]["PORTFOLIO.md"] == site.digest((ROOT / "PORTFOLIO.md").read_bytes())
    assert result["local_links_checked"] > 50
    assert result["live_requests"] == result["data_downloads"] == 0
    evidence = (ROOT / "reports/decisions-routing-comparison.html").read_bytes()
    published = (output / "reports/decisions-routing-comparison.html").read_bytes()
    wrapped = rb'<div class="scroll">(<table>.*?</table>)</div>'
    assert published != evidence
    assert re.sub(wrapped, rb"\1", published, flags=re.S) == re.sub(
        wrapped, rb"\1", evidence, flags=re.S
    )
    for page in output.rglob("*.html"):
        TableParser(page).feed(page.read_text())
    assert set(p.name for p in (output / "reports").iterdir()) == {
        "decisions-routing-comparison.html",
        "move-quality-full-v1.json",
    }
    assert not any(".env" in str(p) for p in output.rglob("*"))
    comparison = (output / "comparison.html").read_text()
    assert "24 fresh questions" in comparison and 'id="routing-data"' in comparison
    assert "Known-opening" in (output / "metrics.html").read_text() or (
        "nonempty source opening family" in (output / "metrics.html").read_text()
    )
    assert "uv sync --locked" in (output / "demo.html").read_text()
    architecture = (output / "architecture.html").read_text()
    assert 'href="https://jfkbot.github.io/chess-analytics-lab/dbt-docs/"' in architecture
    assert "tiny fixture" in architecture
    placeholder = (output / "dbt-docs" / "index.html").read_text()
    assert "dbt docs generate" in placeholder
    assert site.PRIMARY_NAV == (
        ("Home", "index.html"),
        ("Dashboard", "dashboard.html"),
        ("Architecture", "architecture.html"),
        ("AI analysis", "comparison.html"),
        ("Portfolio", "portfolio.html"),
    )
    assert site.MORE_NAV == (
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
    primary = [path for _, path in site.PRIMARY_NAV]
    more = [path for _, path in site.MORE_NAV]
    labels = [label for label, _ in site.PRIMARY_NAV] + ["More"]
    labels += [label for label, _ in site.MORE_NAV]
    descriptions = set()
    for name in result["pages"]:
        parser = site.SiteLinks()
        text = (output / name).read_text()
        parser.feed(text)
        navigation = NavigationParser()
        navigation.feed(text)
        assert navigation.landmarks == ["Primary"]
        assert navigation.names == labels
        assert navigation.disclosures == [{"class": "nav-more"}]
        assert navigation.summaries == ([{"aria-current": "true"}] if name in more else [{}])
        assert [link["href"] for grouped, link in navigation.links if not grouped] == primary
        assert [link["href"] for grouped, link in navigation.links if grouped] == more
        destinations = [link["href"] for _, link in navigation.links]
        assert len(destinations) == len(set(destinations))
        assert set(destinations) == set(result["pages"])
        current = [link for _, link in navigation.links if "aria-current" in link]
        assert current == [{"href": name, "aria-current": "page"}]
        header = text.split('<header class="topbar"', 1)[1].split("</header>", 1)[0]
        assert '<span class="brand">Chess Analytics Lab</span>' in header
        assert "Learning lab" not in header
        assert "nav-toggle" not in header and "js-class.js" not in text
        if name == "import-games.html":
            assert "script-src 'self'" in text
            assert "unsafe-inline" not in text
        canonical = site.SITE_URL + ("" if name == "index.html" else name)
        assert f'<link rel="canonical" href="{canonical}">' in text
        assert f'<meta property="og:url" content="{canonical}">' in text
        assert f'content="{site.SITE_URL}assets/social-preview.png"' in text
        assert '<meta name="twitter:card" content="summary_large_image">' in text
        assert 'href="assets/favicon.svg"' in text and 'href="favicon.ico"' in text
        description = text.split('<meta name="description" content="', 1)[1].split('"', 1)[0]
        descriptions.add(description)
    assert len(descriptions) == len(result["pages"])
    css = (output / "assets/site.css").read_text()
    assert ".nav-compact" not in css and "nav-toggle" not in css and "html.js" not in css
    assert not (output / "assets/js-class.js").exists()
    assert (output / "favicon.ico").read_bytes() == (ROOT / "site/assets/favicon.ico").read_bytes()
    assert (output / "assets/opening-positions.json").read_bytes() == (
        ROOT / "reports/opening-positions.json"
    ).read_bytes()
    positions = site.checked_positions(ROOT)
    identifiers = {
        key
        for cohort in positions["cohorts"].values()
        for view in cohort["views"].values()
        for key in view["positions"]
    }
    assert {p.stem for p in (output / "assets/opening-positions").glob("*.svg")} == identifiers
    assert 'id="position-explorer"' in (output / "transpositions.html").read_text()
    analytics = (output / "transpositions.html").read_text()
    for name in ("cohort", "family", "kind"):
        assert f'<select id="position-{name}" disabled>' in analytics
    static_rows = analytics.split('<tbody id="position-rows">', 1)[1].split("</tbody>", 1)[0]
    assert static_rows.count("<tr>") == 20
    for cohort, label in (("elite_reference", "Elite"), ("rated_public", "Public 1000+")):
        games = positions["cohorts"][cohort]["denominator_games"]
        assert f'<option value="{cohort}">{label} · {games:,} games</option>' in analytics
    learning = (output / "opening-learning.html").read_text()
    assert 'id="position-coverage-chart"' in analytics
    assert 'id="position-depth-chart"' in analytics
    assert 'id="position-scatter-chart"' in analytics
    assert 'href="opening-learning.html#getting-more-games"' in analytics
    assert "opening-learning.html" in (output / "sitemap.xml").read_text()
    assert 'id="opening-data"' not in analytics
    assert 'id="opening-data"' in learning
    assert 'id="position-explorer"' not in learning
    metrics = (output / "metrics.html").read_text()
    assert "opening_positions.json" in metrics
    assert "Alternative-route share" in metrics
    index = (output / "index.html").read_text()
    assert 'href="portfolio.html">Portfolio overview</a>' in index.split("</header>", 1)[1]
    portfolio = (output / "portfolio.html").read_text()
    assert "Portfolio overview · Chess Analytics Lab" in portfolio
    assert '<article class="article">' in portfolio
    assert 'href="architecture.html"' in portfolio
    assert 'href="metrics.html"' in portfolio
    assert '<body class="page-portfolio">' in portfolio
    assert 'class="portfolio-intro"' in portfolio
    assert 'class="portfolio-lead"' in portfolio
    assert portfolio.count('class="portfolio-live-pill"') == 3
    assert "chess-analytics-lab.streamlit.app" not in portfolio
    assert portfolio.count('class="portfolio-card"') == 6
    topic_cards = portfolio.split('class="portfolio-grid"', 1)[1].split("</div>", 1)[0]
    assert re.findall(r'<section class="portfolio-card"><h2 id="([^"]+)">', topic_cards) == [
        "data-engineering",
        "metrics-and-dashboard",
        "ai-agents-and-evals",
        "local-demo",
    ]
    live_links = portfolio.split('<nav id="live"', 1)[1].split("</nav>", 1)[0]
    for href in (
        "dashboard.html",
        "live-eval.html",
        "trace-explorer.html",
    ):
        assert f'href="{site.SITE_URL}{href}"' in live_links
    assert f'href="{site.REPO_URL}README.md#five-minute-offline-demo"' in topic_cards
    assert portfolio.count(f'<p><a href="{site.REPO_URL}docs/DECISIONS.md">Decisions log</a>') == 1
    assert 'id="feature-timeline"' not in portfolio
    assert 'class="portfolio-arch"' in portfolio
    assert 'id="portfolio-stage-src"' in portfolio
    stages = portfolio.split('<ol class="portfolio-arch"', 1)[1].split("</ol>", 1)[0]
    assert "<a " not in stages and "From " not in stages
    for title, description in site.PORTFOLIO_STAGES.values():
        assert f"<strong>{title}</strong>" in stages
        assert f"<small>{description}</small>" in stages
    assert "Inputs: DuckDB / Parquet snapshots." in stages
    assert "Inputs: dbt marts + MetricFlow, Analytical corpus." in stages
    assert stages.count("data-connect-next") == 5
    hero = portfolio.split('<div class="hero">', 1)[1].split("</div>", 2)[2]
    assert '<p class="lead">' not in hero
    assert 'class="source-note"' not in portfolio
    assert "Generated from maintained Markdown" in architecture
    assert portfolio.count("Chess Analytics Lab turns chess game records") == 1
    assert 'href="https://github.com/jfkbot">John (jfkbot)</a>' in portfolio
    assert (
        "Offline replay checks" in topic_cards and "The coach has no live receipt." in topic_cards
    )
    assert f'href="{site.REPO_URL}docs/M7-DECEMBER.md"' not in portfolio
    for forbidden in ("```mermaid", "language-mermaid", "mermaid.initialize", "cdn.jsdelivr"):
        assert forbidden not in portfolio
    assert 'class="cards preview-cards"' in index
    assert "Drop in a PGN file" in index
    assert f'href="{site.REPO_URL}docs/M7-DECEMBER.md">December evaluation checkpoint</a>' in index
    assert "50/50 in each of three live runs" in index and "150/150 audits" in index
    assert "<code>gpt-6-luna</code>" in index and "TypeSafe's Jev classifier" in index
    report = (output / "live-eval.html").read_text()
    assert 'class="page-live-eval"' in report
    assert 'href="live-eval.html" aria-current="page"' in report
    assert "86.25%" in report and "97.50%" in report and "97.08%" in report
    assert "same pass-rate" not in report
    assert "does not separate" not in report
    assert "3,810.5" in report
    assert "same frozen inputs" in report
    assert "left out of the test" in report
    assert "boundary_budget" in report
    assert "needs_clarification" in report
    assert "public_extract.py" in report
    assert "implementation_sha256" in report
    assert "unexplained" not in report.lower()
    assert "under investigation" not in report.lower()
    assert "fonts.googleapis.com" not in report
    assert "data:font/woff2" not in report
    assert 'id="ev-heatmap-title"' in report and 'id="ev-heatmap-desc"' in report
    assert "were not re-run" not in report
    assert "recomputed from the rows" in report
    assert "GitHub run-id order" in report
    luna_at = report.index("live-eval-receipt-39494372489.json")
    sol_at = report.index("live-eval-receipt-39519293762.json")
    grok_at = report.index("live-eval-receipt-grok-4.7-low-r5-39541049632.json")
    medium_at = report.index("live-eval-receipt-grok-4.7-medium-r1-39583448999.json")
    high_at = report.index("live-eval-receipt-grok-4.7-high-r1-39583461520.json")
    low_at = report.index("live-eval-receipt-grok-4.7-low-r1-39588587088.json")
    assert luna_at < sol_at < grok_at < medium_at < high_at < low_at
    assert 'id="effort-sweep"' in report
    assert "Grok reasoning-effort sweep" in report
    assert "not strictly comparable" in report
    assert "06bc03a3eabab5bbf3b958ec" in report
    assert "bea194558220eb669940d8f3" in report
    assert "split_cohorts keeps the highest repeat count" in report
    assert "instruction hash is what keeps that run out of the sign test" in report
    assert 'data-sweep-slot="low-1"' not in report
    assert "1-repeat receipt not in this report yet" not in report
    assert "grok-4.7 · low (1f45f2)" not in report
    assert "grok-4.7 · low (aded2b)" not in report
    assert "low ×5" in report and "low ×1" in report
    sweep = report[report.index('id="effort-sweep"') : report.index('id="methods"')]
    assert "grok-4.7 · low</div>" in sweep or "grok-4.7 · low<" in sweep
    for title in ("grok-4.7 · low", "grok-4.7 · medium", "grok-4.7 · high"):
        assert title in sweep
    assert "(1f45f2)" not in sweep
    assert "(aded2b)" not in sweep
    assert "different instruction hash, stays the headline" in sweep
    assert "$0.22253" in sweep and "$0.322454" in sweep and "$0.408746" in sweep
    assert "reasoning effort <code>low</code> · run <code>1f45f2ec</code>" in sweep
    assert 'rel="preload"' in report
    assert "inter-latin-wght-normal.woff2" in report
    assert "live-eval.html" in (output / "sitemap.xml").read_text()


def test_move_quality_publishes_verified_tables_and_original_receipt(built_site):
    output, result = built_site
    receipt_path = Path("reports/move-quality-full-v1.json.gz")
    compressed = (ROOT / receipt_path).read_bytes()
    assert len(compressed) < 1_048_576
    raw = gzip.decompress(compressed)
    assert len(raw) == 3_566_871
    assert (output / receipt_path.with_suffix("")).read_bytes() == raw
    assert result["sources"][receipt_path.as_posix()] == site.digest(compressed)
    doc = (ROOT / "docs/MOVE_QUALITY_RESULTS.md").read_text()
    assert doc == site.move_quality_document(doc, json.loads(raw))
    assert re.findall(r"^#{1,2} .+$", doc, re.MULTILINE)[:3] == [
        "# Full move-quality live evaluation",
        "## Key findings",
        "## Method, scope and caveats",
    ]
    assert (
        doc.index("## Key findings")
        < doc.index("**HTML version:**")
        < doc.index("## Method, scope and caveats")
    )
    page = (output / "move-quality.html").read_text()
    assert 'href="reports/move-quality-full-v1.json" download' in page
    assert 'docs/adr/0134-offline-move-quality-eval.md#metrics">move-quality rubric</a>' in page
    assert "the ten cases used in the fresh pilot and the Google rerun" in page
    assert "**HTML version:**" not in page and "HTML version:" not in page
    main = page.split('<main id="main">', 1)[1].split("</main>", 1)[0]
    assert re.search(r"<h1>.*?</h1>\s*</div>\s*<article.*?<h2 id=\"key-findings\"", main, re.S)
    assert (
        main.index('id="key-findings"')
        < main.index('id="mq-scorecards"')
        < main.index('aria-label="On this page"')
        < main.index('id="method-scope-and-caveats"')
        < main.index("Argon's headline means use only 5 scored answers")
        < main.index('id="unexposed_90-headline"')
    )
    findings = main.split('id="key-findings"', 1)[1].split("</section>", 1)[0]
    assert (
        '<div class="scroll" tabindex="0" role="region" '
        'aria-label="Scrollable results table"><table>' in findings
    )
    assert re.findall(r"<th[^>]*>([^<]+)</th>", findings) == [
        "Model",
        "Tier",
        "No engine",
        "With engine",
        "Price",
        "Cost per correct",
    ]
    table_body = findings.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    rows = [
        re.findall(r"<td>(.*?)</td>", row)
        for row in re.findall(r"<tr>(.*?)</tr>", table_body, re.S)
    ]
    assert [(name, tier, price) for name, tier, _, _, price, _ in rows] == [
        ("GPT-6.3-Astra", "Top", "$4/$20 Batch"),
        ("Claude Opus 5.6", "Top", "$2/$10 Batch"),
        ("Gemini 4 Argon", "Top", "$2/$10 Batch<br>$4/$20 Standard"),
        ("GPT-6.2-Sol", "Mid", "$1/$5 Batch"),
        ("Gemini 4 Neon", "Mid", "$1.5/$7.5 Batch<br>$3/$15 Standard"),
        ("Claude Sonnet 5.6", "Mid", "$1/$5 Batch"),
    ]
    assert "USD per million input/output tokens" in findings
    assert "Google's with-engine arms used synchronous Standard rates" in findings
    assert (
        "The tiers are matched by price within each provider's lineup and are not each provider's "
        "flagship (" in findings
    )
    assert 'docs/adr/0136-live-move-quality-run-plan.md#matrix-and-prices">ADR 0136</a>' in findings
    assert findings.count("<li>") == 4
    assert "Astra, Opus, Sol, Neon, and Sonnet) had no significant pairwise differences" in findings
    assert "smallest unadjusted pairwise p = 0.0703" in findings
    assert "Only Argon scored significantly below every other model." in findings
    assert "Argon trailed price-matched Opus by 42.2 percentage points" in findings
    assert (
        "Mid-tier Sol matched the leaders and had the lowest cost per correct without the engine "
        "($0.002324)." in findings
    )
    assert "The engine improved all 6 models." in findings
    assert "Sonnet (+12.2 pp, p=0.013) and Sol (+8.9 pp, p=0.039)" in findings
    assert "Neon barely changed (+1.1 pp)" in findings
    assert "49 format errors and 14 explicit refusals out of 99 misses" in findings
    assert "10 fresh-pilot cases" in findings
    assert "correct answers across all 100 cases" in findings
    assert "Astra led" not in doc and "Astra led" not in page
    assert page.index('id="unexposed_90-headline"') < page.index('id="all_100"')
    assert page.index('id="all_100"') < page.index('id="exposed_10"')


def test_portfolio_move_quality_results_match_report(built_site):
    output, _ = built_site
    portfolio = (output / "portfolio.html").read_text()
    assert (
        portfolio.index('id="live"')
        < portfolio.index('id="move-quality-live-eval"')
        < portfolio.index('class="portfolio-arch"')
    )
    results = portfolio.split('id="move-quality-live-eval"', 1)[1].split("</section>", 1)[0]
    # The site build validates these links against the generated page and the repo.
    assert f'href="{site.SITE_URL}move-quality.html#key-findings"' in results
    assert f'href="{site.REPO_URL}docs/MOVE_QUALITY_RESULTS.md#run-and-receipt"' in results

    report = (ROOT / "docs/MOVE_QUALITY_RESULTS.md").read_text()
    run = re.search(
        r"The (.+?) run completed both arms for (.+?) models on the frozen\s+(\d+)-case", report
    )
    spend = re.search(r"Spend was OpenAI \$([\d.]+) \(cap [^)]+\), OpenRouter \$([\d.]+)", report)
    p_value = re.search(r"smallest unadjusted pairwise p = ([\d.]+)", report)
    sol_cost = re.search(r"^- Mid-tier Sol .*without the engine \(\$([\d.]+)\)", report, re.M)
    assert run and spend and p_value and sol_cost
    date, models, cases = run.groups()
    total = sum(map(Decimal, spend.groups()))
    assert (
        f"<strong>Run: {date}</strong> · {models} models · {cases} frozen cases"
        f" · with and without Stockfish · ${total:.2f} total" in results
    )
    grader = re.search(r"grader uses Stockfish\s+\d+ at depth (\d+)", report)
    assert grader and f"Stockfish at depth {grader[1]}" in results
    assert f"smallest unadjusted McNemar p = {Decimal(p_value[1]):.2f}" in results
    assert "5 highest-scoring models" in report
    assert "five highest-scoring models show no significant pairwise differences" in results
    assert "<code>unexposed_90</code>" in results
    assert "Mid-tier Sol" in results and f"${sol_cost[1]}" in results
    assert "top-tier Argon" in results
    for text in (report, results):
        assert "answer-format errors or explicit refusals" in text
    assert "USD per million input/output tokens" in report
    assert "USD per million input/output tokens" not in portfolio
    assert not re.search(r"\$[\d.]+\s*/\s*\$[\d.]+", portfolio)

    report_tiers = re.findall(r"^\| ([^|]+?) \| (Top|Mid) \|", report, re.M)
    assert len(report_tiers) == 6
    tier_lines = re.findall(r"<p><strong>(Top|Mid) tier:</strong> (.*?)\.</p>", results)
    assert [tier for tier, _ in tier_lines] == ["Top", "Mid"]
    portfolio_tiers = [(model, tier) for tier, line in tier_lines for model in line.split(", ")]
    assert sorted(portfolio_tiers) == sorted(report_tiers)
    assert "Tiers are price-matched within each provider's lineup." in results

    analyst_result = (
        "<p><strong>Analyst eval:</strong> 50/50 on the frozen December 1 holdout in each of "
        "three live repetitions (150/150 evidence/access audits). This is a fixed-case result, "
        "not general model accuracy.</p>"
    )
    assert analyst_result in results
    assert portfolio.count(analyst_result) == 1


MQ_CHART_NAMES = ("move-quality-accuracy-by-model.svg", "move-quality-cost-vs-accuracy.svg")
MQ_CHART_CAPTIONS = (
    "Accuracy by model and engine access on unexposed_90, with Wilson 95% confidence intervals.",
    "No-engine unexposed_90 accuracy with Wilson 95% confidence intervals "
    "versus cost per correct across all 100 cases.",
)
SVG_NS = {"svg": "http://www.w3.org/2000/svg"}


def test_move_quality_charts_follow_findings_and_publish_local_svgs(built_site):
    output, manifest = built_site
    page = (output / "move-quality.html").read_text()
    doc = (ROOT / "docs/MOVE_QUALITY_RESULTS.md").read_text()
    figures = re.search(
        r'<section class="mq-findings".*?</section><div class="mq-charts">(.*?)</div>\s*'
        r'<section aria-labelledby="mq-scorecards">',
        page,
        re.S,
    )
    assert figures is not None
    rendered = re.findall(
        r'<figure class="mq-chart">\s*<a href="([^"]+)">(.*?)</a>\s*'
        r"<figcaption>(.*?)</figcaption>",
        figures[1],
        re.S,
    )
    assert [ref for ref, _, _ in rendered] == [f"assets/{name}" for name in MQ_CHART_NAMES]
    assert [caption for _, _, caption in rendered] == list(MQ_CHART_CAPTIONS)
    chart_markdown = doc.split("<!-- GENERATED MOVE-QUALITY CHARTS -->", 1)[1].split(
        "<!-- END GENERATED MOVE-QUALITY SUMMARY -->", 1
    )[0]
    for (ref, inline, caption), name in zip(rendered, MQ_CHART_NAMES, strict=True):
        local_path = f"docs/images/{name}"
        svg = (output / ref).read_bytes()
        assert svg == (ROOT / local_path).read_bytes() == inline.encode()
        assert manifest["outputs"][ref] == manifest["sources"][local_path] == site.digest(svg)
        graphic = ElementTree.fromstring(svg)
        assert graphic.attrib["role"] == "img"
        assert graphic.attrib["viewBox"] == "0 0 356 398"
        title = graphic.find("svg:title", SVG_NS)
        desc = graphic.find("svg:desc", SVG_NS)
        assert title is not None and title.text
        assert desc is not None and desc.text and desc.text.startswith(caption)
        assert f"![{title.text}](images/{name})\n\n*{caption}*" in chart_markdown
        for key, element in (("aria-labelledby", title), ("aria-describedby", desc)):
            identifier = graphic.attrib[key]
            assert element.attrib["id"] == identifier
            assert page.count(f'id="{identifier}"') == 1
        background = graphic.find("svg:rect", SVG_NS)
        assert background is not None
        assert background.attrib["fill"] == "#f8f3e8"
        assert background.attrib["width"] == graphic.attrib["width"]
        assert background.attrib["height"] == graphic.attrib["height"]
        assert all("transform" not in t.attrib for t in graphic.findall(".//svg:text", SVG_NS))


def _chart_point(group, *, diamond):
    if diamond:
        mark = group.find("svg:polygon", SVG_NS)
        assert mark is not None
        top, _, bottom, _ = [tuple(map(float, p.split(","))) for p in mark.attrib["points"].split()]
        return top[0], (top[1] + bottom[1]) / 2
    mark = group.find("svg:circle", SVG_NS)
    assert mark is not None
    return float(mark.attrib["cx"]), float(mark.attrib["cy"])


def test_move_quality_charts_plot_receipt_accuracies_intervals_and_costs(built_site):
    output, _ = built_site
    accuracy, costs = [
        ElementTree.parse(output / "assets" / name).getroot() for name in MQ_CHART_NAMES
    ]
    receipt = json.loads(site.move_quality_receipt(ROOT))
    by_label = {site.MQ_NAMES[name][0]: model for name, model in receipt["models"].items()}
    expected_order = ["Astra", "Opus", "Argon", "Sol", "Neon", "Sonnet"]
    labels = {t.text: t.attrib for t in accuracy.findall("svg:text", SVG_NS)}
    xmin, xmax = (float(labels[tick]["x"]) for tick in ("30%", "100%"))
    cost_labels = {t.text: t.attrib for t in costs.findall("svg:text", SVG_NS)}
    cost_min, cost_max = (float(cost_labels[tick]["x"]) for tick in ("$0.002", "$0.024"))
    y30, y90 = (float(cost_labels[tick]["y"]) - 4 for tick in ("30%", "90%"))

    def accuracy_x(rate):
        return xmin + (rate - 0.3) / 0.7 * (xmax - xmin)

    def accuracy_y(rate):
        return y30 + (rate - 0.3) / 0.6 * (y90 - y30)

    rows = accuracy.findall("svg:g[@data-model]", SVG_NS)
    points = costs.findall("svg:g[@data-model]", SVG_NS)
    assert [row.attrib["data-model"] for row in rows] == expected_order
    assert [point.attrib["data-model"] for point in points] == expected_order
    for label, row, point in zip(expected_order, rows, points, strict=True):
        model = by_label[label]
        for arm in ("no_engine", "with_engine"):
            group = row.find(f"svg:g[@data-arm='{arm}']", SVG_NS)
            assert group is not None
            metrics = model["arms"][arm]
            ci = metrics["in_tolerance_wilson"]
            px, py = _chart_point(group, diamond=arm == "with_engine")
            assert px == pytest.approx(accuracy_x(metrics["in_tolerance_rate"]), abs=0.02)
            interval, *_ = group.findall("svg:line", SVG_NS)
            assert float(interval.attrib["x1"]) == pytest.approx(accuracy_x(ci["lower"]), abs=0.02)
            assert float(interval.attrib["x2"]) == pytest.approx(accuracy_x(ci["upper"]), abs=0.02)
            assert float(interval.attrib["y1"]) == float(interval.attrib["y2"]) == py
        metrics = model["arms"]["no_engine"]
        ci = metrics["in_tolerance_wilson"]
        cost = metrics["cost_usd"] / metrics["all_cases"]["correct"]
        px, py = _chart_point(point, diamond=model["tier"] == "top")
        expected_x = cost_min + math.log(cost / 0.002) / math.log(12) * (cost_max - cost_min)
        assert px == pytest.approx(expected_x, abs=0.02)
        assert py == pytest.approx(accuracy_y(metrics["in_tolerance_rate"]), abs=0.02)
        assert point.findtext("svg:text", namespaces=SVG_NS) == label
        interval, *_ = point.findall("svg:line", SVG_NS)
        assert float(interval.attrib["y1"]) == pytest.approx(accuracy_y(ci["lower"]), abs=0.02)
        assert float(interval.attrib["y2"]) == pytest.approx(accuracy_y(ci["upper"]), abs=0.02)
        assert float(interval.attrib["x1"]) == float(interval.attrib["x2"]) == px


def test_move_quality_accuracy_offsets_equal_arms():
    receipt = json.loads(site.move_quality_receipt(ROOT))
    headline = site.mq_headline(receipt)
    neon = "google/gemini-4-neon"
    headline.correct[neon, "with_engine"] = headline.correct[neon, "no_engine"]
    chart = ElementTree.fromstring(site.move_quality_charts(receipt, headline)[MQ_CHART_NAMES[0]])
    row = chart.find("svg:g[@data-model='Neon']", SVG_NS)
    assert row is not None
    no_engine, with_engine = row.findall("svg:g[@data-arm]", SVG_NS)
    x1, y1 = _chart_point(no_engine, diamond=False)
    x2, y2 = _chart_point(with_engine, diamond=True)
    assert x1 == x2 and y2 - y1 >= 12
    connector = row.find("svg:line", SVG_NS)
    assert connector is not None
    assert [float(connector.attrib[key]) for key in ("x1", "y1", "x2", "y2")] == [x1, y1, x2, y2]


@pytest.mark.parametrize(
    ("name", "missing"), [(MQ_CHART_NAMES[0], True), (MQ_CHART_NAMES[1], False)]
)
def test_move_quality_build_rejects_chart_drift_and_write_regenerates(
    tmp_path, monkeypatch, name, missing
):
    docs = tmp_path / "docs"
    docs.mkdir()
    shutil.copy2(ROOT / "docs" / site.MOVE_QUALITY_DOC, docs)
    receipt = tmp_path / site.MOVE_QUALITY_RECEIPT
    receipt.parent.mkdir()
    shutil.copy2(ROOT / site.MOVE_QUALITY_RECEIPT, receipt)

    monkeypatch.setattr(
        sys, "argv", ["build_docs_site.py", "--project", str(tmp_path), "--write-move-quality"]
    )
    site.main()
    chart = docs / "images" / name
    if missing:
        chart.unlink()
    else:
        chart.write_bytes(chart.read_bytes() + b"<!-- changed -->\n")
    with pytest.raises(
        ValueError, match=rf"Stale or missing move-quality chart: docs/images/{name}"
    ):
        site.build(tmp_path, tmp_path / "work" / "output")
    site.main()
    for filename in MQ_CHART_NAMES:
        assert (docs / "images" / filename).read_bytes() == (
            ROOT / "docs/images" / filename
        ).read_bytes()


@pytest.mark.parametrize(
    ("original", "altered"),
    [
        ("| Gemini 4 Argon | Top |", "| Gemini 4 Argon | Mid |"),
        ("| $2/$10 Batch |", "| $4/$20 Batch |"),
        ("$4/$20 Standard |", "$2/$10 Standard |"),
        ("| 76/90 |", "| 75/90 |"),
        ("| 82/90 |", "| 81/90 |"),
        ("| $0.002324 |", "| $0.002325 |"),
        ("unadjusted pairwise p = 0.0703", "unadjusted pairwise p = 0.0704"),
        ("42.2 percentage points", "38 percentage points"),
        ("Mid-tier Sol matched the leaders", "Mid-tier Neon matched the leaders"),
        ("+12.2 pp, p=0.013", "+11.2 pp, p=0.013"),
        ("14 explicit refusals out of 99 misses", "15 explicit refusals out of 99 misses"),
        ("the 10 fresh-pilot cases", "the 9 fresh-pilot cases"),
        ("only 5 scored answers", "only 6 scored answers"),
        ("and 7 with access", "and 8 with access"),
    ],
)
def test_move_quality_page_rejects_altered_headline_figures(tmp_path, original, altered):
    raw = site.move_quality_receipt(ROOT)
    doc = (ROOT / "docs" / site.MOVE_QUALITY_DOC).read_text()
    assert original in doc
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / site.MOVE_QUALITY_DOC).write_text(doc.replace(original, altered, 1))
    with pytest.raises(ValueError, match="Stale move-quality results"):
        site.move_quality_page(tmp_path, raw)


def test_site_checks_positions_once_and_rebuild_preserves_source_evidence(tmp_path):
    evidence = ROOT / "reports/decisions-routing-comparison.html"
    before = evidence.read_bytes()
    output = tmp_path / "output"
    with patch.object(site, "checked_positions", wraps=site.checked_positions) as check:
        site.build(ROOT, output)
    check.assert_called_once_with(ROOT)
    site.build(ROOT, output)
    assert evidence.read_bytes() == before


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("reports/decisions-fresh-pass-1.json", "Frozen comparison report hash changed"),
        ("evals/cases/jev_routing_v1.tsv", "Frozen route case hash changed"),
        ("evals/cases/decisions_routing_v1.json", "Frozen route case hash changed"),
    ],
)
def test_publication_rejects_changed_frozen_run(tmp_path, path, reason):
    for folder in ("reports", "evals/cases"):
        (tmp_path / folder).mkdir(parents=True)
    for name in site.REPORTS:
        shutil.copy2(ROOT / "reports" / name, tmp_path / "reports" / name)
    for name in (
        "jev_routing_v1.tsv",
        "jev_routing_v1_manifest.json",
        "decisions_routing_v1.json",
        "decisions_routing_v1_manifest.json",
    ):
        shutil.copy2(ROOT / "evals/cases" / name, tmp_path / "evals/cases" / name)
    site.routing(tmp_path)
    frozen = tmp_path / path
    frozen.write_bytes(frozen.read_bytes() + b"\n")
    with pytest.raises(ValueError, match=reason):
        site.routing(tmp_path)


def test_portfolio_reads_root_source_and_rewrites_links(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/PORTFOLIO.md").write_text("Unmaintained duplicate")
    (tmp_path / "docs/ARCHITECTURE.md").write_text("# Pipeline")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/pipeline.py").write_text("# Source")
    (tmp_path / "PORTFOLIO.md").write_text(
        "# Root portfolio\n\n"
        "[Guide](docs/ARCHITECTURE.md#pipeline)\n"
        "[Source](src/pipeline.py#L1)\n"
        "[Directory](src/)\n"
        "[Web](https://example.com/path?q=1#section)\n"
        "[HTTP](http://example.com/)\n"
        "[Section](#root-portfolio)\n\n"
        "```mermaid\nflowchart LR\n  source --> ingest\n```\n"
        "\n## Local demo\n\n"
        "```sh\nchesslab demo\n```\n"
    )
    content = site.md(tmp_path, "PORTFOLIO.md")
    assert "Root portfolio" in content and "Unmaintained duplicate" not in content
    for url in (
        "architecture.html#pipeline",
        site.REPO_URL + "src/pipeline.py#L1",
        site.REPO_URL + "src",
        "https://example.com/path?q=1#section",
        "http://example.com/",
        "#root-portfolio",
    ):
        assert f'href="{url}"' in content
    assert "mermaid" not in content and "flowchart LR" not in content
    assert 'class="portfolio-arch"' in content
    assert 'id="portfolio-stage-source"' in content
    assert "<strong>source</strong>" in content
    assert "Inputs: source." in content
    assert 'id="portfolio-stage-source" data-connect-next' in content
    assert 'href="#portfolio-stage-source"' not in content
    assert '<code class="language-sh">' in content


@pytest.mark.parametrize("target", ["missing.md", "missing/", "../outside.md"])
def test_portfolio_rejects_missing_or_outside_relative_targets(tmp_path, target):
    (tmp_path / "PORTFOLIO.md").write_text(f"[Invalid]({target})")
    with pytest.raises(ValueError, match="Missing or outside-repository Markdown target"):
        site.md(tmp_path, "PORTFOLIO.md")


def test_transposition_routes_share_one_legal_position():
    example = site.transposition_example()
    assert example["kind"] == "illustrative_legal_routes_not_observed_training_results"
    routes = example["routes"]
    assert routes[0]["states"][-1]["position_key"] == routes[1]["states"][-1]["position_key"]
    assert routes[0]["states"][-1]["to_move"] == "White"
    assert len(routes[0]["states"]) == 7


def _without_svg(value):
    if isinstance(value, dict):
        assert "svg" not in value
        for item in value.values():
            _without_svg(item)
    elif isinstance(value, list):
        for item in value:
            _without_svg(item)


def test_opening_boards_are_prerendered_without_an_html_sink():
    """CodeQL js/xss-through-dom: do not assign builder SVG through innerHTML."""
    script = (ROOT / "site/assets/site.js").read_text()
    assert "innerHTML" not in script
    assert "insertAdjacentHTML" not in script
    assert "DOMParser" not in script
    html = site.transpositions()
    assert 'aria-label="Opening board after six half-moves, White to move"' in html
    frames = re.findall(r'<div class="opening-frame"[^>]*>', html)
    assert len(frames) == 14
    assert frames.count('<div class="opening-frame" data-route="0" data-ply="6">') == 1
    assert sum(" hidden" in frame for frame in frames) == 13
    parts = html.split('<div class="opening-frame"')[1:]
    seen = set()
    for part in parts:
        frame, _, _rest = part.partition("</div>")
        identifiers = set(re.findall(r'\bid="([^"]+)"', frame))
        hrefs = set(re.findall(r'href="#([^"]+)"', frame))
        assert hrefs and hrefs <= identifiers
        assert identifiers.isdisjoint(seen)
        seen.update(identifiers)
        assert 'id="white-pawn"' not in frame
    payload = html.split('id="opening-data">', 1)[1].split("</script>", 1)[0]
    data = json.loads(payload)
    _without_svg(data)
    assert data["routes"][0]["states"][6]["to_move"] == "White"
    assert data["routes"][0]["states"][6]["san"] == "d5"
    assert "<svg" not in payload


def test_homepage_preview_reads_checked_reports():
    positions = site.checked_positions(ROOT)
    html = site.homepage_preview(ROOT, positions)
    corpus = json.loads((ROOT / "reports/opening-corpus.json").read_text())
    elite = positions["cohorts"]["elite_reference"]["views"]["all"]
    checkpoint = json.loads((ROOT / "reports/decisions-checkpoint.json").read_text())
    run = next(
        item
        for item in checkpoint["runs"]
        if item["report"] == "decisions-historical-test.json" and item["split"] == "test"
    )
    assert f'<span class="preview-stat">{corpus["counts"]["training_games"]:,}</span>' in html
    assert f'<span class="preview-stat">{elite["transposing_positions"]:,}</span>' in html
    assert f"{elite['denominator_games']:,}" in html
    assert f'<span class="preview-stat">{run["correct"]}/{run["cases"]}</span>' in html
    assert "OpenAI Decisions classifier" in html
    assert "A separate test checks the final answers." in html
    answers = checkpoint["retained_final_answer_comparison"]["arms"]["baseline"]
    paired = json.loads((ROOT / "reports/M8-e2e-checkpoint.json").read_text())
    assert answers == paired["arms"]["baseline"]
    assert f"{answers['answerable_passed']}/{answers['answerable_total']}" in html
    assert f"{answers['boundary_passed']}/{answers['boundary_total']}" in html
    assert "direct analyst (baseline)" in html
    assert "retained_final_answer_comparison (baseline)" in html
    assert "Questions it should decline" in html
    assert "boundary" not in html.lower()
    answerable_pct = 100 * answers["answerable_passed"] / answers["answerable_total"]
    decline_pct = 100 * answers["boundary_passed"] / answers["boundary_total"]
    assert f'style="width: {answerable_pct:.1f}%"' in html
    assert f'style="width: {decline_pct:.1f}%"' in html
    assert "Drop in a PGN" in html
    assert "Analyze games" in html
    analyze = html.split('href="import-games.html"', 1)[1]
    assert "preview-stat" not in analyze
    assert 'role="img"' in html
    assert "vertical axis runs from 0 to 0.50" in html
    for href in (
        "architecture.html",
        "transpositions.html",
        "comparison.html",
        "import-games.html",
    ):
        assert f'class="card preview-card" href="{href}"' in html


def test_opening_corpus_panel_matches_the_checked_report():
    report = json.loads((ROOT / "reports/opening-corpus.json").read_text())
    html = site.opening_corpus(ROOT)
    assert "opening-corpus-data" not in html
    sources = report["training_sources"]
    rows = re.findall(r'<tr data-cohort="(\w+)"( hidden)?>(.*?)</tr>', html, re.S)
    assert len(rows) == len(sources) == 10
    for (cohort, hidden, row), source in zip(rows, sources, strict=True):
        assert cohort == source["cohort"]
        assert bool(hidden) == (cohort != "elite_reference")
        assert re.findall(r"<td[^>]*>(.*?)</td>", row) == [
            source["period"],
            "Elite reference" if cohort == "elite_reference" else "Public 1000+",
            f"{source['games']:,}",
            f"{source['first_date']} to {source['last_date']}",
            f"{source['minimum_rating']:,}",
        ]
    for cohort in ("elite_reference", "rated_public", "all"):
        games = sum(s["games"] for s in sources if cohort == "all" or s["cohort"] == cohort)
        assert f'<option value="{cohort}" data-count="{games:,}">' in html
    elite = report["counts"]["elite_training_games"]
    assert f'id="opening-cohort-count">{elite:,}</strong>' in html
    assert f"<noscript>The default Elite cohort contains {elite:,} games." in html


def test_opening_corpus_rejects_inconsistent_bands(tmp_path):
    report = json.loads((ROOT / "reports/opening-corpus.json").read_text())
    report["rating_bands"] = {"1000-1599": 1}
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports/opening-corpus.json").write_text(json.dumps(report))
    with pytest.raises(ValueError, match="rating bands do not reconcile"):
        site.opening_corpus(tmp_path)


def test_build_rejects_inconsistent_rating_bands(tmp_path, monkeypatch):
    corpus = ROOT / "reports/opening-corpus.json"
    report = json.loads(corpus.read_text())
    report["rating_bands"] = {"1000-1599": 1}
    read_text = Path.read_text

    def read_report(path, *args, **kwargs):
        return json.dumps(report) if path == corpus else read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_report)
    with pytest.raises(ValueError, match="opening corpus rating bands do not reconcile"):
        site.build(ROOT, tmp_path / "output")


def test_unrelated_output_and_missing_links_are_rejected(tmp_path):
    output = tmp_path / "unrelated"
    output.mkdir()
    note = output / "keep.txt"
    note.write_text("Owner content")
    with pytest.raises(ValueError, match="not a generated site"):
        site.build(ROOT, output)
    assert note.read_text() == "Owner content"
    (output / "index.html").write_text('<a href="missing.html">Missing</a>')
    with pytest.raises(ValueError, match="Broken generated link"):
        site.validate_site(output)


def test_link_checker_catches_moved_github_modules_and_missing_anchors(tmp_path):
    output = tmp_path / "site"
    output.mkdir()
    page = output / "index.html"
    page.write_text(f'<a href="{site.REPO_URL}src/chess_analytics/ingest.py">Code</a>')
    with pytest.raises(ValueError, match="Broken generated link"):
        site.validate_site(output, ROOT)
    page.write_text('<h1 id="main">Home</h1><a href="#missing">Section</a>')
    with pytest.raises(ValueError, match="Broken generated anchor"):
        site.validate_site(output, ROOT)
    page.write_text(
        '<h1 id="main">Home</h1><a href="#main">Section</a>'
        f'<a href="{site.REPO_URL}src/chess_analytics/ingest/pipeline.py">Code</a>'
        f'<a href="{site.REPO_URL}docs/DEMO.md#2-build-and-check-the-synthetic-snapshots">Demo</a>'
    )
    assert site.validate_site(output, ROOT) == 3
    page.write_text(f'<a href="{site.REPO_URL}docs/DEMO.md#missing">Demo</a>')
    with pytest.raises(ValueError, match="Broken generated anchor"):
        site.validate_site(output, ROOT)
    page.write_text(f'<a href="{site.REPO_URL}src/chess_analytics/game_import.py#L1-L4">Code</a>')
    assert site.validate_site(output, ROOT) == 1
    page.write_text(f'<a href="{site.REPO_URL}src/chess_analytics/game_import.py#L99999">Code</a>')
    with pytest.raises(ValueError, match="Broken generated anchor"):
        site.validate_site(output, ROOT)


def test_homepage_preview_answer_accuracy_follows_checkpoint_json(tmp_path):
    reports = tmp_path / "reports"
    reports.mkdir()
    for name in (
        "opening-corpus.json",
        "decisions-checkpoint.json",
        "decisions-historical-test.json",
        "M8-e2e-checkpoint.json",
    ):
        shutil.copy2(ROOT / "reports" / name, reports / name)
    checkpoint_path = reports / "decisions-checkpoint.json"
    paired_path = reports / "M8-e2e-checkpoint.json"
    checkpoint = json.loads(checkpoint_path.read_text())
    paired = json.loads(paired_path.read_text())
    original = dict(checkpoint["retained_final_answer_comparison"]["arms"]["baseline"])
    mutated_passed = original["answerable_passed"] - 1
    mutated_decline = original["boundary_passed"] - 1
    for payload in (checkpoint["retained_final_answer_comparison"]["arms"], paired["arms"]):
        payload["baseline"]["answerable_passed"] = mutated_passed
        payload["baseline"]["boundary_passed"] = mutated_decline
    checkpoint_path.write_text(json.dumps(checkpoint))
    paired_path.write_text(json.dumps(paired))
    html = site.homepage_preview(tmp_path, site.checked_positions(ROOT))
    assert f"{mutated_passed}/{original['answerable_total']}" in html
    assert f"{mutated_decline}/{original['boundary_total']}" in html
    assert f"{original['answerable_passed']}/{original['answerable_total']}" not in html
    helper = site.retained_answer_accuracy(tmp_path)
    assert helper["answerable_passed"] == mutated_passed
    assert helper["decline_passed"] == mutated_decline
    assert helper["arm"] == "baseline"


def test_homepage_preview_rejects_disagreeing_answer_checkpoints(tmp_path):
    reports = tmp_path / "reports"
    reports.mkdir()
    for name in ("decisions-checkpoint.json", "M8-e2e-checkpoint.json"):
        shutil.copy2(ROOT / "reports" / name, reports / name)
    paired_path = reports / "M8-e2e-checkpoint.json"
    paired = json.loads(paired_path.read_text())
    paired["arms"]["baseline"]["answerable_passed"] = 0
    paired_path.write_text(json.dumps(paired))
    with pytest.raises(ValueError, match="Final-answer checkpoints do not reconcile"):
        site.retained_answer_accuracy(tmp_path)


def test_homepage_rejects_disagreeing_final_answer_checkpoints(tmp_path):
    (tmp_path / "reports").mkdir()
    for name in ("opening-corpus.json", "M8-e2e-checkpoint.json", "decisions-checkpoint.json"):
        shutil.copy2(ROOT / "reports" / name, tmp_path / "reports" / name)
    checkpoint = tmp_path / "reports/M8-e2e-checkpoint.json"
    data = json.loads(checkpoint.read_text())
    data["arms"]["baseline"]["passed"] = 32
    checkpoint.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Final-answer checkpoints do not reconcile"):
        site.homepage_results(tmp_path)


@pytest.mark.parametrize("damage", ["denominator", "coverage", "route", "hash"])
def test_position_publication_rejects_inconsistent_evidence(tmp_path, damage):
    checkpoint = json.loads((ROOT / "reports/opening-positions-checkpoint.json").read_text())
    for name in {
        *checkpoint["files"],
        "reports/opening-corpus.json",
        "reports/opening-positions-checkpoint.json",
    }:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    path = tmp_path / "reports/opening-positions.json"
    data = json.loads(path.read_text())
    cohort = data["cohorts"]["elite_reference"]
    if damage == "denominator":
        cohort["denominator_games"] += 1
    elif damage == "coverage":
        cohort["views"]["all"]["rankings"]["transposing"]["top_20_game_coverage"] = (
            cohort["denominator_games"] + 1
        )
    elif damage == "route":
        next(iter(cohort["views"]["all"]["positions"].values()))["routes"][0]["uci"] = "e2e5"
    if damage == "hash":
        path.write_text(path.read_text() + "\n")
    else:
        path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        site.checked_positions(tmp_path)


def test_import_page_has_bounded_checked_reference_and_local_runtime(built_site):
    output, _ = built_site
    text = (output / "import-games.html").read_text()
    assert "connect-src 'none'" in text and "worker-src 'self'" in text
    assert 'type="file"' in text and "game-import-ui.js" in text
    encoded = text.split('id="import-reference-data">', 1)[1].split("</script>", 1)[0]
    reference = json.loads(encoded)
    checked = site.checked_positions(ROOT)
    assert reference["corpus_snapshot_id"] == checked["corpus_snapshot_id"]
    for cohort, payload in reference["cohorts"].items():
        for view, data in payload["views"].items():
            expected = checked["cohorts"][cohort]["views"][view]
            for kind, ids in data["rankings"].items():
                assert ids == expected["rankings"][kind]["ids"] and len(ids) <= 20
            for identifier, position in data["positions"].items():
                original = expected["positions"][identifier]
                assert position["position_key"] == original["position_key"]
                assert position["routes"] == [{"uci": r["uci"]} for r in original["routes"]]
                assert len(position["routes"]) <= 3
    assert len(list((output / "assets/pieces").glob("*.svg"))) == 12
    assert (output / "assets/vendor/chess-1.4.0.mjs").read_bytes() == (
        ROOT / "site/assets/vendor/chess-1.4.0.mjs"
    ).read_bytes()
    assert (output / "assets/import-example.pgn").read_bytes() == (
        ROOT / "tests/fixtures/imports/authored-games.pgn"
    ).read_bytes()
    assert "local_user_opening_analysis" in (output / "metrics.html").read_text()


def test_trace_explorer_publishes_fixture_traces(built_site):
    output, manifest = built_site
    page = (output / "trace-explorer.html").read_text()
    assert '<a href="trace-explorer.html" aria-current="page">Trace Explorer</a>' in page
    assert "trace-explorer.html" in (output / "sitemap.xml").read_text()
    paths = sorted((ROOT / "tests/fixtures/traces").glob("*.jsonl"))
    assert len(paths) == 2
    for path in paths:
        records = [json.loads(line) for line in path.read_text().splitlines()]
        trace_id = records[0]["trace_id"]
        assert f'href="#trace-{trace_id}"' in page and f'id="trace-{trace_id}"' in page
        assert trace_id[:8] in page and path.name in page and records[0]["name"] in page
        assert manifest["sources"][path.relative_to(ROOT).as_posix()] == site.digest(
            path.read_bytes()
        )
    assert 'aria-label="Choose a trace"' in page
    assert '<label>Status <select name="status">' in page
    assert '<label>Kind <select name="kind">' in page and 'aria-live="polite"' in page
    assert page.count('class="trace-row"') == page.count('class="trace-inspector"') == 29
    assert page.count('style="--depth: 0"') == 4
    assert page.count('style="--depth: 1"') == 25
    for kind in ("agent", "llm", "tool", "eval"):
        assert f'<span class="badge">{kind}</span>' in page
    assert '<span class="badge trace-ok">ok</span>' in page
    assert '<span class="badge trace-error">error</span>' in page
    assert 'data-status="error" data-kind="tool"' in page
    assert "1db848e1516f9215" in page and "DuckDB query exceeded the fixture timeout" in page
    assert "evidence_id" in page and "tool.name" in page and "No events." in page


def test_trace_and_retrieval_builds_are_deterministic(built_site, tmp_path):
    first, _ = built_site
    second = tmp_path / "second"
    site.build(ROOT, second)
    for name in ("trace-explorer.html", "retrieval.html", "site-build.json"):
        assert (first / name).read_bytes() == (second / name).read_bytes()


def _retrieval_table_rows(page: str, table_id: str) -> list[tuple[str, ...]]:
    table = re.search(rf'<table id="{table_id}"[^>]*>.*?</table>', page, re.S)
    assert table is not None, table_id
    return [
        tuple("".join(cell.itertext()).strip() for cell in row)
        for row in ElementTree.fromstring(table[0]).findall("./*/tr")
    ]


def test_retrieval_publishes_frozen_benchmark(built_site):
    output, manifest = built_site
    page = (output / "retrieval.html").read_text()
    assert '<a href="retrieval.html" aria-current="page">Retrieval benchmark</a>' in page
    assert f"<loc>{site.SITE_URL}retrieval.html</loc>" in (output / "sitemap.xml").read_text()
    assert f'href="{site.REPO_URL}docs/adr/0131-duckdb-hybrid-retrieval-evals.md"' in page
    assert "latency" not in page.lower()

    qrels_path = "evals/retrieval/qrels_v1.json"
    with connect() as conn:
        build_index(conn, ROOT)
        report = evaluate_benchmark(conn, load_qrels(ROOT / qrels_path))
    gate = check_ablation_gate(report)
    assert f"<code>{qrels_path}</code>" in page
    assert f"<code>{report['qrels_sha256']}</code>" in page
    assert manifest["sources"][qrels_path] == report["qrels_sha256"]
    for label, expected in (
        ("Documents", report["corpus_docs"]),
        ("Chunks", report["corpus_chunks"]),
        ("Dev queries", report["query_counts"]["dev"]),
        ("Test queries", report["query_counts"]["test"]),
        ("Total queries", report["query_counts"]["overall"]),
    ):
        assert f"<dt>{label}</dt><dd>{expected}</dd>" in page

    arms = {"bm25": "BM25", "vector": "Hashed vector", "hybrid": "Hybrid RRF"}
    metrics = {
        "recall_at_5": "Recall@5",
        "recall_at_10": "Recall@10",
        "mrr_at_10": "MRR@10",
        "ndcg_at_5": "NDCG@5",
        "ndcg_at_10": "NDCG@10",
    }
    for split in ("dev", "test"):
        expected_rows = [("Arm", *metrics.values())]
        for mode, label in arms.items():
            scores = report["metrics"][split][mode]
            expected_rows.append((label, *(f"{scores[key]:.3f}" for key in metrics)))
        assert _retrieval_table_rows(page, f"retrieval-{split}") == expected_rows

    heading = re.search(r'<h2 id="retrieval-gate-title"[^>]*>.*?</h2>', page, re.S)
    assert heading is not None
    overall = "Pass" if gate["passed"] else "Fail"
    assert "".join(ElementTree.fromstring(heading[0]).itertext()) == f"Ablation gate {overall}"
    checks = _retrieval_table_rows(page, "retrieval-gate")[1:]
    assert checks == [
        (
            check["split"].capitalize(),
            metrics[check["metric"]],
            f"{check['hybrid']:.3f}",
            f"{check['floor']:.3f}",
            arms[check["baseline"]],
            f"{check['baseline_score']:.3f}",
            f"{check['loss']:.3f}",
            f"{check['margin']:.2f}",
            "Pass" if check["passed"] else "Fail",
        )
        for check in gate["checks"]
    ]


def test_portfolio_build_is_deterministic(built_site, tmp_path):
    first, _ = built_site
    second = tmp_path / "second-portfolio"
    site.build(ROOT, second)
    for name in ("portfolio.html", "assets/site.css", "site-build.json"):
        assert (first / name).read_bytes() == (second / name).read_bytes()


def test_portfolio_grids_use_fixed_equal_columns():
    css = (ROOT / "site/assets/site.css").read_text().split("body.page-portfolio {", 1)[1]
    desktop = _media_block(css, r"@media\s*\(\s*min-width:\s*961px\s*\)\s*\{")
    phone = _media_block(css, r"@media\s*\(\s*max-width:\s*600px\s*\)\s*\{")
    assert "auto-fit" not in css and "auto-fill" not in css
    assert "overflow-wrap: anywhere;" in _media_block(css, r"\.portfolio\s*\{")
    for selector, columns in (("portfolio-grid", 2), ("portfolio-arch", 4)):
        rule = rf"\.{selector}\s*\{{"
        assert f"grid-template-columns: repeat({columns}, minmax(0, 1fr));" in _media_block(
            desktop, rule
        )
        assert "grid-template-columns: minmax(0, 1fr);" in _media_block(phone, rule)


def test_trace_explorer_empty_sources(tmp_path):
    page, paths = site.trace_explorer(tmp_path)
    assert "No traces to display." in page and paths == []
    source = tmp_path / "reports/coach/traces/empty.jsonl"
    source.parent.mkdir(parents=True)
    source.touch()
    page, paths = site.trace_explorer(tmp_path)
    assert "No traces to display." in page and "No spans recorded in" in page
    assert paths == [source]


def test_trace_explorer_prefers_reports_and_escapes_span_fields(tmp_path):
    fixture = ROOT / "tests/fixtures/traces/coach_sample_a.jsonl"
    fallback = tmp_path / fixture.relative_to(ROOT)
    fallback.parent.mkdir(parents=True)
    shutil.copy2(fixture, fallback)
    report = tmp_path / "reports/coach/traces/report.jsonl"
    report.parent.mkdir(parents=True)
    record = json.loads(fixture.read_text().splitlines()[0])
    record.update(name="<b>span</b>", start_ms=0, end_ms=0)
    record["events"] = [{"name": "<b>event</b>", "timestamp_ms": 0, "attributes": {"z": "<b>"}}]
    report.write_text(json.dumps(record) + "\n")
    page, paths = site.trace_explorer(tmp_path)
    assert paths == [report] and fixture.name not in page
    assert "&lt;b&gt;span&lt;/b&gt;" in page and "&lt;b&gt;event&lt;/b&gt;" in page
    assert "&#34;&lt;b&gt;&#34;" in page and "width: 0.000000%" in page
    report.write_text("{}\n")
    with pytest.raises(ValueError, match=r"Invalid trace source .*report\.jsonl: line 1:"):
        site.trace_explorer(tmp_path)


def test_import_publication_rejects_changed_vendor(tmp_path):
    vendor = tmp_path / "site/assets/vendor"
    shutil.copytree(ROOT / "site/assets/vendor", vendor)
    (vendor / "chess-1.4.0.mjs").write_text("modified dependency")
    with pytest.raises(ValueError, match="Vendored chess library hash changed"):
        site.game_import(tmp_path, tmp_path / "output", positions={})


def test_pages_pr_preview_keeps_the_deploy_guard():
    workflow = (ROOT / ".github/workflows/pages.yml").read_text()
    preview = workflow.split("      - name: Downloadable PR preview\n", 1)[1]
    preview, pages_upload = preview.split("      - uses: actions/upload-pages-artifact@", 1)
    pages_upload, deploy = pages_upload.split("\n  deploy:", 1)
    assert "if: github.event_name == 'pull_request'" in preview
    assert "uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9" in preview
    assert "path: work/docs-site" in preview
    assert "include-hidden-files: true" in preview
    assert "if-no-files-found: error" in preview
    guard = "if: github.ref == 'refs/heads/main' && github.event_name != 'pull_request'"
    assert f"\n        {guard}\n" in pages_upload
    assert f"\n    {guard}\n" in deploy
    assert "tests/test_dashboard_cube.py tests/test_dashboard_export.py" in workflow
    assert "actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce" in workflow


def test_explorer_publishes_only_all_openings_and_loads_locally(built_site):
    output, manifest = built_site
    for name in manifest["pages"]:
        page = (output / name).read_text()
        assert ("assets/opening-explorer.mjs" in page) == (name == "opening-explorer.html")
    banner = (output / "transpositions.html").read_text().split("</header>", 1)[1]
    assert 'href="opening-explorer.html"' in banner
    for name in ("manifest.txt", "README.md", "COPYING.txt", *site.opening_explorer.TSVS):
        assert "site/vendor/chess-openings/" + name in manifest["sources"]
    assets = output / "assets"
    positions = json.loads((assets / "opening-index-v1.json").read_bytes())["positions"]
    data = json.loads((assets / "opening-counts-v1.json").read_bytes())
    receipt = json.loads((ROOT / "reports/opening-positions-checkpoint.json").read_bytes())
    for field in ("corpus_snapshot_id", "visit_snapshot_id"):
        assert data[field] == receipt[field]
    assert (data["min_ply"], data["max_ply"]) == (6, 20)
    elite, public = (data["cohorts"][k] for k in ("elite_reference", "rated_public"))
    assert elite["denominator_games"] == 240086
    assert public["denominator_games"] == 802260
    assert elite["windows"] == [["2025-11-01", "2025-11-30"]]
    assert len(public["windows"]) == 9
    assert public["windows"][0][0] == "2025-12-01"
    assert public["windows"][-1][-1] == "2026-08-01"
    assert len(elite["positions"]) == len(public["positions"]) == 20
    assert len(elite["positions"].keys() - positions.keys()) == 0
    assert len(public["positions"].keys() - positions.keys()) == 2
    for order in ("d4 Nf6 c4 e6 Nf3 d5", "d4 d5 c4 e6 Nf3 Nf6"):
        board = site.chess.Board()
        for move in order.split():
            board.push_san(move)
        assert board.epd() not in public["positions"]
        row = elite["positions"][board.epd()]
        assert (row["games"], row["acyclic_routes"]) == (6431, 28)
        assert [route["games"] for route in row["routes"]] == [2140, 1716, 484]
