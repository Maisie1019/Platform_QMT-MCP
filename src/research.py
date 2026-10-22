"""Daily target-weight research with provenance and explicit assumptions."""

import json
import math
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .config import config
from .workspace import file_hash, workspace_path


def read_matrix(csv_path, symbol=None):
    path = workspace_path(csv_path, must_exist=True)
    frame = pd.read_csv(path, dtype={'date': str})
    if 'date' not in frame or frame.empty:
        raise ValueError('CSV requires a date column and at least one row')
    dates = pd.to_datetime(frame.pop('date'), errors='raise')
    if dates.duplicated().any() or dates.isna().any():
        raise ValueError('Dates must be unique and nonempty')
    frame.index = pd.DatetimeIndex(dates).normalize()
    if frame.index.duplicated().any():
        raise ValueError('Only one observation per day is supported')
    if symbol is not None and 'close' in frame:
        frame = frame[['close']].rename(columns={'close': symbol})
    if frame.empty or not len(frame.columns):
        raise ValueError('CSV requires instrument columns')
    frame = frame.apply(pd.to_numeric, errors='raise').sort_index()
    if not np.isfinite(frame.to_numpy()).all():
        raise ValueError('Missing or infinite values are not allowed')
    return frame


def prepare_price_csv(source_csv, date_column='time', symbol_column='code',
                      close_column='close', drop_incomplete=False):
    source = workspace_path(source_csv, must_exist=True)
    data = pd.read_csv(source, dtype={symbol_column: str, date_column: str})
    required = {date_column, symbol_column, close_column}
    if not required.issubset(data.columns) or data.empty:
        raise ValueError('Source requires date, instrument and close-price columns')
    data[date_column] = pd.to_datetime(data[date_column], errors='raise').dt.normalize()
    data[symbol_column] = data[symbol_column].str.replace('.XSHE', '.SZ', regex=False).str.replace('.XSHG', '.SH', regex=False)
    if data[[date_column, symbol_column]].isna().any().any():
        raise ValueError('Source dates and instrument codes must not be empty')
    prices = data.pivot(index=date_column, columns=symbol_column, values=close_column).sort_index()
    incomplete = prices.isna().any(axis=1)
    if incomplete.any() and not drop_incomplete:
        raise ValueError(f'{int(incomplete.sum())} dates have missing prices; explicitly set drop_incomplete=true to use common dates')
    removed_dates = prices.index[incomplete].strftime('%Y-%m-%d').tolist()
    prices = prices.loc[~incomplete].apply(pd.to_numeric, errors='raise')
    if len(prices) < 2 or not np.isfinite(prices.to_numpy()).all() or (prices <= 0).any().any():
        raise ValueError('Prepared dataset requires at least two dates of finite positive prices')
    output = workspace_path(config.workspace.processed_dir)
    output.mkdir(parents=True, exist_ok=True)
    path = output / f'prices_{uuid.uuid4().hex[:12]}.csv'
    prices.to_csv(path, index_label='date', mode='x')
    metadata = {'source_csv': str(source), 'source_sha256': file_hash(source),
                'csv_path': str(path), 'observations': len(prices), 'symbols': list(prices.columns),
                'start': str(prices.index[0].date()), 'end': str(prices.index[-1].date()),
                'columns': {'date': date_column, 'symbol': symbol_column, 'price': close_column},
                'dropped_incomplete_dates': removed_dates,
                'adjustment': 'Unverified; supplied close values preserved without adjustment',
                'universe': 'Supplied universe; survivorship and inception availability are not independently verified'}
    path.with_suffix('.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
    return {key: value for key, value in metadata.items() if key != 'dropped_incomplete_dates'} | {'dropped_date_count': len(removed_dates)}


def evaluate(prices, weights, commission_rate=0.0003, slippage=0.001, periods_per_year=252):
    if len(prices) < 2 or not np.isfinite(prices.to_numpy()).all() or (prices <= 0).any().any():
        raise ValueError('At least two daily observations with finite positive prices are required')
    if not prices.index.is_monotonic_increasing or prices.index.has_duplicates:
        raise ValueError('Prices must have sorted unique dates')
    if any(not math.isfinite(value) or value < 0 for value in (commission_rate, slippage)):
        raise ValueError('Costs must be finite and nonnegative')
    if periods_per_year < 1:
        raise ValueError('Annual periods must be positive')
    if set(weights.columns) != set(prices.columns):
        raise ValueError('Price and weight instruments must match exactly')
    if weights.empty or weights.index.has_duplicates or not weights.index.is_monotonic_increasing:
        raise ValueError('Weights must have sorted unique dates')
    if not weights.index.isin(prices.index).all():
        raise ValueError('Every signal date must appear in the price data')
    if not np.isfinite(weights.to_numpy()).all() or (weights < 0).any().any() or (weights.sum(axis=1) > 1 + 1e-9).any():
        raise ValueError('Weights must be finite, nonnegative and sum to at most one')
    aligned = weights.reindex(index=prices.index, columns=prices.columns).ffill().fillna(0.0)
    exposure = aligned.shift(1).fillna(0.0)
    returns = prices.pct_change(fill_method=None).fillna(0.0)
    gross = (exposure * returns).sum(axis=1)
    prior_drifted = exposure.shift(1).fillna(0) * (1 + returns.shift(1).fillna(0))
    prior_drifted = prior_drifted.div(1 + gross.shift(1).fillna(0), axis=0)
    turnover = (exposure - prior_drifted).abs().sum(axis=1)
    costs = turnover * (commission_rate + slippage)
    net = gross - costs
    if (net <= -1).any():
        raise ValueError('Cost assumptions exhaust portfolio equity')
    equity = (1 + net).cumprod()
    effective = net.iloc[1:]
    annual_return = float(equity.iloc[-1] ** (periods_per_year / len(effective)) - 1)
    volatility = float(effective.std(ddof=0) * np.sqrt(periods_per_year))
    sharpe = float(effective.mean() / effective.std(ddof=0) * np.sqrt(periods_per_year)) if volatility else 0.0
    metrics = {
        'total_return': float(equity.iloc[-1] - 1), 'annual_return': annual_return,
        'annual_volatility': volatility, 'sharpe_zero_risk_free': sharpe,
        'max_drawdown': float((equity / equity.cummax() - 1).min()),
        'positive_day_ratio': float((effective > 0).mean()),
        'total_turnover_one_way': float(turnover.sum()),
        'annual_turnover_one_way': float(turnover.iloc[1:].mean() * periods_per_year),
        'total_cost_fraction_sum': float(costs.sum()), 'observations': len(prices),
    }
    daily = pd.DataFrame({'gross_return': gross, 'net_return': net, 'turnover': turnover,
                          'cost': costs, 'equity': equity})
    if not all(math.isfinite(value) for value in metrics.values()) or not np.isfinite(daily.to_numpy()).all():
        raise ValueError('Nonfinite result; check input magnitudes and sample length')
    return metrics, daily, aligned, exposure


def run_backtest(prices_csv, weights_csv=None, symbol=None, short_period=5, long_period=20,
                 commission_rate=0.0003, slippage=0.001):
    prices = read_matrix(prices_csv, symbol)
    provenance = {'prices': str(workspace_path(prices_csv)), 'prices_sha256': file_hash(workspace_path(prices_csv))}
    sidecar = workspace_path(prices_csv).with_suffix('.json')
    if sidecar.is_file() and sidecar.stat().st_size <= 65536:
        provenance['prices_metadata'] = json.loads(sidecar.read_text(encoding='utf-8-sig'))
    if weights_csv:
        weights = read_matrix(weights_csv)
        provenance.update(weights=str(workspace_path(weights_csv)), weights_sha256=file_hash(workspace_path(weights_csv)))
        strategy = 'exported_target_weights'
    else:
        if len(prices.columns) != 1 or not 0 < short_period < long_period:
            raise ValueError('MA example requires one instrument and 0 < short < long')
        close = prices.iloc[:, 0]
        weights = (close.rolling(short_period).mean() > close.rolling(long_period).mean()).astype(float).to_frame(prices.columns[0])
        strategy = f'ma_{short_period}_{long_period}'
    metrics, daily, aligned, exposure = evaluate(prices, weights, commission_rate, slippage)
    run_id = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d_%H%M%S') + '_' + uuid.uuid4().hex[:8]
    output = workspace_path(config.workspace.results_dir) / run_id
    output.mkdir(parents=True, exist_ok=False)
    assumptions = {
        'frequency': 'daily', 'signal_lag_bars': 1, 'periods_per_year': 252,
        'commission_rate': commission_rate, 'slippage': slippage,
        'execution': 'theoretical close-to-close target weights; not executable fill simulation',
        'cost_model': 'drift-aware turnover times symmetric proportional costs; additive approximation',
        'limitations': ['No lot sizes, minimum fees, equity T+1, price limits, suspension or liquidity model',
                        'Corporate actions and survivorship depend on supplied prices and universe',
                        'No benchmark, risk-free adjustment, futures margin or derivatives support',
                        'Signal causality inside exported weights must be checked by the strategy author'],
    }
    report = {'run_id': run_id, 'strategy': strategy, 'start': str(prices.index[0].date()),
              'end': str(prices.index[-1].date()), 'symbols': list(prices.columns),
              'metrics': metrics, 'assumptions': assumptions, 'provenance': provenance,
              'output_dir': str(output)}
    for filename, frame in [('prices.csv', prices), ('weights.csv', aligned), ('exposure.csv', exposure), ('daily.csv', daily)]:
        frame.to_csv(output / filename, index_label='date')
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    return report
