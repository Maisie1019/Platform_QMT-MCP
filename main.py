"""Local QuantMCP server and diagnostic/backtest CLI."""

import argparse
import importlib.metadata
import importlib.util
import json
import logging
import sys
import uuid
from pathlib import Path

from fastmcp import FastMCP

from src.config import PROJECT_ROOT, config
from src.research import prepare_price_csv, run_backtest
from src.stdio import isolate_native_stdout
from src.tools import QMTStrategyTool, TradingTool
from src.tools.daily_tool import daily_command
from src.utils.xtquant_client import xt_client
from src.workspace import list_workspace_files, workspace_path

mcp = FastMCP('QuantMCP Local Research')
trading_tool = TradingTool()
qmt_tool = QMTStrategyTool()


def doctor(check_qmt=True):
    installed = importlib.util.find_spec('xtquant') is not None
    connected = xt_client.connect() if check_qmt else None
    bridge = None
    if config.market.backend == 'qmt_bridge' and check_qmt:
        try:
            bridge = xt_client.bridge_status()
        except Exception as error:
            bridge = {'ready': False, 'reason': str(error)}
    if not check_qmt:
        next_step = 'Connectivity check skipped'
    elif config.market.backend == 'qmt_bridge':
        next_step = ('Bridge heartbeat ready; call get_quote/get_market_history to verify actual data'
                     if connected else 'In full QMT create a Python model, paste _framework/qmt/qmt_bootstrap.py, compile and Run; MiniQMT is not required')
    else:
        next_step = 'QMT market connection ready' if connected else 'External XTQuant unavailable; use the full-QMT Python bridge or a supported MiniQMT service'
    return {
        'python': sys.executable, 'python_version': sys.version.split()[0],
        'fastmcp_version': importlib.metadata.version('fastmcp'),
        'xtquant_installed': installed,
        'xtquant_version': importlib.metadata.version('xtquant') if installed else None,
        'workspace': config.workspace.root, 'workspace_exists': Path(config.workspace.root).is_dir(),
        'trading_mode': config.trading.mode, 'live_trading_enabled': False,
        'qmt_userdata_exists': bool(config.trading.qmt_path) and Path(config.trading.qmt_path).is_dir(),
        'broker_account_configured': bool(config.trading.account_id),
        'broker_simulation_confirmed': config.trading.simulation_confirmed,
        'market_backend': xt_client.backend, 'bridge': bridge,
        'market_connected': connected, 'market_error': xt_client.last_error if check_qmt else None,
        'next_step': next_step,
    }


@mcp.tool(annotations={'readOnlyHint': True})
def get_system_status(check_qmt: bool = True) -> dict:
    """Diagnose local Python, SDK, workspace and QMT connectivity without submitting orders."""
    return doctor(check_qmt)


@mcp.tool(annotations={'readOnlyHint': True})
def discover_workspace(pattern: str = '*.py', limit: int = 100) -> dict:
    """List strategy or data files below E:/quantcode using a relative glob; never executes them."""
    return list_workspace_files(pattern, limit)


@mcp.tool(annotations={'readOnlyHint': True})
def preview_workspace_file(path: str, max_characters: int = 12000) -> dict:
    """Read a bounded UTF-8 code, CSV, JSON or Markdown file inside the research workspace."""
    resolved = workspace_path(path, must_exist=True)
    if resolved.suffix.lower() not in ('.py', '.csv', '.json', '.md', '.txt', '.toml', '.yaml', '.yml'):
        raise ValueError('Unsupported preview file type')
    if not 1 <= max_characters <= 50000:
        raise ValueError('max_characters must be between 1 and 50000')
    with resolved.open(encoding='utf-8-sig') as stream:
        text = stream.read(max_characters + 1)
    return {'path': str(resolved), 'text': text[:max_characters], 'truncated': len(text) > max_characters}


@mcp.tool()
def get_market_history(symbol: str, start_date: str, end_date: str,
                       download: bool = False, dividend_type: str = 'none') -> dict:
    """Read QMT daily OHLCV, optionally download missing history, and export a new CSV plus provenance.

    Dates use YYYY-MM-DD. Full-QMT bridge supports dividend_type=none and configured symbols only.
    XTQuant also supports front/back/front_ratio/back_ratio. Full QMT requires a running bridge model.
    Returns the last ten observations and the full saved CSV path.
    """
    import re
    if not re.fullmatch(r'\d{6}\.(SH|SZ|BJ)', symbol):
        raise ValueError('Use a cash-security symbol such as 000001.SZ')
    frame = xt_client.get_market_data(symbol, start_date, end_date, download, dividend_type)
    destination = workspace_path(config.workspace.data_dir)
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / f'{symbol}_{uuid.uuid4().hex[:12]}.csv'
    frame.to_csv(path, index_label='date', mode='x')
    metadata = {'source': xt_client.history_source, 'symbol': symbol, 'start': start_date, 'end': end_date,
                'period': '1d', 'dividend_type': dividend_type, 'fill_data': False,
                'csv_path': str(path), 'observations': len(frame)}
    path.with_suffix('.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
    return {**metadata, 'tail': json.loads(frame.tail(10).to_json(orient='table', date_format='iso'))['data']}


@mcp.tool(annotations={'readOnlyHint': True})
def get_quote(symbol: str) -> dict:
    """Get real QMT last/bid/ask prices and timestamp. Never substitutes a fixed or random quote."""
    return xt_client.quote(symbol)


@mcp.tool()
def prepare_local_prices(source_csv: str, date_column: str = 'time', symbol_column: str = 'code',
                          close_column: str = 'close', drop_incomplete: bool = False) -> dict:
    """Convert a workspace long-format price CSV to a new daily price matrix without changing the source.

    Supports the existing 9ETF_data.csv time/code/close layout and maps XSHE/XSHG
    suffixes to SZ/SH. Missing dates fail unless drop_incomplete=true is explicit;
    the source hash and every dropped date are saved in a metadata sidecar.
    """
    return prepare_price_csv(source_csv, date_column, symbol_column, close_column, drop_incomplete)


@mcp.tool()
def backtest_strategy(prices_csv: str, weights_csv: str | None = None,
                      symbol: str | None = None, short_period: int = 5, long_period: int = 20,
                      commission_rate: float = 0.0003, slippage: float = 0.001) -> dict:
    """Run daily long-only target-weight research and save report, returns, exposure and data hashes.

    CSVs are inside the workspace, with date and instrument columns. For QMT OHLCV
    supply symbol. Supply exported weights from an existing strategy, or omit
    weights_csv for the MA example. Signals lag one bar. This is a theoretical
    research backtest, with no lot, exchange fill or futures margin model.
    """
    return run_backtest(prices_csv, weights_csv, symbol, short_period, long_period, commission_rate, slippage)


@mcp.tool(annotations={'destructiveHint': True})
def place_order(symbol: str, quantity: int, price: float, direction: str = 'BUY') -> dict:
    """Submit a limit order to the configured paper or explicitly confirmed QMT simulation account.

    Default is local persistent paper trading using fresh QMT quotes. Equity T+1,
    cash, lot and position limits apply. No live-money trading mode is available.
    A broker submission acknowledgement does not mean the order has filled.
    """
    if config.market.backend == 'qmt_bridge' and config.trading.mode == 'paper':
        raise ValueError('Mainline QMT paper uses rebalance_daily_paper with a sealed snapshot and risk profile; legacy manual ledger is retained for inspection')
    return trading_tool.place_order(symbol, quantity, price, direction)


@mcp.tool(annotations={'destructiveHint': True})
def cancel_order(order_id: str) -> dict:
    """Cancel a pending paper order or request cancellation in the configured QMT simulation account."""
    return trading_tool.cancel_order(order_id)


@mcp.tool()
def get_account() -> dict:
    """Query cash, positions and recent orders; lazily creates a paper ledger and expires old DAY orders."""
    return trading_tool.snapshot()


@mcp.tool(annotations={'destructiveHint': True})
def match_paper_orders() -> dict:
    """Explicitly poll fresh QMT quotes and attempt pending paper fills. No background order scheduler."""
    if config.trading.mode != 'paper':
        raise ValueError('This tool is only available in paper mode')
    if config.market.backend == 'qmt_bridge':
        raise ValueError('Mainline QMT matching is handled by rebalance_daily_paper; the legacy ledger is not an acceptance account')
    return {'orders': trading_tool.paper.match_pending()}


@mcp.tool()
def save_qmt_strategy(strategy_name: str, code: str) -> dict:
    """Save Python source in the quant workspace without overwriting or executing existing strategies."""
    return qmt_tool.save_strategy(strategy_name, code)


@mcp.tool()
def generate_ma_strategy(symbol: str = '000001.SZ', short_period: int = 5,
                         long_period: int = 20, strategy_name: str | None = None) -> dict:
    """Save a local research MA generate_weights(prices) adapter; it does not register a native QMT strategy."""
    return qmt_tool.generate_ma_strategy(symbol, short_period, long_period, strategy_name)


@mcp.tool()
def backtest_daily_account(data_dir: str, profile: str | None = None) -> dict:
    """Mainline daily account replay: sealed QMT snapshot, cash, lots, T+1, liquidity and costs.

    Uses the existing research environment and the shared quantqmt engine. It
    creates a NEW report; it does not submit orders or change any paper account.
    """
    return daily_command('backtest', data=data_dir, profile=profile)


@mcp.tool(annotations={'readOnlyHint': True})
def check_prelive_acceptance(run_dir: str, evidence_path: str | None = None) -> dict:
    """Check bound data/code, fills, cash/holdings, research and runtime evidence.

    Missing or inconsistent evidence blocks acceptance. This never enables live trading.
    """
    return daily_command('acceptance', run=run_dir, evidence=evidence_path)


@mcp.tool()
def check_daily_connectivity() -> dict:
    """Save real read-only QMT bridge/calendar/quote/history/metadata checks; never send orders."""
    return daily_command('connectivity')


@mcp.tool(annotations={'destructiveHint': True})
def rebalance_daily_paper(data_dir: str, profile: str) -> dict:
    """Run one constrained LOCAL paper rebalance; no broker order is submitted.

    Requires a reviewed sealed snapshot, explicit risk profile, fresh quotes
    and the configured execution window. Uses the mainline versioned account.
    """
    return daily_command('paper', data=data_dir, profile=profile)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--transport', choices=['stdio', 'sse', 'http'])
    parser.add_argument('--doctor', action='store_true')
    parser.add_argument('--offline', action='store_true', help='Skip QMT connectivity check with --doctor')
    parser.add_argument('--backtest', metavar='PRICES_CSV')
    parser.add_argument('--weights', metavar='WEIGHTS_CSV')
    parser.add_argument('--symbol')
    parser.add_argument('--account', action='store_true')
    parser.add_argument('--quote', metavar='SYMBOL', help='Read a real QMT quote without submitting an order')
    arguments = parser.parse_args()
    log_dir = PROJECT_ROOT / 'logs'
    log_dir.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s',
                        handlers=[logging.FileHandler(log_dir / 'quantmcp.log', encoding='utf-8'), logging.StreamHandler(sys.stderr)])
    try:
        if arguments.doctor:
            print(json.dumps(doctor(not arguments.offline), ensure_ascii=False, indent=2))
        elif arguments.backtest:
            print(json.dumps(run_backtest(arguments.backtest, arguments.weights, arguments.symbol), ensure_ascii=False, indent=2))
        elif arguments.account:
            print(json.dumps(trading_tool.snapshot(), ensure_ascii=False, indent=2))
        elif arguments.quote:
            print(json.dumps(xt_client.quote(arguments.quote), ensure_ascii=False, indent=2))
        else:
            transport = arguments.transport or config.server.transport
            if transport == 'stdio':
                isolate_native_stdout()
            options = {} if transport == 'stdio' else {'host': config.server.host, 'port': config.server.port}
            mcp.run(transport=transport, show_banner=False, **options)
    finally:
        trading_tool.close()
        xt_client.disconnect()


if __name__ == '__main__':
    main()
