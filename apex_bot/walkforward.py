"""Rolling walk-forward optimization to keep parameter choice honest."""
from __future__ import annotations

import itertools
from dataclasses import dataclass

import pandas as pd

from .backtest import run_backtest
from .config import RebateModel, RiskParams, StrategyParams, SymbolSpec, rebate_for, with_overrides
from .rebate import breakdown

TREND_GRID: dict[str, list] = {
    "donchian_period": [20, 24, 48],
    "adx_trend_threshold": [20.0, 23.0, 26.0],
    "trail_atr_mult": [2.0, 2.5, 3.0],
}

ASIAN_GRID: dict[str, list] = {
    "ab_flat_hour": [17, 19, 21],
    "ab_min_stop_atr": [0.2, 0.3, 0.45],
    "ab_window_end": [11, 13],
    "ab_vol_gate_atr": [0.0, 0.10, 0.15],   # USDJPY H1 ATR units; 0 = gate off
}


SCALP_GRID: dict[str, list] = {
    "scalp_lookback": [12, 24, 36],
    "scalp_tp_atr": [1.0, 1.4, 2.0],
    "scalp_fade_min_ext_atr": [1.5, 2.5, 3.5],
}


def grid_for(params: StrategyParams) -> dict[str, list]:
    if params.enable_scalp:
        return SCALP_GRID
    if params.enable_asian_breakout and not params.enable_trend:
        return ASIAN_GRID
    return TREND_GRID


@dataclass
class WalkForwardResult:
    folds: pd.DataFrame           # per-fold chosen params + out-of-sample metrics
    oos_equity: pd.Series         # stitched out-of-sample equity curve
    oos_metrics: dict


def _score(metrics: dict) -> float:
    """Selection objective: reward risk-adjusted return, penalize thin samples."""
    if metrics.get("trades", 0) < 8:
        return -1e9
    sharpe = metrics.get("sharpe") or 0.0
    dd = abs(metrics.get("max_drawdown") or 1.0)
    return sharpe - 2.0 * max(0.0, dd - 0.15)


def walk_forward(
    df: pd.DataFrame,
    spec: SymbolSpec,
    base_params: StrategyParams,
    risk: RiskParams,
    grid: dict[str, list] | None = None,
    train_bars: int = 6_000,
    test_bars: int = 1_500,
    initial_equity: float = 100_000.0,
    rebate: RebateModel | None = None,
    rebate_harvest: bool = False,
) -> WalkForwardResult:
    rebate = rebate if rebate is not None else rebate_for("standard")
    grid = grid or grid_for(base_params)
    keys = list(grid)
    combos = [dict(zip(keys, vals)) for vals in itertools.product(*grid.values())]

    fold_rows = []
    oos_curves: list[pd.Series] = []
    oos_curves_rb: list[pd.Series] = []
    oos_trades: list = []
    equity = initial_equity
    start = 0
    fold = 0
    while start + train_bars + test_bars <= len(df):
        train = df.iloc[start : start + train_bars]
        test = df.iloc[start + train_bars - 600 : start + train_bars + test_bars]  # warmup overlap for indicators
        test_eval_from = df.index[start + train_bars]

        best, best_score = None, -1e18
        for combo in combos:
            p = with_overrides(base_params, **combo)
            m = run_backtest(
                train, spec, p, risk, initial_equity,
                rebate=rebate, rebate_harvest=rebate_harvest,
            ).metrics
            s = _score(m)
            if s > best_score:
                best, best_score = combo, s

        if best_score <= 0:
            # nothing worked in-sample -> sit this fold out instead of forcing trades
            fold_rows.append({"fold": fold, "sat_out": True})
            start += test_bars
            fold += 1
            continue

        p = with_overrides(base_params, **best)
        res = run_backtest(
            test, spec, p, risk, equity,
            rebate=rebate, rebate_harvest=rebate_harvest,
        )
        oos_curve = res.equity_curve[res.equity_curve.index >= test_eval_from]
        if len(oos_curve):
            equity = float(oos_curve.iloc[-1])
            oos_curves.append(oos_curve)
        if res.equity_curve_with_rebate is not None:
            oos_rb = res.equity_curve_with_rebate[res.equity_curve_with_rebate.index >= test_eval_from]
            if len(oos_rb):
                oos_curves_rb.append(oos_rb)
        oos_trades.extend(
            t for t in res.trades
            if t.entry_time is not None and t.entry_time >= test_eval_from
        )

        fold_rows.append({"fold": fold, "sat_out": False, **best,
                          **{f"oos_{k}": v for k, v in res.metrics.items()
                             if k in ("trades", "total_return", "total_return_with_rebate",
                                      "sharpe", "sharpe_with_rebate", "max_drawdown",
                                      "pnl_without_rebate", "pnl_with_rebate", "rebate_total")}})
        start += test_bars
        fold += 1

    stitched = pd.concat(oos_curves) if oos_curves else pd.Series(dtype=float)
    stitched = stitched[~stitched.index.duplicated(keep="last")].sort_index()
    stitched_rb = pd.concat(oos_curves_rb) if oos_curves_rb else None
    if stitched_rb is not None and len(stitched_rb):
        stitched_rb = stitched_rb[~stitched_rb.index.duplicated(keep="last")].sort_index()
    else:
        stitched_rb = None

    from .backtest import compute_metrics

    oos_metrics = (
        compute_metrics(stitched, oos_trades, initial_equity, stitched_rb)
        if len(stitched) > 2 else {"trades": len(oos_trades)}
    )
    price = float(df["close"].iloc[-1]) if len(df) else 1.0
    oos_metrics.update(breakdown(spec, rebate, price).as_dict())
    oos_metrics["rebate_harvest"] = rebate_harvest
    if rebate_harvest and not oos_metrics.get("harvest_qualifies", False):
        oos_metrics["harvest_note"] = (
            "rebate_harvest: no trade qualifies -- modeled rebate does not cover "
            "round-trip cost + slippage buffer"
        )
    return WalkForwardResult(pd.DataFrame(fold_rows), stitched, oos_metrics)
