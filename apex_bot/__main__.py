"""CLI: python -m apex_bot {backtest|walkforward|live} ..."""
from __future__ import annotations

import argparse
import json
import logging
import sys

from .config import BotConfig, SYMBOLS
from .data import fetch_mt5, load_csv, resample, synthetic_ohlc

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _load(args, symbol: str, timeframe: str):
    if args.csv:
        df = load_csv(args.csv)
    elif args.source == "mt5":
        df = fetch_mt5(symbol, timeframe=timeframe, bars=args.bars)
    else:
        df = synthetic_ohlc(symbol, n_bars=args.bars, seed=args.seed)
    return resample(df, timeframe)


def cmd_backtest(args) -> None:
    from .backtest import run_backtest

    cfg = BotConfig(profile=args.profile)
    for symbol in args.symbols:
        params = cfg.params_for(symbol)
        df = _load(args, symbol, params.timeframe)
        res = run_backtest(df, SYMBOLS[symbol], params, cfg.risk, cfg.initial_equity)
        print(f"\n=== {symbol} {params.timeframe} ({len(df)} bars, {df.index[0]:%Y-%m-%d} .. {df.index[-1]:%Y-%m-%d}) ===")
        print(json.dumps(res.metrics, indent=2))
        if args.out:
            res.trades_frame().to_csv(f"{args.out}/{symbol}_trades.csv", index=False)
            res.equity_curve.to_csv(f"{args.out}/{symbol}_equity.csv")


def cmd_walkforward(args) -> None:
    from .walkforward import walk_forward

    cfg = BotConfig(profile=args.profile)
    for symbol in args.symbols:
        params = cfg.params_for(symbol)
        df = _load(args, symbol, params.timeframe)
        train_bars, test_bars = args.train_bars, args.test_bars
        wf = walk_forward(df, SYMBOLS[symbol], params, cfg.risk,
                          train_bars=train_bars, test_bars=test_bars)
        print(f"\n=== {symbol} {params.timeframe} walk-forward ({len(wf.folds)} folds) ===")
        if len(wf.folds):
            print(wf.folds.to_string(index=False))
        print("Out-of-sample:", json.dumps(wf.oos_metrics, indent=2))


def cmd_live(args) -> None:
    from .live_mt5 import MT5Executor

    executor = MT5Executor(BotConfig(symbols=args.symbols, profile=args.profile),
                           dry_run=not args.execute, allow_real=args.allow_real)
    executor.run(poll_seconds=args.poll)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="apex_bot")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--symbols", nargs="+", default=["XAUUSD", "USDJPY"], choices=list(SYMBOLS))
        p.add_argument("--source", choices=["synthetic", "mt5"], default="synthetic")
        p.add_argument("--csv", help="path to OHLC csv (overrides --source)")
        p.add_argument("--bars", type=int, default=20_000)
        p.add_argument("--seed", type=int, default=7)
        p.add_argument("--profile", choices=["scalp", "swing"], default="scalp")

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
    p_live.add_argument("--profile", choices=["scalp", "swing"], default="scalp")
    p_live.add_argument("--poll", type=int, default=30)
    p_live.add_argument("--execute", action="store_true", help="actually send orders (default: dry-run)")
    p_live.add_argument("--allow-real", action="store_true", help="permit non-demo account (dangerous)")
    p_live.set_defaults(func=cmd_live)

    args = ap.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
