import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_backtest as rb

u, idx, oh, fin = rb.load_data()
combos = [
    ("B0. 단순 이평선만 (점수X, 거래량X)", {"use_score": False, "vol_mode": "none"}),
    ("B1. 이평선+거래량 (점수X, 현행신호)", {"use_score": False, "vol_mode": "gt1_reconfirm"}),
    ("B2. 현행 11번 정량 65점 (기준안)", {"use_score": True, "min_score": 65, "vol_mode": "gt1_reconfirm", "fin_mode": "sector"}),
    ("조합1: 재무전체+흑자+재확인제거 (65점)", {"use_score": True, "min_score": 65, "vol_mode": "gt1_only", "fin_mode": "market", "require_op_profit": True}),
    ("조합2: 재무전체+흑자+재확인제거 (60점)", {"use_score": True, "min_score": 60, "vol_mode": "gt1_only", "fin_mode": "market", "require_op_profit": True}),
    ("조합3: 재무혼합+흑자+재확인제거 (65점)", {"use_score": True, "min_score": 65, "vol_mode": "gt1_only", "fin_mode": "hybrid", "require_op_profit": True}),
    ("조합4: 재무혼합+흑자+재확인제거 (60점)", {"use_score": True, "min_score": 60, "vol_mode": "gt1_only", "fin_mode": "hybrid", "require_op_profit": True}),
]

for pname, sd, ed, fyr in [("2026 (04.01~12.18)", "20260401", "20261218", 2025), ("2025 (04.01~12.30)", "20250401", "20251230", 2024)]:
    print(f"\n=== {pname} ===")
    pre = rb.precompute_period(u, idx, oh, fin, sd, ed, fyr)
    for name, cfg in combos:
        r = rb.run_strategy(pre, cfg)
        print(
            f"{name:<36} | 매수:{r['buys']:>3} | 무매수10d:{r['zero_10d']:>2} | "
            f"비중:{r['avg_w']:>4.1f}% | 수익률:{r['cum_ret']:>+6.2f}% | MDD:{r['mdd']:>6.2f}% | "
            f"승률:{r['win_rate']:>4.1f}% | Sharpe:{r['sharpe']:>5.2f}"
        )
