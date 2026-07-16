"""Round 3: fade + overextension filter on XAUUSD M5; USDJPY on M15."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from apex_bot.backtest import run_backtest
from apex_bot.config import BotConfig, SYMBOLS, with_overrides
from apex_bot.data import load_csv, resample

ROOT = Path(__file__).resolve().parent.parent
cfg = BotConfig(profile="scalp")


def show(label, spec_key, df, base, variants):
    print(f"--- {label} ({len(df)} bars) ---")
    for name, overrides in variants.items():
        p = with_overrides(base, **overrides)
        m = run_backtest(df, SYMBOLS[spec_key], p, cfg.risk, cfg.initial_equity).metrics
        keep = {k: m[k] for k in ("trades", "total_return", "sharpe", "max_drawdown", "profit_factor", "win_rate")}
        print(f"{name:28s} {json.dumps(keep)}")


xau = load_csv(str(ROOT / "data" / "XAUUSD_M5.csv"))
fade = {"scalp_mode": "fade", "scalp_tp_atr": 1.4, "scalp_sl_atr": 1.0}
show("XAUUSD M5", "XAUUSD", xau, cfg.params_for("XAUUSD"), {
    "fade_base(prev best)": fade,
    "fade_ext1.5": {**fade, "scalp_fade_min_ext_atr": 1.5},
    "fade_ext2.5": {**fade, "scalp_fade_min_ext_atr": 2.5},
    "fade_ext2.5_lb24": {**fade, "scalp_fade_min_ext_atr": 2.5, "scalp_lookback": 24},
    "fade_ext2.5_tp1.0_sl1.4": {"scalp_mode": "fade", "scalp_tp_atr": 1.0, "scalp_sl_atr": 1.4,
                                "scalp_fade_min_ext_atr": 2.5},
    "fade_ext3.5": {**fade, "scalp_fade_min_ext_atr": 3.5},
})

jpy15 = resample(load_csv(str(ROOT / "data" / "USDJPY_M5.csv")), "M15")
base_jpy = with_overrides(cfg.params_for("USDJPY"), timeframe="M15", scalp_min_atr=0.05,
                          scalp_max_hold_bars=4)   # 4 x M15 = 1 hour
show("USDJPY M15", "USDJPY", jpy15, base_jpy, {
    "momo": {},
    "fade_1.0_1.4": {"scalp_mode": "fade", "scalp_tp_atr": 1.0, "scalp_sl_atr": 1.4},
    "fade_ext2.0": {"scalp_mode": "fade", "scalp_tp_atr": 1.0, "scalp_sl_atr": 1.4,
                    "scalp_fade_min_ext_atr": 2.0},
    "sweep_1.0_1.2": {"scalp_mode": "sweep", "scalp_tp_atr": 1.0, "scalp_sl_atr": 1.2},
})
