"""Read-only evidence gates. No report can enable real-money trading."""

import json
import math
from pathlib import Path

import pandas as pd

from .account_audit import audit_account
from .connection import load_history
from .evidence import external_checks
from .execution import validate_instruments
from .provenance import file_hash, fingerprint
from .risk import check_limits


def evaluate_run(run_dir, evidence_path=None):
    root = Path(run_dir).resolve()
    checks, blockers = {}, []

    def record(name, passed, reason):
        checks[name] = {"passed": bool(passed), "reason": reason}
        if not passed:
            blockers.append(name + ": " + reason)

    try:
        summary = json.loads((root / "summary.json").read_text(encoding="utf-8-sig"))
        identity = json.loads((root / "manifest.json").read_text(encoding="utf-8-sig"))
        core = {k: v for k, v in identity.items() if k not in {"identity", "artifacts"}}
        record(
            "run_identity",
            identity.get("identity") == fingerprint(core)
            and summary.get("run_identity") == identity.get("identity"),
            "Frozen code/config/data/environment identity",
        )
        artifacts = identity.get("artifacts", {})
        record(
            "artifacts",
            {"summary.json", "equity.csv", "fills.csv"} <= set(artifacts)
            and all(Path(n).name == n and file_hash(root / n) == h for n, h in artifacts.items()),
            "Saved output hashes must match",
        )
        code = identity.get("code_sha256", {})
        code = {**code, **identity.get("model_artifacts", {})}
        record(
            "code_version",
            bool(code) and all(file_hash(p) == h for p, h in code.items()),
            "Current code must match the frozen run",
        )
        source = summary["source"]
        bars, loaded = load_history(source["directory"], source["symbols"])
        record(
            "input_identity",
            loaded == source == identity.get("data"),
            "Snapshot manifest must match the frozen consumed version",
        )
        used_config = summary.get("config", {})
        record(
            "config_identity",
            {"initial_cash", "symbols"} <= set(used_config)
            and all(identity["config"].get(k) == v for k, v in used_config.items()),
            "Every consumed summary parameter must match the frozen configuration",
        )
        try:
            rules = validate_instruments(
                identity["config"].get("instrument_rules", {}), source["symbols"]
            )
            record(
                "instrument_rules",
                rules == source.get("instrument_rules"),
                "Frozen rules must match reviewed vendor metadata",
            )
        except ValueError as error:
            record("instrument_rules", False, str(error))
        record(
            "calendar",
            bool(source.get("trading_dates")),
            "A complete vendor trading calendar is required",
        )
        record(
            "corporate_actions",
            source.get("corporate_actions_status") == "verified",
            "Require reviewed record/ex/payment events and source evidence; none is not proof",
        )
        fills_path = root / "fills.csv"
        fills = pd.read_csv(fills_path) if fills_path.stat().st_size > 3 else pd.DataFrame()
        outside = 0
        for _, fill in fills.iterrows():
            bar = bars[fill["symbol"]].loc[pd.Timestamp(fill["date"])]
            outside += (
                not float(bar["low"]) - 1e-9 <= float(fill["price"]) <= float(bar["high"]) + 1e-9
            )
            if (
                not math.isfinite(fill["fee"])
                or fill["fee"] < 0
                or not math.isfinite(fill["slippage_cost"])
                or fill["slippage_cost"] < 0
            ):
                raise ValueError("Invalid fee/slippage cash debit")
            notional = float(fill["quantity"] * fill["price"])
            frozen = identity["config"]
            expected_fee = max(
                frozen.get("min_commission", 5), notional * frozen.get("commission", 0.0003)
            )
            expected_slippage = notional * frozen.get("slippage", 0.0005)
            if (
                abs(fill["fee"] - expected_fee) > 1e-7
                or abs(fill["slippage_cost"] - expected_slippage) > 1e-7
            ):
                raise ValueError(
                    "Saved trade costs differ from the frozen fee/slippage configuration"
                )
        record("fill_prices", outside == 0, f"{len(fills)} checked, {outside} outside raw OHLC")
        equity = pd.read_csv(root / "equity.csv")
        balanced = audit_account(
            equity,
            fills,
            bars,
            summary["config"]["initial_cash"],
            source.get("corporate_actions", []),
        )
        record("accounting", balanced, "Independent daily holdings, cash and NAV conservation")
        parity_path = root / "strategy_parity.csv"
        parity = pd.read_csv(parity_path) if parity_path.exists() else pd.DataFrame()
        record(
            "strategy_parity",
            not parity.empty
            and str(parity.iloc[0]["passed"]).lower() == "true"
            and int(parity.iloc[0]["checked_prefixes"]) >= len(equity) - 1,
            "Full-sample, fresh-prefix and replay-instance weights must agree",
        )
        execution = summary.get("execution_contract", {})
        record(
            "execution_contract",
            execution.get("history") == execution.get("online") == "session_open_reference",
            "Configured reference policies match; runtime timestamps require separate paper evidence",
        )
        limits = identity.get("config", {}).get("risk_limits", {})
        try:
            check_limits(limits)
            record(
                "risk_limits", True, "Explicit limits validated; drill evidence is still required"
            )
        except ValueError as error:
            record("risk_limits", False, str(error))
        for name, (passed, reason) in external_checks(
            evidence_path or root / "prelive_evidence.json", identity
        ).items():
            record(name, passed, reason)
        record(
            "execution_window",
            checks["execution_contract"]["passed"] and checks["paper_observation"]["passed"],
            "Actual opening-window timestamps/reference inputs must be verified from the paper ledger",
        )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        pd.errors.EmptyDataError,
    ) as error:
        record("evidence_readable", False, str(error))
    return {
        "run_dir": str(root),
        "eligible": not blockers,
        "live_authorized": False,
        "checks": checks,
        "blockers": blockers,
    }
