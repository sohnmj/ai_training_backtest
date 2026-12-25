from bt.config import BASELINE, grid_stage1, load_rules


def test_grid():
    g = grid_stage1()
    assert len(g) == len(set(g)) == 24 and BASELINE in g
    assert all(abs(sum(p.weights) - 100) < 1e-9 for p in g)


def test_rules():
    r = load_rules()
    assert r["trade_risk"] == 0.0075 and r["max_stop_distance"] == 0.08
    assert r["corr_days"] == 60 and r["corr_limit"] == 0.7


def test_rules_from_other_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert load_rules()["start_cash"] == 100_000_000
