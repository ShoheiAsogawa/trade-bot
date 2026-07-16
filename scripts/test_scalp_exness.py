"""Scalp sweep on 1.4y of real Exness M5 gold data (the honest sample)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from apex_bot.backtest import run_backtest
from apex_bot.config import BotConfig, SYMBOLS, with_overrides
from apex_bot.data import load_csv

ROOT = Path(__file__).resolve().parent.parent
cfg = BotConfig(profile="scalp")

df = load_csv(str(ROOT / "data" / "XAUUSD_M5_exness.csv"))
base = cfg.params_for("XAUUSD")

fade = {"scalp_mode": "fade", "scalp_tp_atr": 1.4, "scalp_sl_atr": 1.0,
        "scalp_lookback": 24, "scalp_fade_min_ext_atr": 2.5}
variants = {
    "fade_default": {},
    "fade_no_minatr": {"scalp_min_atr": 0.0},
    "fade_volgate_hi": {"scalp_min_atr": 0.0, "scalp_use_vol_gate": True,
                        "atr_pctile_min": 0.60, "atr_pctile_max": 1.0},
    "fade_volgate_lo": {"scalp_min_atr": 0.0, "scalp_use_vol_gate": True,
                        "atr_pctile_min": 0.0, "atr_pctile_max": 0.60},
    "momo": {"scalp_mode": "momo", "scalp_tp_atr": 1.4, "scalp_sl_atr": 1.0,
             "scalp_min_atr": 0.0, "scalp_fade_min_ext_atr": 0.0},
    "momo_volgate_hi": {"scalp_mode": "momo", "scalp_tp_atr": 1.4, "scalp_sl_atr": 1.0,
                        "scalp_min_atr": 0.0, "scalp_fade_min_ext_atr": 0.0,
                        "scalp_use_vol_gate": True, "atr_pctile_min": 0.60, "atr_pctile_max": 1.0},
    "sweep": {"scalp_mode": "sweep", "scalp_tp_atr": 1.0, "scalp_sl_atr": 1.2,
              "scalp_min_atr": 0.0},
    "sweep_lb36_h6": {"scalp_mode": "sweep", "scalp_tp_atr": 1.0, "scalp_sl_atr": 1.2,
                      "scalp_min_atr": 0.0, "scalp_lookback": 36, "scalp_max_hold_bars": 6},
}

print(f"XAUUSD M5 Exness ({len(df)} bars, {df.index[0]:%Y-%m-%d} .. {df.index[-1]:%Y-%m-%d})")
for name, overrides in variants.items():
    p = with_overrides(base, **({**fade, **overrides} if name.startswith("fade") else overrides))
    m = run_backtest(df, SYMBOLS["XAUUSD"], p, cfg.risk, cfg.initial_equity).metrics
    keep = {k: m[k] for k in ("trades", "total_return", "sharpe", "max_drawdown", "profit_factor", "win_rate")}
    print(f"{name:18s} {json.dumps(keep)}")
