import tomllib
from dataclasses import dataclass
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


BASELINE = Params()


def load_rules(path="config.toml") -> dict:
    # 상대 경로는 실행 위치가 아니라 저장소 루트 기준
    with open(ROOT / path, "rb") as f:
        return tomllib.load(f)


def grid_stage1() -> list[Params]:
    weights = [(40, 30, 30), (30, 40, 30), (35, 25, 40), (100 / 3,) * 3]
    return [Params(weights=w, cut=c) for w in weights for c in (50, 55, 60, 65, 70, 75)]
