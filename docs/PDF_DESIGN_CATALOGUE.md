# Heimdall PDF Report — Asset-Manager Design Catalogue & Direction Brief

**Date:** 2026-12-17
**Status:** Research / planning — no PDF generator code changed yet
**Purpose:** Define what a credible institutional asset-manager report looks like, diagnose why the
current Heimdall PDF feels rough, and present concrete visual directions for the user to choose
from before the generator is rebuilt.

---

## 0. Selected direction (2026-12-17)

After reviewing the mockups, the user selected a hybrid of **clean, airy white-space design**
(Option 2 / Vanguard restraint) with the **data density and presentation of Option 4**
(BlackRock / JMTL): navy/cool-blue/orange palette, restrained boxes, subtle background washes,
dense native tables and heatmaps, and no heavy blocky grid.

Agreed report shape:

- **Page 1 is always the Executive Summary / committee dashboard.**
- Every later page owns one clear section goal; the report may be as many pages as needed rather
  than being capped at two pages.
- Template selector in the API/UI:
  - `board_review` — full 10-page Board / Investment Committee review (default)
  - `ic_pack` — 4-page Investment Committee pack
  - `fact_sheet` — 1-page dense Investor / LP fact sheet
- Selected palette: white/cool wash, navy `#0B2A4A`, cool blue `#1C5D8C`, orange `#EF7F36`,
  pale-blue tinted surfaces; serif display titles with clean sans body/tables.

The 4 mockup directions remain in `docs/pdf_design/` as historical design exploration; the
production engine uses the hybrid above.

---

## 1. Reader jobs and design principles

A board, investment-committee or allocator reader opens the PDF with four jobs, in order:

1. **What is this?** Strategy name, mandate/universe, benchmark, period, base currency, simulated status.
2. **Is it any good?** Headline return/risk versus benchmark, with the right comparisons and dates.
3. **How does it work?** Exposures, holdings concentration, costs, cash/collateral, process risks.
4. **What do I need to decide or qualify?** Limitations, governance, disclosures, and (for an IC pack) explicit decisions/asks.

The design should answer those jobs in that order. Everything else is supporting detail or appendix.

### What the best asset-manager reports consistently do

- **One clear hierarchy per page:** a page title, a 2–4 sentence "so what", then one primary visual,
  then supporting tables. Never equal-weight every table and sentence.
- **Facts strip near the top:** date, benchmark, universe, currency, AUM/capital, status all visible
  within the first 5 seconds.
- **Air, rules and alignment over boxes:** modern Canadian/institutional reports use white space,
  hairline rules, one accent colour and typographic scale rather than heavy boxed grids.
- **Consistent data grammar:** strategy is always the primary colour; benchmark is always gray/dashed
  or a fixed secondary colour; negative values use a single muted red; positive uses green or the
  primary colour consistently.
- **Institutional typography:** a small number of sizes (typically 5–7 roles), tabular numerals,
  right-aligned numbers, no full-bold paragraphs, section headings in sentence case or small caps.
- **Heavy content is deliberately paced:** long narrative/methodology is split into columns, callouts
  or appendices; a page never contains just one orphan chart or a wall of 15 identical rows.
- **Disclosures are clear but not the visual hero:** a short simulated-performance banner near the
  cover and a structured "Important information" page at the end with a consistent page footer.

---

## 2. Reference base reviewed

These public reports were downloaded and inspected as layout references (not copied):

| Reference | What it is | What is worth borrowing |
|---|---|---|
| **Vanguard Balanced Index Fund Fact Sheet** (Sept 2026) | 4-page retail/institutional fact sheet | White space, narrow left narrative column, red-only section headings, top fact strip with hairline rules, clean growth chart + annual-return bars, simple allocation tables, quiet footer |
| **Mackenzie Canadian Equity Fund Series A Fund Profile** (2026) | 1-page dense Canadian fund profile | 3-column grid, dotted leaders in data lists, light-blue key-fund-data card, dark-navy table header, paired calendar bar chart, compact holdings/risk tables |
| **Mackenzie Quarterly Fund Review (QFR)** (Mar 2026) | 6-page quarterly manager review | Navy section headers, orange/light-blue accent system, paired fund/benchmark bar charts, "excess return" strip under charts, portfolio characteristics tables, generous vertical spacing |
| **BlackRock Liquidity Funds FedFund Factsheet** (Nov 2026) | 2-page institutional money-market factsheet | Black/white editorial confidence, oversized wordmark, thin rules, orange as the only data colour, two-column narrative/data layout, all-caps micro-headers |
| **TD Wealth Monthly Portfolio Outlook** (Oct 2026) | 11-page CIO/wealth outlook | Strong cover band (forest green/black with large date marker), "Just the facts" headline, green accent bars, callout blocks, allocation "directional scale" cards, clear source/date lines |
| **Institutional investment-committee / board report conventions** | Pension/endowment IC packs, consultant quarterly reports | One-page dashboard first, performance vs policy benchmark, allocation vs policy, liquidity/risk, explicit decisions/exceptions, 2–4 page main body with appendices available on request |
| **Hedge-fund / alternative tear-sheet conventions** | LP one-pagers and manager tearsheets (JMTL lineage) | Single-page density, monthly-return heatmap, net and gross side by side, return and risk tables, exposures, strategy summary, terms/contacts, compliance footer |

The previously referenced JMTL `Master_Backtest.py` repository is currently 404/private in the
audit notes. The **JMTL-style dense quant fact sheet** is represented here by its documented local
lineage in `backend/app/reporting/tear_sheet.py`: one page, stat band, equity/drawdown charts side
by side, monthly heatmap, top holdings, trailing horizons, cost strip. If the user shares the newer
JMTL PDF or file, that should become an additional reference before implementation.

---

## 3. Catalogue of asset-manager report families

### Family A — Mutual-fund / ETF fact sheet ("Vanguard / Mackenzie Profile / BlackRock")

**Visual DNA:** White page; one dominant brand accent; top identity block; small facts strip;
two- or three-column body; one growth chart + one returns chart; compact holdings/allocation tables;
source/footnote strip at the bottom.

**Layout (single page or 2–4 pages):**

- Top-left: report type/date or brand wordmark; top-right: fund/strategy status.
- Title + share class/strategy label, then a horizontal facts strip (AUM, currency, benchmark,
  inception, fee, status).
- Left narrative column: objective, process, why it fits, key risks.
- Right/large visual area: growth of $10,000 / NAV since inception, annual or calendar returns,
  allocation or sector chart.
- Bottom band: holdings, risk statistics, fees/costs, source line, page number.

**Strengths:** trusted, clean, approachable; scales well from 1 to 4 pages; easy to generate
reliably with a grid.
**Weakness for Heimdall:** retail fund sheets under-explain systematic backtest methodology,
execution/accounting realism evidence, liquidity/capacity, and board-level decisions. Add a
committee summary / methodology layer for the board version.

### Family B — Quarterly fund review / manager commentary ("Mackenzie QFR / TDAM / BlackRock commentary")

**Visual DNA:** Strong navy or editorial cover band; large section headline; paired fund vs
benchmark bars; accent strips showing excess return; short "strategy overview" bullets; tables
below charts; commentary in two columns; footer with page number and source.

**Layout (4–6 pages):**

1. Cover / fund snapshot: strategy identity, key facts card, strategy overview, trailing returns
   chart and calendar returns chart.
2. Performance & risk: portfolio characteristics, benchmark statistics, quarterly calendar strip.
3. Portfolio positioning: sector/region/currency allocation, top holdings, exposures, attribution.
4. Manager commentary: what drove returns, what changed, positioning and outlook/risks.
5. Characteristics / disclosures: methodology, fee/cost detail, risk notes.

**Strengths:** most natural fit for a periodic "strategy review" and board pack; supports
narrative + data + benchmark strips.
**Weakness:** heavy marketing narrative can feel salesy if not disciplined; need to keep
"simulated/hypothetical" status explicit and keep the data ledger credible.

### Family C — Institutional investment-committee / board memo pack

**Visual DNA:** Restrained, document-like; one-page dashboard/dashboard summary at the front;
compact tables; formal headings; explicit "Decisions requested" box; exceptions/log section;
appendices available. Usually 2–4 pages for the board, with the full report in an appendix.

**Layout:**

- Page 1: **One-page dashboard** — strategy identity, as-of date, 6–8 KPI tiles, a 3-sentence
  executive summary, NAV/drawdown chart, allocation snapshot, "Decisions requested / matters for
  attention" box, compliance/status line.
- Page 2: **Performance vs benchmark** — period returns, calendar returns, rolling excess,
  risk statistics, benchmark comparison.
- Page 3: **Portfolio, liquidity & financing** — exposures, top holdings, concentration,
  cash/collateral/margin position, cost and trading activity.
- Page 4: **Risk, governance & recommendation** — methodology, model risks, operational readiness,
  limitations, recommendation and next steps.
- Appendix (optional): detailed holdings, ledger excerpts, event counts, disclosures.

**Strengths:** best match for Heimdall's stated "Board of Directors / Investment Committee" use
case; forces prioritisation; makes decisions and caveats visible.
**Weakness:** must be disciplined about narrative quality and not pad with generic boilerplate.

### Family D — Dense quant / hedge-fund tear sheet ("JMTL / LP one-pager")

**Visual DNA:** Maximum information per page; small type; grid of metrics; heatmap; side-by-side
return/drawdown; gross/net exposures; top holdings; strategy description; terms/contacts; compliance
footer. Sometimes black/white with a single accent, sometimes branded.

**Layout:** one page grid with 8–12 modules; second page for definitions/disclosures if needed.

**Strengths:** efficient, analytical, allocator-friendly; close to how systematic strategies are
actually screened.
**Weakness:** can feel cramped/overwhelming for a board; small fonts hurt on paper; needs careful
responsive table sizing and a separate board-friendly version.

### Family E — Private bank / family-office quarterly

**Visual DNA:** Editorial cover with large letter/date, dark color block, letter from CIO/outlook,
macro views, allocation scale cards, clean charts with accent bars, long-form readable paragraphs.

**Strengths:** strongest emotional/professional "designed" feel; excellent for a board cover.
**Weakness:** heavier editorial photography/illustration/branding than a data report needs; can
distract from performance evidence. Borrow the **cover band + allocation/status cards**, not the
whole magazine treatment.

### Family F — Annual report / statutory financial statements

**Visual DNA:** Serif typography, generous white space, formal section numbering, notes, auditor
and governance language, restrained two-colour palette.

**Strengths:** authoritative for methodology, accounting policy and disclosures.
**Weakness:** too slow/dry for the dashboard/performance pages; use it only for the appendix /
Important Information styling.

---

## 4. Comparison matrix

| Family | Visual polish | Data density | Board fit | LP/allocator fit | Implementation effort | Main risk |
|---|---:|---:|---:|---:|---:|---|
| A. Fund fact sheet (Vanguard) | 5 | 3 | 4 | 5 | Medium | under-explains backtest realism |
| B. Quarterly review (Mackenzie) | 5 | 4 | 5 | 5 | Medium-high | can become marketing-heavy |
| C. IC / board pack | 4 | 4 | 5 | 4 | Medium | narrative must be genuinely useful |
| D. Quant tear sheet (JMTL) | 4 | 5 | 3 | 5 | Medium-low | cramped for board/print |
| E. Private-bank quarterly | 5 | 3 | 4 | 3 | High | decoration over substance |
| F. Annual report | 4 | 3 | 4 | 3 | Low | dry/slow |

**Synthesis for Heimdall:** the best outcome is likely **Family B's visual polish + Family C's
dashboard/decisions discipline + Family D's data density** — with a separate **one-page LP fact
sheet** option (Family A/D).

---

## 5. Why the current Heimdall PDF reads as rough

Inspected from the live 9-page render of a long/short strategy:

1. **No visual hierarchy:** cover is a title, a dark disclaimer block, a key-value grid, three
   paragraphs and a plain table in one dense stack. Nothing reads as a "cover" or executive summary.
2. **Default-looking tables:** nearly every table repeats a heavy dark navy header; no grouping,
   subtotals, unit labels or right-aligned typography; some tables (cash by currency) have numeric
   overlap because eight columns are squeezed into A4 with no adaptive widths/wrapping.
3. **Orphan pages / dead space:** a drawdown chart is forced onto page 3 leaving ~70% blank; page 6
   is a single exposure chart alone; page 8 is one table and a paragraph. The report is not planned
   in spreads/pages.
4. **Charts look like matplotlib defaults:** oversized titles, legends inside the plot, low DPI,
   proportionally thin lines, no endpoint labels, no annotation of key drawdowns, inconsistent
   colours between charts.
5. **Wall-of-text methodology:** legal/methodology prose is full-width paragraphs with bold runs,
   no columns or grouping; risks and governance feel like one continuous block.
6. **No decision-focused summary:** the executive summary is generic boilerplate; it does not state
   what the committee is being asked to note/approve, the 3 key strengths, 3 key risks, or any
   exceptions/limitations in a scannable form.
7. **Weak brand system:** Times-Bold title + Helvetica body + navy/gold is not carried coherently
   through page headers, charts, tables and accents; chart colours are hard-coded separately from
   table colours.
8. **Fixed, brittle page breaks:** flowables are simply appended with `PageBreak()` calls; there is
   no page template, column grid, adaptive section packing or overflow guard.
9. **No benchmark/strategy visual story:** benchmark is a thin dashed line on one chart only; no
   excess return strip, no active-return readability, no calendar heatmap.
10. **Disclosure/footer treatment:** every page has the same tiny footer and repeated header; risk
    and disclosure content is a long text dump rather than structured Important Information.

---

## 6. Design foundations for the rebuilt generator

### Grid & margins

- A4 portrait (210 × 297 mm) default; optional US Letter for North America. Outer margin 16–18 mm;
  header/footer live in a 12 mm top/bottom reserve.
- **12-column grid** with 4 mm gutters; standard content zones: full width, 8/4 split, 7/5 split,
  6/6 split. Never eyeball widths in cm; every table/chart uses the grid's computed widths.
- **Page rhythm:** cover/dashboard is full-bleed header band + content; interior pages use section
  eyebrow, headline, short lede, then 2–3 blocks. Never place a single small chart on its own page.

### Typography

- **Font roles:** display/serif or grotesk for cover title; sans for body/tables/charts; tabular
  numerals for all data. Final implementation should bundle an open-license family (e.g. Inter or
  Source Sans 3 for sans, Source Serif 4 for display) rather than relying on PDF base-14 fonts, so
  the identity is consistent everywhere and in Docker. (Prototype mockups use Helvetica/Times as
  stand-ins.)
- **Scale:** 26–34 pt cover title; 16–18 pt section/page title; 11–12 pt lede; 8.5–9.5 pt body;
  7–8 pt tables; 6–6.5 pt footnotes; 6.5–7 pt footer. Maximum 6–7 sizes per document.
- **Rules:** body text is left-aligned, not full-justified; numbers right-aligned; headings are short.

### Colour system

A report should have 3–5 named tokens, not page-local hardcoding:

- `ink` (near-black/navy), `muted` (slate), `rule` (light gray), `paper` (white or warm off-white).
- `primary` (strategy/brand colour), `accent` (benchmark/callout/secondary), `good` (muted green),
  `bad` (muted red), `caution` (amber).
- **Semantic consistency:** strategy is always the primary colour; benchmark is always gray or the
  fixed secondary colour; cash is a neutral/gold; negative values always the same muted red.
- **Accessibility:** never rely on red/green alone; include signs/words or symbols; ensure contrast
  for 7 pt text; test grayscale printing.

### Chart system

- 300 dpi (or vector) output; consistent figure sizing from the grid.
- Titles **outside** the image in the page layout, not baked into matplotlib; charts should not
  repeat large internal titles. Put units on the axis or in a subtitle, and source/date note below.
- Strategy line: 1.8–2.2 pt primary; benchmark: 1.2 pt gray dashed; gridlines only horizontal,
  very light; no top/right spines; legend outside plot or direct labels; annotate endpoint values
  and max drawdown; plot drawdown as a filled underwater panel; use zero line sparingly.
- New charts worth adding from existing data: calendar-year returns vs benchmark with excess strip;
  rolling 12-month excess return or rolling volatility; exposure area/stacked chart; allocation
  bars; cash/collateral composition; cost drag waterfall/bar; turnover/trading activity summary.
- Native PDF tables (not images) for heatmaps and numeric tables so text stays selectable/searchable.

### Table system

- Header: small caps/uppercase 6.5–7 pt, letter-spaced; light rule above/below; solid dark fill only
  for key summary tables, not every table. Zebra bands only when >6 rows, and very light (`#F7F8FA`).
- Group rows with subtle section labels and totals; right-align all numerical columns; use tabular
  figures; unit labels in the column header (`%`, `CAD`, `bps`).
- Adaptive column widths computed from content; never squeeze 8 numeric columns into a narrow page
  without wrapping or splitting into two tables.
- Footnotes directly below tables with markers; source/date lines in muted 6.5 pt.

### Page furniture

- Running header: small brand + report title + section name; hairline rule. Running footer:
  confidentiality/simulated status left, page number + "Page x of y" right. Cover has no running
  header; it has its own brand lockup and metadata.
- Use "Page x of y" and section navigation if multi-page; no repeated huge disclaimers on every page.
- Short simulated-performance statement on cover/executive summary; full disclosures on final page.

---

## 7. Proposed report portfolio for Heimdall

The same `ReportData` model should drive three outputs (API can accept a template selector later):

### 7.1 One-page Investor / LP Fact Sheet (dense, external)

Audience: allocator, prospective investor, data room attachment. 1 page (plus optional 1-page
definitions). Content: brand header, strategy label, as-of/period, 6 KPI facts, growth of $10k vs
benchmark, calendar return bars with excess strip, 1-month/1-year/annualized table, risk stats,
gross/net exposure snapshot, monthly return heatmap, top holdings, cash/financing summary, strategy
summary, simulated disclaimer. JMTL/Vanguard density with Mackenzie/BlackRock polish.

### 7.2 Four-page Investment Committee Pack (default for Board / IC)

Audience: Board of Directors / Investment Committee. This is the recommended default for Heimdall.

- **Page 1 — Dashboard & executive summary:** dark/colored cover band with strategy name, mandate,
  benchmark, period, currency, status; 6–8 KPI tiles; 3–4 sentence "what the Committee needs to
  know"; NAV/drawdown chart; allocation snapshot; "Decisions requested / matters for attention" box.
- **Page 2 — Performance vs benchmark:** period returns table, calendar returns + excess strip,
  benchmark comparison table, risk statistics, NAV and rolling excess chart.
- **Page 3 — Portfolio, liquidity & financing:** exposure composition, top holdings and
  concentration, cash/collateral/futures margin table, financing/leverage, trading activity and
  cost summary.
- **Page 4 — Risks, governance & methodology:** strategy/simulation methodology in two columns,
  key risks/limitations, operational/governance readiness, recommendation, structured Important
  Information (short form). Full definitions/details in the Excel companion or optional appendix.

### 7.3 Ten-to-twelve-page Full Strategy Review (board book / due-diligence)

Audience: deep board/IC review, consultant, archival report. Reuses the IC pages and expands with:
cover + contents; executive summary; performance & risk (with rolling analytics); returns calendar
and monthly heatmap (strategy + benchmark); portfolio composition & exposure; holdings detail and
concentration; cash, collateral, financing & operations; cost & return attribution; methodology;
risks, governance and implementation; Important Information / glossary. Avoid orphan pages; use
deliberate spreads.

---

## 8. Design directions to choose from

Full mockup PDFs/PNGs are in `docs/pdf_design/` (preview only — not the final generator). Each
direction is shown as a cover/dashboard page plus an interior page.

### Option 1 — "Vanguard Clean" (white / crimson / charcoal)

- **Reference DNA:** Vanguard Balanced Index Fund fact sheet.
- **Palette:** white `#FFFFFF`, charcoal ink `#17212B`, muted `#5D6873`, crimson accent `#A50034`,
  hairline gray `#DDE2E7`, benchmark gray `#9AA5AF`, light neutral `#F4F6F8`.
- **Typography:** single clean sans (Inter/Source Sans 3); large left-aligned bold title; red section
  labels in sentence case; generous white space.
- **Layout:** top facts strip with hairline rules; narrow left narrative column (35%) + wide right
  chart/data column (65%); two-column tables; minimal boxes. No heavy dark table headers.
- **Best for:** clean external fact sheet / LP one-pager; highest accessibility; easiest to keep
  elegant across many runs.
- **Trade-off:** slightly less "board pack gravity"; needs careful typography to avoid feeling
  generic; narrative column must be concise.

### Option 2 — "Mackenzie Institutional" (navy / cool blue / orange)

- **Reference DNA:** Mackenzie Fund Profile + Quarterly Fund Review.
- **Palette:** deep navy `#0B2A4A`, mid blue `#1C5D8C`, pale blue card `#DFEAF3`, orange accent
  `#EF7F36`, slate `#5B6B7A`, paper `#FFFFFF`, zebra `#F5F8FB`.
- **Typography:** sans with strong navy display titles; small caps section headings; navy table
  header bands; dotted leaders for snapshot rows.
- **Layout:** Profile-style cover: light-blue fund-snapshot card left, strategy overview right,
  trailing returns chart with fund/benchmark and excess strip, calendar returns bar chart, lower
  holdings/risk tables. Interior: two-column characteristics and performance tables, allocation and
  attribution.
- **Best for:** familiar Canadian institutional look; dense but airy; best match if the user wants
  the report to read like a manager's quarterly fund review or board book.
- **Trade-off:** more visual furniture (header bars, cards) to maintain; needs strict rules so cards
  don't multiply.

### Option 3 — "TD Board Pack" (forest / off-white / amber)

- **Reference DNA:** TD Wealth Monthly Portfolio Outlook + institutional IC dashboard.
- **Palette:** forest green `#0E3A2F` / near-black `#111917`, warm paper `#FBFBF7`, amber `#E3A21A`,
  green accent `#1D8A5A`, muted red `#B5473C`, slate `#5E6A65`.
- **Typography:** editorial dark cover band with oversized white strategy title and period marker;
  inside pages: "Just the facts" bold headline, small-caps metadata, 2-column narrative with square
  green bullets, tables with dark forest/ink headers.
- **Layout:** full-bleed dark cover band (35–40% of page) with brand, strategy title, period/date,
  simulated pill; below: KPI tiles, large NAV/drawdown chart, right-hand "Committee snapshot" card,
  bottom 3-column "What matters / Risks / Recommendation" callout blocks. Interior: dashboard
  sections with allocation scale bars and decision boxes.
- **Best for:** strongest cover/board-room presence; ideal for a formal Investment Committee pack
  where the cover and one-page dashboard matter most; differentiates from generic fund sheets.
- **Trade-off:** darker/heavier; not ideal for a pure one-page external fact sheet; risk of looking
  more "quarterly outlook" than a performance review unless data remains dominant.

### Option 4 — "BlackRock / JMTL Quant Sheet" (monochrome / orange, high density)

- **Reference DNA:** BlackRock institutional factsheet + JMTL-style dense one-pager.
- **Palette:** white, black ink `#111111`, neutral gray `#6D6D6D`, single signal orange `#FF5A1F`,
  hairline `#D9D9D9`, light band `#F5F5F5`.
- **Typography:** oversized black wordmark, bold all-caps or sentence-case section labels, compact
  sans tables, minimal decoration.
- **Layout:** 1-page dense tear sheet: oversized brand/title block, 2-column stat tables, calendar
  bar chart + growth line, monthly heatmap, trailing returns, top holdings, risk/cost blocks,
  disclosures as footnote strip. Optional page 2 for methodology/definitions.
- **Best for:** quant/allocator screening, JMTL continuity, fastest "tear sheet" for data-heavy
  users; pairs with the Excel workbook.
- **Trade-off:** dense; less airy for board reading; needs a companion board pack if used as the
  only external document.

---

## 9. Recommendation

If one design must serve the Board of Directors / Investment Committee by default, I recommend
**Option 2 (Mackenzie Institutional)** as the default full review, with the **Option 3 cover/dashboard
language** as an optional "Board Pack" template. Rationale:

- It balances the visual polish and airy layout of Mackenzie/Vanguard with the formal data density
  expected in a Canadian institutional strategy review.
- Navy/cool-blue/orange maps naturally to Heimdall's existing ledger/data identity without retaining
  the current heavy navy-block look.
- Its grid supports both a high-density profile page and a 4-page IC pack without redesigning
  components from scratch.
- Option 1 is the best pure clean/white alternative; Option 4 is the best pure quant tear sheet;
  Option 3 is the strongest if the cover/board presence is the top priority.

A realistic target is to ship **two templates** from one engine:

1. **`board_review`** — 4-page IC pack (default; option to append full methodology/appendix to 8–12 pages).
2. **`fact_sheet`** — 1-page Investor/LP tear sheet.

---

## 10. Questions for the user to guide implementation

1. Which direction should be the primary look: **Option 1 Vanguard Clean**, **Option 2 Mackenzie
   Institutional**, **Option 3 TD Board Pack**, or **Option 4 BlackRock/JMTL Quant**? (You can also
   say "Option 2 with Option 3 cover" or pick different options for board vs external.)
2. Do you have a Heimdall logo/wordmark or brand colours already? If not, should we keep a neutral
   wordmark and use one of the palettes above?
3. Primary audience/default: **4-page Investment Committee pack**, **full 10–12 page review**, or
   **1-page external fact sheet**? Should the UI expose a template selector, or always export one
   default?
4. Can you share the better JMTL PDF/code (the linked GitHub repo is currently 404/private)? If yes,
   I will compare its exact density/typography against this catalogue before implementation.
5. Any must-have sections or order beyond what is listed in §7 (e.g. drawdown table, rolling
   metrics, turnover, attribution, appendices, page size Letter vs A4)?
6. Should the report be generic white-label (Heimdall branding only), or prepared-for/prepared-by
   fields configurable per run/settings?
