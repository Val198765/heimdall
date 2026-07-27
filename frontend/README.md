# Heimdall — Frontend

Next.js (App Router) + TypeScript + Tailwind terminal UI. See the [root README](../README.md)
for the full project overview and [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md) for design
decisions.

## Setup

```bash
npm install
npm run dev
```

Open [http://localhost:3000](http://localhost:3000). Requires the backend running at
`http://localhost:8000` (see [`../backend/README.md`](../backend/README.md)) — override the
API base URL with a `.env.local`:

```
NEXT_PUBLIC_API_URL=http://localhost:8000/api
```

## Pages

| Route | File | Purpose |
|---|---|---|
| `/` | `src/app/page.tsx` | Overview dashboard — AUM/exposure header stats, gross/net/benchmark chart, cost waterfall, NAV/financing chart, saved strategies |
| `/strategies` | `src/app/strategies/page.tsx` | Strategy Console — write & run `on_rebalance` code (fixed symbols or dynamic index universe), save to the strategy library |
| `/portfolio` | `src/app/portfolio/page.tsx` | Portfolio Builder — multi-sleeve blending (pick from the library or write ad-hoc code) with allocation dials, net of costs |
| `/risk` | `src/app/risk/page.tsx` | Risk & Optimization — bounds-constrained mean-variance optimizer, net of costs |
| `/settings` | `src/app/settings/page.tsx` | Engine-wide configuration, including the cost/financing model defaults |

## Components (`src/app/components/`)

- `NavShell` — sidebar nav + status bar shell, wraps every page via `layout.tsx`
- `PerformanceChart` — two-series (portfolio vs. benchmark) line chart, built on
  [`lightweight-charts`](https://github.com/tradingview/lightweight-charts)
- `MultiSeriesChart` — arbitrary-series overlay chart, with a `valueFormat` prop
  (`percent` | `dollar` | `number`) for cumulative-return, NAV/revolver-draw, and
  leverage-ratio charts respectively
- `AllocationDial` — hand-rolled radial drag control for sleeve weights
- `FrontierChart` — plain-SVG scatter/line chart for the efficient frontier
- `WaterfallChart` — plain horizontal-bar cost breakdown (gross → trading → financing → MER → net)
- `StrategyPicker` — checkbox multi-select over the strategy library, used to add sleeves
- `StatTile` — the small labeled-metric tiles used across all analytics panels

## Design tokens

All colors, spacing tokens, and the categorical chart palette live as CSS custom properties
in `src/app/globals.css` — change them there rather than hardcoding hex values in components
(the chart components are an exception: `lightweight-charts` draws to canvas and needs actual
color strings, not `var(--x)`, so their series colors are hardcoded to match the tokens).

## Checks

```bash
npx eslint .        # lint
npx tsc --noEmit    # typecheck
```

No frontend test suite yet — verification has been manual (in-browser) against the real
backend. If you add non-trivial component logic, consider adding Vitest + React Testing
Library rather than continuing to rely solely on manual checks.
