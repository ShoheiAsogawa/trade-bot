"""Sanity-check Yahoo M5 data quality: bar ranges vs spread, stale bars, gaps."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from apex_bot.config import SYMBOLS
from apex_bot.data import load_csv
from apex_bot.indicators import atr

ROOT = Path(__file__).resolve().parent.parent

for symbol in ("XAUUSD", "USDJPY"):
    spec = SYMBOLS[symbol]
    df = load_csv(str(ROOT / "data" / f"{symbol}_M5.csv"))
    rng = df["high"] - df["low"]
    a = atr(df, 14)
    cost = spec.typical_spread + 2 * spec.slippage
    gaps = (df["open"] - df["close"].shift(1)).abs()
    print(f"--- {symbol} (spread={spec.typical_spread}, round-turn cost={cost:.3f}) ---")
    print(f"bars={len(df)}  zero-range bars={float((rng == 0).mean()):.1%}")
    print(f"bar range  p25={rng.quantile(.25):.4f} p50={rng.quantile(.5):.4f} p75={rng.quantile(.75):.4f}")
    print(f"ATR14      p25={a.quantile(.25):.4f} p50={a.quantile(.5):.4f} p75={a.quantile(.75):.4f}")
    print(f"cost / median ATR = {cost / a.median():.1%}")
    print(f"open-gap   p50={gaps.quantile(.5):.4f} p95={gaps.quantile(.95):.4f} p99={gaps.quantile(.99):.4f}")
    print()
