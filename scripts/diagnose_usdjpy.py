"""Attribution: which module bleeds on USDJPY — trend, mean reversion, or both?"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from apex_bot.backtest import run_backtest
from apex_bot.config import BotConfig, SYMBOLS, with_overrides
from apex_bot.data import load_csv

df = load_csv(str(Path(__file__).resolve().parent.parent / "data" / "USDJPY_H1.csv"))
cfg = BotConfig()
base = cfg.params_for("USDJPY")

variants = {
    "both": {},
    "trend_only": {"enable_mean_reversion": False},
    "mr_only": {"enable_trend": False},
    "trend_only_strict_adx": {"enable_mean_reversion": False, "adx_trend_threshold": 30.0},
    "mr_only_tokyo_session": {"enable_trend": False, "session_start_utc": 0, "session_end_utc": 9},
}

for name, overrides in variants.items():
    p = with_overrides(base, **overrides)
    m = run_backtest(df, SYMBOLS["USDJPY"], p, cfg.risk, cfg.initial_equity).metrics
    keep = {k: m[k] for k in ("trades", "total_return", "sharpe", "max_drawdown", "profit_factor", "win_rate")}
    print(f"{name:28s} {json.dumps(keep)}")
