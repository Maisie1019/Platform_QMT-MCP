"""Explicit offline acceptance commands; no implicit promotion to broker orders."""

import argparse
import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path

from .portfolio import ContractSpec
from .qis import ResearchDataset
from .replay import FuturesReplay, PaperLedger


class MigrationWorkflow:
    """Keep artifact orchestration separate from index and account mathematics."""

    def __init__(self, research_root, output_root, initial_equity=1000000., end_date=None):
        self.dataset = ResearchDataset(research_root, end_date=end_date)
        self.output_root = Path(output_root)
        self.initial_equity = initial_equity

    def replay(self):
        import pandas as pd

        dataset = self.dataset
        parity = dataset.parity()
        if not parity['passed']:
            raise ValueError('original signal parity failed: ' + json.dumps(parity))
        weights = dataset.adapter.target_frame()
        metadata = dataset.contracts.set_index('ts_code')
        # Stress assumptions are explicitly labelled; none are broker parameters.
        specs = {symbol: ContractSpec(symbol, float(metadata.at[symbol, 'multiplier']), .2)
                 for symbol in weights.columns}
        opens = dataset.market.pivot(index='trade_date', columns='ts_code', values='open')
        volumes = dataset.market.pivot(index='trade_date', columns='ts_code', values='vol')
        result = FuturesReplay(specs, self.initial_equity).run(weights, opens, dataset.closes, volumes)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        output = self.output_root / stamp
        output.mkdir(parents=True, exist_ok=False)
        for key in ('equity', 'fills', 'rejected'):
            result[key].to_csv(output / (key + '.csv'), encoding='utf-8-sig')
        equity = result['equity']['equity']
        baseline = pd.Series(self.initial_equity, index=[dataset.positions['trade_date'].min()])
        equity_with_base = pd.concat([baseline, equity])
        returns = equity_with_base.pct_change().dropna()
        drawdown = equity_with_base / equity_with_base.cummax() - 1.
        import math
        report = dict(
            mode='HISTORICAL_REPLAY_AND_PAPER_LEDGER_ONLY', signal_parity=parity,
            requested_end_date=str(dataset.end_date.date()) if dataset.end_date is not None else None,
            initial_equity=self.initial_equity, final_equity=float(equity.iloc[-1]),
            net_return=float(equity.iloc[-1] / self.initial_equity - 1),
            annualized_return=float((equity.iloc[-1] / self.initial_equity) ** (244 / len(returns)) - 1),
            annualized_volatility=float(returns.std() * math.sqrt(244)),
            maximum_drawdown=float(drawdown.min()), fills=len(result['fills']),
            rejected=len(result['rejected']), commission=float(result['portfolio'].fees),
            slippage_cost=float(result['fills']['slippage_cost'].sum()) if not result['fills'].empty else 0.,
            peak_eod_margin_ratio=float(result['equity']['margin_ratio'].max()),
            average_gross_exposure=float(result['equity']['gross_exposure'].mean()),
            minimum_gross_exposure=float(result['equity']['gross_exposure'].min()),
            accounting_error=float(result['portfolio'].equity - self.initial_equity
                                   - result['portfolio'].gross_pnl + result['portfolio'].fees),
            first_session=str(equity.index[0].date()), last_session=str(equity.index[-1].date()),
            assumptions=dict(margin_rate=.2, commission_notional_rate=.0003,
                             slippage_rate=.0005, gross_target=1., sizing='integer lots at open',
                             periods_per_year=244),
            limitations=['Research close fallback is used for valuation only.',
                         'No exchange queue, intraday liquidation or broker fee schedule model.',
                         'Historical paper acceptance is not current-quote paper or broker execution.'],
        )
        # Bind the persistent record to source contents, not merely a directory name.
        sources = dataset.provenance()
        from ..workspace import file_hash
        sources.update({str(path.relative_to(Path(__file__).resolve().parents[2])): file_hash(path)
                        for path in Path(__file__).parent.glob('*.py')})
        report['provenance'] = sources
        payload = dict(source_hashes=sources, initial_equity=self.initial_equity,
                       assumptions=report['assumptions'], last_session=report['last_session'],
                       requested_end_date=report['requested_end_date'])
        identity = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        ledger_path = self.output_root / 'historical_paper.sqlite'
        PaperLedger(ledger_path).record(identity, payload, report)
        persisted = PaperLedger(ledger_path).record(identity, payload, {'unexpected': True})
        if persisted != report:
            raise ValueError('paper restart or input provenance mismatch')
        report['paper_restart_verified'] = True
        (output / 'summary.json').write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
        self._plot(output, equity_with_base, drawdown)
        (output / 'report.md').write_text(
            '# QIS migration acceptance\n\n![Equity and drawdown](equity.png)\n\n'
            'Historical replay only. Broker and current-quote paper are NOT accepted.\n\n'
            '```json\n' + json.dumps(report, indent=2) + '\n```\n', encoding='utf-8')
        return dict(output=str(output.resolve()), **report)

    @staticmethod
    def _plot(output, equity, drawdown):
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt

        figure, axes = plt.subplots(2, 1, figsize=(11, 6), sharex=True)
        axes[0].plot(equity.index, equity.values, color='#16727c')
        axes[0].set_ylabel('Account equity (CNY)')
        axes[0].set_title('QIS integer-lot replay | 1x gross target | assumed fees and margin')
        axes[1].fill_between(drawdown.index, drawdown.values * 100., color='#bd4c45', alpha=.65)
        axes[1].set_ylabel('Drawdown (%)')
        for axis in axes:
            axis.grid(alpha=.2)
        figure.tight_layout()
        figure.savefig(output / 'equity.png', dpi=150)
        plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['audit', 'replay'])
    parser.add_argument('--research-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=Path('logs/qis_migration/replay'))
    parser.add_argument('--initial-equity', type=float, default=1000000.)
    parser.add_argument('--end-date', type=date.fromisoformat,
                        help='Inclusive historical cutoff (YYYY-MM-DD); never changes the live quote clock')
    args = parser.parse_args()
    workflow = MigrationWorkflow(args.research_root, args.output, args.initial_equity, args.end_date)
    result = workflow.replay() if args.command == 'replay' else workflow.dataset.parity()
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
