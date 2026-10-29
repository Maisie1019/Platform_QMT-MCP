"""Example factory; custom factories use the same existing BaseStrategy interface."""

from _framework.strategies.base import EqualWeightStrategy, StrategyConfig


def create_strategy(config):
    return EqualWeightStrategy(StrategyConfig(name=config["name"], rebalance_freq=None))
