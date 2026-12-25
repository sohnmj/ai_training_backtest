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


BASELINE = Params()


def load_rules(path="config.toml") -> dict:
    # 상대 경로는 실행 위치가 아니라 저장소 루트 기준
    with open(ROOT / path, "rb") as f:
        return tomllib.load(f)


def grid_stage1() -> list[Params]:
    weights = [(40, 30, 30), (30, 40, 30), (35, 25, 40), (100 / 3,) * 3]
    return [Params(weights=w, cut=c) for w in weights for c in (50, 55, 60, 65, 70, 75)]
