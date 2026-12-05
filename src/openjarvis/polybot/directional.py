"""v1.18 confident directional trades (live or paper).

The model's number is only trusted as far as the calibration tally says it is. For each side the desk looks at the calibration
bucket its model confidence falls in:
  * proven: the bucket has at least PROVEN_N settled trades. Confidence = the pessimistic win rate (Wilson lower bound). The side
    is bought only if that confidence beats its cost plus taker fee by at least PROVEN_EDGE.
  * exploring: fewer trades than that. Confidence = the raw model number, bought only with a bigger edge (EXPLORE_EDGE), and at
    half size, so the bucket gathers results without much at stake.
Only one side is bought per window. Each coin has its own confidence tiers and lot sizes (TIERS); below a coin's first tier there is no trade.
"""

from __future__ import annotations

from typing import Callable, Optional, Tuple

from openjarvis.polybot import setups
from openjarvis.polybot.strategy import taker_fee

PROVEN_N = 50
PROVEN_EDGE = 0.03
# Hour switch (owner, 2026-11-05): in these Los Angeles hours (window open) the bot trades on the raw model; in every other hour
# on the calibrated model. Green hours from each bot's hourly results. Reviewed every Friday; not changed in between.
# v1.36 (owner, 2026-11-08): every bot trades on its live-calibrated confidence in every hour; no raw-model hours.
RAW_HOURS: dict = {}


def _tiers(asset: str):
    """A desk's tiers, or its coin's (eth15 and eth1h trade like ETH 5m; btc1h like BTC)."""
    from openjarvis.polybot.config import coin_of
    a = (asset or "btc").lower()
    return TIERS.get(a) or TIERS.get(coin_of(a))


def raw_hour(asset: str, ts: float) -> bool:
    """True when a window opening at ts trades on the raw model for this bot (its hour is green)."""
    import datetime as dt
    from zoneinfo import ZoneInfo
    return dt.datetime.fromtimestamp(ts, ZoneInfo("America/Los_Angeles")).hour in RAW_HOURS.get((asset or "btc").lower(), frozenset())
EXPLORE_EDGE = 0.05
# v1.20, the owner's direction plan: lot % of the balance by the model's confidence, per coin (floor of the percentage).
# BTC: 80-84 = 5%, 85-89 = 7%, 90-94 = 8%, 95%+ = 10%; under 80 = no trade.
# The four methods (directional, edge, late, sweep) use the same floor and lot sizes for XRP as for BTC.
# XRP, SOL and ETH (owner, 2026-11-07): 85-87 = 1%, 88-91 = 2%, 92-94 = 3%, 95%+ = 5%; under 85 = no trade.
TIERS = {
    # 2026-11-19 (owner): commodity 15m desks bet a flat 1% from 60% confidence (low on purpose: data across the whole range at a
    # small size) until there is data for sizing and strategy. The 4c minimum edge still applies.
    # 2026-11-19 22:46 (owner): gold, silver and WTI to a flat 3%; natural gas stays at 1%.
    # 2026-11-24 (owner): gold and silver to a flat 5% (gold 38 live fills 87% +16.7% per $ staked, silver 28 fills 93% +12.2%); WTI stays 3%.
    # 2026-11-24 (owner): silver gets a 75% floor and two steps, 75-84% = 5%, 85%+ = 8% (its only live losses under 80% were at 71.9% and 72.7%;
    # 85%+ has won every live fill so far). Gold stays a flat 5% from 60%.
    # 2026-11-24 (owner, later): gold gets tiers too, 60-74% = 3%, 75-89% = 5%, 90%+ = 8% (window limit 8%).
    "gold": ((90, 8.0), (75, 5.0), (60, 3.0)), "silver": ((85, 8.0), (75, 5.0)), "wti": ((60, 0.5),), "natgas": ((60, 0.5),),   # owner, 2026-11-27: every desk except BTC 5m, gold and silver at 0.5% of the balance
    # Owner, 2026-11-11: BTC sizes cut (were 5 / 7 / 8 / 10%) until BTC 5m proves itself; same steps. Used by the pair method's legs.
    # Owner, 2026-11-17: 3 / 5 / 8% (were 1 / 4 / 8%)
    "btc": ((95, 8.0), (90, 8.0), (85, 5.0), (80, 3.0)),
    "btc15": ((95, 8.0), (90, 8.0), (85, 5.0), (80, 3.0)),
    "btclate": ((95, 8.0), (90, 8.0), (85, 5.0), (80, 3.0)),      # v1.23: the late-only paper desk on BTC 5m: the same tiers      # BTC's 15-minute desk: the same tiers as BTC 5m
    # v1.32 (owner, 2026-11-07): XRP, SOL and ETH trade from 85%, 1-5% of the balance in 4 steps
    # Owner, 2026-11-11: XRP 5m sized up after its v1.22 start (22 trades, 82% won, +11.1% per $ staked): no trade under 84%,
    # 84% = 3%, 85-87 = 5%, 88-91 = 7%, 92%+ = 10%; its window limit rises to 10% (config.SMALL_COINS).
    # Owner, 2026-11-17: three steps - 84% = 3%, 85-87% = 5%, 88%+ = 8% (were 7% at 88-91% and 10% at 92%+)
    # Owner, 2026-11-24: XRP back down to two steps, 84-87% = 3%, 88%+ = 5% (the 8% step is gone), and no XRP bet may pass 5% of the
    # balance, bonus included (config.SMALL_COINS window 5%, WIN_BONUS cap 5%). Why: a 5% tier + the 3-point bonus made one 9% bet
    # that lost $35 by 0.7bp (Nov 24, 5:16 AM PT). BTC is unchanged.
    # Owner, 2026-11-24 (later): XRP to a flat 3% from 84% (49 live fills since Nov 14: 69% won, -$25.88, -6.7% per $ staked; +$3.03 without the
    # one cap-size bet). BTC, gold and silver are the desks that move the needle; the small desks stay at 3% or less so one bad bet cannot
    # undo the big three. The win bonus can no longer lift XRP above 3%.
    "xrp": ((84, 0.5),),
    # Owner, 2026-11-17 (live test): ETH 5m and SOL 5m bet a flat 3% (their confidence steps did not predict results).
    # Floor 90% calibrated (owner, 2026-11-17; was 85%): 85% calibrated let in raw 89-94% readings, the range that lost live;
    # 90% calibrated is about raw 95%, the only range that was near break-even.
    "eth": ((85, 0.5),),      # owner, 2026-11-22: ETH back to 85% calibrated (90% left it with no trades since Nov 17); SOL stays at 90%
    "sol": ((90, 0.5),),
}


# Calibrated tiers (owner, 2026-11-05): when a bot trades on the calibrated confidence (every hour outside its green hours), the lot is
# set by the win rate that confidence has actually shown, not by the raw number. Raw-confidence tiers (TIERS) are unchanged.
CAL_TIERS = ((88, 8.0), (84, 5.0), (80, 3.0))    # v1.37: floor raised 77 -> 80 (BTC 5m/15m: raw model 70-79 had won too little; under 70 lost $9.83 on 167 fills)
# Owner, 2026-11-11: BTC sizes cut (were 7 / 8 / 10%) to 1 / 4 / 8%; 2026-11-17 (owner): 3 / 5 / 8%. Same steps.
CAL_ASSETS = ("btc", "btc15", "btclate")


def min_conf(asset: str = "btc", calibrated: bool = False) -> float:
    """The lowest model confidence this coin will trade at (no trade below it)."""
    if calibrated and asset in CAL_ASSETS:
        return min(floor for floor, _ in CAL_TIERS) / 100.0
    tiers = _tiers(asset)
    return min(floor for floor, _ in tiers) / 100.0 if tiers else 1.0


def size_pct(prob: float, asset: str = "btc", calibrated: bool = False) -> float:
    """Lot size as a % of the balance for this coin and the model's confidence (0 = no trade). The percentage is floored: 84.6% counts as 84%."""
    pct = int(prob * 100 + 1e-9)
    tiers = CAL_TIERS if (calibrated and asset in CAL_ASSETS) else (_tiers(asset) or ())
    for floor, lot in tiers:
        if pct >= floor:
            return lot
    return 0.0


def open_sides(fair_up: Optional[float], asset: str = "btc") -> Tuple[bool, bool]:
    """v1.21: which sides a fresh window may open a single leg on. A side opens only when the model's confidence in it
    meets this coin's tier floor (the same gate as a directional trade). Both False when the model is missing."""
    if fair_up is None:
        return False, False
    return size_pct(fair_up, asset) > 0, size_pct(1.0 - fair_up, asset) > 0


# Owner, 2026-11-18: a bet that is also one of the three "what wins" kinds (over 3 minutes left, bought 30-70c, edge over 10c)
# gets this much on top of its confidence tier, capped. XRP 5m only, the one desk with 100+ fills on its current version.
WIN_BONUS = { "btc": (3.0, 10.0)}   # XRP cap 3%, so no lift (owner, 2026-11-24)   # BTC 5m (owner, 2026-11-22): the same +3 points, but only for bets with under 3 minutes left          # coin -> (percentage points added, cap in % of the balance)


# Owner, 2026-11-30 (BTC 5m only): sizing by the model's RAW confidence on top of the calibrated tiers, so the day's biggest bets stop being the weak ones.
# 85-90% raw is the desk's best bucket (all accounts since Nov 10: 368 fills, +7.9% per $ staked, 77% won): the lot is 8% of the balance.
# 90-95% raw is the weakest (260 fills, -5.5% per $ staked, 72% won; it priced the same as the 85-90% bucket and won less): the lot is 3%.
# These are the final lots: the win bonus does not lift them. Anything outside the two ranges keeps its calibrated tier and bonus.
# 2026-12-05 (owner): REVERTED. Live since 11/30 19:10 PT the 85-90% bucket at 8% went 18 fills, -$80, 50% won (it needs ~75% to break
# even), so every BTC bet is back on its calibrated tier + bonus. The table is empty on purpose; the code path stays for a later retest.
BTC_RAW_LOTS = ()      # (raw confidence from, up to, lot % of the balance)
# Once the account's settled profit for the day reaches this % of the day's starting balance, every BTC 5m bet is halved until midnight
# Los Angeles, then the desk is back to full size. Owner, 2026-11-30: stop handing the profit back; review on Dec 14.
BTC_DAY_HALVE_ROI = 9.0
BTC_DAY_HALVE_FACTOR = 0.5


def btc_raw_lot(raw_conf: Optional[float], lot_pct: float) -> Tuple[float, str]:
    """BTC 5m: the lot after the raw-confidence ranges. raw_conf is the model's own probability for the side being bought."""
    if raw_conf is None:
        return lot_pct, ""
    for lo, hi, lot in BTC_RAW_LOTS:
        if lo <= raw_conf < hi:
            return lot, f" (raw model {raw_conf * 100:.0f}%: lot set to {lot:g}%)"
    return lot_pct, ""


def btc_day_halved(booked_pnl: Optional[float], day_start: Optional[float]) -> bool:
    """True once the account's settled P&L today is at least BTC_DAY_HALVE_ROI % of the day's starting balance."""
    if booked_pnl is None or not day_start or day_start <= 0:
        return False
    return booked_pnl / day_start * 100.0 >= BTC_DAY_HALVE_ROI


CUSHION_Z = 0.5
# v1.22: each method (directional, edge, late) may place ONE bet per window. Edge and Late are extra triggers with their own
# entry rules; they keep the same confidence floor, lot tier, cushion and momentum filters as directional. Every method's bets in
# a window together stay under WINDOW_TOTAL_PCT of the balance, and no method may bet against a side already bet in that window.
WINDOW_TOTAL_PCT = 10.0     # owner, 2026-11-17: BTC 5m 10% (was 20%), the same as XRP 5m
EDGE_GAP = 0.04          # edge: the model's odds beat the ask by at least 4 cents (owner, 2026-10-31; was 6)
LATE_PROB = 0.90         # late: the model is at least 90% sure
LATE_MAX_COST = 0.95     # ... and the side costs 95 cents or less


def method_pick(method: str, prob_up: float, up_cost: Optional[float], down_cost: Optional[float], z: Optional[float] = None,
                up_ok: bool = True, down_ok: bool = True, asset: str = "btc",
                calib: Optional[Callable[[float], float]] = None) -> Optional[Tuple[str, float, str, float, float]]:
    """(side, cost, method, edge, lot % of balance) for an edge or late bet, or None. The caller checks the window timing.
    calib (live calibration): maps a side's raw model confidence to what that confidence has actually won; the floor and lot use it."""
    if method not in ("edge", "late"):
        return None
    best = None
    for side, prob, cost, ok in (("up", prob_up, up_cost, up_ok), ("down", 1.0 - prob_up, down_cost, down_ok)):
        if calib is not None:
            prob = calib(prob)
        if cost is None or not (0.05 <= cost <= 0.95) or prob < min_conf(asset, calib is not None) or not ok:
            continue
        if z is not None and (z if side == "up" else -z) < CUSHION_Z:
            continue
        pct = size_pct(prob, asset, calibrated=calib is not None)
        if pct <= 0:
            continue
        if method == "edge":
            if prob - cost < EDGE_GAP:
                continue
        elif prob < LATE_PROB or cost > LATE_MAX_COST:
            continue
        gap = round(prob - cost, 4)
        if best is None or gap > best[3]:
            best = (side, cost, method, gap, pct)
    return best


def window_total_pct(asset: str = "btc") -> float:
    """Every method's bets in one window together: 20% on BTC; 5% on XRP, SOL and ETH (v1.34, owner 2026-11-07)."""
    from openjarvis.polybot.config import SMALL_COINS, coin_of
    small = SMALL_COINS.get(coin_of((asset or "btc").lower()))
    return min(WINDOW_TOTAL_PCT, small[0]) if small else WINDOW_TOTAL_PCT


def may_take(bets: dict, side: str, usd: float, equity: float, asset: str = "btc") -> Tuple[bool, str]:
    """Whether a new bet may go into this window: bets is {method: (side, usd, qty)} already placed in the window."""
    if bets and side not in {s for s, _, _ in bets.values()}:
        return False, "the other side is already bet in this window: not betting against it"
    total = window_total_pct(asset)
    room = max(0.0, float(equity)) * total / 100.0 - sum(u for _, u, _ in bets.values())
    if usd <= 0 or room <= 0 or usd > room + 1e-9:
        return False, f"the window's {total:.0f}% total in bets has no room for this one"
    return True, ""


def window_room(bets: dict, equity: float, asset: str = "btc") -> float:
    """Dollars a new bet may still put into this window across every method (v1.22 per-window total; per coin since v1.34)."""
    return round(max(0.0, max(0.0, float(equity)) * window_total_pct(asset) / 100.0 - sum(u for _, u, _ in bets.values())), 2)


def cushion_z(index: Optional[float], beat: Optional[float], sigma_per_s: Optional[float], secs_left: float) -> Optional[float]:
    """How far the index sits past the price to beat, in standard deviations of the move still to come (positive = on Up's side).
    None when the inputs are missing."""
    if index is None or beat is None or not sigma_per_s or sigma_per_s <= 0:
        return None
    remaining = sigma_per_s * max(1.0, secs_left) ** 0.5
    return (index - beat) / remaining


def decide(prob_up: float, up_cost: Optional[float], down_cost: Optional[float],
           bucket_up: Tuple[int, int], bucket_down: Tuple[int, int],
           z: Optional[float] = None, up_ok: bool = True, down_ok: bool = True,
           asset: str = "btc", calib: Optional[Callable[[float], float]] = None) -> Optional[Tuple[str, float, str, float, float]]:
    """(side, cost per contract, tier, edge after fees, lot % of balance) for the better side, or None.
    bucket_up / bucket_down: (trades, wins) in the calibration bucket of that side's model confidence."""
    best = None
    for side, prob, cost, (n, wins) in (("up", prob_up, up_cost, bucket_up), ("down", 1.0 - prob_up, down_cost, bucket_down)):
        if calib is not None:
            prob = calib(prob)                        # live calibration: the confidence the bot trusts is what the bucket has actually won
        if cost is None or not (0.05 <= cost <= 0.95) or prob < min_conf(asset, calib is not None):
            continue
        if z is not None and (z if side == "up" else -z) < CUSHION_Z:
            continue                                  # v1.18: the index is too close to the price to beat on this side
        if not (up_ok if side == "up" else down_ok):
            continue                                  # v1.18: the recent move is against this side (momentum rule)
        if n >= PROVEN_N:
            conf, need, tier = setups.wilson_lb(wins, n), PROVEN_EDGE, "proven"
        else:
            conf, need, tier = prob, EXPLORE_EDGE, "exploring"
        edge = conf - cost - taker_fee(cost)
        pct = size_pct(prob, asset, calibrated=calib is not None)
        if edge >= need and pct > 0 and (best is None or edge > best[3]):
            best = (side, cost, tier, round(edge, 4), pct)
    return best


def explain(prob_up: Optional[float], up_cost: Optional[float], down_cost: Optional[float], bucket_up: Tuple[int, int],
            bucket_down: Tuple[int, int], z: Optional[float], in_window: bool, asset: str = "btc",
            window: Tuple[float, float] = (30.0, 240.0)) -> str:
    """Plain words for why the directional rule did not trade this moment (shown on the desk status)."""
    if not in_window:
        lo, hi = window
        if hi >= 600:
            return f"Directional: outside its {lo / 60:.0f}-{hi / 60:.0f} minute window."
        return f"Directional: outside its {lo:.0f}-{hi:.0f} second window."
    if prob_up is None:
        return "Directional: no model reading yet."
    parts = []
    for side, prob, cost, (n, wins) in (("Up", prob_up, up_cost, bucket_up), ("Down", 1.0 - prob_up, down_cost, bucket_down)):
        if cost is None:
            parts.append(f"{side}: no price")
        elif not (0.05 <= cost <= 0.95):
            parts.append(f"{side}: costs {cost * 100:.0f}c, outside 5-95c")
        elif prob < min_conf(asset):
            parts.append(f"{side}: model {prob * 100:.0f}% is under {min_conf(asset) * 100:.0f}%")
        elif z is not None and (z if side == "Up" else -z) < CUSHION_Z:
            parts.append(f"{side}: index too close to the beat ({(z if side == 'Up' else -z):.2f} sd, needs 0.5)")
        else:
            conf, need = (setups.wilson_lb(wins, n), PROVEN_EDGE) if n >= PROVEN_N else (prob, EXPLORE_EDGE)
            edge = conf - cost - taker_fee(cost)
            parts.append(f"{side}: edge {edge * 100:.1f}c after fees, needs {need * 100:.0f}c" if edge < need else f"{side}: passes")
    return "Directional: " + "; ".join(parts) + "."
