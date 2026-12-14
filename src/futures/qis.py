"""Read-only bridge from the research index's contract schedule to exposures.

The source phi values describe CONTRACT LOT ratios. For a variety with nominal
weight w, the exposure of leg j is w * phi_j * price_j / sum(phi * price).
Using w * phi is incorrect when the old and new futures prices differ.
"""

import ast
from pathlib import Path

import numpy as np
import pandas as pd


class QisAdapter:
    """Expose dated, long-only contract targets using previous-session prices."""

    def __init__(self, positions, closes):
        self.positions = positions.copy()
        self.positions['trade_date'] = pd.to_datetime(self.positions['trade_date'])
        self.closes = closes.sort_index().copy()
        if self.positions.duplicated(['trade_date', 'variety']).any():
            raise ValueError('duplicate date/variety signal')
        if self.closes.index.has_duplicates or self.closes.columns.has_duplicates:
            raise ValueError('duplicate price labels')
        values = self.positions[['phi1', 'phi2', 'weight']].to_numpy(float)
        if not np.isfinite(values).all() or (values < 0).any():
            raise ValueError('signal fractions must be finite and nonnegative')
        if not np.allclose(values[:, :2].sum(axis=1), 1., atol=1e-12, rtol=0):
            raise ValueError('roll lot ratios must sum to one')
        totals = self.positions.groupby('trade_date')['weight'].sum()
        if not np.allclose(totals, 1., atol=1e-9, rtol=0):
            raise ValueError('variety weights must sum to one')
        self._legs = self._build_legs()

    def _build_legs(self):
        parts = []
        for leg in (1, 2):
            part = self.positions[['trade_date', 'variety', 'weight',
                                   f'contract{leg}', f'phi{leg}']].copy()
            part.columns = ['trade_date', 'variety', 'variety_weight', 'symbol', 'phi']
            parts.append(part[part['phi'] > 0])
        legs = pd.concat(parts, ignore_index=True)
        if legs['symbol'].isna().any():
            raise ValueError('positive roll leg has no contract')
        previous = self.closes.shift(1).stack().rename('reference').rename_axis(
            ['trade_date', 'symbol']).reset_index()
        current = self.closes.stack().rename('close').rename_axis(
            ['trade_date', 'symbol']).reset_index()
        legs = legs.merge(previous, on=['trade_date', 'symbol'], how='left', validate='many_to_one')
        legs = legs.merge(current, on=['trade_date', 'symbol'], how='left', validate='many_to_one')
        legs['lot_value'] = legs['phi'] * legs['reference']
        basket = legs.groupby(['trade_date', 'variety'])['lot_value'].transform('sum')
        legs['weight'] = legs['variety_weight'] * legs['lot_value'] / basket
        return legs

    def targets(self, trade_date):
        """Require an exact signal date. Never extend the last research signal."""
        rows = self._legs[self._legs['trade_date'] == pd.Timestamp(trade_date)]
        if rows.empty:
            raise ValueError('no exact-date signal; refresh research inputs first')
        references = rows['reference'].to_numpy(float)
        if not np.isfinite(references).all() or (references <= 0).any():
            raise ValueError('missing or invalid reference price')
        targets = rows.groupby('symbol')['weight'].sum().sort_index()
        if not np.isclose(targets.sum(), 1., atol=1e-9, rtol=0):
            raise ValueError('contract exposure does not sum to one')
        return targets

    def target_frame(self):
        """Return dated contract exposures, excluding the non-tradable base anchor."""
        frame = self._legs.pivot_table(index='trade_date', columns='symbol',
                                       values='weight', aggfunc='sum').fillna(0.)
        return frame.iloc[1:].copy()

    def research_returns(self):
        """Reconstruct frictionless close-to-close returns, without claiming fills.

        Missing reference days are reported as NaN. They cannot silently become
        tradable signals. Missing current closes use the source carry policy.
        """
        legs = self._legs.copy()
        legs['contribution'] = legs['weight'] * (legs['close'] / legs['reference'] - 1.)
        result = legs.groupby('trade_date')['contribution'].sum(min_count=1)
        invalid = legs['reference'].isna() | (legs['reference'] <= 0)
        result.loc[legs.loc[invalid, 'trade_date'].unique()] = np.nan
        result.name = 'adapter_return'
        return result


class ResearchDataset:
    """Load existing cached artifacts; never import research's conflicting src package."""

    def __init__(self, root, tag='v6', end_date=None):
        self.root = Path(root).resolve()
        self.end_date = pd.Timestamp(end_date).normalize() if end_date is not None else None
        self.processed = self.root / 'data' / 'processed' / tag
        self.positions = pd.read_parquet(self.processed / 'daily_positions.parquet')
        self.positions['trade_date'] = pd.to_datetime(self.positions['trade_date'])
        if self.end_date is not None:
            self.positions = self.positions[self.positions['trade_date'] <= self.end_date].copy()
        if self.positions['trade_date'].nunique() < 2:
            raise ValueError('historical window requires a base date and an executable signal date')
        self.contracts = pd.read_parquet(self.root / 'data/raw/contracts.parquet')
        if self.contracts['ts_code'].duplicated().any():
            raise ValueError('duplicate contract metadata')
        # Read the existing unit correction as a literal, without executing the
        # research config (it creates directories and imports its own src tree).
        tree = ast.parse((self.root / 'configs/index_config.py').read_text(encoding='utf-8-sig'))
        corrections = [node for node in tree.body if isinstance(node, ast.AnnAssign)
                       and isinstance(node.target, ast.Name) and node.target.id == 'VALUE_MULTIPLIER_SCALE']
        if len(corrections) != 1:
            raise ValueError('missing explicit quote-unit multiplier corrections')
        scales = ast.literal_eval(corrections[0].value)
        self.contracts['multiplier'] *= self.contracts['variety'].map(scales).fillna(1.)
        symbols = set(self.positions['contract1'].dropna()) | set(self.positions['contract2'].dropna())
        frames = []
        fields = ['ts_code', 'trade_date', 'open', 'close', 'pre_close', 'settle', 'vol']
        for path in sorted((self.root / 'data/raw').glob('fut_daily_*.parquet')):
            frame = pd.read_parquet(path, columns=fields)
            frames.append(frame[frame['ts_code'].isin(symbols)])
        self.market = pd.concat(frames, ignore_index=True)
        self.market['trade_date'] = pd.to_datetime(self.market['trade_date'].astype(str))
        if self.end_date is not None:
            # Cut raw observations before constructing previous-session references.
            # The full source files remain unchanged and retain their provenance.
            self.market = self.market[self.market['trade_date'] <= self.end_date].copy()
        if self.market.duplicated(['trade_date', 'ts_code']).any():
            raise ValueError('duplicate market rows; audit rather than choose an arbitrary row')
        life = self.contracts.set_index('ts_code')[['list_date', 'delist_date']].apply(pd.to_datetime)
        self.market = self.market.join(life, on='ts_code')
        self.market = self.market[
            self.market['trade_date'].between(self.market['list_date'], self.market['delist_date'])]
        self.market = self.market.sort_values(['trade_date', 'ts_code'])
        self.days = pd.DatetimeIndex(sorted(self.market['trade_date'].unique()))
        self.closes = self._research_prices()
        self.adapter = QisAdapter(self.positions, self.closes)

    def _research_prices(self):
        """Mirror the documented close/pre_close/settle/forward-fill research policy.

        This matrix is for signal parity only. Execution uses raw open and volume.
        """
        closes = self.market.pivot(index='trade_date', columns='ts_code', values='close')
        for field in ('pre_close', 'settle'):
            fallback = self.market.pivot(index='trade_date', columns='ts_code', values=field)
            closes = closes.fillna(fallback)
        return closes.ffill()

    def provenance(self):
        """Fingerprint every consumed data artifact and the unit-rule source."""
        from ..workspace import file_hash

        paths = [self.processed / 'daily_positions.parquet', self.processed / 'index_level.csv',
                 self.root / 'data/raw/contracts.parquet', self.root / 'configs/index_config.py']
        paths.extend(sorted((self.root / 'data/raw').glob('fut_daily_*.parquet')))
        return {str(path.relative_to(self.root)): file_hash(path) for path in paths}

    def parity(self):
        original = pd.read_csv(self.processed / 'index_level.csv', index_col=0, parse_dates=True)
        if self.end_date is not None:
            original = original.loc[original.index <= self.end_date]
        rebuilt = self.adapter.research_returns().reindex(original.index)
        difference = rebuilt - original['ret']
        # The base date initializes the index using same-day information; exclude
        # it from executable signals and from subsequent-return parity checks.
        sample = difference.iloc[1:]
        return dict(days=len(sample), compared=int(sample.notna().sum()),
                    missing_dates=[str(day.date()) for day in sample.index[sample.isna()]],
                    max_absolute_error=float(sample.abs().max()),
                    passed=bool(sample.notna().all() and sample.abs().max() < 1e-10))
