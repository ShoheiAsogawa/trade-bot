"""Pull deep M5/H1 history from the Exness MT5 terminal and save loader-compatible CSVs.

Also reports each symbol's live spread so config.py assumptions can be checked.
"""
from __future__ import annotations

import sys
from pathlib import Path

import MetaTrader5 as mt5
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PATH = r"C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe"
OUT = Path(__file__).resolve().parent.parent / "data"
WANT = {"XAUUSD": ["XAUUSDm", "XAUUSD"], "USDJPY": ["USDJPYm", "USDJPY"]}
PULLS = {"M5": None, "H1": None}        # fetched via date-range windows below
START_YEAR = 2018


def resolve(logical: str) -> str:
    for cand in WANT[logical]:
        info = mt5.symbol_info(cand)
        if info is not None:
            if not info.visible:
                mt5.symbol_select(cand, True)
            return cand
    raise RuntimeError(f"no symbol found for {logical}")


def fetch(symbol: str, tf_name: str, _count=None) -> pd.DataFrame:
    """Fetch in 6-month windows to stay under the terminal's per-call bar cap."""
    tf = getattr(mt5, f"TIMEFRAME_{tf_name}")
    now = pd.Timestamp.utcnow().tz_localize(None)
    chunks = []
    start = pd.Timestamp(f"{START_YEAR}-01-01")
    while start < now:
        end = min(start + pd.DateOffset(months=6), now)
        rates = mt5.copy_rates_range(symbol, tf, start.to_pydatetime(), end.to_pydatetime())
        if rates is not None and len(rates):
            chunks.append(pd.DataFrame(rates))
        start = end
    if not chunks:
        raise RuntimeError(f"{symbol} {tf_name}: no data ({mt5.last_error()})")
    df = pd.concat(chunks, ignore_index=True)
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
    df = df.drop_duplicates(subset="time").set_index("time").sort_index()
    df = df.rename(columns={"tick_volume": "volume"})
    return df[["open", "high", "low", "close", "volume"]]


if not mt5.initialize(path=PATH):
    raise SystemExit(f"initialize failed: {mt5.last_error()}")

OUT.mkdir(exist_ok=True)
for logical, _ in WANT.items():
    name = resolve(logical)
    si = mt5.symbol_info(name)
    print(f"{logical} -> {name}: digits={si.digits} point={si.point} "
          f"spread_now={si.spread}pt contract={si.trade_contract_size} "
          f"minlot={si.volume_min} steplot={si.volume_step}")
    for tf_name, count in PULLS.items():
        df = fetch(name, tf_name, count)
        path = OUT / f"{logical}_{tf_name}_exness.csv"
        df.to_csv(path)
        print(f"  {tf_name}: {len(df):,} bars  {df.index[0]:%Y-%m-%d} .. {df.index[-1]:%Y-%m-%d %H:%M}  -> {path.name}")

mt5.shutdown()
