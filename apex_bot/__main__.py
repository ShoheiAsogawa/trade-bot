"""CLI: python -m apex_bot {backtest|walkforward|live|rebate} ..."""
from __future__ import annotations

import argparse
import json
import logging
import sys

from .config import (
    ACCOUNT_TYPES,
    BotConfig,
    RebateModel,
    SYMBOLS,
    rebate_for,
    spec_for,
)
from .data import fetch_mt5, load_csv, resample, synthetic_ohlc
from .rebate import format_report

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

PROFILES = ("scalp", "swing", "rebate_harvest")
REF_PRICE = {"XAUUSD": 2000.0, "USDJPY": 150.0}


def _load(args, symbol: str, timeframe: str):
    if args.csv:
        df = load_csv(args.csv)
    elif args.source == "mt5":
        df = fetch_mt5(symbol, timeframe=timeframe, bars=args.bars)
    else:
        df = synthetic_ohlc(symbol, n_bars=args.bars, seed=args.seed)
    return resample(df, timeframe)


def _rebate_model(args) -> RebateModel:
    base = rebate_for(args.account_type)
    kind = base.kind
    pct = base.spread_rebate_pct
    usd = base.usd_per_lot
    if getattr(args, "rebate_pct", None) is not None:
        kind, pct = "spread_pct", args.rebate_pct
    if getattr(args, "rebate_usd_per_lot", None) is not None:
        kind, usd = "usd_per_lot", args.rebate_usd_per_lot
    buf = getattr(args, "harvest_buffer", None)
    buffer_usd = base.harvest_slippage_buffer_usd if buf is None else buf
    return RebateModel(
        kind=kind,
        spread_rebate_pct=pct,
        usd_per_lot=usd,
        harvest_slippage_buffer_usd=buffer_usd,
    )


def _config(args) -> BotConfig:
    return BotConfig(
        symbols=list(args.symbols),
        profile=args.profile,
        account_type=args.account_type,
        rebate=_rebate_model(args),
    )


def _print_cost_report(symbol: str, cfg: BotConfig, price: float) -> None:
    spec = cfg.spec_for(symbol)
    print(format_report(spec, cfg.rebate_model(), price, account_type=cfg.account_type))


def _metric_keys(metrics: dict) -> dict:
    """Keep the printed JSON readable: headline PnL plus cost/rebate, drop the rest."""
    keep = [
        "trades", "total_return", "total_return_with_rebate",
        "pnl_without_rebate", "pnl_with_rebate", "rebate_total",
        "cagr", "sharpe", "sharpe_with_rebate", "max_drawdown",
        "max_drawdown_with_rebate", "profit_factor", "win_rate", "avg_trade",
        "final_equity", "final_equity_with_rebate",
        "round_trip_cost_per_lot_usd", "spread_cost_per_lot_usd",
        "slippage_cost_per_lot_usd", "commission_per_lot_usd",
        "rebate_per_lot_usd", "net_cost_per_lot_usd",
        "residual_spread_fraction",
        "harvest_qualifies", "harvest_note", "harvest_signals_skipped",
        "rebate_kind", "spread_rebate_pct",
    ]
    return {k: metrics[k] for k in keep if k in metrics}


def cmd_backtest(args) -> None:
    from .backtest import run_backtest

    cfg = _config(args)
    harvest = cfg.rebate_harvest()
    for symbol in args.symbols:
        params = cfg.params_for(symbol)
        spec = cfg.spec_for(symbol)
        df = _load(args, symbol, params.timeframe)
        price = float(df["close"].iloc[-1]) if len(df) else REF_PRICE.get(symbol, 1.0)
        print()
        _print_cost_report(symbol, cfg, price)
        res = run_backtest(
            df, spec, params, cfg.risk, cfg.initial_equity,
            rebate=cfg.rebate_model(), rebate_harvest=harvest,
        )
        print(f"\n=== {symbol} {params.timeframe} {cfg.profile} "
              f"({len(df)} bars, {df.index[0]:%Y-%m-%d} .. {df.index[-1]:%Y-%m-%d}) ===")
        print(json.dumps(_metric_keys(res.metrics), indent=2))
        if harvest and res.metrics.get("trades", 0) == 0:
            print("rebate_harvest: 0 trades — modeled rebate never covered round-trip cost + buffer")
        if args.out:
            res.trades_frame().to_csv(f"{args.out}/{symbol}_trades.csv", index=False)
            res.equity_curve.to_csv(f"{args.out}/{symbol}_equity.csv")
            if res.equity_curve_with_rebate is not None:
                res.equity_curve_with_rebate.to_csv(f"{args.out}/{symbol}_equity_with_rebate.csv")


def cmd_walkforward(args) -> None:
    from .walkforward import walk_forward

    cfg = _config(args)
    harvest = cfg.rebate_harvest()
    for symbol in args.symbols:
        params = cfg.params_for(symbol)
        spec = cfg.spec_for(symbol)
        df = _load(args, symbol, params.timeframe)
        price = float(df["close"].iloc[-1]) if len(df) else REF_PRICE.get(symbol, 1.0)
        print()
        _print_cost_report(symbol, cfg, price)
        wf = walk_forward(
            df, spec, params, cfg.risk,
            train_bars=args.train_bars, test_bars=args.test_bars,
            rebate=cfg.rebate_model(), rebate_harvest=harvest,
        )
        print(f"\n=== {symbol} {params.timeframe} {cfg.profile} walk-forward "
              f"({len(wf.folds)} folds) ===")
        if len(wf.folds):
            print(wf.folds.to_string(index=False))
        print("Out-of-sample:", json.dumps(_metric_keys(wf.oos_metrics), indent=2))
        if harvest and wf.oos_metrics.get("trades", 0) == 0:
            print("rebate_harvest: 0 trades — modeled rebate never covered round-trip cost + buffer")


def cmd_live(args) -> None:
    from .live_mt5 import MT5Executor

    cfg = BotConfig(
        symbols=list(args.symbols),
        profile=args.profile,
        account_type=args.account_type,
        rebate=_rebate_model(args),
    )
    executor = MT5Executor(cfg, dry_run=not args.execute, allow_real=args.allow_real)
    executor.run(poll_seconds=args.poll)


def cmd_rebate(args) -> None:
    """Print structural cost vs rebate for configured account types (no market data)."""
    types = [args.account_type] if args.account_type else list(ACCOUNT_TYPES)
    symbols = args.symbols or ["XAUUSD"]
    for symbol in symbols:
        for atype in types:
            spec = spec_for(symbol, atype)
            rebate = rebate_for(atype)
            if args.rebate_pct is not None:
                rebate = RebateModel(
                    kind="spread_pct",
                    spread_rebate_pct=args.rebate_pct,
                    harvest_slippage_buffer_usd=rebate.harvest_slippage_buffer_usd,
                )
            if args.rebate_usd_per_lot is not None:
                rebate = RebateModel(
                    kind="usd_per_lot",
                    usd_per_lot=args.rebate_usd_per_lot,
                    harvest_slippage_buffer_usd=rebate.harvest_slippage_buffer_usd,
                )
            if args.harvest_buffer is not None:
                rebate = RebateModel(
                    kind=rebate.kind,
                    spread_rebate_pct=rebate.spread_rebate_pct,
                    usd_per_lot=rebate.usd_per_lot,
                    harvest_slippage_buffer_usd=args.harvest_buffer,
                )
            print(format_report(spec, rebate, REF_PRICE[symbol], account_type=atype))
            print()


def _add_rebate_flags(p) -> None:
    p.add_argument("--account-type", choices=list(ACCOUNT_TYPES), default="standard",
                   help="Exness account cost+rebate model (rates in config.py)")
    p.add_argument("--rebate-pct", type=float, default=None,
                   help="override spread-pct rebate (e.g. 0.40 = 40%% of spread)")
    p.add_argument("--rebate-usd-per-lot", type=float, default=None,
                   help="override Zero/Raw USD-per-lot rebate")
    p.add_argument("--harvest-buffer", type=float, default=None,
                   help="extra USD/lot required on top of round-trip cost for harvest")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="apex_bot")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--symbols", nargs="+", default=["XAUUSD", "USDJPY"], choices=list(SYMBOLS))
        p.add_argument("--source", choices=["synthetic", "mt5"], default="synthetic")
        p.add_argument("--csv", help="path to OHLC csv (overrides --source)")
        p.add_argument("--bars", type=int, default=20_000)
        p.add_argument("--seed", type=int, default=7)
        p.add_argument("--profile", choices=list(PROFILES), default="scalp")
        _add_rebate_flags(p)

    p_bt = sub.add_parser("backtest")
    common(p_bt)
    p_bt.add_argument("--out", help="directory to dump trades/equity CSVs")
    p_bt.set_defaults(func=cmd_backtest)

    p_wf = sub.add_parser("walkforward")
    common(p_wf)
    p_wf.add_argument("--train-bars", type=int, default=6_000)
    p_wf.add_argument("--test-bars", type=int, default=1_500)
    p_wf.set_defaults(func=cmd_walkforward)

    p_live = sub.add_parser("live")
    p_live.add_argument("--symbols", nargs="+", default=["XAUUSD", "USDJPY"], choices=list(SYMBOLS))
    p_live.add_argument("--profile", choices=list(PROFILES), default="scalp")
    p_live.add_argument("--poll", type=int, default=30)
    p_live.add_argument("--execute", action="store_true", help="actually send orders (default: dry-run)")
    p_live.add_argument("--allow-real", action="store_true", help="permit non-demo account (dangerous)")
    _add_rebate_flags(p_live)
    p_live.set_defaults(func=cmd_live)

    p_rb = sub.add_parser("rebate", help="print cost vs rebate table (no market data)")
    p_rb.add_argument("--symbols", nargs="+", default=["XAUUSD"], choices=list(SYMBOLS))
    p_rb.add_argument("--account-type", choices=list(ACCOUNT_TYPES), default=None,
                      help="one account type; default prints all")
    p_rb.add_argument("--rebate-pct", type=float, default=None)
    p_rb.add_argument("--rebate-usd-per-lot", type=float, default=None)
    p_rb.add_argument("--harvest-buffer", type=float, default=None)
    p_rb.set_defaults(func=cmd_rebate)

    args = ap.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
