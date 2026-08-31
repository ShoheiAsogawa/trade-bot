"""MetaTrader 5 live/paper executor.

Safety defaults:
- dry_run=True unless explicitly disabled — orders are logged, not sent.
- Refuses to run on a real-money account unless allow_real=True is passed.
- Same risk gates as the backtester (daily loss limit, drawdown halt).

Run on a *demo account first*. Nothing here is financial advice and past
backtest performance does not guarantee live results.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import pandas as pd

from .config import BotConfig
from .rebate import format_report, harvest_qualifies
from .strategy import Signal, compute_features, decide

log = logging.getLogger("apex_bot.live")


@dataclass
class LiveState:
    day_start_equity: float
    peak_equity: float
    halted: bool = False


class MT5Executor:
    def __init__(self, config: BotConfig, dry_run: bool = True, allow_real: bool = False, magic: int = 771177):
        self.config = config
        self.dry_run = dry_run
        self.allow_real = allow_real
        self.magic = magic
        self.mt5 = None
        self.state: LiveState | None = None
        self._last_entry_bar: dict[str, pd.Timestamp] = {}

    def connect(self) -> None:
        import MetaTrader5 as mt5

        if not mt5.initialize():
            raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
        self.mt5 = mt5
        info = mt5.account_info()
        if info is None:
            raise RuntimeError("account_info() returned None")
        is_demo = info.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO
        if not is_demo and not self.allow_real:
            mt5.shutdown()
            raise RuntimeError(
                "Real-money account detected. Pass allow_real=True only after "
                "validating on demo. Refusing to continue."
            )
        self.state = LiveState(day_start_equity=info.equity, peak_equity=info.equity)
        log.info("Connected: login=%s demo=%s equity=%.2f dry_run=%s", info.login, is_demo, info.equity, self.dry_run)
        for symbol in self.config.symbols:
            spec = self.config.spec_for(symbol)
            tick = mt5.symbol_info_tick(symbol)
            price = tick.ask if tick is not None else 0.0
            log.info("\n%s", format_report(spec, self.config.rebate_model(), price or 1.0,
                                           account_type=self.config.account_type))

    def _bars(self, symbol: str, timeframe: str, n: int = 800) -> pd.DataFrame:
        mt5 = self.mt5
        rates = mt5.copy_rates_from_pos(symbol, getattr(mt5, f"TIMEFRAME_{timeframe}"), 0, n)
        df = pd.DataFrame(rates)
        df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
        return df.set_index("time")[["open", "high", "low", "close"]]

    def _my_positions(self, symbol: str):
        positions = self.mt5.positions_get(symbol=symbol) or ()
        return [p for p in positions if p.magic == self.magic]

    def _risk_gates_ok(self) -> bool:
        info = self.mt5.account_info()
        st = self.state
        st.peak_equity = max(st.peak_equity, info.equity)
        if info.equity <= st.peak_equity * (1 - self.config.risk.max_drawdown_halt):
            if not st.halted:
                log.error("MAX DRAWDOWN HALT triggered at equity %.2f", info.equity)
            st.halted = True
        if st.halted:
            return False
        if info.equity <= st.day_start_equity * (1 - self.config.risk.daily_loss_limit):
            log.warning("Daily loss limit hit; no new entries today.")
            return False
        return True

    def _lots_for(self, symbol: str, stop_distance: float, price: float) -> float:
        from .backtest import size_position

        info = self.mt5.account_info()
        return size_position(info.equity, stop_distance, self.config.spec_for(symbol), price, self.config.risk)

    def _send(self, symbol: str, signal: Signal, lots: float, stop_distance: float,
              tp_distance: float, module: str) -> None:
        mt5 = self.mt5
        tick = mt5.symbol_info_tick(symbol)
        is_buy = signal is Signal.LONG
        price = tick.ask if is_buy else tick.bid
        sl = price - stop_distance if is_buy else price + stop_distance
        tp = 0.0
        if tp_distance > 0:
            tp = price + tp_distance if is_buy else price - tp_distance
        if self.dry_run:
            log.info("[DRY-RUN] %s %s %.2f lots @ %.5f sl=%.5f tp=%.5f",
                     "BUY" if is_buy else "SELL", symbol, lots, price, sl, tp)
            return
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": lots,
            "type": mt5.ORDER_TYPE_BUY if is_buy else mt5.ORDER_TYPE_SELL,
            "price": price,
            "sl": sl,
            "deviation": 20,
            "magic": self.magic,
            "comment": f"apex_{module}",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }
        if tp:
            request["tp"] = tp
        result = mt5.order_send(request)
        log.info("order_send retcode=%s comment=%s", result.retcode, result.comment)

    def _close_position(self, position, why: str) -> None:
        mt5 = self.mt5
        if self.dry_run:
            log.info("[DRY-RUN] close #%s %s (%s)", position.ticket, position.symbol, why)
            return
        tick = mt5.symbol_info_tick(position.symbol)
        is_long = position.type == mt5.POSITION_TYPE_BUY
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": position.symbol,
            "volume": position.volume,
            "type": mt5.ORDER_TYPE_SELL if is_long else mt5.ORDER_TYPE_BUY,
            "position": position.ticket,
            "price": tick.bid if is_long else tick.ask,
            "deviation": 20,
            "magic": self.magic,
            "comment": f"apex_close_{why}",
            "type_filling": mt5.ORDER_FILLING_IOC,
        }
        result = mt5.order_send(request)
        log.info("close #%s (%s) retcode=%s", position.ticket, why, result.retcode)

    def _modify_sl(self, position, new_sl: float) -> None:
        if self.dry_run:
            log.info("[DRY-RUN] trail #%s sl -> %.5f", position.ticket, new_sl)
            return
        request = {
            "action": self.mt5.TRADE_ACTION_SLTP,
            "position": position.ticket,
            "symbol": position.symbol,
            "sl": new_sl,
            "tp": position.tp,
        }
        self.mt5.order_send(request)

    def _manage(self, symbol: str, feats: pd.DataFrame, params) -> None:
        """Mirror backtester exits: trail/flip for trend, flat-hour for asian."""
        from .strategy import trail_stop

        _TF_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400}
        row = feats.iloc[-2]  # last closed bar
        now = pd.Timestamp.utcnow()
        for position in self._my_positions(symbol):
            direction = 1 if position.type == self.mt5.POSITION_TYPE_BUY else -1
            module = position.comment.removeprefix("apex_")
            bars_held = (now.timestamp() - position.time) / _TF_SECONDS[params.timeframe]
            if module == "scalp" and bars_held >= params.scalp_max_hold_bars:
                self._close_position(position, "time_stop")
            elif module == "asian" and now.hour >= params.ab_flat_hour:
                self._close_position(position, "flat_hour")
            elif module == "trend":
                against = (direction > 0) != (row["ema_fast"] > row["ema_slow"])
                if against:
                    self._close_position(position, "trend_flip")
                    continue
                if not pd.isna(row["atr"]):
                    current = position.sl or (row["close"] - direction * 1e9)
                    new_sl = trail_stop(direction, float(row["close"]), float(row["atr"]),
                                        params.trail_atr_mult, current)
                    if abs(new_sl - (position.sl or 0.0)) > 1e-9:
                        self._modify_sl(position, new_sl)

    def poll_once(self) -> None:
        for symbol in self.config.symbols:
            params = self.config.params_for(symbol)
            feats = compute_features(self._bars(symbol, params.timeframe), params)
            self._manage(symbol, feats, params)
            if self._my_positions(symbol) or not self._risk_gates_ok():
                continue
            signal_bar = feats.index[-2]  # last *closed* bar
            if self._last_entry_bar.get(symbol) == signal_bar:
                continue  # already acted on this bar (e.g. stopped out within the hour)
            d = decide(feats.iloc[-2], params)
            if d.signal is Signal.NONE:
                continue
            tick = self.mt5.symbol_info_tick(symbol)
            if self.config.rebate_harvest():
                spec = self.config.spec_for(symbol)
                if not harvest_qualifies(spec, self.config.rebate_model(), tick.ask):
                    log.info(
                        "rebate_harvest: skip %s — modeled rebate does not cover "
                        "round-trip cost + slippage buffer",
                        symbol,
                    )
                    continue
            lots = self._lots_for(symbol, d.stop_distance, tick.ask)
            if lots > 0:
                log.info("Signal %s on %s (%s), lots=%.2f", d.signal.name, symbol, d.reason, lots)
                self._send(symbol, d.signal, lots, d.stop_distance, d.tp_distance, d.module)
                self._last_entry_bar[symbol] = signal_bar

    def run(self, poll_seconds: int = 60) -> None:
        self.connect()
        log.info("Live loop started (poll every %ss). Ctrl+C to stop.", poll_seconds)
        last_day = None
        try:
            while True:
                today = pd.Timestamp.utcnow().date()
                if last_day != today:
                    info = self.mt5.account_info()
                    self.state.day_start_equity = info.equity
                    last_day = today
                self.poll_once()
                time.sleep(poll_seconds)
        except KeyboardInterrupt:
            log.info("Stopped by user.")
        finally:
            self.mt5.shutdown()
