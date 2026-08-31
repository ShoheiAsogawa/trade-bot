"""Event-driven bar backtester with realistic cost model and risk controls.

Execution model:
- Decisions use only bar-close information; fills happen at the next bar open.
- Entry/exit prices include half-spread + slippage on each side.
- Intrabar stop fills are conservative: if a bar touches the stop, the stop fills
  (at the stop price or the bar open if it gapped through).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .config import RebateModel, RiskParams, StrategyParams, SymbolSpec, rebate_for
from .rebate import breakdown, harvest_qualifies, rebate_per_lot_usd
from .strategy import Signal, compute_features, decide, mr_exit, trail_stop


@dataclass
class Trade:
    symbol: str
    direction: int              # +1 long, -1 short
    entry_time: pd.Timestamp
    entry_price: float
    lots: float
    reason: str
    module: str                 # "trend" | "mr" | "asian" | "scalp"
    stop: float
    tp: float | None = None
    exit_time: pd.Timestamp | None = None
    exit_price: float = 0.0
    exit_reason: str = ""
    pnl: float = 0.0            # account currency, net of costs, WITHOUT rebate
    rebate: float = 0.0         # partner cashback credited at close
    pnl_with_rebate: float = 0.0
    bars_held: int = 0
    nights_held: int = 0


@dataclass
class BacktestResult:
    symbol: str
    equity_curve: pd.Series
    trades: list[Trade]
    equity_curve_with_rebate: pd.Series | None = None
    metrics: dict = field(default_factory=dict)

    def trades_frame(self) -> pd.DataFrame:
        return pd.DataFrame([t.__dict__ for t in self.trades])


def _to_usd(pnl_quote: float, spec: SymbolSpec, rate: float) -> float:
    if spec.quote_currency == "USD":
        return pnl_quote
    return pnl_quote / rate    # JPY -> USD at current price


def _round_lots(lots: float, spec: SymbolSpec) -> float:
    stepped = np.floor(lots / spec.lot_step) * spec.lot_step
    return float(np.clip(stepped, 0.0, spec.max_lot))


def size_position(
    equity: float, stop_distance: float, spec: SymbolSpec, price: float, risk: RiskParams
) -> float:
    if stop_distance <= 0:
        return 0.0
    risk_usd = equity * risk.risk_per_trade
    loss_per_lot_quote = stop_distance * spec.contract_size
    loss_per_lot_usd = _to_usd(loss_per_lot_quote, spec, price)
    lots = risk_usd / max(loss_per_lot_usd, 1e-9)
    lots = _round_lots(lots, spec)
    return lots if lots >= spec.min_lot else 0.0


def run_backtest(
    df: pd.DataFrame,
    spec: SymbolSpec,
    params: StrategyParams,
    risk: RiskParams,
    initial_equity: float = 100_000.0,
    rebate: RebateModel | None = None,
    rebate_harvest: bool = False,
) -> BacktestResult:
    rebate = rebate if rebate is not None else rebate_for("standard")
    feats = compute_features(df, params)
    # hot loop reads plain numpy arrays; building a dict row per bar is ~10x
    # faster than feats.iloc[i] and keeps decide()/mr_exit() signatures unchanged
    col_arrays = {c: feats[c].to_numpy() for c in feats.columns}
    opens = col_arrays["open"]
    highs = col_arrays["high"]
    lows = col_arrays["low"]
    times = feats.index
    ref_price = float(col_arrays["close"][-1]) if len(feats) else 1.0

    half_spread = spec.typical_spread / 2.0
    slip = spec.slippage

    equity = initial_equity
    equity_rb = initial_equity
    peak_equity = initial_equity
    halted = False
    day_start_equity = initial_equity
    current_day = None
    harvest_skipped = 0

    pos: Trade | None = None
    pending: tuple[Signal, str, float, float, str] | None = None
    trades: list[Trade] = []
    eq_times: list[pd.Timestamp] = []
    eq_vals: list[float] = []
    eq_vals_rb: list[float] = []

    def close_position(t: Trade, price: float, when: pd.Timestamp, why: str) -> tuple[float, float]:
        fill = price - t.direction * (half_spread + slip)
        pnl_quote = (fill - t.entry_price) * t.direction * spec.contract_size * t.lots
        pnl = _to_usd(pnl_quote, spec, fill)
        pnl -= spec.commission_per_lot * t.lots
        swap = (
            spec.swap_long_per_lot_day if t.direction > 0 else spec.swap_short_per_lot_day
        ) * t.lots * t.nights_held
        pnl += swap
        rb = rebate_per_lot_usd(spec, rebate, fill) * t.lots
        t.exit_time, t.exit_price, t.exit_reason = when, fill, why
        t.pnl, t.rebate, t.pnl_with_rebate = pnl, rb, pnl + rb
        trades.append(t)
        return pnl, rb

    for i in range(1, len(feats)):
        row = {c: arr[i] for c, arr in col_arrays.items()}
        t_now = times[i]
        o, h, l = opens[i], highs[i], lows[i]

        if current_day != t_now.date():
            current_day = t_now.date()
            day_start_equity = equity

        # 1) execute pending entry at this bar's open
        if pending is not None and pos is None and not halted:
            sig, reason, stop_dist, tp_dist, module = pending
            direction = sig.value
            fill = o + direction * (half_spread + slip)
            if rebate_harvest and not harvest_qualifies(spec, rebate, fill):
                harvest_skipped += 1
            else:
                lots = size_position(equity, stop_dist, spec, fill, risk)
                if lots > 0:
                    pos = Trade(
                        symbol=spec.name, direction=direction, entry_time=t_now,
                        entry_price=fill, lots=lots, reason=reason,
                        module=module, stop=fill - direction * stop_dist,
                        tp=(fill + direction * tp_dist) if tp_dist > 0 else None,
                    )
        pending = None

        def _settle(t: Trade, px: float, why: str) -> None:
            nonlocal equity, equity_rb, pos
            pnl, rb = close_position(t, px, t_now, why)
            equity += pnl
            equity_rb += pnl + rb
            pos = None

        # 2) manage open position: intrabar stop first (conservative), then TP, then close-based exits
        if pos is not None:
            stopped = (pos.direction > 0 and l <= pos.stop) or (pos.direction < 0 and h >= pos.stop)
            tp_hit = pos.tp is not None and (
                (pos.direction > 0 and h >= pos.tp) or (pos.direction < 0 and l <= pos.tp)
            )
            if stopped:
                gap_through = (pos.direction > 0 and o < pos.stop) or (pos.direction < 0 and o > pos.stop)
                px = o if gap_through else pos.stop
                _settle(pos, px, "stop")
            elif tp_hit:
                gap_beyond = (pos.direction > 0 and o > pos.tp) or (pos.direction < 0 and o < pos.tp)
                px = o if gap_beyond else pos.tp
                _settle(pos, px, "tp")
            else:
                pos.bars_held += 1
                if i > 0 and times[i].date() != times[i - 1].date():
                    pos.nights_held += 1
                if pos.module == "mr" and mr_exit(row, pos.direction, pos.bars_held, params):
                    _settle(pos, row["close"], "mr_exit")
                elif pos.module == "asian" and t_now.hour >= params.ab_flat_hour:
                    _settle(pos, row["close"], "flat_hour")
                elif pos.module == "scalp" and pos.bars_held >= params.scalp_max_hold_bars:
                    _settle(pos, row["close"], "time_stop")
                elif pos.module == "trend":
                    if not pd.isna(row["atr"]):
                        pos.stop = trail_stop(
                            pos.direction, row["close"], row["atr"], params.trail_atr_mult, pos.stop
                        )
                    # trend invalidation: EMA cross against position
                    against = (pos.direction > 0) != (row["ema_fast"] > row["ema_slow"])
                    if against:
                        _settle(pos, row["close"], "trend_flip")

        # 3) risk gates, then generate next decision on this closed bar
        peak_equity = max(peak_equity, equity)
        if equity <= peak_equity * (1 - risk.max_drawdown_halt):
            halted = True
        daily_loss_hit = equity <= day_start_equity * (1 - risk.daily_loss_limit)

        if pos is None and not halted and not daily_loss_hit:
            d = decide(row, params)
            if d.signal is not Signal.NONE:
                pending = (d.signal, d.reason, d.stop_distance, d.tp_distance, d.module)

        u = _unrealized(pos, row["close"], spec)
        eq_times.append(t_now)
        eq_vals.append(equity + u)
        eq_vals_rb.append(equity_rb + u)

    if pos is not None:
        pnl, rb = close_position(pos, feats["close"].iloc[-1], times[-1], "end_of_data")
        equity += pnl
        equity_rb += pnl + rb
        eq_vals[-1] = equity
        eq_vals_rb[-1] = equity_rb

    curve = pd.Series(eq_vals, index=pd.DatetimeIndex(eq_times), name="equity")
    curve_rb = pd.Series(eq_vals_rb, index=pd.DatetimeIndex(eq_times), name="equity_with_rebate")
    result = BacktestResult(spec.name, curve, trades, equity_curve_with_rebate=curve_rb)
    result.metrics = compute_metrics(curve, trades, initial_equity, curve_rb)
    result.metrics.update(breakdown(spec, rebate, ref_price).as_dict())
    result.metrics["rebate_harvest"] = rebate_harvest
    result.metrics["harvest_signals_skipped"] = harvest_skipped
    if rebate_harvest and not harvest_qualifies(spec, rebate, ref_price):
        result.metrics["harvest_note"] = (
            "rebate_harvest: no trade qualifies -- modeled rebate does not cover "
            "round-trip cost + slippage buffer"
        )
    return result


def _unrealized(pos: Trade | None, close: float, spec: SymbolSpec) -> float:
    if pos is None:
        return 0.0
    pnl_quote = (close - pos.entry_price) * pos.direction * spec.contract_size * pos.lots
    return _to_usd(pnl_quote, spec, close)


def _curve_stats(curve: pd.Series, initial: float) -> dict:
    daily = curve.resample("1D").last().dropna()
    rets = daily.pct_change().dropna()
    years = max((curve.index[-1] - curve.index[0]).days / 365.25, 1e-9)
    total_return = curve.iloc[-1] / initial - 1
    cagr = (curve.iloc[-1] / initial) ** (1 / years) - 1
    sharpe = float(rets.mean() / rets.std() * np.sqrt(252)) if rets.std() > 0 else 0.0
    downside = rets[rets < 0].std()
    sortino = float(rets.mean() / downside * np.sqrt(252)) if downside and downside > 0 else 0.0
    dd = (curve / curve.cummax() - 1).min()
    return {
        "total_return": round(float(total_return), 4),
        "cagr": round(float(cagr), 4),
        "sharpe": round(sharpe, 2),
        "sortino": round(sortino, 2),
        "max_drawdown": round(float(dd), 4),
        "final_equity": round(float(curve.iloc[-1]), 2),
    }


def compute_metrics(
    curve: pd.Series,
    trades: list[Trade],
    initial: float,
    curve_with_rebate: pd.Series | None = None,
) -> dict:
    if len(curve) < 2:
        out = {"trades": len(trades)}
    else:
        out = _curve_stats(curve, initial)
        pnls = np.array([t.pnl for t in trades]) if trades else np.array([])
        wins, losses = (pnls[pnls > 0], pnls[pnls <= 0]) if len(pnls) else (pnls, pnls)
        pf = float(wins.sum() / -losses.sum()) if len(pnls) and losses.sum() < 0 else (
            float("inf") if len(pnls) and wins.sum() > 0 else None
        )
        out.update({
            "trades": len(trades),
            "profit_factor": round(pf, 2) if pf is not None and np.isfinite(pf) else None,
            "win_rate": round(float(len(wins) / len(pnls)), 3) if len(pnls) else 0.0,
            "avg_trade": round(float(pnls.mean()), 2) if len(pnls) else 0.0,
            "pnl_without_rebate": round(float(pnls.sum()), 2) if len(pnls) else 0.0,
        })
    rb_total = float(sum(getattr(t, "rebate", 0.0) for t in trades))
    pnl_with = float(sum(getattr(t, "pnl_with_rebate", t.pnl) for t in trades))
    out["rebate_total"] = round(rb_total, 2)
    out["pnl_with_rebate"] = round(pnl_with, 2)
    if curve_with_rebate is not None and len(curve_with_rebate) >= 2:
        rb_stats = _curve_stats(curve_with_rebate, initial)
        out["total_return_with_rebate"] = rb_stats["total_return"]
        out["sharpe_with_rebate"] = rb_stats["sharpe"]
        out["max_drawdown_with_rebate"] = rb_stats["max_drawdown"]
        out["final_equity_with_rebate"] = rb_stats["final_equity"]
    elif trades:
        out["total_return_with_rebate"] = round((initial + pnl_with) / initial - 1, 4)
        out["final_equity_with_rebate"] = round(initial + pnl_with, 2)
    return out
