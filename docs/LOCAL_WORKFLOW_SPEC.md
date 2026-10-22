# Local QMT research integration

Date: 2026-10-21. Workspace: E:/quantcode.

Update 2026-10-22: full QMT is supported through the workspace's existing
ContextInfo file-mailbox bridge. This computer uses market.backend=qmt_bridge
and trading.mode=paper; MiniQMT is not required for market data. See
FULL_QMT_WORKFLOW.md for activation and the backtest-only native QMT MA example.
The workspace qmt.ps1 broker workflow handles full-QMT simulation-account orders;
the MCP qmt_simulation mode continues to target external XTQuant Trader only.

## Scope and build order

1. Configuration: JSON with environment overrides, absolute paths, isolated
   Python environment, stdio for Codex and Claude.
2. Research: discover workspace files, read daily prices from CSV or QMT, accept
   target-weight CSV from existing strategies, save backtests with provenance.
3. Trading: persistent SQLite paper ledger with fresh QMT bid/ask execution,
   cash/position limits, fees, limit orders and cancellation. Optional broker
   simulation requires an explicitly configured simulation account. No live
   money trading mode is provided.

## Contracts

- Price CSV: date and instrument columns; single instrument also accepts
  date,open,high,low,close,volume. Weights: date and instrument columns.
- Daily, long-only, unlevered close-to-close target-weight research. Signal t
  becomes exposure for t+1; costs apply when exposure changes. This is a research
  approximation, not an exchange matching engine.
- No fabricated prices, fills or connection success. Local backtests work while
  QMT is offline; QMT errors must be explicit.
- Paper fills require fresh quotes and fees, and enforce equity T+1. Same-day
  instruments require explicit configuration.
- MCP never executes arbitrary strategy files. Existing strategies export
  weights; a sample adapter follows the workspace BaseStrategy interface.
- All research paths resolve inside the workspace. Never overwrite raw data or
  previous output. No credentials in tracked files or diagnostic output.

## Acceptance

- Real stdio MCP initialization and tools/list work from another cwd.
- Tests cover configuration precedence, signal lag, costs, initial turnover,
  missing data, path containment, persistent paper positions, T+1, stale quotes,
  rejected orders and cancellation.
- Local sample data and weights produce reproducible saved backtests.
- QMT doctor reports SDK/client availability and actionable login instructions
  without placing an order.
- Codex and Claude configuration is preserved and backed up before integration.
- Documentation records verified behavior and remaining login/account steps.
