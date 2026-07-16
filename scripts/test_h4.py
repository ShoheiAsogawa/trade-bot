"""Does moving to H4 restore edge? Resample H1 -> H4 and re-test both symbols."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from apex_bot.backtest import run_backtest
from apex_bot.config import BotConfig, SYMBOLS, with_overrides
from apex_bot.data import load_csv

ROOT = Path(__file__).resolve().parent.parent


def to_h4(df):
    o = df.resample("4h").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    )
    return o.dropna(subset=["open", "high", "low", "close"])


cfg = BotConfig()
for symbol in ("XAUUSD", "USDJPY"):
    df = to_h4(load_csv(str(ROOT / "data" / f"{symbol}_H1.csv")))
    base = cfg.params_for(symbol)
    variants = {
        "h4_default": {},
        "h4_trend_only": {"enable_mean_reversion": False},
        "h4_trend_only_dc20": {"enable_mean_reversion": False, "donchian_period": 20},
        "h4_trend_only_dc12": {"enable_mean_reversion": False, "donchian_period": 12},
        "h4_mr_only": {"enable_trend": False},
    }
    print(f"--- {symbol} H4 ({len(df)} bars) ---")
    for name, overrides in variants.items():
        p = with_overrides(base, **overrides)
        m = run_backtest(df, SYMBOLS[symbol], p, cfg.risk, cfg.initial_equity).metrics
        keep = {k: m[k] for k in ("trades", "total_return", "sharpe", "max_drawdown", "profit_factor", "win_rate")}
        print(f"{name:24s} {json.dumps(keep)}")
