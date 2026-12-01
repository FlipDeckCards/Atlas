"""2026-11-30 (owner), BTC 5m only: raw-confidence lots (85-90% -> 8%, 90-95% -> 3%, final, no bonus) and every bet halved once the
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


def test_raw_lot_ranges():
    f = directional.btc_raw_lot
    assert f(0.85, 3.0)[0] == 8.0 and f(0.8999, 5.0)[0] == 8.0       # 85-90 -> 8
    assert f(0.90, 8.0)[0] == 3.0 and f(0.9499, 5.0)[0] == 3.0       # 90-95 -> 3
    for raw in (0.80, 0.8499, 0.95, 0.99, None):
        assert f(raw, 5.0)[0] == 5.0                                   # everything else keeps its lot


def test_day_halved_threshold():
    h = directional.btc_day_halved
    assert h(27.0, 300.0) and h(30.0, 300.0)
    assert not h(26.99, 300.0) and not h(0.0, 300.0) and not h(-20.0, 300.0)
    assert not h(None, 300.0) and not h(30.0, None) and not h(30.0, 0.0)


def test_lot_on_the_desk_without_a_big_day():
    d = _desk(model=0.87)
    assert d._win_bonus(3.0, "up", 0.7, 120.0)[0] == 8.0              # bonus (under 3 min) does not lift it past 8
    assert _desk(model=0.92)._win_bonus(5.0, "up", 0.7, 120.0)[0] == 3.0
    assert _desk(model=0.08)._win_bonus(5.0, "down", 0.7, 120.0)[0] == 3.0   # Down: raw confidence 92%
    assert _desk(model=0.97)._win_bonus(5.0, "up", 0.7, 250.0)[0] == 5.0      # 95%+ untouched


def test_halving_after_nine_percent():
    assert _desk(model=0.87, booked=27.0)._win_bonus(3.0, "up", 0.7, 120.0)[0] == 4.0
    assert _desk(model=0.92, booked=40.0)._win_bonus(5.0, "up", 0.7, 120.0)[0] == 1.5
    assert _desk(model=0.97, booked=40.0)._win_bonus(5.0, "up", 0.7, 250.0)[0] == 2.5
    assert _desk(model=0.87, booked=26.0)._win_bonus(3.0, "up", 0.7, 120.0)[0] == 8.0      # not yet 9%
    assert _desk(model=0.87, booked=None)._win_bonus(3.0, "up", 0.7, 120.0)[0] == 8.0      # unreadable: no halving
    assert _desk(model=0.87, mode="paper", booked=40.0)._win_bonus(3.0, "up", 0.7, 120.0)[0] == 8.0  # live only


def test_other_desks_untouched():
    for a in ("eth", "sol", "xrp", "gold", "silver", "btc15"):
        d = _desk(asset=a, model=0.87, booked=40.0)
        assert d._win_bonus(1.0, "up", 0.5, 120.0)[0] <= 1.0 + 5.0 and d._win_bonus(1.0, "up", 0.5, 120.0)[0] != 8.0
