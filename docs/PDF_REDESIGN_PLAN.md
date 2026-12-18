# Heimdall PDF Generator — Redesign & Implementation Plan

**Status:** Implemented (2026-12-17) — hybrid clean white-space + dense data-module engine
**Companion:** `docs/PDF_DESIGN_CATALOGUE.md` (research, families, mockups)
**Goal:** Replace the current ad-hoc 9-page ReportLab script with a designed, modular,
testable report engine that produces asset-manager-grade PDFs (board pack + one-page fact sheet)
with reliable layout and no overflow/orphan pages.

---

## 0. Implementation status (2026-12-17)

The redesign is implemented in `backend/app/accounting/pdf_report/` as a modular ReportLab engine
(not a patch to the old monolithic PDF function):

- `data.py` builds one `ReportData` snapshot from the latest stored run.
- `theme.py`, `formatting.py`, `components.py` provide the navy/cool-blue/orange design system,
  typography, soft backgrounds, native tables, heatmaps, KPI strips, callouts and footer/header.
- `charts.py` standardises growth/drawdown, calendar/excess, exposure and allocation charts.
- `pages_board.py` renders the 10-page Board review (Executive Summary + focused pages for
  Performance, Returns, Risk/Exposure, Portfolio/Holdings, Cash/Collateral/Financing,
  Trading/Costs, Methodology, Risks/Governance and Important Information).
- `pages_ic.py` renders the 4-page IC pack; `pages_factsheet.py` renders the 1-page dense fact sheet.
- `render.py` exposes `board_review`, `ic_pack`, `fact_sheet`; `reporting.py` preserves CSV/Excel
  and delegates PDFs; API `GET /api/accounting/runs/{run_id}/export?format=pdf&template=...`,
  MCP `export_accounting_fact_sheet(format="pdf", template=...)` and the result-panel UI expose the
  templates.
- Existing PDF metrics/benchmark/disclosure data are preserved; tests cover page counts and
  required section headings for all three templates.

## 1. Design brief

### Must deliver

- A **cover / one-page dashboard** that a board member can understand in under a minute:
  identity, mandate, benchmark, period, currency, status, 6–8 KPI tiles, NAV/drawdown visual,
  executive summary and decisions/attention box.
- A **performance & risk** page: period returns, calendar returns with benchmark + excess strip,
  risk/benchmark comparison table, NAV/drawdown and rolling/exposure charts.
- A **portfolio & operations** spread: allocation/exposure, concentration/top holdings,
  cash/collateral/futures margin composition, financing/leverage, trading/cost summary.
- A **governance & disclosures** section: methodology, key risks/limitations, implementation
  readiness, structured Important Information.
- Ability to render all run shapes gracefully:
  - index universe + benchmark, or fixed symbols without benchmark;
  - long-only, long/short, dollar-neutral, levered;
  - futures rolls / margin; multi-currency cash / collateral;
  - cash-only / very short history / no holdings / no cash history;
  - large position counts (top-N + summary rather than overflow);
  - very long history (monthly heatmap/year selector and condensed tables).
- Crisp, selectable/searchable typography and native PDF tables; charts at 300 dpi (or vector);
  page numbers/source lines; deterministic output for tests.
- Default export fast enough for interactive use: target **< 2.5–3.0 s** for a 4-page pack,
  `< 5 s` for a 10–12 page review, PDF `< 5–8 MB`; avoid excessive full-resolution images.

### Non-goals for this phase

- No new market-data sources or index constituent weights.
- No external browser/Chromium dependency in the backend container (keep ReportLab + matplotlib
  for portability; see §3).
- No redesign of the Excel/CSV exports beyond what is needed to share data definitions.
- No committing generated mockups as product assets unless requested.

---

## 2. Current implementation problems (root causes)

`backend/app/accounting/reporting.py` currently builds the whole PDF in one ~1,400-line function using
`SimpleDocTemplate` + a single flowable list and manual `PageBreak()` calls:

1. **No page templates or grid:** margins are constants but columns/tables compute their own widths;
   the 8-column cash table squeezed into A4 caused numeric overlap.
2. **No separation of content and presentation:** data parsing, narrative strings, table styles and
   chart generation are interleaved; styling is scattered as constants and inline hex.
3. **Fixed page breaks:** sections are placed by `PageBreak()`, so a chart or table can end up alone
   on a page with huge dead space.
4. **Charts are ad-hoc matplotlib figures:** inconsistent titles/colours/legend placement, low DPI
   (160), internal titles baked into images, hard-coded hex values separate from ReportLab colours.
5. **No table system:** every table is a raw `Table` with a heavy navy header, no grouping,
   no adaptive widths/wrapping, no unit labels.
6. **No reusable report model:** export re-derives metrics/frames from raw dicts and scans
   DataFrames; repeated logic risks inconsistency between UI/PDF and makes tests brittle.
7. **No visual/regression QA:** tests only assert PDF bytes/status/keywords; no overflow, page-count,
   empty-state or section-layout assertions.
8. **Disclosure/narrative density:** long paragraphs in one column; no executive-summary hierarchy;
   title/cover lacks a real design.

---

## 3. Architecture proposal

### 3.1 Package layout

Replace the monolithic `backend/app/accounting/reporting.py` PDF portion with a package while keeping
`export_csv_zip`, `export_excel`, and the public `export_pdf_factsheet` function stable for API/MCP:

```
backend/app/accounting/reporting/
  __init__.py            # export_csv_zip, export_excel, export_pdf_factsheet
  data.py                # ReportData dataclass + prepare_report_data(run_id, template=...)
  theme.py               # DesignTokens, palette, typography, spacing, theme variants
  fonts.py               # register bundled TTF fonts (fallback to Helvetica/Times)
  layout.py              # page geometry, grid columns, frames, page templates, furniture
  components.py          # KPI tile, section header, callout, data table, heatmap, badge,
                         # footnote, two-column narrative, page break helpers
  charts.py              # standardized matplotlib chart builders (300 dpi, theme-driven)
  templates/
    board_review.py      # cover/dashboard + interior pages for IC pack / full review
    fact_sheet.py        # dense one-page external tear sheet
    disclosures.py       # methodology/risks/governance/Important Information content
  narrative.py           # generated, factual, metric-aware copy (separated for tests/review)
  validation.py          # layout overflow guards / content fit helpers
```

Keep old helper names (`_fmt`, etc.) internal or move to `formatting.py`; API imports only
`export_csv_zip/excel/pdf_factsheet` (or add `export_pdf(run_id, template=...)` while preserving
backward compatibility).

### 3.2 Why ReportLab canvas/BaseDocTemplate rather than browser HTML→PDF

- Backend Docker image already ships ReportLab + matplotlib; adding Playwright/Chromium (hundreds
  of MB, sandboxing/root requirements) or WeasyPrint system libs is unnecessary and adds failure
  modes.
- ReportLab **can** produce genuinely polished asset-manager layouts if we use `BaseDocTemplate`
  with custom `PageTemplate`/`Frame`s, `onPage` canvas drawing for cover bands/rules/page furniture,
  native tables/flowables, and carefully designed components. The mockups in `docs/pdf_design/`
  are built with ReportLab/matplotlib to prove the visual ceiling.
- Native PDF tables/text keep selectable text/search and small file sizes; charts as 300 dpi PNG or
  vector (matplotlib) are sufficient.
- If a future need requires rich HTML/CSS templates or complex editorial art direction, the
  `ReportData` layer and template interface make swapping the renderer possible without touching
  business data.

### 3.3 Data contract (`ReportData`)

Compute once per export; no raw dict scanning inside layout code:

```python
@dataclass
class ReportData:
    meta: ReportMeta            # run_id, strategy name, kind, period, generated, base_ccy, status
    mandate: MandateInfo        # universe, benchmark symbol/name, rebalance, initial capital/final NAV
    summary: SummaryMetrics     # total/ann return, vol, Sharpe, Sortino, Calmar, Omega, DD, VaR...
    nav: pd.Series              # date-indexed NAV
    returns: pd.Series          # daily net returns
    benchmark: BenchmarkBundle | None  # series, metrics, comparison, name/symbol
    monthly: pd.DataFrame       # strategy monthly returns
    benchmark_monthly: pd.DataFrame | None
    period_returns: list[...]
    calendar_years: list[...]
    exposure: pd.DataFrame
    holdings_latest: pd.DataFrame | None
    concentration: dict
    cash_history: pd.DataFrame | None
    cash_subaccounts: list[...]
    activity: ActivityMetrics   # fills, rejects, residuals, days, event counts
    costs: dict | None
    events: dict[str, int]
    settings/request snapshot
    stress/warnings (e.g. missing benchmark, empty period, huge leverage)
```

- Normalize dates/currencies/None safely; cap/condense top holdings; derive series once.
- Computing derived metrics from existing payload (`summary`, `benchmark`, `returns`, `nav`,
  `exposure`) must not alter numbers; add characterization tests comparing old/new extracted values.
- Empty-state helpers return explicit "Not applicable / no data captured" notes rather than a blank
  / broken table.

### 3.4 Layout engine

- `BaseDocTemplate` + `PageTemplate` for: `cover`, `interior`, optional `two_col`, `appendix`.
- A4 default, optional Letter via theme/config.
- Theme tokens: margins, columns, gutters, type sizes/leading/colors, table/component spacing.
- `Grid` helpers: `full()`, `cols(n, gap)`, widths computed from `content_width` so tables cannot
  overflow. Every table builds widths from the grid and uses a `Paragraph`/measured-width wrapper
  or adaptive font shrink/wrap.
- `KeepTogether` + computed row heights and an overflow guard; no forced `PageBreak` unless
  starting a deliberate spread. Use `PageBreak` at template-level page boundaries only (dashboard
  page, performance spread, etc.). For the 4-page IC pack each page is deliberately composed as a
  full page; for full review allow flow with `PageTemplate` frames.
- Custom `Flowable`s:
  - `SectionHeader(eyebrow, title, lede)`
  - `KpiStrip` / `KpiTile` (label, value, sublabel, delta/tone)
  - `DataTable` (grouped rows, totals, units, zebra, numeric alignment, footnote markers, no
    automatic heavy dark header; variants `primary` / `compact` / `matrix`)
  - `Heatmap` (native table cells with semantic background tint, text labels, YTD column)
  - `Callout` (tinted background, accent rule, title/body; for decisions/risks/definitions)
  - `TwoColumnNarrative` (balanced columns; avoid widows)
  - `ChartPanel` (matplotlib image + caption/source/date, no baked-in titles)
  - `PageFurniture` (running header/footer, cover band, page numbers, simulated badge)

### 3.5 Typography & fonts

- Bundle open-license fonts in `backend/app/assets/fonts/` (e.g. Source Sans 3 + Source Serif 4,
  or Inter + Source Serif 4) and register with ReportLab `TTFont`; fallback to base-14 if missing.
  This guarantees Docker/Windows parity and a professional identity. Check license inclusion (SIL OFL).
- Type roles:
  - Display/cover title 28–34 pt; section title 15–18 pt; eyebrow 6.5–7 pt uppercase tracking.
  - Lede 10.5–11.5 pt; body 8.5–9.5 pt; table 7–7.8 pt; footnote/source 6–6.5 pt; footer 6.5–7 pt.
- Tabular figures via font feature or `DejaVu Sans`-style digits; ensure numbers align. We can test
  whether bundled fonts are tabular; fallback `DejaVu Sans` for tables if needed.
- Avoid full-bold paragraphs, all-caps long sentences, and tiny 5.5 pt text (current PDF has too-small
  tables/footers in places).

### 3.6 Charts

- Standardize through `charts.py` with `theme.chart_palette`:
  - `growth_drawdown_chart(nav, benchmark_nav)` — 2-panel; strategy primary 2 pt, benchmark gray
    dashed 1.2 pt; endpoint values and max-DD annotation; horizontal-only grid; text sizes 6.5–9.
  - `calendar_returns_chart(annual_series, benchmark_series)` — paired bars + excess strip (as in
    Mackenzie QFR) or single bars with value labels; negative bars muted red.
  - `monthly_heatmap_table` — native PDF table, not matplotlib (selectable, crisp), year cells
    tinted on a consistent diverging scale, YTD column.
  - `trailing_returns_chart` — 1M/3M/6M/YTD/1Y/3Y/5Y/SI bars with strategy vs benchmark.
  - `exposure_chart(exposure_df)` — long/short/futures/cash as % NAV, area or clean lines; legend
    outside; optional gross/net strip.
  - `allocation_chart` — horizontal bar with labels/percentages, sorted, neutral cash/restricted
    tones.
  - `cost_waterfall` — annualized cost drag components.
  - `rolling_chart` (optional) — rolling 12m excess/volatility vs benchmark if history supports.
- All figures use deterministic DPI (300), `bbox_inches="tight"`, consistent fonts/colors, no
  internal large title; caption below in layout (title + source/date).
- Charts as 300 dpi PNG for now; evaluate vector embedding if file size/quality requires it.
  Mockups generated via matplotlib same as final path.

### 3.7 Tables

- Implement `DataTable` component with:
  - column specs `{key, label, align, width, format, unit, bold/total}`;
  - automatic width allocation using measured strings, grid content width, minimum widths;
  - wrapping for long labels (`Paragraph` cells) and numeric right alignment;
  - header style variants; optional group rows and total rows; subtle rules only; semantic
    positive/negative colouring optional (and sign text always shown);
  - footnote markers and a footnote area below;
  - adaptive font (8→6.8 pt) and, if still too wide, split into two stacked tables with a note
    rather than overlap. No cell text may clip.
- Use no dark header fill on every table: primary/overview tables can use dark header or left rule;
  secondary tables use small-caps label + hairlines. This alone removes much of the current "default
  table" feeling.
- Shared formatting helpers: currency base, local currency, percent, bps, signed percent, ratios,
  large-dollar compaction (`$1.2M`, `$1.4B`) in tiles with full values in detail tables; dash for
  N/A; negative values with true minus sign/en-dash? Use consistent ASCII hyphen-minus or true minus;
  test PDF text extraction.

### 3.8 Themes / templates

Implement one **theme abstraction** first (chosen direction), with tokens in `theme.py`.
If user later wants multiple visual looks, themes can be data (palette/fonts/spacing) switched by
template param.

Templates:
- `board_review`:
  - 4-page IC pack by default; optional flag to append full detailed pages → 10–12 pages.
  - Every page is composed as a deliberate page template with fixed sections and intentional
    chart/table placement so no orphan pages.
- `fact_sheet`:
  - 1-page dense external tear sheet (Option 4 / JMTL-style) or optional 2 pages with definitions.
- API:
  - Existing `/api/accounting/runs/{run_id}/export?format=pdf` returns default template
    (`board_review`) for backwards compatibility.
  - Add optional `template=board_review|fact_sheet|full_review` query param (and MCP tool arg) only
    after default is approved; keep same `application/pdf` content type. Possibly add `?pages=full`
    later. Keep tests for existing behavior.
  - `Content-Disposition` filename could include strategy slug/date, e.g.
    `heimdall_<strategy>_<runid>.pdf` (backward-compatible is fine).

### 3.9 Validation / tests

Add PDF-specific tests beyond `ok` status/keywords:

- **Fixture matrix** using existing fake sources / saved run helpers:
  1. long-only index universe with benchmark, 3+ years;
  2. long/short low-vol dollar-neutral with collateral, monthly rebalance;
  3. futures roll run with margin transfer;
  4. multi-currency / FX run if available;
  5. cash-only (empty weights) run;
  6. short history / no benchmark fixed-symbol run;
  7. large universe/long history run (condensed tables).
- Assertions:
  - PDF builds, `%PDF` header, non-trivial size, expected page count for template/fixtures;
  - extracted text via a PDF text parser (dev dependency e.g. `pypdf`) contains required sections,
    strategy name, benchmark, "Simulated / hypothetical" and "Important Information"; no
    `None`/`nan`/unformatted `{}` strings;
  - capture `reportlab` flowable/table layout diagnostics: all tables fit `CONTENT_W`, no cell
    overflows (component computes widths and can expose/assert), no page has only a stray
    caption/footnote (test page text non-empty and chart/table placement list expected);
  - chart serialization is deterministic and uses theme palette (unit test helper);
  - `ReportData` metric consistency test: same values as UI summary/benchmark payload.
- Visual regression process (manual/CI optional): render representative fixtures to PNGs and
  inspect/compare contact sheets; keep generated reference images outside tests or under a
  lightweight snapshot folder if desired.
- Performance test (not strict in CI but logged): export 4-page pack < ~3 s and full review
  < ~5 s on sample run; keep charts cached per export.

### 3.10 Docs / rollout

- Update `docs/PLAN.md`, `docs/API.md`, `docs/ACCOUNTING.md`, `README.md`, MCP docs for template
  parameter/default report description.
- Keep `export_pdf_factsheet` symbol for MCP/API compatibility; add `export_pdf(run_id, template=)`.
- Rebuild backend Docker image; smoke test real runs (index benchmark, long/short, futures roll,
  cash-only) and visual check of rendered PDFs.
- Only commit/push after explicit user approval per `AGENTS.md`.

---

## 4. Proposed sequence after design choice

1. **Confirm direction & template scope** (docs/mockups review): choose theme, default template,
   audience/page count, font/logo/palette, JMTL reference if available.
2. **Phase 1 — foundation + cover/dashboard:** create reporting package, `ReportData`, theme/fonts,
   grid/layout, components, charts API; implement chosen cover/dashboard page (Page 1) with real
   run data; render and inspect.
3. **Phase 2 — performance & returns pages:** implement period returns, calendar/excess strip,
   risk comparison, NAV/drawdown/rolling charts, monthly heatmap; inspect against fixtures.
4. **Phase 3 — portfolio, cash, costs, governance:** implement exposures/holdings/concentration,
   cash/collateral/futures margin tables with adaptive widths, financing/leverage, costs/attribution,
   methodology/risks/decisions/Important Information.
5. **Phase 4 — alternate template(s) & API:** one-page `fact_sheet` (JMTL/Vanguard/BlackRock style)
   and/or full review appendix; expose template param; MCP arg.
6. **Phase 5 — QA & migration:** fixture tests, text/overflow checks, performance, Docker rebuild,
   real NDU/Norgate smoke, docs update; remove old monolithic PDF code paths.

---

## 5. Open decisions blocked on user

See `docs/PDF_DESIGN_CATALOGUE.md` §10. The key blockers are:

- chosen visual direction (Options 1–4);
- default template/audience and whether to expose multiple templates;
- brand wordmark/colours if any;
- JMTL reference file (optional);
- page size and any must-have sections.

Until those are confirmed, work stops at catalogue/mockups/planning so the implementation is built
once rather than reworked.
