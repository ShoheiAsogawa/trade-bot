"""Symbol specifications and strategy/risk configuration."""
from __future__ import annotations

from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class SymbolSpec:
    name: str
    contract_size: float        # units per 1.0 lot
    quote_currency: str         # currency PnL accrues in before conversion
    digits: int
    typical_spread: float       # in price units (e.g. 0.30 for XAUUSD, 0.012 for USDJPY)
    slippage: float             # assumed per-side slippage in price units
    commission_per_lot: float   # round-turn commission in account currency (USD)
    swap_long_per_lot_day: float   # account currency per lot per night (negative = cost)
    swap_short_per_lot_day: float
    min_lot: float = 0.01
    max_lot: float = 50.0
    lot_step: float = 0.01


# Exness Standard account: spread-only pricing (no commission).
# User-reported spreads: XAUUSD 240 points = 0.24 USD, USDJPY 10 points = 1.0 pip.
XAUUSD = SymbolSpec(
    name="XAUUSD",
    contract_size=100.0,
    quote_currency="USD",
    digits=3,
    typical_spread=0.24,
    slippage=0.05,
    commission_per_lot=0.0,
    swap_long_per_lot_day=-35.0,   # verify against your Exness account (may be swap-free)
    swap_short_per_lot_day=18.0,
)

USDJPY = SymbolSpec(
    name="USDJPY",
    contract_size=100_000.0,
    quote_currency="JPY",
    digits=3,
    typical_spread=0.010,
    slippage=0.003,
    commission_per_lot=0.0,
    swap_long_per_lot_day=15.0,    # verify against your Exness account
    swap_short_per_lot_day=-40.0,
)

SYMBOLS: dict[str, SymbolSpec] = {s.name: s for s in (XAUUSD, USDJPY)}


@dataclass(frozen=True)
class RebateModel:
    """Partner/IB cashback (TariTali-style). Rates are CONFIGURED, not scraped.

    kind:
      - "spread_pct": rebate = spread_rebate_pct * round-trip spread (Standard/Pro)
      - "usd_per_lot": rebate = usd_per_lot USD round-turn (Zero/Raw)
    harvest_slippage_buffer_usd is extra USD/lot required on top of modeled
    round-trip cost before rebate_harvest will take a trade.
    """

    kind: str = "spread_pct"  # "spread_pct" | "usd_per_lot"
    spread_rebate_pct: float = 0.40
    usd_per_lot: float = 0.0
    harvest_slippage_buffer_usd: float = 0.0


# Default IB rates — verify against the actual partner dashboard.
# Standard 40% of spread matches the repo's existing Exness Standard cost model.
REBATE_STANDARD = RebateModel(kind="spread_pct", spread_rebate_pct=0.40)
REBATE_PRO = RebateModel(kind="spread_pct", spread_rebate_pct=0.40)
# Zero/Raw: per-lot cashback. Placeholder is deliberately below a typical gold
# Zero commission so the structural "rebate < commission" case is explicit.
REBATE_ZERO = RebateModel(kind="usd_per_lot", usd_per_lot=8.0, spread_rebate_pct=0.0)

# Pro/Zero XAUUSD placeholders. Standard is the user-reported 0.24. Replace
# Pro/Zero spread+commission with the values on your contract specification.
XAUUSD_PRO = replace(XAUUSD, typical_spread=0.13, slippage=0.03)
XAUUSD_ZERO = replace(XAUUSD, typical_spread=0.03, slippage=0.02, commission_per_lot=20.0)
USDJPY_PRO = replace(USDJPY, typical_spread=0.006, slippage=0.002)
USDJPY_ZERO = replace(USDJPY, typical_spread=0.001, slippage=0.001, commission_per_lot=7.0)

ACCOUNT_SPECS: dict[str, dict[str, SymbolSpec]] = {
    "standard": {"XAUUSD": XAUUSD, "USDJPY": USDJPY},
    "pro": {"XAUUSD": XAUUSD_PRO, "USDJPY": USDJPY_PRO},
    "zero": {"XAUUSD": XAUUSD_ZERO, "USDJPY": USDJPY_ZERO},
}
REBATES: dict[str, RebateModel] = {
    "standard": REBATE_STANDARD,
    "pro": REBATE_PRO,
    "zero": REBATE_ZERO,
}
ACCOUNT_TYPES = tuple(ACCOUNT_SPECS)


def spec_for(symbol: str, account_type: str = "standard") -> SymbolSpec:
    try:
        return ACCOUNT_SPECS[account_type][symbol]
    except KeyError as e:
        raise ValueError(f"unknown account_type/symbol: {account_type}/{symbol}") from e


def rebate_for(account_type: str = "standard") -> RebateModel:
    try:
        return REBATES[account_type]
    except KeyError as e:
        raise ValueError(f"unknown account_type: {account_type}") from e


@dataclass(frozen=True)
class StrategyParams:
    timeframe: str = "H1"
    # regime detection
    adx_period: int = 14
    adx_trend_threshold: float = 23.0
    # trend module
    donchian_period: int = 24
    ema_fast: int = 20
    ema_slow: int = 60
    atr_period: int = 14
    trail_atr_mult: float = 2.5
    init_stop_atr_mult: float = 2.0
    # range module (mean reversion)
    bb_period: int = 20
    bb_std: float = 2.0
    rsi_period: int = 2
    rsi_buy_below: float = 10.0
    rsi_sell_above: float = 90.0
    mr_stop_atr_mult: float = 2.5
    mr_max_hold_bars: int = 48
    # volatility filter: tradable ATR percentile band (rolling 500 bars)
    atr_pctile_min: float = 0.15
    atr_pctile_max: float = 0.97
    # scalp module: N-bar breakout, fixed TP/SL, hard time stop
    scalp_mode: str = "momo"           # "momo" rides the break, "fade" fades a close-through, "sweep" fades a wick rejection
    scalp_lookback: int = 12           # breakout window in bars
    scalp_tp_atr: float = 1.4          # take-profit distance in ATR
    scalp_sl_atr: float = 1.0          # stop distance in ATR
    scalp_max_hold_bars: int = 12      # e.g. 12 x M5 = 1 hour hard exit
    scalp_min_atr: float = 0.0         # skip when ATR below this (spread would eat the edge)
    scalp_body_atr: float = 0.3        # signal bar body must exceed this x ATR
    scalp_fade_min_ext_atr: float = 0.0  # fade only when |close - ema_slow| >= this x ATR
    scalp_use_vol_gate: bool = False     # apply atr_pctile_min/max band to scalp entries too
    # asian-range breakout module (Tokyo range -> London breakout)
    ab_asian_start: int = 0            # UTC hours defining the range
    ab_asian_end: int = 7
    ab_window_start: int = 7           # breakout entry window
    ab_window_end: int = 13
    ab_flat_hour: int = 21             # force-flat at/after this UTC hour
    ab_min_stop_atr: float = 0.3       # skip if stop distance < 0.3*ATR (range too tight)
    ab_min_asian_bars: int = 5
    ab_vol_gate_atr: float = 0.0       # skip when ATR below this (dead-vol regimes bleed)
    # session filter, hours in UTC (inclusive start, exclusive end)
    session_start_utc: int = 0
    session_end_utc: int = 24
    enable_trend: bool = True
    enable_mean_reversion: bool = True
    enable_asian_breakout: bool = False
    enable_scalp: bool = False


@dataclass(frozen=True)
class RiskParams:
    risk_per_trade: float = 0.005      # fraction of equity risked per trade
    daily_loss_limit: float = 0.02     # stop opening trades after -2% on the day
    max_drawdown_halt: float = 0.20    # circuit breaker: halt all trading
    max_positions_per_symbol: int = 1


# profiles:
# - "swing": module choice validated by walk-forward on ~2-3y of real H1/H4 data
# - "scalp": M5 momentum-burst scalps, minutes to 1 hour hold, validated on real M5 data
# - "rebate_harvest": same signals as scalp; backtester only fills if rebate covers cost
def default_params(symbol: str, profile: str = "scalp") -> StrategyParams:
    if profile == "rebate_harvest":
        return default_params(symbol, "scalp")
    if profile == "scalp":
        if symbol == "XAUUSD":
            # fade M5 breakout bursts that are overextended vs EMA100; validated on
            # real M5 data (momo PF 0.56 -> fade 1.03 -> +ext filter 1.10, Sharpe 1.5)
            return StrategyParams(
                timeframe="M5",
                enable_trend=False, enable_mean_reversion=False,
                enable_asian_breakout=False, enable_scalp=True,
                ema_fast=20, ema_slow=100,
                session_start_utc=7, session_end_utc=17,   # London + NY overlap
                scalp_mode="fade",
                scalp_lookback=24,
                scalp_tp_atr=1.4, scalp_sl_atr=1.0,
                scalp_max_hold_bars=12,                    # hard exit after 1 hour
                scalp_fade_min_ext_atr=2.5,
                scalp_min_atr=0.90,                        # >= 3x typical spread
            )
        if symbol == "USDJPY":
            # every scalp variant (momo/fade/sweep, M5/M15) lost money on real data
            # EVEN AT RAW SPREAD -> no edge, all modules off. Use the swing profile
            # (Tokyo-range breakout) for USDJPY instead.
            return StrategyParams(
                timeframe="M5",
                enable_trend=False, enable_mean_reversion=False,
                enable_asian_breakout=False, enable_scalp=False,
            )
        return StrategyParams(timeframe="M5", enable_scalp=True,
                              enable_trend=False, enable_mean_reversion=False)

    if symbol == "XAUUSD":
        return StrategyParams(
            timeframe="H4",
            session_start_utc=7, session_end_utc=20,   # London + NY
            adx_trend_threshold=22.0,
            donchian_period=20,
            trail_atr_mult=3.0,
            enable_mean_reversion=False,
        )
    if symbol == "USDJPY":
        return StrategyParams(
            timeframe="H1",
            session_start_utc=0, session_end_utc=21,
            enable_trend=False,
            enable_mean_reversion=False,
            enable_asian_breakout=True,
        )
    return StrategyParams()


@dataclass
class BotConfig:
    symbols: list[str] = field(default_factory=lambda: ["XAUUSD", "USDJPY"])
    profile: str = "scalp"             # "scalp" | "swing" | "rebate_harvest"
    account_type: str = "standard"     # "standard" | "pro" | "zero"
    initial_equity: float = 100_000.0
    risk: RiskParams = field(default_factory=RiskParams)
    rebate: RebateModel | None = None  # None -> default for account_type

    def params_for(self, symbol: str) -> StrategyParams:
        return default_params(symbol, self.profile)

    def spec_for(self, symbol: str) -> SymbolSpec:
        return spec_for(symbol, self.account_type)

    def rebate_model(self) -> RebateModel:
        return self.rebate if self.rebate is not None else rebate_for(self.account_type)

    def rebate_harvest(self) -> bool:
        return self.profile == "rebate_harvest"


def with_overrides(p: StrategyParams, **kw) -> StrategyParams:
    return replace(p, **kw)
