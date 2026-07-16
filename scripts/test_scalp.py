"""Scalp variant sweep on real M5 data: momo vs fade, RR shapes, hold times."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from apex_bot.backtest import run_backtest
from apex_bot.config import BotConfig, SYMBOLS, with_overrides

ROOT = Path(__file__).resolve().parent.parent
from apex_bot.data import load_csv

cfg = BotConfig(profile="scalp")
variants = {
    "momo_base": {},
    "fade_rr_1.0_1.4": {"scalp_mode": "fade", "scalp_tp_atr": 1.0, "scalp_sl_atr": 1.4},
    "fade_rr_1.4_1.0": {"scalp_mode": "fade", "scalp_tp_atr": 1.4, "scalp_sl_atr": 1.0},
    "fade_rr_0.8_1.6_h6": {"scalp_mode": "fade", "scalp_tp_atr": 0.8, "scalp_sl_atr": 1.6, "scalp_max_hold_bars": 6},
    "fade_lb24": {"scalp_mode": "fade", "scalp_lookback": 24, "scalp_tp_atr": 1.0, "scalp_sl_atr": 1.4},
    "fade_bigbody": {"scalp_mode": "fade", "scalp_body_atr": 0.6, "scalp_tp_atr": 1.0, "scalp_sl_atr": 1.4},
}

for symbol in ("XAUUSD", "USDJPY"):
    df = load_csv(str(ROOT / "data" / f"{symbol}_M5.csv"))
    base = cfg.params_for(symbol)
    print(f"--- {symbol} M5 ({len(df)} bars) ---")
    for name, overrides in variants.items():
        p = with_overrides(base, **overrides)
        m = run_backtest(df, SYMBOLS[symbol], p, cfg.risk, cfg.initial_equity).metrics
        keep = {k: m[k] for k in ("trades", "total_return", "sharpe", "max_drawdown", "profit_factor", "win_rate")}
        print(f"{name:22s} {json.dumps(keep)}")
