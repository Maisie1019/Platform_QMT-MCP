"""QMT raw bars -> explicit daily, Shanghai-date data contract."""

from __future__ import annotations

import numpy as np
import pandas as pd

FIELDS = ["open", "high", "low", "close", "volume"]


def normalize_bars(data, symbol: str) -> pd.DataFrame:
    frame = pd.DataFrame(data).copy()
    if frame.empty:
        raise ValueError(f"{symbol}: empty QMT history; download daily bars in QMT first")
    if "time" in frame:
        date = pd.to_datetime(frame["time"], unit="ms", utc=True).dt.tz_convert("Asia/Shanghai")
        index = pd.DatetimeIndex(date).tz_localize(None).normalize()
    elif "date" in frame:
        index = pd.DatetimeIndex(pd.to_datetime(frame["date"].astype(str))).normalize()
    else:
        index = pd.DatetimeIndex(pd.to_datetime(frame.index.astype(str))).normalize()
    frame.index = index
    frame.index.name = "date"
    frame = frame.drop(columns=["date"], errors="ignore").sort_index()
    if frame.index.has_duplicates or frame.index.hasnans:
        raise ValueError(f"{symbol}: duplicate/invalid daily dates")
    if not set(FIELDS).issubset(frame):
        raise ValueError(f"{symbol}: required columns are {FIELDS}")
    frame[FIELDS] = frame[FIELDS].apply(pd.to_numeric, errors="raise")
    values = frame[FIELDS].to_numpy(dtype=float)
    if not np.isfinite(values).all() or (frame[FIELDS[:4]] <= 0).any().any():
        raise ValueError(f"{symbol}: nonfinite or nonpositive prices")
    if (frame["volume"] < 0).any():
        raise ValueError(f"{symbol}: negative volume")
    if (
        (frame["high"] < frame[["open", "close", "low"]].max(axis=1))
        | (frame["low"] > frame[["open", "close", "high"]].min(axis=1))
    ).any():
        raise ValueError(f"{symbol}: invalid OHLC range")
    frame["symbol"] = symbol
    return frame


def close_matrix(bars: dict[str, pd.DataFrame]) -> pd.DataFrame:
    prices = pd.concat({s: b["close"] for s, b in bars.items()}, axis=1).sort_index()
    if prices.isna().any().any():
        raise ValueError("Unaligned ETF dates; inspect missing/listing dates; no implicit fill")
    return prices


def signal_matrix(bars, actions):
    """Total-return signal view; raw cash prices remain execution/valuation inputs."""
    prices = close_matrix(bars)
    returns = prices.pct_change(fill_method=None)
    seen = set()
    for event in actions:
        symbol, day = event["symbol"], pd.Timestamp(event["ex_date"])
        if (symbol, day) in seen:
            raise ValueError("Multiple same-day actions need an explicit combined factor")
        seen.add((symbol, day))
        if day not in prices.index or prices.index.get_loc(day) == 0:
            continue
        previous = prices[symbol].shift(1).loc[day]
        returns.loc[day, symbol] = (
            prices.loc[day, symbol] * event.get("split_factor", 1) + event.get("cash_per_share", 0)
        ) / previous - 1
    return (1 + returns.fillna(0)).cumprod().mul(prices.iloc[0], axis=1)


def completed_weights(strategy, prices: pd.DataFrame) -> dict[str, float]:
    returns = prices.pct_change(fill_method=None).dropna()
    if returns.empty:
        raise ValueError("Need at least two completed daily bars")
    weights = strategy.generate_weights(returns)
    if not isinstance(weights, pd.DataFrame) or weights.empty:
        raise ValueError("Strategy must return a nonempty target-weight DataFrame")
    if set(weights.columns) != set(prices.columns) or weights.index.has_duplicates:
        raise ValueError("Strategy weight columns/dates do not match the data contract")
    if not weights.index.isin(returns.index).all():
        raise ValueError("Strategy weight dates violate the available-history contract")
    row = weights.reindex(returns.index).ffill().iloc[-1]
    return row.to_dict()


def session_date(value):
    text = str(value)
    if text.isdigit() and len(text) == 13:
        return (
            pd.to_datetime(int(text), unit="ms", utc=True)
            .tz_convert("Asia/Shanghai")
            .tz_localize(None)
            .normalize()
        )
    return pd.Timestamp(text[:8] if text.isdigit() else text).normalize()
