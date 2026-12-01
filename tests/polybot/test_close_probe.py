from openjarvis.polybot import close_probe as cp


def test_variants_and_line():
    px = {t: 100.0 for t in range(940, 1000)}
    px[1000] = 110.0
    v = cp.variants(px, 1000)
    assert v["A"] == 100.0 and v["E"] == 110.0 and v["D"] == 100.0 and v["B"] > 100.0
    out = cp.line("s", px, 1000, 100.0, True)
    assert out.startswith("CLOSEPROBE s venue=UP prints=60/60") and "A=+0.00bp/U/ok" in out


def test_gaps_and_empty_never_raise():
    assert cp.line("s", {}, 1000, 100.0, False).count("=na") == 6
    px = {t: 100.0 for t in range(940, 960)}
    assert cp.variants(px, 1000)["F"] is not None
