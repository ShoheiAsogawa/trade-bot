"""Is USDJPY scalping dead because of costs or because of signal?

Re-run the best variants assuming a raw-spread account (0.5 pip + commission).
If it still loses, the signal itself has no edge in this period.
"""
from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from apex_bot.backtest import run_backtest
from apex_bot.config import BotConfig, SYMBOLS, with_overrides
from apex_bot.data import load_csv, resample

ROOT = Path(__file__).resolve().parent.parent
cfg = BotConfig(profile="scalp")

raw_spec = replace(SYMBOLS["USDJPY"], typical_spread=0.005, slippage=0.002)
df5 = load_csv(str(ROOT / "data" / "USDJPY_M5.csv"))
df15 = resample(df5, "M15")

sets = {
    "M5": (df5, cfg.params_for("USDJPY")),
    "M15": (df15, with_overrides(cfg.params_for("USDJPY"), timeframe="M15",
                                 scalp_min_atr=0.05, scalp_max_hold_bars=4)),
}
variants = {
    "momo": {},
    "fade_1.0_1.4": {"scalp_mode": "fade", "scalp_tp_atr": 1.0, "scalp_sl_atr": 1.4},
    "fade_1.4_1.0_ext2.5": {"scalp_mode": "fade", "scalp_tp_atr": 1.4, "scalp_sl_atr": 1.0,
                            "scalp_fade_min_ext_atr": 2.5, "scalp_lookback": 24},
    "sweep_1.0_1.2": {"scalp_mode": "sweep", "scalp_tp_atr": 1.0, "scalp_sl_atr": 1.2},
}

for tf, (df, base) in sets.items():
    print(f"--- USDJPY {tf}, raw spread 0.5pip ({len(df)} bars) ---")
    for name, overrides in variants.items():
        p = with_overrides(base, **overrides)
        m = run_backtest(df, raw_spec, p, cfg.risk, cfg.initial_equity).metrics
        keep = {k: m[k] for k in ("trades", "total_return", "sharpe", "max_drawdown", "profit_factor", "win_rate")}
        print(f"{name:22s} {json.dumps(keep)}")
