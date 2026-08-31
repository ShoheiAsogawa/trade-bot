"""Rebate / cashback math and harvest-gate tests. No network, no secrets."""
from __future__ import annotations

import unittest

from apex_bot.backtest import run_backtest
from apex_bot.config import (
    REBATE_STANDARD,
    REBATE_ZERO,
    RiskParams,
    XAUUSD,
    default_params,
    rebate_for,
    spec_for,
)
from apex_bot.config import RebateModel
from apex_bot.data import synthetic_ohlc
from apex_bot.rebate import (
    breakdown,
    harvest_qualifies,
    rebate_per_lot_usd,
    round_trip_cost_per_lot_usd,
    slippage_cost_per_lot_usd,
    spread_cost_per_lot_usd,
)


class StandardSpreadPctTests(unittest.TestCase):
    """Default Exness Standard: 40% of spread. Residual cost is structural."""

    def setUp(self) -> None:
        self.spec = spec_for("XAUUSD", "standard")
        self.rebate = rebate_for("standard")
        self.price = 2000.0

    def test_spread_cost_is_24_usd_per_lot(self):
        # 0.24 price * 100 oz = $24 round-trip spread
        self.assertAlmostEqual(spread_cost_per_lot_usd(self.spec, self.price), 24.0)

    def test_slippage_cost_is_10_usd_per_lot(self):
        # 2 sides * 0.05 * 100 = $10
        self.assertAlmostEqual(slippage_cost_per_lot_usd(self.spec, self.price), 10.0)

    def test_round_trip_cost_is_spread_plus_slippage(self):
        self.assertAlmostEqual(round_trip_cost_per_lot_usd(self.spec, self.price), 34.0)

    def test_rebate_is_40_percent_of_spread(self):
        self.assertEqual(self.rebate.kind, "spread_pct")
        self.assertAlmostEqual(self.rebate.spread_rebate_pct, 0.40)
        self.assertAlmostEqual(rebate_per_lot_usd(self.spec, self.rebate, self.price), 9.6)

    def test_sixty_percent_of_spread_plus_slippage_remains(self):
        b = breakdown(self.spec, self.rebate, self.price)
        self.assertAlmostEqual(b.residual_spread_fraction, 0.60)
        self.assertAlmostEqual(b.net_cost_usd, 24.4)  # 0.60*24 + 10
        self.assertGreater(b.net_cost_usd, 0.0)
        self.assertFalse(b.harvest_qualifies)

    def test_harvest_gate_fails_even_with_zero_buffer(self):
        self.assertFalse(harvest_qualifies(self.spec, self.rebate, self.price))
        # Even ignoring slippage, 40% of spread cannot cover 100% of spread.
        cost_spread_only = spread_cost_per_lot_usd(self.spec, self.price)
        self.assertLess(rebate_per_lot_usd(self.spec, self.rebate, self.price), cost_spread_only)

    def test_matches_existing_xauusd_spec(self):
        self.assertEqual(self.spec.typical_spread, XAUUSD.typical_spread)
        self.assertEqual(self.spec.commission_per_lot, 0.0)
        self.assertIs(self.rebate, REBATE_STANDARD)


class ProAndZeroTests(unittest.TestCase):
    def test_pro_is_percent_of_tighter_spread(self):
        spec = spec_for("XAUUSD", "pro")
        rebate = rebate_for("pro")
        self.assertEqual(rebate.kind, "spread_pct")
        self.assertLess(spec.typical_spread, spec_for("XAUUSD", "standard").typical_spread)
        rb = rebate_per_lot_usd(spec, rebate, 2000.0)
        spread = spread_cost_per_lot_usd(spec, 2000.0)
        self.assertAlmostEqual(rb, 0.40 * spread)
        self.assertFalse(harvest_qualifies(spec, rebate, 2000.0))
        b = breakdown(spec, rebate, 2000.0)
        self.assertGreater(b.net_cost_usd, 0.0)

    def test_zero_per_lot_rebate_smaller_than_commission(self):
        spec = spec_for("XAUUSD", "zero")
        rebate = rebate_for("zero")
        self.assertEqual(rebate.kind, "usd_per_lot")
        self.assertIs(rebate, REBATE_ZERO)
        self.assertLess(rebate.usd_per_lot, spec.commission_per_lot)
        self.assertAlmostEqual(rebate_per_lot_usd(spec, rebate, 2000.0), 8.0)
        b = breakdown(spec, rebate, 2000.0)
        self.assertGreater(b.commission_usd, b.rebate_usd)
        self.assertGreater(b.net_cost_usd, 0.0)
        self.assertFalse(b.harvest_qualifies)

    def test_usdjpy_converts_spread_from_jpy(self):
        spec = spec_for("USDJPY", "standard")
        rebate = rebate_for("standard")
        price = 150.0
        spread_usd = spread_cost_per_lot_usd(spec, price)
        # 0.010 * 100_000 JPY / 150 = 6.666...
        self.assertAlmostEqual(spread_usd, 1000.0 / 150.0)
        self.assertAlmostEqual(rebate_per_lot_usd(spec, rebate, price), 0.40 * spread_usd)

    def test_unknown_kind_raises(self):
        with self.assertRaises(ValueError):
            rebate_per_lot_usd(XAUUSD, RebateModel(kind="not_a_kind"), 2000.0)


class BacktestRebateTests(unittest.TestCase):
    def test_trades_credit_rebate_without_changing_risk_pnl(self):
        df = synthetic_ohlc("XAUUSD", n_bars=4_000, seed=7)
        params = default_params("XAUUSD", "swing")
        res = run_backtest(df, XAUUSD, params, RiskParams(), rebate=REBATE_STANDARD)
        self.assertGreater(len(res.trades), 0)
        for t in res.trades:
            expected_rb = 9.6 * t.lots
            self.assertAlmostEqual(t.rebate, expected_rb, places=4)
            self.assertAlmostEqual(t.pnl_with_rebate, t.pnl + t.rebate, places=6)
        self.assertAlmostEqual(
            res.metrics["pnl_with_rebate"],
            res.metrics["pnl_without_rebate"] + res.metrics["rebate_total"],
            places=2,
        )
        # Cashback is not in the risk-equity curve (paid later).
        self.assertGreater(res.metrics["final_equity_with_rebate"], res.metrics["final_equity"])
        self.assertAlmostEqual(res.metrics["rebate_per_lot_usd"], 9.6, places=4)
        self.assertAlmostEqual(res.metrics["net_cost_per_lot_usd"], 24.4, places=4)

    def test_harvest_takes_zero_trades_on_standard(self):
        df = synthetic_ohlc("XAUUSD", n_bars=4_000, seed=7)
        scalp = default_params("XAUUSD", "scalp")
        baseline = run_backtest(df, XAUUSD, scalp, RiskParams(), rebate=REBATE_STANDARD)
        harvest = run_backtest(
            df, XAUUSD, scalp, RiskParams(),
            rebate=REBATE_STANDARD, rebate_harvest=True,
        )
        self.assertGreater(len(baseline.trades), 0)
        self.assertEqual(len(harvest.trades), 0)
        self.assertFalse(harvest.metrics["harvest_qualifies"])
        self.assertIn("no trade qualifies", harvest.metrics["harvest_note"])
        self.assertGreater(harvest.metrics["harvest_signals_skipped"], 0)

    def test_harvest_matches_scalp_when_rebate_covers_cost(self):
        df = synthetic_ohlc("XAUUSD", n_bars=4_000, seed=7)
        scalp = default_params("XAUUSD", "scalp")
        fat = RebateModel(kind="usd_per_lot", usd_per_lot=1_000.0)
        self.assertTrue(harvest_qualifies(XAUUSD, fat, 2000.0))
        plain = run_backtest(df, XAUUSD, scalp, RiskParams(), rebate=fat, rebate_harvest=False)
        gated = run_backtest(df, XAUUSD, scalp, RiskParams(), rebate=fat, rebate_harvest=True)
        self.assertEqual(len(plain.trades), len(gated.trades))
        self.assertGreater(len(gated.trades), 0)

    def test_zero_account_still_structurally_negative(self):
        spec = spec_for("XAUUSD", "zero")
        rebate = rebate_for("zero")
        df = synthetic_ohlc("XAUUSD", n_bars=3_000, seed=3)
        params = default_params("XAUUSD", "swing")
        res = run_backtest(df, spec, params, RiskParams(), rebate=rebate)
        self.assertAlmostEqual(res.metrics["rebate_per_lot_usd"], 8.0)
        self.assertGreater(res.metrics["commission_per_lot_usd"], res.metrics["rebate_per_lot_usd"])
        self.assertGreater(res.metrics["net_cost_per_lot_usd"], 0.0)
        self.assertFalse(res.metrics["harvest_qualifies"])


class BotConfigTests(unittest.TestCase):
    def test_rebate_harvest_profile_reuses_scalp_params(self):
        scalp = default_params("XAUUSD", "scalp")
        harvest = default_params("XAUUSD", "rebate_harvest")
        self.assertEqual(scalp, harvest)
        self.assertTrue(harvest.enable_scalp)

    def test_spec_for_rejects_unknown_account(self):
        with self.assertRaises(ValueError):
            spec_for("XAUUSD", "deluxe")

    def test_live_stays_dry_run_without_allow_real(self):
        from apex_bot.config import BotConfig
        from apex_bot.live_mt5 import MT5Executor

        ex = MT5Executor(BotConfig(profile="rebate_harvest"))
        self.assertTrue(ex.dry_run)
        self.assertFalse(ex.allow_real)


if __name__ == "__main__":
    unittest.main()
