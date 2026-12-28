# 14차 현행 완화안과 116번 독립 검산

저장소 전체를 내려받아 루트에서 Python 3.11 이상으로 실행한다. 외부 주식 프로젝트, 네트워크, 패키지 설치는 필요 없다.

```console
python -I -B -X utf8 verify_116.py
```

체결률 100%·95% 각각 기존 강한 하락 87개 구간과 [정식 완화안](docs/14차_운용가이드/06_백테스트와_검증.md#soft-kospi) 674개 구간을 다시 계산한다. 정식안은 조정 J에서만 일반 인버스 상한 20%를 적용한다. 저장된 일별 잔고·주문·비용 후 수익률을 대조하고 불일치 시 중단한다. 기존 결과는 덮어쓰지 않는다.

116번 원본 모듈 5개는 `experiments/14차_종목변동성_ETF/offline116/종목자료/`에 고정했다. 마감선별은 일봉 재생에 필요한 검증만 제공한다. 저장된 후보·시장 관측과 일봉을 사용하며 09:05 호가는 시가로 대체한다. 실시간 수집이나 후보 원천자료 재생성은 포함하지 않는다. 아래 B안은 이전 기준이다.

# 14차 결합② · 눌림 전환 B안 재현

[14차 운용 목차](docs/14차_운용가이드/README.md#plan) · [운용 항목](docs/14차_운용가이드/README.md#check) · [상세 투자흐름도](docs/14_상세_투자흐름도.md) · [B안 사전 검산](docs/14차_운용가이드/06_백테스트와_검증.md#strong-risk-study)

## 처음 실행하기

```sh
git clone https://github.com/sohnmj/ai_training_backtest.git
cd ai_training_backtest
```

Python 3.12 권장(최소 3.11). 저장소를 복제하고 루트에서 아래 한 줄을 실행한다. 외부 폴더, API 키, 패키지 설치가 필요 없다. 실주문을 전송하지 않는다.

```sh
python -X utf8 run_plan14.py
```

Windows에서는 python 대신 py -3.12, macOS·Linux에서는 python3도 가능하다. 입력 검사를 위해 -O 옵션은 사용하지 않는다.

## 결과 확인

- 성공 시 `PASS: 3190 windows and 10 summary rows match the reference.`가 출력된다.
- 결과는 `results/runs/plan14_B/`에 저장된다. 재실행 시 이 폴더의 계산 결과만 갱신한다. [기준 요약표](results/current/14차_결합2_눌림전환4종/summary.csv)와 [구간 원표](results/current/14차_결합2_눌림전환4종/windows.csv)는 보존한다.
- 전환 전 기준(base)·A·B·C·D × 주문 수량 체결률 95%·100% × 공통 시작일 319개를 검산한다. B95와 B100이 전환 B안이다. 2026년 연속 운용 수익률은 각각 32.71%, 38.34%이고 두 기간 연결 수익률은 89.87%, 91.42%다. 비금융주 일봉 가정이며 실제 체결 실적이 아니다.
- `plan14_engine/`에 기존 엔진과 종목·지수·일봉·재무 JSON 4개를 보관한다. 기존 검산의 SHA-256을 대조하므로 줄바꿈을 포함해 원본을 유지한다.
- 별도 횡보 A60 실험의 수급 자료 위치는 `PLAN14_FLOW_DIR`로 지정할 수 있다. 기본 경로는 `data/flows`다.

## 폴더 구성과 검산 기록

| 경로 | 용도 |
|---|---|
| [experiments](experiments/) | 결과 폴더와 이름이 같은 실험별 실행 코드. 개별 실험은 루트에서 PYTHONPATH를 src로 지정해 실행한다. 일부 실험은 기존 결과를 갱신하므로 B안 검산에는 루트의 run_plan14.py를 쓴다. |
| [results/current](results/current/) | 채택한 B안과 동일 조건 대조군의 기준 원장 |
| [results/comparisons](results/comparisons/) | 전략·조건별 비교 26건 |
| [results/diagnostics](results/diagnostics/) | 체결 차이와 급등 구간 등 원인 분석 7건 |
| [results/archive](results/archive/) | 이전 보고서와 재검증 방지용 규칙 확인 기록. 실행 코드가 참조하므로 유지한다. |
| `results/runs/` | 로컬 재실행 결과. Git 추적 제외 |

폴더 재배치 전후 원장과 설정 등 123개 파일의 SHA-256이 일치했다. 14차 B안 검산에서 319개 시작일 × 10개 조건의 3,190개 구간과 요약 10행을 대조했다. 재생성된 windows, summary, daily, annual_entries, needed CSV 5개 모두 기준 파일과 바이트 단위로 일치했다. 다른 실험은 보관 자료의 동일성을 확인했다.

## CODEX 백테스트 통합

`plan14_engine/`을 14차 검산의 기준 위치로 쓴다. 기존 CODEX 검산의 [실행 엔진](plan14_engine/run_backtest.py)과 [종목·시세·재무 입력](plan14_engine/cache/)은 원본과 SHA-256이 일치한다. [기본 검산 결과](plan14_engine/cache/backtest_results.json)는 CODEX 보관본과 전략별 수치가 같다.

| 작업 | 저장소 루트에서 실행 | 입력 및 출력 |
|---|---|---|
| 초기 가상 규칙 점검 | `python -B -X utf8 plan14_engine/feasibility_check.py` | 가상 종가 및 모의 응답으로 주문·차단 규칙 23개 확인 |
| 2025·2026년 초기 교차 검산 | `python -B -X utf8 plan14_engine/verify_combos.py` | 보관 JSON 입력으로 연도별 7개 조합을 계산해 콘솔에 표시 |
| 종목·시세·연간 재무 수집 | `python -B -X utf8 plan14_engine/fetch_data.py` | KIND와 네이버 금융 자료를 `data/plan14/`에 저장 |
| 지수·일봉 재수집 | `python -B -X utf8 plan14_engine/fetch_ohlcv.py` | `data/plan14/universe.json`을 사용한다. 아직 없으면 보관 종목 목록을 읽고 수집한 시세만 `data/plan14/`에 저장한다. |

수집 스크립트를 실행할 때는 인터넷과 Python `requests`가 필요하다. `data/plan14/`는 Git에서 제외되며, 최신 수집본을 별도 실험에 쓴다. 위의 B안 재현과 초기 교차 검산은 `plan14_engine/cache/`의 고정 입력을 읽는다. 수집기는 기존 비금융주 표본 방식으로 작성돼 있다.

## 운용서와 결과를 함께 읽는 법

운용 기준은 [단계별 투자운용서](docs/14차_운용가이드/README.md)에서 관리한다. 각 단계에 세부 규칙과 확인 항목 표가 함께 있다.

1. [상세 흐름도 주문 단계](docs/14_상세_투자흐름도.md#execution)에서 최초 진입 경로를 확인한다. 눌림에서 주도주로 전환하면 위험 0.9%, 합산 15%까지 한 번 보충한다. 처음부터 주도주였다면 위험 1.0%, 합산 20%까지 한 번 추가한다. 두 경로는 중복 적용하지 않는다.
2. [요약표](results/current/14차_결합2_눌림전환4종/summary.csv)의 arm 열에서 B95와 B100을 각각 base95, base100과 비교한다. avg는 8일 평균 수익률, worst는 최악 낙폭의 크기, hit5·hit10은 종료 수익률 달성 횟수, linked는 두 기간 연결 수익률이다.
3. [운용 항목](docs/14차_운용가이드/README.md#check)에서 본선용 심사와 일봉 검산 범위를 구분한다. 실제 09시 05분 호가, 금융주 심사, 기업별 추가 충격과 LLM 판독 등은 이 실행으로 검증되지 않는다.
