"""Logging-only diagnostic (2026-11-30): which way of computing the window close matches the venue's own answer?

Pure arithmetic on the one-second index prints the desk already holds. It never trades, sizes or changes any rule; the desk calls it
inside a try/except and only writes one log line (CLOSEPROBE ...) so the variants can be compared with the venue later.
"""

from __future__ import annotations

from typing import Dict, Optional


def _avg(px: Dict[int, float], lo: int, hi: int, fill: bool = False) -> Optional[float]:
    vals, last = [], None
    for t in range(lo, hi + 1):
        if t in px:
            last = px[t]
            vals.append(last)
        elif fill and last is not None:
            vals.append(last)
    return sum(vals) / len(vals) if vals else None


def _last(px: Dict[int, float], hi: int) -> Optional[float]:
    for t in range(hi, hi - 30, -1):
        if t in px:
            return px[t]
    return None


def variants(px: Dict[int, float], end: int) -> Dict[str, Optional[float]]:
    """A current (end-60..end-1), B (end-59..end), C (end-60..end), D last print <= end-1, E last print <= end,
    F like A with missing seconds carried forward."""
    return {"A": _avg(px, end - 60, end - 1), "B": _avg(px, end - 59, end), "C": _avg(px, end - 60, end),
            "D": _last(px, end - 1), "E": _last(px, end), "F": _avg(px, end - 60, end - 1, fill=True)}


def line(slug: str, px: Dict[int, float], end: int, beat: float, venue_up: bool) -> str:
    """One log line: each variant's gap to the strike in basis points, its Up/Down call, and whether it matches the venue."""
    parts = []
    for k, v in variants(px, int(end)).items():
        if v is None:
            parts.append(f"{k}=na")
            continue
        up = round(v, 6) >= round(beat, 6)
        parts.append(f"{k}={(v - beat) / beat * 1e4:+.2f}bp/{'U' if up else 'D'}/{'ok' if up == venue_up else 'MISS'}")
    n = sum(1 for t in range(int(end) - 60, int(end)) if t in px)
    return f"CLOSEPROBE {slug} venue={'UP' if venue_up else 'DOWN'} prints={n}/60 " + " ".join(parts)
