"""Attach to the (already logged-in) Exness MT5 terminal and report account/symbols."""
import MetaTrader5 as mt5

PATH = r"C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe"

ok = mt5.initialize(path=PATH)
print("initialize:", ok, "" if ok else mt5.last_error())
if ok:
    term = mt5.terminal_info()
    print("terminal connected:", term.connected if term else None)
    info = mt5.account_info()
    if info:
        print("login:", info.login, "server:", info.server,
              "demo:", info.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO,
              "equity:", info.equity, info.currency)
    else:
        print("account_info: None ->", mt5.last_error())
    matches = [s.name for s in (mt5.symbols_get() or []) if "XAU" in s.name or "USDJPY" in s.name]
    print("symbols:", matches[:20])
    mt5.shutdown()
