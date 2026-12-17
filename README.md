# 김해공항 운항 지연·혼잡 분석

데이터분석(Orange3·Python) 기말 대체과제. 가상 직군: 한국공항공사 김해공항 운영기획부 데이터분석 담당자.

공공 API 6개를 GitHub Actions로 자동 수집해 ① 출발 지연 예측 모델 ② 공항 내 소요시간 예측 모델을 만들고,
승객용 도착시간 계산기와 공사용 대시보드를 정적 웹으로 제공한다.

- **웹사이트**: https://gimhae-airport-analysis.pages.dev (Cloudflare Pages, `web/` 폴더가 바뀌어 push되면 자동 배포)
- **최종 보고서**: [docs/final_report.md](docs/final_report.md)
- **핵심 수치 요약**: [docs/key_numbers.md](docs/key_numbers.md)
- 결정 기록(기준값·출처): [docs/decisions.md](docs/decisions.md) · 전처리 규칙: [docs/preprocessing_rules.md](docs/preprocessing_rules.md)
- Orange3 재현 방법: [docs/orange_workflow.md](docs/orange_workflow.md)
- 기획 프롬프트·체크리스트: [김해공항_ClaudeCode_프롬프트.md](김해공항_ClaudeCode_프롬프트.md)

## 골든서클
- **Why**: 승객은 공항에 언제 도착해야 할지 모르고, 공사는 혼잡 시간대 인력 배치 근거가 부족하다.
- **How**: 운항·탑승객·소요시간·날씨 데이터를 자동으로 모아, 운항 전에 알 수 있는 정보만으로 지연과 소요시간을 분석한다.
- **What**: 공항 도착시간 계산기(승객용), 지연·혼잡 대시보드와 인력 배치 제안(공사용).

## 데이터
| 데이터 | 출처 | 수집 |
|---|---|---|
| 실시간 항공기 운항정보 조회 GW | 한국공항공사 | 하루 2회, 최근 3일 다시 받기 (2026-11-09~) |
| 전국공항 시간대별 탑승승객 수 조회 GW | 한국공항공사 | 하루 2회 + 1년치 백필 (공사 사전 예상치) |
| 항공기 운항 스케줄 정보 GW | 한국공항공사 | 하루 2회 |
| 공항 소요시간 정보 GW / 공항 혼잡도 정보 GW | 한국공항공사 | 15분 간격 (2026-11-19~, 쓸 수 있는 값은 11-24~) |
| 지상(종관, ASOS) 시간자료 | 기상청 | 하루 2회 + 1년치 백필, 김해시(253)·부산(159) |
| 항공통계, 항공교통서비스 보고서 | 국토교통부 | 기준선 비교용 (수동) |

API 키는 저장소에 없다. 로컬은 `.env`, GitHub는 Secrets(`DATA_GO_KR_SERVICE_KEY`, `KMA_ASOS_SERVICE_KEY`)에만 둔다.

## 폴더
```
src/            수집(collect_*.py), 전처리(preprocess.py), 모델(model.py, process_model.py), 연쇄 지연(chain_delay.py), 당일 경보 검증(alert_check.py),
                웹 데이터(build_web_data.py), 보고서(build_report.py), 전체 재실행(run_all.py)
data/           flights.csv, passengers.csv, weather.csv, realtime/, processed/(모델 입력·Orange3용 .tab)
outputs/        model/(지연 모델), process_model/(소요시간 모델): 성능표·가중치·차트, chain/(연쇄 지연)
web/            정적 웹사이트 (Chart.js, data/*.json만 읽음)
docs/           보고서, 결정 기록, API 명세
.github/workflows/  collect.yml(하루 2회), realtime.yml(15분 간격, 스스로 이어 달리기), refresh.yml(수집 뒤 웹 데이터 자동 갱신)
```

## 실행
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python src/run_all.py        # 전처리 → 모델 2개 → 연쇄 지연 → 웹 데이터 → 보고서
cd web && python3 -m http.server 8765  # http://127.0.0.1:8765
```
수집 스크립트는 표준 라이브러리만 쓴다: `python3 src/collect_all.py`, `python3 src/collect_realtime.py` (`.env` 필요).

## 분석 기준
- 지연 = 실제 출발 − 예정 출발이 30분 초과(국내·국제 공통). API의 실제 시각이 이륙 기준이라 게이트 기준 15분은 쓸 수 없고, 국토부 구 기준(국내 30분·국제 60분)에서 국제선도 30분으로 통일했다.
- feature는 운항 전에 알 수 있는 값만 쓴다. 실제·변경 시각, 운항 상태는 누수라 뺐다.
- 학습·테스트는 날짜 순서로 나눈다(뒤 25% 날짜가 테스트).
- 하루 지연율이 평소 범위를 크게 벗어난 날은 "이상일"로 표시하고, 빼지 않은 값과 뺀 값을 함께 적는다.
- 기준값과 외부 사실의 출처는 보고서 3-10에 정리했고, 출처가 없는 값은 화면에 "임의 설정"·"가정값"으로 표시했다.
