import datetime as dt
from openjarvis.server.crew import desk


def test_floor_is_nov14_la_midnight():
    assert desk.D30_FLOOR == dt.datetime(2026, 11, 14, 8, 0, tzinfo=dt.timezone.utc)


def test_window_start_floor_then_rolling():
    f = lambda now: max(now - dt.timedelta(days=30), desk.D30_FLOOR)
    assert f(dt.datetime(2026, 11, 30, tzinfo=dt.timezone.utc)) == desk.D30_FLOOR
    late = dt.datetime(2027, 1, 15, tzinfo=dt.timezone.utc)
    assert f(late) == late - dt.timedelta(days=30)
