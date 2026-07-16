"""Regime-adaptive signal engine.

Computes, per bar, a desired action based on indicators known at bar close.
The backtester executes actions at the *next* bar's open — no lookahead.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

import numpy as np
import pandas as pd

from .config import StrategyParams
from .indicators import adx, atr, bollinger, donchian, ema, rolling_percentile_rank, rsi


class Signal(Enum):
    NONE = 0
    LONG = 1
    SHORT = -1


@dataclass(frozen=True)
class BarDecision:
    signal: Signal
    reason: str
    stop_distance: float        # initial stop distance in price units
    module: str                 # "trend" | "mr" | "asian" | "scalp" | ""
    tp_distance: float = 0.0    # take-profit distance; 0 = no fixed target


def _add_asian_range(out: pd.DataFrame, p: StrategyParams) -> pd.DataFrame:
    hours = out.index.hour
    day = pd.Series(out.index.date, index=out.index)
    is_asian = pd.Series((hours >= p.ab_asian_start) & (hours < p.ab_asian_end), index=out.index)

    out["ab_high"] = out["high"].where(is_asian).groupby(day).cummax().groupby(day).ffill()
    out["ab_low"] = out["low"].where(is_asian).groupby(day).cummin().groupby(day).ffill()
    enough_bars = is_asian.groupby(day).cumsum() >= p.ab_min_asian_bars

    in_window = pd.Series((hours >= p.ab_window_start) & (hours < p.ab_window_end), index=out.index)
    up = in_window & enough_bars & (out["close"] > out["ab_high"])
    dn = in_window & enough_bars & (out["close"] < out["ab_low"])
    first = (up | dn) & ((up | dn).groupby(day).cumsum() == 1)
    out["ab_signal"] = np.where(first & up, 1, np.where(first & dn, -1, 0))
    return out


def compute_features(df: pd.DataFrame, p: StrategyParams) -> pd.DataFrame:
    out = df.copy()
    out["ema_fast"] = ema(df["close"], p.ema_fast)
    out["ema_slow"] = ema(df["close"], p.ema_slow)
    out["atr"] = atr(df, p.atr_period)
    out["adx"] = adx(df, p.adx_period)
    out["dc_upper"], out["dc_lower"] = donchian(df, p.donchian_period)
    out["bb_upper"], out["bb_mid"], out["bb_lower"] = bollinger(df["close"], p.bb_period, p.bb_std)
    out["rsi"] = rsi(df["close"], p.rsi_period)
    out["atr_pctile"] = rolling_percentile_rank(out["atr"], 500)
    out["hour_utc"] = out.index.hour
    out["is_trend_regime"] = out["adx"] > p.adx_trend_threshold
    if p.enable_asian_breakout:
        out = _add_asian_range(out, p)
    if p.enable_scalp:
        out["scalp_hi"] = df["high"].rolling(p.scalp_lookback).max().shift(1)
        out["scalp_lo"] = df["low"].rolling(p.scalp_lookback).min().shift(1)
        out["body"] = df["close"] - df["open"]
    return out


def in_session(hour: int, p: StrategyParams) -> bool:
    if p.session_start_utc <= p.session_end_utc:
        return p.session_start_utc <= hour < p.session_end_utc
    return hour >= p.session_start_utc or hour < p.session_end_utc


def decide(row: pd.Series, p: StrategyParams) -> BarDecision:
    """Decision from features of a *closed* bar."""
    none = BarDecision(Signal.NONE, "", 0.0, "")

    needed = ("atr", "adx", "dc_upper", "dc_lower", "bb_mid", "rsi", "atr_pctile")
    if any(pd.isna(row[k]) for k in needed):
        return none
    if not in_session(int(row["hour_utc"]), p):
        return none

    a = float(row["atr"])

    scalp_vol_ok = (not p.scalp_use_vol_gate) or (
        p.atr_pctile_min <= row["atr_pctile"] <= p.atr_pctile_max
    )
    if p.enable_scalp and scalp_vol_ok and not pd.isna(row.get("scalp_hi", float("nan"))) and a >= p.scalp_min_atr:
        if p.scalp_mode == "sweep":
            # wick pierced the level but the bar closed back inside: failed breakout
            swept_hi = row["high"] > row["scalp_hi"] and row["close"] < row["scalp_hi"]
            swept_lo = row["low"] < row["scalp_lo"] and row["close"] > row["scalp_lo"]
            if swept_hi and not swept_lo:
                return BarDecision(Signal.SHORT, "scalp_sweep", p.scalp_sl_atr * a, "scalp",
                                   tp_distance=p.scalp_tp_atr * a)
            if swept_lo and not swept_hi:
                return BarDecision(Signal.LONG, "scalp_sweep", p.scalp_sl_atr * a, "scalp",
                                   tp_distance=p.scalp_tp_atr * a)
        elif abs(float(row["body"])) >= p.scalp_body_atr * a:
            uptrend = row["ema_fast"] > row["ema_slow"]
            broke_up = row["close"] > row["scalp_hi"] and row["body"] > 0
            broke_dn = row["close"] < row["scalp_lo"] and row["body"] < 0
            if p.scalp_mode == "momo":
                if uptrend and broke_up:
                    return BarDecision(Signal.LONG, "scalp_momo", p.scalp_sl_atr * a, "scalp",
                                       tp_distance=p.scalp_tp_atr * a)
                if not uptrend and broke_dn:
                    return BarDecision(Signal.SHORT, "scalp_momo", p.scalp_sl_atr * a, "scalp",
                                       tp_distance=p.scalp_tp_atr * a)
            else:  # fade: bet the burst retraces
                ext = abs(float(row["close"]) - float(row["ema_slow"]))
                if ext < p.scalp_fade_min_ext_atr * a:
                    return none
                if broke_up:
                    return BarDecision(Signal.SHORT, "scalp_fade", p.scalp_sl_atr * a, "scalp",
                                       tp_distance=p.scalp_tp_atr * a)
                if broke_dn:
                    return BarDecision(Signal.LONG, "scalp_fade", p.scalp_sl_atr * a, "scalp",
                                       tp_distance=p.scalp_tp_atr * a)

    if p.enable_asian_breakout and row.get("ab_signal", 0) != 0 and a >= p.ab_vol_gate_atr:
        mid = (row["ab_high"] + row["ab_low"]) / 2.0
        dist = abs(float(row["close"]) - mid)
        if dist >= p.ab_min_stop_atr * a:
            sig = Signal.LONG if row["ab_signal"] > 0 else Signal.SHORT
            return BarDecision(sig, "asian_breakout", dist, "asian")

    if not (p.atr_pctile_min <= row["atr_pctile"] <= p.atr_pctile_max):
        return none

    if row["is_trend_regime"] and p.enable_trend:
        uptrend = row["ema_fast"] > row["ema_slow"]
        if uptrend and row["close"] > row["dc_upper"]:
            return BarDecision(Signal.LONG, "trend_breakout", p.init_stop_atr_mult * a, "trend")
        if not uptrend and row["close"] < row["dc_lower"]:
            return BarDecision(Signal.SHORT, "trend_breakout", p.init_stop_atr_mult * a, "trend")
        return none

    if not row["is_trend_regime"] and p.enable_mean_reversion:
        if row["close"] < row["bb_lower"] and row["rsi"] < p.rsi_buy_below:
            return BarDecision(Signal.LONG, "range_fade", p.mr_stop_atr_mult * a, "mr")
        if row["close"] > row["bb_upper"] and row["rsi"] > p.rsi_sell_above:
            return BarDecision(Signal.SHORT, "range_fade", p.mr_stop_atr_mult * a, "mr")

    return none


def trail_stop(direction: int, close: float, a: float, mult: float, current_stop: float) -> float:
    """Chandelier-style ratcheting trail: only ever tightens."""
    candidate = close - direction * mult * a
    if direction > 0:
        return max(current_stop, candidate)
    return min(current_stop, candidate)


def mr_exit(row: pd.Series, direction: int, bars_held: int, p: StrategyParams) -> bool:
    """Mean-reversion exit: middle band touch, RSI normalization, or time stop."""
    if bars_held >= p.mr_max_hold_bars:
        return True
    if direction > 0:
        return bool(row["close"] >= row["bb_mid"] or row["rsi"] > 60)
    return bool(row["close"] <= row["bb_mid"] or row["rsi"] < 40)
