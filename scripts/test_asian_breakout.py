"""Asian-range breakout test for USDJPY.

Range = 00:00-06:59 UTC high/low. During 07:00-12:59 UTC, first H1 close
beyond the range enters in that direction; stop at range midpoint;
flat by 20:00 UTC. One trade per day, costs included, R-multiple accounting.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from apex_bot.config import SYMBOLS
from apex_bot.data import load_csv

ROOT = Path(__file__).resolve().parent.parent
spec = SYMBOLS["USDJPY"]
COST = spec.typical_spread + 2 * spec.slippage   # round-turn, price units

df = load_csv(str(ROOT / "data" / "USDJPY_H1.csv"))
df["date"] = df.index.date
df["hour"] = df.index.hour

results = []
for day, g in df.groupby("date"):
    asian = g[(g["hour"] >= 0) & (g["hour"] < 7)]
    window = g[(g["hour"] >= 7) & (g["hour"] < 13)]
    late = g[(g["hour"] >= 13) & (g["hour"] < 21)]
    if len(asian) < 5 or len(window) < 3:
        continue
    hi, lo = asian["high"].max(), asian["low"].min()
    rng = hi - lo
    if rng <= 0:
        continue
    mid = (hi + lo) / 2

    entry_px, direction, entry_time = None, 0, None
    for t, row in window.iterrows():
        if row["close"] > hi:
            entry_px, direction, entry_time = row["close"], 1, t
            break
        if row["close"] < lo:
            entry_px, direction, entry_time = row["close"], -1, t
            break
    if entry_px is None:
        continue

    stop = mid
    risk = abs(entry_px - stop)
    if risk < COST * 3:      # range too tight to pay costs
        continue

    path = pd.concat([window[window.index > entry_time], late])
    exit_px = path["close"].iloc[-1] if len(path) else entry_px
    for _, row in path.iterrows():
        if (direction > 0 and row["low"] <= stop) or (direction < 0 and row["high"] >= stop):
            exit_px = stop
            break
    pnl_px = (exit_px - entry_px) * direction - COST
    results.append({"date": day, "dir": direction, "r": pnl_px / risk, "range": rng})

r = pd.DataFrame(results)
wins = r[r["r"] > 0]
print(f"trades={len(r)}  win_rate={len(wins)/len(r):.3f}  avg_R={r['r'].mean():.3f}  "
      f"PF={wins['r'].sum() / -r[r['r']<=0]['r'].sum():.2f}")
eq = (1 + 0.005 * r["r"]).cumprod()
peak = eq.cummax()
print(f"compounded (0.5% risk): total={eq.iloc[-1]-1:+.2%}  maxDD={(eq/peak-1).min():.2%}")
by_year = r.assign(year=pd.to_datetime(r["date"].astype(str)).dt.year).groupby("year")["r"].agg(["count", "mean", "sum"])
print(by_year)
