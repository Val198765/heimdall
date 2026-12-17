# Heimdall — Living Build Plan & Status

**Last updated:** 2026-12-17 (after laptop restart recovery)
**Current commit:** `b9cd924` on `dev` (synced with `origin/dev`)
**Purpose:** this is the single, frequently updated operating plan. Update the status snapshot,
work queue and changelog here whenever a session ships, uncovers or re-prioritises work.
`ROADMAP.md` is the historical archive; `FUTURE_IDEAS.md` / `ENGINE_ISSUES.md` hold deeper notes.

---

## 1. Current status snapshot

| Area | Status | Notes |
|---|---|---|
| Docker-first runtime | ✅ Running | backend `:8000`, UI `:3000`, noVNC `:6080`, paper IB Gateway `:4002`; all healthy after restart |
| Norgate Data Updater (NDU) | ✅ Connected | Windows host NDU at `:38889`; host auto-start supervisor at `:38890` |
| IBKR paper account | ✅ Connected | `/api/live/account` connected (paper account), auto-login with current image; no 2FA needed |
| Accounting engine | ✅ Authoritative | double-entry ledger, whole shares / integer futures, auction fills, ADV caps, FX/margin, shorts + 102% collateral, borrow fees, short dividends, cash parking, futures rolls, events |
| Strategy Console | ✅ Shipped | minimal code/universe/dates, saved strategy library (11 seeded examples), no run-history UI; defaults to point-in-time index universe + index benchmark (fixed tickers marked advanced); full ex-post stats table (Sharpe/Sortino/Calmar/Omega/drawdown/ulcer/VaR/CVaR/skew/kurtosis/etc.) + expanded benchmark comparison; result tabs Summary / Daily Holdings / Events / Ledger / Trades |
| Portfolio Builder / Risk & Optimization | ✅ Shipped | ledger-backed sleeves, optimization and re-simulation; same cash/short/futures settings |
| Exports | ✅ Shipped | CSV zip, Excel workbook, institutional PDF fact sheet (benchmark, monthly returns, charts, composition, cash definitions, costs, methodology, simulated disclaimer) |
| Index benchmark comparison | ✅ Shipped | `universe_index` runs attach Norgate index level series (e.g. `$SPTSX60TR.ca`) + ex-post IR/TE/alpha/beta/capture metrics; shown in UI and PDF |
| Live paper trading | ✅ Core shipped / ⚠️ verify orders | unified accounting signal path, Settings/overrides, shorts, futures multipliers, MKT for futures/FX, symbol normalisation (`.ca`, share classes, dated futures), TSE routing; **no paper orders submitted yet** (previews only); read-only `GET /api/live/reconciliation` compares broker account/open orders with blotter |
| Cash clarity | ✅ Shipped | API/UI/report define Operating (total), Restricted collateral, Unrestricted operating, Parked (swept), Free/available, Total cash, Base value |
| Strategies runtime sandbox | ✅ Fixed / ⚠️ bounded | guarded NumPy/Pandas internal imports; empty weights = 100% cash allowed; strategy timeout exists, no hard process kill for a hung call |
| MCP / AI assistant | ✅ Accounting tools added | 6 read-only MCP tools now cover run accounting backtest, latest run, holdings, ledger, events and fact-sheet export; legacy research tools still exist for the old fast engine |
| Scheduled EOD NAV snapshot | ✅ Shipped | `core/nav_snapshot.py` daemon thread captures a final weekday snapshot at 21:05 UTC (configurable via `HEIMDALL_NAV_SNAPSHOT_*`); dedupes per UTC day, safe under tests / broker errors |
| Backend verification | ✅ 686 tests pass | `backend/.venv/Scripts/python.exe -m pytest -q`; ruff clean |
| Frontend verification | ✅ Clean | `npx tsc --noEmit`, `npm run lint`, `npm run build` |

### Startup after a reboot

1. Start Docker Desktop.
2. In PowerShell at the repo root:
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\setup\docker_up.ps1
   ```
   This starts the host NDU supervisor (`:38890`) and runs `docker compose up --build -d`.
3. Verify:
   - UI: http://localhost:3000
   - API health: http://localhost:8000/api/health → `200`
   - NDU status: `GET /api/data-status/ndu` → `ndu_connected: true`
   - Live paper account: `GET /api/live/account` → `connected: true`
   - noVNC (only if login/2FA needs attention): http://localhost:6080/
4. If the Gateway shows “version no longer supported”:
   ```powershell
   docker compose pull ibgateway
   docker compose up -d --force-recreate ibgateway novnc
   ```

Useful commands:
```bash
cd backend && .venv/Scripts/python.exe -m pytest -q && .venv/Scripts/python.exe -m ruff check .
cd frontend && npx tsc --noEmit -p tsconfig.json && npm run lint && npm run build
```

---

## 2. What is already done (recent milestones)

- `b9cd924` — **Runtime + analytics + reporting upgrade**
  - fixed NumPy/Pandas lazy import in strategy sandbox (ES futures `__import__` error)
  - all-empty weights allowed (Cash Parking / Sweep Demo works as 100% cash)
  - strategy safety: arbitrary imports remain blocked; clearer exception type in errors
  - removed “Load past runs” / run-history archive; latest run only for result tabs/exports
  - explicit cash breakdown + definitions across API, UI, CSV/Excel and PDF
  - PIT index benchmark (`$SPTSX60TR.ca` etc.) with IR, tracking error, active return, beta,
    Jensen alpha, capture, hit rate, correlation, R², M²; UI + PDF comparison
  - institutional 5-page PDF fact sheet: simulated disclaimer, identification, performance +
    benchmark tables, NAV/drawdown chart, monthly return chart, calendar monthly tables,
    exposure chart, composition/top holdings, cash definitions, costs/P&L, events, methodology
- `17262cf` — **Live paper-trading parity + gateway/noVNC**
  - live target weights use unified accounting signal path (overrides, shorts, continuous
    futures alias resolution)
  - IBKR ↔ Norgate symbol normalisation; Canadian `.ca` routing fixed to primary exchange `TSE`
  - futures point-value sizing, MKT orders for futures/FX, what-if fallback, broker-mark fallback
  - noVNC root opens console; Gateway updated to current image (paper auto-login works)
- `620155b` — **Docker-first verification + cleanup**
  - migrated native app state into Docker volume; removed stale 501MB vendor cache
  - fixed SQLite ownership in volume; added `migrate_native_data.ps1`
  - surfaced run-save errors in diagnostics; docs/Dockerfile cleanup
- `11bd395` — **Accounting realism + artifacts + exports**
  - shorts with 102% restricted collateral, borrow fees/payable, short dividends
  - parked-cash sweep/disinvestment
  - continuous futures roll config (`futures_contract_offset`, roll days before expiry) + events
  - event log (dividends, splits, shorts, rolls, delistings, index-removal exits)
  - persisted latest-run artifacts: daily holdings, cash/margin, ledger browser, trades
  - CSV zip / Excel / institutional PDF exports; 11 example strategies seeded as normal entries
- Earlier work: PIT Decimal fix, background jobs/progress, index addition/removal dates,
  strategy settings overrides, IBKR multi-currency snapshot, simplified single Settings page,
  removal of local market-data cache, NDU host supervisor, Docker Compose stack.
- Norgate investigation (2026-12-17): Norgate exposes PIT membership flags, watchlists, index
  price/total-return series and current fundamentals — **no daily index constituent weights**.
  Index-level benchmark comparison is implemented; weighted index attribution needs another data
  source.
- Current session (pending commit) — **Strategy ex-post + benchmark + agents' work**
  - Strategy Console ex-post metrics expanded in API/UI/PDF: Omega, VaR/CVaR, skewness/kurtosis,
    drawdown duration, ulcer index, positive-day rate, best/worst day; benchmark table expanded;
    Strategy Console defaults to PIT index universe and labels fixed symbols as advanced/custom;
    Cash Parking example now uses the index universe instead of a single ticker.
  - MCP accounting tools (agent): `run_accounting_backtest`, `get_latest_accounting_run`,
    `get_accounting_holdings`, `get_accounting_ledger`, `get_accounting_events`,
    `export_accounting_fact_sheet` + docs `docs/MCP.md`.
  - Live reliability (agent): backend EOD NAV snapshot scheduler + `GET /api/live/reconciliation`
    read-only broker-vs-blotter reconciliation with checks/limitations + tests.
  - Follow-up: reconciliation extended with actual IBKR executions/commission variance
    (`broker_executions`, `commission_summary`, execution checks) and surfaced in the Live UI;
    Settings warns when leverage > 1x with margin disabled. Tests: 686 passing.
  - PDF report redesigned as a formal 9-page institutional strategy review / board report:
    cover executive summary, performance & risk, calendar/monthly returns, composition &
    exposure, cash/collateral operations, costs & attribution, methodology/risks/governance
    and Important Information/disclosures. Tests updated.

---

## 3. Work queue — what needs to be done now

### P0 — Close the live-to-ledger loop
- [x] **Broker-vs-blotter reconciliation**: `GET /api/live/reconciliation` + Live UI panel;
      compares broker positions/open orders and session executions/commissions against blotter
      (checks + commission variance). **Remaining limitation:** historical/Flex execution data &
      multi-day commission history still need IBKR activity/Flex import if required.
- [ ] **Verify live submission path end-to-end on paper** with a tiny book (equity first; then
      check futures/FX MKT orders if desired), including margin gate, blotter persistence, and
      pending-action confirm flow.
- [x] **Backend-side EOD NAV snapshot job**: daemon thread captures one `final` weekday snapshot
      at 21:05 UTC (configurable), independent of UI polling; deduped per UTC day.

### P1 — Product consistency / UX follow-ups
- [ ] **UX/defaults audit (#19 in `FUTURE_IDEAS.md`)**
  - decide `whole_shares` default rationale (now the accounting engine is always whole-share)
  - clarify whether “full universe / any stock” is a new mode or just `symbols` mode docs
  - add clear warning/coupling for `max_gross_leverage > 1.0` with `allow_revolver=false` under
    Reg T (currently easy to select a self-liquidating combo)
  - simplify redundant controls across Strategy Console / Portfolio / Risk / Settings
- [x] **MCP / assistant accounting tools**: six read-only accounting tools shipped with tests and
      `docs/MCP.md` updates. Remaining polish: clearly mark legacy-engine-only research tools in
      docs/UI and consider adding a strategy-run convenience tool for index universes.
- [ ] **Better Norgate data coverage status** in UI for trial/real entitlement mismatches
      (e.g. held US names without vendor coverage currently fall back to broker marks).
- [ ] Decide whether to offer an **equal-weight PIT index composition approximation** in UI
      (clearly labelled as proxy, since Norgate has no historical weights).

### P2 — Robustness & realism backlog
- [ ] **Hard process isolation for strategy code** (current mechanism bounds slow code between
      days but cannot forcibly kill a single hung `on_rebalance` call).
- [ ] **Rate limiting** on compute-heavy endpoints (deferred while localhost-only; revisit if
      exposed beyond loopback).
- [ ] **More corporate actions**: mergers, spin-offs, symbol changes/renames beyond current
      splits/dividends/delisting/index-removal handling.
- [ ] **Margin model follow-ups**: Reg T maintenance-call liquidation simulation; CIRO (Canadian)
      margin rules if needed (explicitly deferred by user earlier); document house-margin caveats.
- [ ] **Live futures/FX operational polish**: contract rollover in live account, FX position
      reconciliation, and deeper paper-order verification.
- [ ] **Performance/polish**: further reduce PDF/image generation latency if reports feel slow
      on large ledgers; optionally add benchmark monthly active-return table / attribution.

### Known limitations / non-goals to keep honest
- Backtests are **simulated/hypothetical**; fact sheet carries explicit disclaimer.
- No market-data cache/database is stored by the app; Norgate data is fetched per run in memory.
- Norgate does not provide daily index constituent weights.
- Live trading is paper-only (`PAPER_PORTS` guard); never route real capital.

---

## 4. Definition of done for the next session

- [ ] Stack restarted and health checks green (backend, frontend, NDU, paper Gateway).
- [ ] Chosen P0/P1 items implemented with tests.
- [ ] Backend suite passing + ruff clean; frontend tsc/eslint/build clean.
- [ ] Live paper previews re-verified against Norgate live data and current paper account.
- [ ] `docs/PLAN.md` status snapshot + work queue updated; `README`/relevant docs updated.
- [ ] Commit/push to `dev` only after explicit user approval per `AGENTS.md`.
