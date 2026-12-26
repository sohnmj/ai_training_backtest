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
    # 국면별 매매 시험
    halt_fix: bool = False    # 거래정지 중인 보유 종목은 상관계수 비교에서 뺀다
    modes: bool = False       # 시장 모드(공격·중립·방어)에 따라 문턱, 한도, 주문, 매도를 바꾼다
    groups: bool = False      # 경기 민감도와 규모에 따라 배점, 종목 한도, 매도를 바꾼다. modes와 함께 쓴다
    overheat: bool = False    # 과열된 종목과 업종은 사지 않고, 과열 종목은 20일선 이탈 첫날 판다


BASELINE = Params()
PREVIOUS = replace(BASELINE, far_stop=True, limit_up=True, ma60_twice=True)  # 추세추종 시험의 비교 기준 R
TREND = {name: replace(PREVIOUS, limit_up=False, account_risk=0.06, trend=True, trend_days=days)
         for name, days in {"A": 0, "B": 2, "C": 3, "D": 5}.items()}
HALT_FIXED = replace(PREVIOUS, halt_fix=True)  # 국면별 매매 시험의 비교 기준 R′
REGIME = {"R′": HALT_FIXED, "G1": replace(HALT_FIXED, modes=True), "G2": replace(HALT_FIXED, modes=True, groups=True),
          "G3": replace(HALT_FIXED, modes=True, groups=True, overheat=True)}
# 모드별로 바뀌는 문턱과 한도. 없는 값은 config.toml과 같고, 방어 모드에서는 사지 않는다
MODES = {"공격": {"cut": 60, "account_risk": 0.10, "name_limit": 0.25, "sector_limit": 0.50, "trade_risk": 0.015, "liquidity_limit": 0.002},
         "중립": {"cut": 65, "account_risk": 0.025},
         "방어": {}}
# 경기 민감도 그룹: 재무·추세·위험 배점과 거래소 업종. 표에 없는 업종은 혼합이다
GROUPS = {"민감(전기전자)": ((30, 40, 30), ["전기·전자"]),
          "민감(기타)": ((30, 30, 40), ["화학", "유통", "운송장비·부품", "금속", "기계·장비", "건설", "운송·창고", "섬유·의류", "비금속",
                                    "종이·목재", "기타제조", "광업"]),
          "방어": ((50, 20, 30), ["음식료·담배", "전기·가스", "통신"]),
          "혼합": ((40, 30, 30), [])}


def load_rules(path="config.toml") -> dict:
    # 상대 경로는 실행 위치가 아니라 저장소 루트 기준
    with open(ROOT / path, "rb") as f:
        return tomllib.load(f)


def grid_stage1() -> list[Params]:
    weights = [(40, 30, 30), (30, 40, 30), (35, 25, 40), (100 / 3,) * 3]
    return [Params(weights=w, cut=c) for w in weights for c in (50, 55, 60, 65, 70, 75)]
