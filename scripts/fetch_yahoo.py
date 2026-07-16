"""Fetch real hourly OHLC from Yahoo Finance and save loader-compatible CSVs.

GC=F (COMEX gold futures) proxies spot XAUUSD; JPY=X is USDJPY.
Yahoo caps hourly history at ~730 days.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import yfinance as yf

TICKERS = {"XAUUSD": "GC=F", "USDJPY": "JPY=X"}
OUT_DIR = Path(__file__).resolve().parent.parent / "data"


def fetch(symbol: str, ticker: str, period: str = "730d", interval: str = "1h") -> pd.DataFrame:
    df = yf.download(ticker, period=period, interval=interval, auto_adjust=False, progress=False)
    if df.empty:
        raise RuntimeError(f"No data returned for {ticker}")
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]]
    df.index = pd.to_datetime(df.index, utc=True)
    df.index.name = "time"
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df.dropna(subset=["open", "high", "low", "close"])
    return df


def main() -> None:
    import sys

    OUT_DIR.mkdir(exist_ok=True)
    tf = sys.argv[1] if len(sys.argv) > 1 else "H1"
    period, interval = ("60d", "5m") if tf == "M5" else ("730d", "1h")
    for symbol, ticker in TICKERS.items():
        df = fetch(symbol, ticker, period, interval)
        path = OUT_DIR / f"{symbol}_{tf}.csv"
        df.to_csv(path)
        print(f"{symbol}: {len(df)} bars {df.index[0]:%Y-%m-%d} .. {df.index[-1]:%Y-%m-%d} -> {path}")


if __name__ == "__main__":
    main()
