"""기획서 규칙 점검용. Python 3.10+ 표준 라이브러리만 사용.
python feasibility_check.py
네트워크, 거래 API, LLM을 호출하지 않는다. 모의 응답과 가상 가격을 쓴다.
손익 백테스트나 실제 자동매매 프로그램이 아니다.
"""
from statistics import mean
from fractions import Fraction
from datetime import date
import json

passed=0
def check(name, result, expected):
    global passed
    if result!=expected:
        raise AssertionError((name,result,expected))
    passed+=1
    print(f"[OK] {name} = {result}")

def signal(close,vol):
    def ma(n,ago=0):
        end=len(close)-ago
        return mean(close[end-n:end])
    p=close[-1]
    entry=(min(p,ma(60))>ma(200)>ma(200,20)
           and close[-2]<=ma(20,1) and p>ma(20)
           and vol[-1]>mean(vol[-21:-1]))
    return entry, p<ma(60), entry and p>ma(60)

# 250개 가상 일봉. 장기 추세는 상승하되 최근 20일은 조정된 경우
series=[40000]*190+[55000]*40+[48000]*19
check("기존 진입, 기존 청산, 60일선 초과 조건 추가 후 진입",
      signal(series+[50000],[100]*249+[130]),(True,True,False))
check("실제 반등 조건을 갖춘 가상 입력",signal(series+[54000],[100]*249+[130]),(True,False,True))

def utility_target(gamma,prob):
    def score(i):
        w=i/10
        def u(r):
            return ((1+w*r)**(1-gamma)-1)/(1-gamma)
        return prob*u(.08)+(1-prob)*u(-.06)
    return max(range(11),key=score)*10

check("위험기피계수 2,3,5의 주식 목표(%)",[utility_target(g,.5) for g in [2,3,5]],[100,70,40])
check("상승 확률 48,50,52%의 주식 목표(%)",[utility_target(3,p) for p in [.48,.50,.52]],[50,70,90])

def quantity(target,remaining_risk,stop=4000):
    # 가상 신규 종목. 업종 상한과 현금은 여유가 있고 수수료와 미끄러짐은 제외.
    price=50000
    max_weight=min(Fraction(target,100),Fraction(15,20),Fraction(5,6))
    slot=100_000_000*max_weight/10
    return min(slot//price,500000//stop,max(0,remaining_risk)//stop)

check("한도 여유 및 잔여 25만원, 계수 5의 가상 주문량",
      [quantity(70,3000000),quantity(70,250000),quantity(40,3000000)],[125,62,80])
def allocation(n,loss_limit,gamma=3,stop=4000):
    target=utility_target(gamma,.50)
    left=loss_limit
    qs=[]
    for i in range(n):
        q=quantity(target,left,stop)
        qs.append(q)
        left-=q*stop
    return qs,100*(sum(qs)*50000)/100_000_000
check("같은 가격·손절폭 10종목 순차 배정(서로 다른 업종)",allocation(10,3000000),([125]*6+[0]*4,37.5))
check("같은 가격·손절폭 후보 5개",allocation(5,3000000),([125]*5,31.25))
check("계좌 한도 5% 비교안",allocation(10,5000000),([125]*10,62.5))
for loss,values in [(2000,[75,70,40]),(3000,[50,50,40]),(4000,[37.5]*3)]:
    rows=[allocation(10,3000000,g,loss) for g in [2,3,5]]
    check(f"동일한 {loss/500:.0f}% 손절폭에서 계수 2,3,5별 총 주식 비중(%)",
          [w for q,w in rows],values)
    print("   계수별 매수 종목 수", [sum(x>0 for x in q) for q,w in rows])
# 위험 한도 안의 목표를 먼저 동일 배분한 경우와 순차 배정 비교
check("10종목 위험 예산 균등 배분 시 예시 수량",min(140,125,(3000000//10)//4000),75)
check("10종목 균등 배분 시 주식 비중(%)",75*50000*10/100000000*100,37.5)

# 원문 필드 및 LLM 결과를 모두 가상으로 넣어 코드의 차단 규칙만 점검한다.
# 사건의 의미 자체가 맞는지, 모델이 이를 정확하게 추출하는지는 평가하지 않는다.
source={"ref":"CASE-01","text":"두 회사는 180억 원 규모의 계약을 해지했다.","amount":180,"sales":1000}
sample={"ref":"CASE-01","quote":"계약을 해지했다","event":"termination","amount":180}
def validate(raw):
    try:
        e=json.loads(raw)
        if not isinstance(e,dict) or set(e)!=set(sample):return "hold"
        if e["ref"]!=source["ref"] or not e["quote"] or e["quote"] not in source["text"]:return "hold"
        if e["event"]!="termination" or e["amount"]!=source["amount"]:return "hold"
        return "block" if e["amount"]*10>=source["sales"] else "next_check"
    except (ValueError,KeyError,TypeError):
        return "hold"

check("매출 18% 유효 해지 가상 응답",validate(json.dumps(sample)),"block")
for name,raw in [("응답 없음",None),("JSON 오류","{"),("가짜 인용",json.dumps(dict(sample,quote="해지 철회"))),
                 ("금액 오류",json.dumps(dict(sample,amount=18))),("주문 지시 필드 추가",json.dumps(dict(sample,order=1000)))]:
    check(name,validate(raw),"hold")
def next_action(acknowledged,filled,open_qty,price):
    if not acknowledged or filled+open_qty!=125:return "reconcile"
    if price<=46000 and filled>0:
        return "cancel_pending_then_check_sellable" if open_qty else "exit"
    return "wait" if open_qty else "filled"
check("125주 중 70주 체결·55주 대기",next_action(True,70,55,50000),"wait")
check("주문 응답 누락 시 재전송 대신 대조",next_action(False,0,0,50000),"reconcile")
check("일부 체결 후 손절 시 대기 취소 후 수량 확인",next_action(True,70,55,45000),"cancel_pending_then_check_sellable")
check("전량 체결 후 손절은 모델 호출 없이 판단",next_action(True,125,0,46000),"exit")
print(f"{passed} checks passed. 2027-02-13/14 weekdays (Mon=1):", date(2027,2,13).isoweekday(),date(2027,2,14).isoweekday())
