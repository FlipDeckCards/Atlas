"""2026-11-30 (owner), BTC 5m only: raw-confidence lots (reverted 2026-12-05) and every bet halved once the
account's settled profit today is 9% of the day's starting balance (live only; resets with the day)."""
from openjarvis.polybot import directional
from openjarvis.polybot.config import from_env
from openjarvis.polybot.desk import Desk


def _desk(asset="btc", model=0.87, mode="live", booked=None, start=300.0):
    import dataclasses
    d = Desk(dataclasses.replace(from_env({}, asset=asset), mode=mode), None, None)
    d.fair_model = model
    d.rs.booked_pnl, d.rs.day_start = booked, start
    return d


def test_raw_lot_ranges_reverted():
    f = directional.btc_raw_lot
    assert directional.BTC_RAW_LOTS == ()
    for raw in (0.80, 0.85, 0.8999, 0.90, 0.9499, 0.95, 0.99, None):
        assert f(raw, 5.0) == (5.0, "")                                # every bet keeps its calibrated lot (2026-12-05 revert)


def test_day_halved_threshold():
    h = directional.btc_day_halved
    assert h(27.0, 300.0) and h(30.0, 300.0)
    assert not h(26.99, 300.0) and not h(0.0, 300.0) and not h(-20.0, 300.0)
    assert not h(None, 300.0) and not h(30.0, None) and not h(30.0, 0.0)


def test_lot_on_the_desk_without_a_big_day():
    assert _desk(model=0.87)._win_bonus(3.0, "up", 0.7, 120.0)[0] == _desk(model=0.87)._win_bonus_base(3.0, "up", 0.7, 120.0)[0]
    assert _desk(model=0.92)._win_bonus(5.0, "up", 0.7, 120.0)[0] == _desk(model=0.92)._win_bonus_base(5.0, "up", 0.7, 120.0)[0]


def _base(m, lot, secs, **kw):
    return _desk(model=m, **kw)._win_bonus_base(lot, "up", 0.7, secs)[0]


def test_halving_after_nine_percent():
    for m, lot, secs in ((0.87, 3.0, 120.0), (0.92, 5.0, 120.0), (0.97, 5.0, 250.0)):
        assert _desk(model=m, booked=40.0)._win_bonus(lot, "up", 0.7, secs)[0] == _base(m, lot, secs) * 0.5
    full = _base(0.87, 3.0, 120.0)
    assert _desk(model=0.87, booked=26.0)._win_bonus(3.0, "up", 0.7, 120.0)[0] == full      # not yet 9%
    assert _desk(model=0.87, booked=None)._win_bonus(3.0, "up", 0.7, 120.0)[0] == full      # unreadable: no halving
    assert _desk(model=0.87, mode="paper", booked=40.0)._win_bonus(3.0, "up", 0.7, 120.0)[0] == full  # live only


def test_other_desks_untouched():
    for a in ("eth", "sol", "xrp", "gold", "silver", "btc15"):
        d = _desk(asset=a, model=0.87, booked=40.0)
        assert d._win_bonus(1.0, "up", 0.5, 120.0)[0] <= 1.0 + 5.0 and d._win_bonus(1.0, "up", 0.5, 120.0)[0] != 8.0
