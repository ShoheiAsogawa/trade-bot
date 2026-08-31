"""Exness partner/IB cashback (TariTali-style) accounting.

Rates live in config — they are not scraped from IB pages and must be
checked against the actual partner dashboard. Cashback is typically paid
later (not in the trade PnL), so the backtester keeps risk equity
rebate-free and reports a second PnL that credits rebate at close.
"""
from __future__ import annotations

from dataclasses import dataclass

from .config import RebateModel, SymbolSpec


@dataclass(frozen=True)
class CostRebateBreakdown:
    """Per-lot round-trip cost vs modeled rebate, in account-currency USD."""

    account_note: str
    spread_usd: float
    slippage_usd: float
    commission_usd: float
    round_trip_cost_usd: float
    rebate_usd: float
    net_cost_usd: float
    harvest_buffer_usd: float
    harvest_qualifies: bool
    rebate_kind: str
    spread_rebate_pct: float
    residual_spread_fraction: float  # 1 - pct for spread_pct models; unused otherwise

    def as_dict(self) -> dict:
        out = {
            "round_trip_cost_per_lot_usd": round(self.round_trip_cost_usd, 4),
            "spread_cost_per_lot_usd": round(self.spread_usd, 4),
            "slippage_cost_per_lot_usd": round(self.slippage_usd, 4),
            "commission_per_lot_usd": round(self.commission_usd, 4),
            "rebate_per_lot_usd": round(self.rebate_usd, 4),
            "net_cost_per_lot_usd": round(self.net_cost_usd, 4),
            "harvest_slippage_buffer_usd": round(self.harvest_buffer_usd, 4),
            "harvest_qualifies": self.harvest_qualifies,
            "rebate_kind": self.rebate_kind,
            "spread_rebate_pct": self.spread_rebate_pct,
        }
        if self.rebate_kind == "spread_pct":
            out["residual_spread_fraction"] = round(self.residual_spread_fraction, 4)
        return out


def _quote_to_usd(amount_quote: float, spec: SymbolSpec, price: float) -> float:
    if spec.quote_currency == "USD":
        return amount_quote
    if price <= 0:
        raise ValueError("price must be positive to convert quote PnL to USD")
    return amount_quote / price


def spread_cost_per_lot_usd(spec: SymbolSpec, price: float) -> float:
    """Round-trip spread paid, in USD, at the configured typical spread."""
    return _quote_to_usd(spec.typical_spread * spec.contract_size, spec, price)


def slippage_cost_per_lot_usd(spec: SymbolSpec, price: float) -> float:
    """Round-trip slippage (both sides) in USD."""
    return _quote_to_usd(2.0 * spec.slippage * spec.contract_size, spec, price)


def round_trip_cost_per_lot_usd(spec: SymbolSpec, price: float) -> float:
    """Spread + both-side slippage + round-turn commission, USD per 1.0 lot."""
    return (
        spread_cost_per_lot_usd(spec, price)
        + slippage_cost_per_lot_usd(spec, price)
        + spec.commission_per_lot
    )


def rebate_per_lot_usd(spec: SymbolSpec, rebate: RebateModel, price: float) -> float:
    if rebate.kind == "spread_pct":
        return rebate.spread_rebate_pct * spread_cost_per_lot_usd(spec, price)
    if rebate.kind == "usd_per_lot":
        return float(rebate.usd_per_lot)
    raise ValueError(f"unknown rebate kind: {rebate.kind!r} (use spread_pct or usd_per_lot)")


def harvest_qualifies(spec: SymbolSpec, rebate: RebateModel, price: float) -> bool:
    """True iff modeled rebate covers round-trip cost plus the harvest buffer.

    This is the rebate_harvest entry gate. On Standard at 40% of spread it is
    structurally false: ~60% of the spread plus all slippage remains as cost.
    """
    cost = round_trip_cost_per_lot_usd(spec, price)
    rb = rebate_per_lot_usd(spec, rebate, price)
    return rb + 1e-12 >= cost + rebate.harvest_slippage_buffer_usd


def breakdown(spec: SymbolSpec, rebate: RebateModel, price: float) -> CostRebateBreakdown:
    spread = spread_cost_per_lot_usd(spec, price)
    slip = slippage_cost_per_lot_usd(spec, price)
    comm = spec.commission_per_lot
    cost = spread + slip + comm
    rb = rebate_per_lot_usd(spec, rebate, price)
    residual = (1.0 - rebate.spread_rebate_pct) if rebate.kind == "spread_pct" else float("nan")
    return CostRebateBreakdown(
        account_note=spec.name,
        spread_usd=spread,
        slippage_usd=slip,
        commission_usd=comm,
        round_trip_cost_usd=cost,
        rebate_usd=rb,
        net_cost_usd=cost - rb,
        harvest_buffer_usd=rebate.harvest_slippage_buffer_usd,
        harvest_qualifies=harvest_qualifies(spec, rebate, price),
        rebate_kind=rebate.kind,
        spread_rebate_pct=rebate.spread_rebate_pct,
        residual_spread_fraction=residual,
    )


def format_report(spec: SymbolSpec, rebate: RebateModel, price: float, account_type: str = "") -> str:
    b = breakdown(spec, rebate, price)
    header = f"{spec.name} cost vs rebate"
    if account_type:
        header += f" (account={account_type})"
    if rebate.kind == "spread_pct":
        model = f"{rebate.spread_rebate_pct:.0%} of spread"
    else:
        model = f"${rebate.usd_per_lot:.2f} per lot (round-turn)"
    lines = [
        f"=== {header} ===",
        f"spread={spec.typical_spread}  slippage/side={spec.slippage}  "
        f"commission/lot={spec.commission_per_lot}  contract={spec.contract_size}",
        f"round-trip cost/lot: ${b.round_trip_cost_usd:.2f}"
        f"  (spread ${b.spread_usd:.2f} + slippage ${b.slippage_usd:.2f}"
        f" + commission ${b.commission_usd:.2f})",
        f"rebate model: {model} = ${b.rebate_usd:.2f}/lot",
        f"net cost/lot after rebate: ${b.net_cost_usd:.2f}",
        f"harvest gate (rebate >= cost + buffer ${b.harvest_buffer_usd:.2f}): "
        f"{'PASS' if b.harvest_qualifies else 'FAIL'}",
    ]
    if rebate.kind == "spread_pct":
        lines.append(
            f"residual spread left as cost: {b.residual_spread_fraction:.0%}"
            f" plus 100% of slippage and commission"
        )
    if rebate.kind == "usd_per_lot":
        vs = "smaller than" if b.rebate_usd < b.commission_usd else "covers"
        lines.append(
            f"per-lot rebate ${b.rebate_usd:.2f} is {vs} commission ${b.commission_usd:.2f}"
        )
    return "\n".join(lines)
