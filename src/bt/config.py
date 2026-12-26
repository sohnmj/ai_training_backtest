import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Params:  # 실험마다 바뀌는 값. dict 키로 쓴다
    weights: tuple[float, float, float] = (40, 30, 30)  # 재무, 추세, 위험
    cut: float = 60
    min_marcap: float = 3000e8
    account_risk: float = 0.025
    roundtrip_cost: float = 0.0033
    # 규칙 변경 시험. 모두 끄면 기준안이다
    far_stop: bool = False    # ① 손절 거리가 8%를 넘어도 산다
    limit_up: bool = False    # ② 지정가 = 판단일 종가 × 1.01을 호가 단위로 내린 값
    ma60_twice: bool = False  # ③ 60일선 이탈이 2거래일 연속일 때 판다
    # 추세추종 시험
    trend: bool = False       # A: 갭과 상관없이 시가에 산다. 종목 20%, 업종 40%. 강한 추세는 60일선까지를 위험으로 본다
    trend_days: int = 0       # B~D: 강한 추세는 60일선 아래 연속 일수로만 판다. 0이면 A와 같다
    regime: bool = False      # E: 강한 추세에 시장과 업종에 따른 매도를 더한다


BASELINE = Params()
PREVIOUS = replace(BASELINE, far_stop=True, limit_up=True, ma60_twice=True)  # 추세추종 시험의 비교 기준 R
TREND = {name: replace(PREVIOUS, limit_up=False, account_risk=0.06, trend=True, trend_days=days)
         for name, days in {"A": 0, "B": 2, "C": 3, "D": 5}.items()}


def load_rules(path="config.toml") -> dict:
    # 상대 경로는 실행 위치가 아니라 저장소 루트 기준
    with open(ROOT / path, "rb") as f:
        return tomllib.load(f)


def grid_stage1() -> list[Params]:
    weights = [(40, 30, 30), (30, 40, 30), (35, 25, 40), (100 / 3,) * 3]
    return [Params(weights=w, cut=c) for w in weights for c in (50, 55, 60, 65, 70, 75)]
