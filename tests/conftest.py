"""여러 테스트가 함께 쓰는 가짜 자료. 기본값은 모든 거래 자격을 통과한다. 표의 값을 직접 바꿔 쓴다."""
import pandas as pd

from bt.finance import FINANCE
from bt.panel import Panel


def make_panel(days=300, codes=("A0", "B0")) -> Panel:
    """2022-01-03부터 평일마다 값이 똑같은 표. 이름은 종목코드와 같다."""
    index = pd.bdate_range("2022-01-03", periods=days, name="date")

    def table(value):
        return pd.DataFrame(value, index=index, columns=pd.Index(codes, name="code"))

    prices = {name: table(10_000.0) for name in ("open", "high", "low", "close", "raw_close")}
    return Panel(**prices, volume=table(1_000_000.0), turnover=table(1e10), marcap=table(1e12),
                 sector=table("화학").astype(object), name=pd.DataFrame([list(codes)] * days, index, table(0).columns, dtype=object),
                 kospi=pd.Series(2_500.0, index=index, name="close"))


def make_fin(panel) -> pd.DataFrame:
    """분기마다 결산 45일 뒤에 공개되는 재무 지표. 표의 모든 날짜에 유효한 줄이 있다."""
    ends = pd.date_range(panel.close.index[0] - pd.DateOffset(years=1), panel.close.index[-1], freq="QE")
    fin = pd.DataFrame([(code, end) for code in panel.close.columns for end in ends], columns=["code", "period_end"])
    fin["first_pub"] = fin["usable_after"] = fin.period_end + pd.Timedelta(days=45)
    fin[FINANCE[:-1]] = 0.1
    return fin.assign(net_income=1e11, op_income=1e11, equity=1e12, interest_source="int_expense", corrected=False)


def make_audit(panel) -> pd.DataFrame:
    """해마다 3월 20일에 접수된 전년도 사업보고서의 적정 의견."""
    first, last = panel.close.index[0].year, panel.close.index[-1].year
    return pd.DataFrame([(code, year, "적정", f"{year + 1}0320000001", "api")
                         for code in panel.close.columns for year in range(first - 2, last)],
                        columns=["code", "year", "opinion", "rcept_no", "source"])


def make_company(panel) -> pd.DataFrame:
    return pd.DataFrame({"code": panel.close.columns, "corp_code": "00000000", "acc_mt": "12"})
