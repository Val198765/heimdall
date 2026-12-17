# Accounting Engine & Norgate Data Access

This document covers the ledger-backed accounting engine (`backend/app/accounting/`) and how it
uses Norgate Data. It is the authoritative realistic backtest path; the legacy vectorised
engine in `app/engine/` remains as a fast research mode and is explicitly approximate.

## Language / performance stance

- **Python 3.12 + NumPy/Pandas** stays the implementation language: strategy code is Python,
  the existing stack/tests are Python, and vectorised array operations cover the data-heavy
  paths. The accounting core uses `decimal.Decimal` for money/journal arithmetic (exact
  balances, no float drift); performance-critical market/analytics paths stay NumPy/Pandas.
- If profiling shows a hot loop that genuinely needs it, move that loop to a compiled helper
  (Cython/Rust extension) rather than rewriting the platform. No such need has been measured
  yet.
- `app/core/telemetry.py` (`ResourceMonitor`) records wall time, CPU time, CPU utilisation,
  peak RSS and per-stage timings. Every accounting backtest returns a `diagnostics` block
  with the slowest stages first; background jobs in `app/core/jobs.py` attach the same snapshot
  to `Job.diagnostics`. Use these before optimising anything.

## Norgate Data — what the installed API actually provides

Verified against the locally installed `norgatedata` package (v1.0.77) and Norgate's data
content documentation. NDU is a Windows-only desktop app holding the proprietary database and
exposing a local HTTP API on `localhost:38889/api/v1/`.

- **Acquisition/consumption**: every call is an HTTP request to NDU; there is no SDK bulk
  endpoint. "Bulk" means issuing concurrent per-symbol requests into memory via a bounded
  thread pool (`NorgateLiveSource.load_bars_bulk`, default 8 workers). The NDU is a localhost
  service, so concurrency is cheap; the result is discarded at the end of the run.
- **No local market-data store**: `app/data/norgate_live_source.py` and
  `app/data/norgate_live_feed.py` never write prices/membership/metadata to disk. There is no
  Parquet/DuckDB cache or auto-sync in the application; the old cache data was removed.
- **Raw vs adjusted prices**: `price_timeseries` accepts `StockPriceAdjustmentType.NONE`
  (raw/unadjusted), `CAPITAL` (splits/capital reconstructions only), `CAPITALSPECIAL`, and
  `TOTALRETURN`. Raw columns include Open/High/Low/Close/Volume/Turnover, plus `Unadjusted
  Close`, `Dividend`, and (futures) `Open Interest` / `Delivery Month` for continuous series.
- **Corporate actions**: Norgate does **not** publish explicit split ratios; it exposes a
  binary `capital_event_timeseries` indicator plus adjusted prices. We fetch raw and CAPITAL
  series together and infer the per-date share-count split factor from `CAPITAL_close /
  raw_close` (the ratio jumps on the ex-date row). Ordinary + special cash dividends are in the
  raw series' `Dividend` column, dated on the day before the ex-date (the entitlement date).
- **Point-in-time index membership**: `watchlist_symbols("<Index> Current & Past")` gives the
  full historical roster; `index_constituent_timeseries(symbol, "<Index>")` gives each symbol's
  day-by-day membership flag. Loaded into an in-memory `date -> set[symbol]` map per run.
- **Security metadata**: `base_type`, `currency`, `exchange_name`, `security_name`, `domicile`,
  GICS classifications via `classification*`.
- **Futures metadata**: `margin(symbol)` (initial margin per contract), `point_value(symbol)`,
  `tick_size(symbol)`, `first_notice_date(symbol)`, `futures_market_symbol`,
  `futures_market_session_symbol`, `futures_market_symbols`,
  `futures_market_session_symbols`, `futures_market_session_contracts`. Continuous contracts
  are separate symbols from individual contracts; continuous series are for signals, actual
  contracts for accounting.
- **Index composition / weights**: Norgate exposes point-in-time membership flags (0/1) and
  current/current-and-past rosters, but **no daily constituent weights** (verified against the
  installed package/NDU API). For index-universe runs the service therefore attaches the
  index's own price/total-return series (e.g. `$SPTSX60TR.ca` for `S&P TSX 60`) as a benchmark
  and computes ex-post relative stats (IR, tracking error, alpha/beta, capture, etc.).
- **Forex**: primary crosses are named like `USDCAD`, `EURUSD`, etc.; Norgate also provides
  the inverse ("flip") cross for each primary rate. `NorgateLiveSource` expects FX series in
  base-currency-per-1-local-unit convention (e.g. base USD + CAD stock => `CADUSD`), with
  overrides via `fx_symbols` in the API request because entitlement depends on subscription.
- **Economic / rate series**: quoted in percent (e.g. `%3MTCM` 3-Month Treasury Constant
  Maturity; US/CA short rates and policy rates). `policy_rate_symbols` in the accounting
  backtest request maps a currency to a Norgate series (e.g. `{"USD": "%3MTCM"}`); the series
  is converted from percent to decimal. SOFR-specific series depend on the Norgate
  entitlement; if unavailable, pass a flat `default_policy_rate` or a mapped economic symbol.
- **Databases**: `databases()` lists what the current subscription/trial includes (e.g. US
  Equities, US Equities Delisted, CA Stock Market, CA Delisted, Futures, Forex, Economic).
  Run `backend/scripts/probe_norgate_capabilities.py` with NDU running to see the current
  entitlement and sample symbols.
- **History depth** is whatever the local Norgate licence provides; the adapter does not cap
  history itself.

## Ledger (`app/accounting/ledger.py`, `store.py`)

- **Debit-positive double-entry journal**. Every posting has `(account, amount, currency,
  base_amount, fx_rate)`; an entry must balance in the base currency (`sum(base_amount) == 0`).
  Cross-currency conversions debit one currency, credit another and post the spread/P&L to
  `income:fx_gain` / `expense:fx_loss`.
- **Chart of accounts**: namespaced `asset:`, `liability:`, `equity:`, `income:`, `expense:`.
  Canonical accounts include per-currency `asset:cash` (currency tracked on each posting),
  `asset:securities:<SYMBOL>` (base-currency carrying value), `asset:margin_deposit`,
  `asset:fx_valuation`, `asset:margin_deposit_valuation`, `liability:margin_loan`,
  `equity:capital`, dividend/interest/commission/realized/unrealized/FX/futures-MTM/MER
  accounts.
- **Reports**: running local balances per `(account, currency)`, base balances, trial balance
  (debits == credits), net assets (`assets + signed liabilities`), and an accounting identity
  check (`net_assets == contributed capital + retained earnings`).
- **Persistence** (`LedgerStore`): SQLite WAL database (`backend/data/accounting.sqlite`),
  stores only the platform's own journal entries/postings (never vendor market data). Decimal
  values are stored as fixed-precision text. This is the transactional book of record, not a
  market-data database. Completed backtest/portfolio/optimize runs are also persisted in
  `backend/data/accounting_runs.sqlite` (`run_store.py`): app-owned trades, daily holdings/cash,
  events, ledger entries/postings, valuation snapshots and metrics — never raw vendor history.
  The UI/API browses those runs (daily holdings, events, paginated ledger, trades) and exports
  CSV zip / Excel workbook / PDF fact sheet.

## Execution model (`execution.py`)

- **No lookahead**: the strategy signal on day N executes at day N+1's close auction proxy;
  ADV uses only bars with date <= execution day.
- **Order planning**: target weights -> whole shares for equities, signed integer contracts for
  futures using Norgate point value/price. Negative equity weights open short positions (whole
  shares); shorts post sale proceeds to cash and restrict collateral equal to
  `short_collateral_ratio` (default 1.02 = 102%) of short market value per currency.
- **Filters**: point-in-time index membership, minimum price, minimum trailing ADV dollars
  apply to opening/increasing orders. Exits/reductions remain allowed for any tradable name
  (so a name that loses eligibility is not trapped), still subject to the volume cap. Every
  rejection is recorded with a reason (`not_index_member`, `below_min_price`,
  `below_min_adv_dollars`, `no_volume`, `no_bar_on_date`, ...).
- **Liquidity cap**: max participation (default 3%) of trailing ADV shares/contracts per day.
  Excess clips into a residual order carried forward (expiry configurable) or is dropped if
  carry is disabled; a fresh rebalance signal supersedes residuals because the new target
  order is computed from actual positions.
- **Auction price**: official close adjusted adversely by `auction_spread_bps +
  slippage_bps + impact_bps * (participation / max_participation_rate)`, rounded to the
  instrument's tick in the adverse direction (buys round up, sells round down).
- **Commissions**: equities `max(min_commission, per_share*qty + bps*notional)`, futures
  `futures_commission_per_contract * contracts` (+ optional bps).

## Simulation engine (`simulator.py`)

Day loop over trading days, every cash/position fact posted to the ledger:

1. Apply split factors at the start of the ex-date (share quantity scales; carrying value
   unchanged).
2. On an execution day, mark existing positions/FX to today's close, estimate NAV (including
   unsettled futures variation), plan orders from the prior signal's target weights, execute,
   apply fills, then replace the residual queue.
3. On non-execution days, attempt any unfilled residual orders at today's close.
4. Apply cash dividends on the entitlement date to positions held at that day's close;
   short positions pay short dividends as an expense.
5. Sync short collateral (`short_collateral_ratio` × short market value per currency) into
   `asset:short_collateral` / restricted-cash tracking, release surplus on covers, accrue short
   borrow fees (`short_borrow_bps`) to `liability:short_borrow_payable`, and realize P&L on
   covers.
6. Futures: settle daily variation margin to cash (`prev_qty * point_value * (settle -
   prev_settle) + sum(trade_qty * point_value * (settle - trade_price))`), adjust initial
   margin deposits (`contracts * margin`), and process configured continuous-contract rolls
   (close old contract / open new contract at EOD auction proxy with spread/slippage/commission
   and margin updates; emits a `futures_roll` event).
7. Sweep free operating cash into `asset:parked_cash` (unless `cash_sweep_enabled=false`) and
   accrue parking interest (`policy_rate - cash_parking_spread`); trades/margin calls disinvest
   parked cash first before converting/borrowing. Capitalise margin-loan interest
   (`policy_rate + margin_spread`), optionally auto-repay from positive base cash, optionally
   charge MER.
8. Revalue equity securities and monetary balances: equities to `qty * local_close * fx`
   (unrealised gain/loss); foreign cash, parked cash and margin deposits through FX valuation
   accounts with the offset to FX gain/loss.

Cash funding: shortfalls in a local currency are automatically converted from base cash with
`fx_spread_bps`; if base cash is also insufficient the engine borrows in base currency (margin
loan) when `allow_margin=True`, otherwise it raises `InsufficientCashError`. Selling proceeds
stay in local currency (FX exposure); free cash is swept daily to parked cash and is
liquid (disinvested before external funding). Restricted short collateral is never counted as


**Cash definitions (UI / API / report):**
- `operating_cash`: full `asset:cash` balance in local currency, **including** the restricted
  short-collateral ring-fence.
- `restricted_cash`: short-sale collateral equal to `short_collateral_ratio` × short market value
  per currency; not spendable.
- `unrestricted_operating_cash` = `operating_cash - restricted_cash`.
- `parked_cash`: free operating cash swept daily into `asset:parked_cash` (unless disabled),
  earning policy rate − parking spread; still liquid and disinvested first before external
  funding/FX/margin borrowing.
- `free_cash` (free/available) = `unrestricted_operating_cash + parked_cash`.
- `total_cash` = `operating_cash + parked_cash` (balance-sheet cash including restricted);
  `total_base` / `total_cash_base` convert that total at the day's FX rate.

## API

- `GET /api/accounting/capabilities` — probe Norgate databases/watchlists/futures sessions.
- `POST /api/accounting/backtest/run` — run strategy code (`on_rebalance`) through the
  in-memory Norgate live source and the ledger simulator. Request accepts fixed `symbols` or
  `universe_index`, dates, base currency/capital, execution/filter/cap parameters, FX symbol
  overrides, policy-rate symbol mapping, short/cash-parking settings and futures roll config
  (`futures_contract_offset`, `futures_roll_days_before_expiry`). Response returns NAV/returns
  series, fills, rejections with reasons, events, exposure, cash by currency, trial balance,
  accounting identity, diagnostics and a persisted `run_id`.
- `POST /api/accounting/{backtest,portfolio,optimize}/start` — background job variants
  returning `{job_id}`; `GET /api/accounting/jobs/{job_id}` reports progress and the final
  result (including `run_id`).
- `GET /api/accounting/runs/{run_id}`, plus `/holdings`, `/ledger`, `/events`, `/trades` and
  `/export?format=csv|excel|pdf` — inspect/export the latest run's artifacts (there is no run
  history list; saved strategies can be rerun). See [docs/API.md](API.md) for query parameters.
- Accounting backtest responses include `benchmark` for `universe_index` runs: the index
  symbol/name/kind, aligned index NAV/returns, index performance metrics and portfolio-vs-index
  ex-post comparison metrics (IR, tracking error, active return, beta, alpha, capture, etc.).
  Calendars/cash fields are explicit: `operating_cash` (full `asset:cash` incl. restricted),
  `restricted_cash`, `unrestricted_operating_cash`, `parked_cash`, `free_cash`,
  `total_cash` and base-currency values.
- Empty strategy weights (`{}` every day) are valid: the run holds 100% cash, sweeps into parked
  cash and earns policy-rate interest (used by the Cash Parking demo).
- `GET /api/accounting/books`, `GET /api/accounting/books/{book_id}/trial-balance` — inspect
  persisted ledger books.

## Verified live trial surface (2026-12-17 probe)

The local NDU trial currently exposes: `CA Equities` (6031), `CA Equities Delisted` (8571),
`CA Indices`, `Continuous Futures` (224), `Economic` (20), `Forex Spot` (15 CAD crosses),
`Futures` (3978 contracts), `World Indices`, and S&P/TSX watchlists (60/Composite etc.). No US
equities are included in this trial.

Symbol conventions confirmed live:
- Canadian equities: `.ca` suffix, e.g. `RY.ca`, `BMO.ca`, `CNR.ca`; delisted names carry their
delisting date in the symbol, e.g. `ACO.Y-202512.ca` (history available).
- Futures: individual contracts like `ES-2026H` (with point value / tick / margin metadata);
  continuous series use `&ES` (signals only -- the order planner rejects
  `continuous_futures_not_tradable`).
- Forex: `CADUSD`, `USDCAD`, etc. (base-per-local convention; default USD-base pair for CAD is
  `CADUSD`, CAD-base pair for USD is `USDCAD`).
- Economic: `%FFYE` (US Fed Funds Effective), `%CACRT` (BoC overnight target), `%CA3MTB`,
  `%IRX`, `%TNX`. Norgate does not list a direct SOFR rate series in this trial; the accounting
  service defaults to `%FFYE` for USD and `%CACRT` for CAD unless overridden via
  `policy_rate_symbols`. Rate series are quoted in percent and converted to decimal.

Live end-to-end checks run against this trial:
- 4 TSX stocks, 2025-06-02 -> 2026-12-15, CAD 1M: 1510 fills, zero rejections, trial balanced,
  dividends + CAD `%CACRT` cash interest + FX all posted; accounting identity error 0.0.
- S&P/TSX 60 point-in-time index universe, 2026-01-05 -> 2026-03-31: 2883 fills, balanced.
- `ES-2026H` futures, USD 500k, 2025-12-01 -> 2026-03-15: 1 contract, USD 16,060 initial margin
  deposit, daily variation-margin settlement (-13,300), cash interest at `%FFYE`, balanced.

## NDU auto-start

`app/data/ndu_control.py` can bring the Norgate Data Updater up when it is not reachable:
- **Native Windows / WSL**: launches `HEIMDALL_NDU_EXE_PATH` (default installed path) detached
  without a shell, then polls `norgate_api_url/status` until `OK`.
- **Docker on Windows**: the container cannot start a Windows exe, so run the host helper
  `scripts/setup/ndu_supervisor.py` (Python stdlib HTTP listener on 127.0.0.1:38890, optional
  shared token) and set `HEIMDALL_NDU_SUPERVISOR_URL=http://host.docker.internal:38890`
  (compose does by default). The backend POSTs `/start` to the helper and then polls NDU.

Auto-start runs in a background thread from the FastAPI lifespan (skipped under pytest), plus a
manual `POST /api/data-status/ndu/start` endpoint and a **Start NDU** button in the web header
when the NDU status dot is red. Launch failures are reported cleanly and never crash the app.

## Delisting handling

If a held equity has no bar for `delisting_grace_sessions` consecutive trading sessions (default
5, avoiding cross-market holidays/short halts), the simulator liquidates the position at its
last known close minus `delisting_haircut_bps` (default 1000 = 10%), posts the trade through the
normal ledger path, and records a `delisting_liquidation` event/fill.

## IBKR status (paper-only for now)

`app/live/ibkr_client.py` now maps contracts through `app/live/contracts.py`:
- Canadian `.ca` equities -> SMART `Stock` in CAD with **TSE** primary exchange (IBKR's code
  for Toronto; `TSX` is rejected as an invalid destination; share-class dots converted to
  IBKR spaces, e.g. `CCL.B.ca` -> `CCL B`).
- US/plain tickers -> SMART `Stock` in USD (existing behaviour).
- Dated futures (`ES-2026H`) -> IBKR `Future` using Norgate exchange/currency/point-value
  metadata and YYYYMM expiry; continuous futures (`&ES`) are rejected for order routing.
- FX pairs (`CADUSD`/`USDCAD`) -> IDEALPRO `Forex`.
- Qualification now raises cleanly if IBKR returns an unresolved contract (conId 0).
- `AccountSnapshot` exposes `base_currency` and per-currency `cash_by_currency` from IBKR
  account summary rows instead of filtering everything to USD; `/api/live/account` surfaces both.
- **Target weights use the unified accounting signal path** (`live/target_weights.py`):
  `compute_live_target_portfolio` fetches live Norgate data into memory, runs each sleeve's
  code with the same point-in-time membership/warmup/`STRATEGY_SETTINGS` handling as the
  accounting engine, preserves short (negative) weights, resolves continuous futures aliases
  to dated contracts using `futures_contract_offset`/roll days, and returns prices + instrument
  metadata. Previews/sizing handle futures point-value multipliers; equities use MOC orders
  and futures/FX use MKT (IBKR rejects MOC for futures). IBKR positions/orders/contract details
  normalize back to Norgate symbols (`.ca` CAD suffix, share-class dots, dated futures,
  FX pairs) so live reconciliation matches target weights. If vendor data lacks a currently-held
  symbol, preview falls back to IBKR's own position mark for sizing.

Paper ports only; broker-vs-ledger trade reconciliation (matching broker fills/commissions
against persisted ledger entries) is still next.

## Known limitations / next increments

- Corporate actions beyond splits/dividends/delisting/index-removal and futures expiry/roll
  (mergers, spin-offs, symbol changes) need explicit capital-event handling.
- Daily index constituent weights are not provided by Norgate (only membership flags); index
  allocation/attribution beyond index-level benchmark comparison needs another data source.
- Broker-style margin (Reg T/CIRO) maintenance calls / liquidation engine is not simulated;
  current margin is auto-borrow in base currency with interest, while short collateral is
  tracked as restricted cash.
- FX attribution split between price and currency components for securities (currently total
  revaluation goes to unrealised gain; cash FX translation is separate).
- Sandboxed strategy worker for untrusted strategy code.

## Futures roll configuration & recent events

- **Continuous futures aliases** (e.g. `&ES`) are resolved per run to dated contracts using
  Settings roll config: `futures_contract_offset` (`0` = nearest/front, `1` = next deferred,
  etc., to hold longer-dated contracts) and `futures_roll_days_before_expiry` (calendar days
  before first-notice date, or the third-Friday expiry fallback for equity-index contracts).
  The selected contract stays until its roll window, then rolls to the nearest eligible
  contract. Roll legs execute at EOD auction proxy with spread/slippage/commissions and margin
  update, and emit a `futures_roll` event. Missing bars cause a `futures_roll_skipped` event.
- **Events log** covers dividends (long and short), splits, short sales/covers, short borrow
  accruals, futures rolls/skips, delistings and index-removal forced exits
  (`index_removal_exit`) based on point-in-time index membership.
- **Short/cash/roll settings** (`short_collateral_ratio`, `short_borrow_bps`,
  `cash_sweep_enabled`, `futures_contract_offset`, `futures_roll_days_before_expiry`) are
  exposed on the single Settings page and may be overridden for one run via
  `STRATEGY_SETTINGS` / top-level constants.

## Progress, index change dates, strategy examples & overrides

- Background job endpoints (`POST /api/accounting/{backtest,portfolio,optimize}/start` ->
  `{job_id}`, `GET /api/accounting/jobs/{job_id}`) report `{status, completed, total, phase}` and
  the UI shows a progress bar. Phases: Fetching price history, Fetching instrument metadata,
  Fetching index membership, Running strategy, Simulating ledger / sleeve / blended portfolio,
  Optimizing sleeve allocations. Large universes benefit from raising "Norgate parallel fetch
  workers" in Settings; metadata fetches for accounting skip display-only fields and universe
  data is shared across sleeves in a portfolio/optimization run.
- Research Lab index additions/removals now include the effective session `date` for each name.
- The saved strategy library ships seeded with 11 example strategies as *normal* library
  entries (no separate examples silo/endpoint): Equal Weight, Top-N Momentum, 200-Day Trend
  Filter, Low Volatility, Long/Short Low Volatility (Dollar-Neutral), Cash Parking / Sweep Demo,
  Liquidity-Filtered Equal Weight, Short-Term Reversal, ES Futures Trend + Auto Roll (Front),
  ES Futures Trend + Auto Roll (Longer-Dated, `futures_contract_offset=1`) and Per-Strategy
  Settings Override Demo. They can be edited/saved/deleted like any strategy.
- Strategy code can override Settings for that run only: declare
  `STRATEGY_SETTINGS = {"max_gross_leverage": 1.2, "min_cash_pct": 0.05, "slippage_bps": 8,
  "rebalance_frequency": "monthly", "warmup_days": 150}` or top-level uppercase constants
  (`MAX_GROSS_LEVERAGE = 1.2`, `MIN_CASH_PCT = 0.05`). Global Settings stay untouched. Single
  strategy runs honor all allowed fields; multi-sleeve books use global book-level execution/
  cash settings while each sleeve controls its own frequency/warmup.

## IB Gateway / credentials

The fast dev stack runs backend + frontend natively on Windows; IB Gateway is a separate
process. Run the installed Gateway manually (`scripts/setup/start_ibgateway.ps1` launches
`C:\Jts\ibgateway\...\ibgateway.exe` for manual login on paper API port 4002) or use the
Docker compose `ibgateway` + `novnc` services. IBKR credentials cannot be stored as a one-way
hash because IBC/Gateway must replay the actual password to IBKR; use manual login, an OS
credential manager/password manager, or the gitignored `.env` for the containerized IBC setup.
