"""Data sources: CSV, MetaTrader5, and a regime-switching synthetic generator."""
from __future__ import annotations

import numpy as np
import pandas as pd

REQUIRED_COLS = ["open", "high", "low", "close"]

_TF_RULE = {"M1": "1min", "M5": "5min", "M15": "15min", "M30": "30min", "H1": "1h", "H4": "4h", "D1": "1D"}


def resample(df: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Aggregate OHLC(V) to a coarser timeframe; no-op if already H1 and H1 requested."""
    rule = _TF_RULE[timeframe]
    agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
    if "volume" in df.columns:
        agg["volume"] = "sum"
    out = df.resample(rule).agg(agg)
    return out.dropna(subset=["open", "high", "low", "close"])


def load_csv(path: str) -> pd.DataFrame:
    """CSV with columns: time, open, high, low, close[, volume]. time parseable, UTC assumed."""
    df = pd.read_csv(path)
    df.columns = [c.strip().lower() for c in df.columns]
    time_col = next(c for c in df.columns if c in ("time", "datetime", "date", "timestamp"))
    df[time_col] = pd.to_datetime(df[time_col], utc=True)
    df = df.set_index(time_col).sort_index()
    missing = [c for c in REQUIRED_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"CSV missing columns: {missing}")
    return df[REQUIRED_COLS + (["volume"] if "volume" in df.columns else [])]


def fetch_mt5(symbol: str, timeframe: str = "H1", bars: int = 20_000) -> pd.DataFrame:
    """Pull history from a running MetaTrader 5 terminal (Windows only)."""
    import MetaTrader5 as mt5  # optional dependency

    if not mt5.initialize():
        raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
    tf = getattr(mt5, f"TIMEFRAME_{timeframe}")
    rates = mt5.copy_rates_from_pos(symbol, tf, 0, bars)
    mt5.shutdown()
    if rates is None or len(rates) == 0:
        raise RuntimeError(f"No rates returned for {symbol}")
    df = pd.DataFrame(rates)
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
    df = df.set_index("time").rename(columns={"tick_volume": "volume"})
    return df[REQUIRED_COLS + ["volume"]]


def synthetic_ohlc(
    symbol: str,
    n_bars: int = 20_000,
    seed: int = 7,
    start: str = "2023-01-02",
) -> pd.DataFrame:
    """Regime-switching random walk with vol clustering and session seasonality.

    Not a substitute for real data — used for pipeline smoke tests and CI.
    """
    rng = np.random.default_rng(seed)
    if symbol == "XAUUSD":
        s0, base_vol, digits = 1950.0, 0.0016, 2
    elif symbol == "USDJPY":
        s0, base_vol, digits = 148.0, 0.0009, 3
    else:
        s0, base_vol, digits = 100.0, 0.001, 4

    idx = pd.date_range(start, periods=n_bars, freq="1h", tz="UTC")
    # markov regime: 0 = range, 1 = trend-up, 2 = trend-down
    trans = np.array([[0.990, 0.005, 0.005], [0.015, 0.985, 0.000], [0.015, 0.000, 0.985]])
    regime = np.zeros(n_bars, dtype=int)
    for i in range(1, n_bars):
        regime[i] = rng.choice(3, p=trans[regime[i - 1]])
    drift = np.array([0.0, 0.00035, -0.00035])[regime]

    # GARCH-ish vol clustering + intraday seasonality (London/NY busier)
    hours = idx.hour.to_numpy()
    season = 0.6 + 0.8 * np.exp(-((hours - 14) % 24 - 0) ** 2 / 40.0)
    vol = np.empty(n_bars)
    vol[0] = base_vol
    shocks = rng.standard_normal(n_bars)
    for i in range(1, n_bars):
        vol[i] = np.sqrt(0.05 * base_vol**2 + 0.90 * vol[i - 1] ** 2 + 0.05 * (vol[i - 1] * shocks[i - 1]) ** 2)
    ret = drift + vol * season * shocks
    close = s0 * np.exp(np.cumsum(ret))
    open_ = np.concatenate([[s0], close[:-1]])
    span = np.abs(rng.standard_normal(n_bars)) * vol * season * close
    high = np.maximum(open_, close) + span * 0.6
    low = np.minimum(open_, close) - span * 0.6

    df = pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": (season * 1000).astype(int)},
        index=idx,
    ).round(digits)
    # drop weekend bars to mimic FX calendar
    return df[df.index.dayofweek < 5]
