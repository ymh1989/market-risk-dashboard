---
title: 통합 리스크 모니터링 대시보드
sdk: static
app_file: index.html
---

# 통합 리스크 모니터링 대시보드

시장리스크와 ELS 발행·헤지 환경을 함께 점검하는 정적 대시보드입니다. 시장 종합점수에 반영되는 18개 가중지표와 연구용 관찰지표 8개, 스트레스 사례, KOSPI ML risk-off 신호, SPX·SX5E·NKY·HSCEI·KOSPI200 ELS 리스크를 한 화면에서 확인할 수 있습니다. 별도 프런트엔드 빌드 도구 없이 `index.html`, `src/*`, `data/*.json`으로 실행됩니다.

운영 페이지: [https://ymh1989.github.io/market-risk-dashboard/](https://ymh1989.github.io/market-risk-dashboard/)

## 실행

```bash
make serve
```

브라우저에서 `http://localhost:5173`을 열면 됩니다.

## 테스트

```bash
make test
pytest -q
node --test tests/dashboard_ui.test.cjs
```

`make test`는 대시보드 데이터 스키마, 시장리스크 점수 계산과 화면용 산출물 존재 여부를 확인합니다. `pytest -q`는 ML feature·target 정렬, 미래정보 누수 방지, walk-forward 분할, 전처리 학습 범위와 재현성을 검증합니다.

Node.js 18 이상에서 실행하는 화면 회귀검사는 누락값 정렬, 점수 미산출 메모리 카드, 게시 실행번호 혼합 시 재시도·중단, 요청 시간 제한을 확인합니다. 별도 npm 패키지는 필요하지 않습니다.

## 화면 설계 원칙

대시보드는 현재 상태와 의사결정에 필요한 지표를 먼저 배치하고, 백테스트와 과거 스트레스 사례는 각 화면의 하단에 둡니다. 관련 정보는 불필요한 중첩 테두리보다 여백과 정렬로 묶고, 상태색에는 항상 등급·방향 텍스트를 함께 표시합니다. 긴 설명은 서술형 문단보다 항목·값 또는 짧은 목록으로 표시하며, 한국어 단어가 문장 중간에서 갈라지지 않도록 문맥 단위 줄바꿈을 적용합니다. 본문은 왼쪽 정렬과 1.5배 이상의 행간을 사용하며, 글꼴 굵기는 일반과 굵게 두 단계로 제한합니다. 키보드 포커스, 밝은·어두운 테마 대비와 모션 감소 설정도 동일한 화면 구조에서 지원합니다.

## 시장 이슈 레이더

- 통합 요약: 위험 우선 3개 이슈, 클릭 시 시장리스크 상세로 이동
- 시장리스크: 프랑스·유럽 재정, 금리, 에너지, 달러 조달, 국내 수급, 반도체 6개 관찰 이슈
- 뉴스 동향 / 기존 카드의 위험 수준 / 원자료의 최근 방향을 분리 표시
- 상세: 공개 보도 링크, 점검 경로, 원자료 수준·1D·1W·보관 기사 첫 보도 전 대비 변화
- 공통 차트 기간·커서, 상단 고정·필터·정렬, 오프라인 HTML 지원
- 기존 점수·가중치 변경 없음. 사내 뉴스 전문 미게시, 공개 RSS 제목·링크만 사용
- 로컬 Qwen 모델로 기사 관련성·우선 점검 근거 선별. 수치·판독 방향은 코드가 계산하고, 모델 장애 시 키워드 방식 유지
- 별도 `시장 이슈` 탭에서 활성·관찰·보관 관리. 신규·전환 후보는 개인 Telegram 승인 후 게시. [인증·상태 기준·설치](docs/issue-review-workflow.md)
- 기존 이슈의 후속 보도: 24시간 내 독립 출처 3곳 이상 확인과 공개 판독 ‘경계·악화’가 겹치면 개인방에만 안내. 이슈별 하루 1회 이내, 직전 상태 변화 알림과 중복 제외
- 정기 배치에 포함. 수동 갱신 `make update-issue-radar`, 보관 기사만 사용 `python3 scripts/update_issue_radar.py --offline`
- 설정: `config/market_issues.json` / [데이터·판독·제약 상세](docs/market-issue-radar.md)

## 시장리스크 데이터 갱신

```bash
make update-m7-credit-proxy
make update-kb-market-funds
make update-market-risk
make backtest-market-risk
make analyze-stress-episodes
make export-els-index-risk
```

이 명령들은 Yahoo Finance, Naver Finance 주식·시장지표 엔드포인트, FRED, 금융투자협회 FreeSIS와 KB증권 OpenAPI에서 데이터를 받아 시장리스크 점수, 감사용 스냅샷, 최근 시계열, 백테스트, 과거 스트레스 사례와 ELS 기초지수별 리스크를 갱신합니다. 현재 모델은 한국 시장지표, 수급·거래량, 국내 증시주변자금, 글로벌 크레딧·위험선호, 미국 신용스프레드·금융여건, 운임·원자재·국제환율, AI 반도체 및 빅테크 AI 수요 지표를 함께 사용합니다.

FRED 계열은 `.env`의 `FRED_API_KEY`가 있으면 공식 `fred/series/observations` JSON API를 우선 사용합니다. 키가 없거나 API가 실패하면 FRED 공개 CSV, 로컬 저장 캐시 순서로 대체하며 API 키는 로그와 산출물에 기록하지 않습니다.

ML 장기 원자료 `data/raw/market_data.csv`도 증분 원장으로 관리합니다. 최초 실행만 설정 시작일인 1996년부터 적재하고, 이후 자동 갱신은 마지막 관측일보다 14일 앞에서 Yahoo·Naver·FRED를 다시 조회해 수정값과 신규 날짜만 병합합니다. `--range` 또는 `--start/--end`를 직접 지정한 수동 실행은 요청한 범위를 그대로 조회합니다. 저장은 임시 파일을 완성한 뒤 교체해 실행 중단 시 기존 원장을 보호합니다.

```bash
python3 scripts/update_market_risk.py --check-fred-api
```

위 점검은 `DGS2` 최근 관측치만 조회하며 대시보드 파일을 변경하지 않습니다.

- 한국 시장: KOSPI, KOSDAQ, USD/KRW
- 글로벌 스트레스: VIX, 미국 10년 금리 proxy
- 외국인소진율: 삼성전자, SK하이닉스, 한미반도체. 거래량은 KODEX 200·KODEX 레버리지를 포함한 5종목
- 거래량 압력(7%): 장중에는 최근 60거래일 중 5종목 모두 유효한 같은 시각의 누적량 평균 대비 괴리율을 기존 일별 분포로 환산. 20일 미만·개장 직후·특별 거래일에는 직전 마감점수 유지(게시 이력이 없으면 직전 일봉 재계산). 장 마감은 기존 60일 평균 기준
- 종합점수·가중카드 1D: 직전 국내 거래일 마감 게시본의 점수·기여도와 비교. Git 이력이 없거나 가중 구성이 다르면 재계산 시계열 사용. 3D·1W·1M 및 연구용 시계열은 기존 산식 유지
- AI 반도체 공급망: SOX, NVIDIA, TSMC ADR, Broadcom, AMD, Micron, ASML, 삼성전자, SK하이닉스, 한미반도체, DB하이텍, 리노공업
- 빅테크 AI 수요: Apple, Microsoft, Alphabet, Meta, Amazon의 가격 스트레스와 메모리 공급사 대비 수익률 격차
- 단일종목 레버리지: 삼성전자·SK하이닉스의 KOSPI 대비 상대 변동성과 단기 가격 스트레스
- 글로벌 proxy: HYG/LQD 신용스프레드 proxy, EEM 신흥국 위험선호 proxy
- 교차자산 전이: SCFI·BDTI 비용압력과 BDI 실물수요의 괴리, 브렌트유의 원화 환산 비용, USD/CNY·철광석을 결합한 중국 경기 압력
- 보조 원자재: 구리/금 상대가격을 중국 경기 카드의 상세값으로 제공하되 별도 점수는 부여하지 않습니다.
- 연구 관찰카드: 국내 신용·예탁금, 엔 캐리, 한미·미일 금리차, 옵션 기간구조, 미국 증시 폭, 광의 재인플레이션, M7 신용, 원유 가격차 등. 관찰카드는 가중치 0으로 종합점수·위험군 점수·고위험 지표 수에서 제외합니다.

### 브렌트유-WTI 스프레드

- [브렌트유 선물(BZ=F)](https://finance.yahoo.com/quote/BZ%3DF/history/)에서 [WTI 선물(CL=F)](https://finance.yahoo.com/quote/CL%3DF/history/)을 뺀 값(달러/배럴). 뉴욕 시간 17시 이전에는 당일 일봉을 제외하고, 두 종가가 있는 날만 비교합니다. 방향성의 네이버 브렌트유와는 거래 상품·월물 전환 시점이 다를 수 있습니다.
- 공통 종가 120개부터 기존 혼합 정규화 적용: 수준 55%(최대 504개) + 20개 관측 전 대비 양의 확대폭 45%(최대 252개). 1·5·20일 변화는 점수가 아닌 실제 가격차의 증감입니다.
- 장중 잠정값은 두 시세 모두 직접 조회되고 같은 거래일·최근 1시간 이내·시차 10분 이내일 때만 별도 표시합니다. 점수에는 넣지 않습니다.
- 미국 수출항·운송 차질과 함께 볼 신호입니다. 해외 공급 부족과 월물 교체도 가격차를 바꿀 수 있어 수출 차질의 증거로 단정하지 않습니다.

## 국내 증시주변자금 관찰카드

`국내 레버리지·대기자금`은 두 공개·시장 집계 원천을 결합합니다. 개인 계좌 평가액·보유종목·예수금은 읽거나 게시하지 않습니다.

- 과거 원장: 금융투자협회 FreeSIS `증시자금추이(STATSCU0100000060)`와 `신용공여 잔고 추이(STATSCU0100000070)` 최근 5년 일별값
- 최신 보강: KB증권 OpenAPI `증시주변자금동향(최종일)(IVA10370)` 한 건
- 원천 우선순위: 같은 날짜의 예탁금·신용잔고·미수금·선물예수금은 백만원 단위 FreeSIS 값 우선
- 동일일 검증: KB 십억원 값을 백만원으로 환산한 뒤 절대 10억원 또는 상대 0.1% 이내일 때만 보강
- 증분 갱신: 최초 5년 백필, 이후 FreeSIS 마지막 관측일보다 14일 앞에서 수정값과 신규 날짜만 재조회
- 잔액·증감률 차트: `exchange_calendars`의 XKRX 거래일을 동일 간격으로 표시. 주말·휴장일만 압축하고, 미관측 거래일은 빈칸·선 끊김·툴팁 `미관측`으로 구분
- 표시용 달력은 `kb-market-funds.json`의 `tradingCalendar`에 보존. 확인 가능한 달력이 없거나 조회 범위를 덮지 못하면 기존 달력축 유지. 실제 관측일은 달력과 달라도 삭제하지 않음
- 1M/3M/YTD/1Y/3Y 조회 범위, 잔액·증감률·점수 계산은 기존 기준 유지. 해외자산·비트코인 등 다른 시계열은 달력축 유지

- 신용잔고/고객예탁금 45%: 대기자금 대비 레버리지 규모
- 신용잔고 일간 증감률 25%: 레버리지 유입·청산 속도
- 미수금/고객예탁금 20%: 단기 결제·반대매매 취약성
- 고객예탁금 일간 감소 10%: 현금 완충력 약화
- 보조값: MMF, 선물예수금, 회사채 BBB-AA 및 CP-CD 스프레드

FreeSIS 금액은 백만원을 기준 원장으로 보존하고 화면 호환용 십억원 값을 함께 생성합니다. 점수는 각 날짜까지의 자료만 사용하는 expanding 혼합 정규화로 다시 계산하므로 미래값을 사용하지 않습니다. OOS 하락 탐지력과 오경보율 개선이 확인되기 전까지 종합점수 가중치는 0입니다.

인증 없이 FreeSIS 원장만 갱신하려면 다음 명령을 사용합니다. GitHub Actions도 이 경로로 과거 원장과 최신 확정일을 갱신합니다.

```bash
PYTHONPATH=src python3 scripts/update_kb_market_funds.py --kofia-only --strict
```

키를 복사하지 않고 hobby 프로젝트의 환경파일을 함께 쓰려면 market-lab의 `.env`에 아래처럼 경로만 지정합니다.

```bash
KB_OPENAPI_ENV_FILE=/Users/minhyunyoo/projects/hobby/finance-engineering-telegram-bot/.env
```

금액 필드는 원천값과 시장 총액 대조에 따라 십억원 단위로 표시하되, 공식 응답 명세에 단위 표기가 없어 원천값도 함께 보존합니다. 비율 산식은 금액 단위에 영향을 받지 않습니다. 조회 실패 시 직전 검증값을 `stale-fallback`으로 표시하고 실제 관측일을 유지합니다.

## 시장 충격 분해

첫 화면의 `시장 충격 분해`는 종합점수를 변경하지 않고 급락의 성격을 해석하는 가중치 0 연구 보조층입니다.

- 가격 충격: 기존 `Crash Stress` 그룹 점수
- 수급·유동성 충격: 시장확산 부담 45%, KRX 직접 수급 30%, `Liquidity` 25%
- KRX 직접 수급: 외국인 45%, 기관 35%, 프로그램 20%의 5거래일 매도압력 분위수
- 시장확산 부담: 일간 확산도 35%, 5일 평균 45%, 20일 평균 20%를 위험 방향으로 변환
- 거시·신용 확인: 기존 `Macro` 그룹 점수
- 스트레스 가속도: 종합점수·Crash 그룹의 5일 변화와 Breadth 5일 평균 변화

가격 충격과 시장 내부 매도 확산이 함께 높고 거시 확인값이 상대적으로 낮으면 `수급성 오버슈팅 가능성`으로 표시합니다. 가격·수급·거시 부담이 동시에 높으면 `시스템 스트레스 주의`로 분류합니다. 이 판정은 원인 해석용이며 기존 종합점수, 6개 그룹 가중치와 경보단계를 바꾸지 않습니다. 직접 순매수 누락 시에만 기존 외국인 보유비중 `Flow` proxy를 대체값으로 사용하고 화면에 표시합니다.

## KOSPI 시장 내부강도

`시장 내부강도` 탭은 KRX의 KOSPI 전 종목 EOD 응답을 날짜별로 집계해 지수와 시장 참여 폭을 함께 표시합니다.

- 일간 확산도: `(상승 종목 수 - 하락 종목 수) / (상승 + 하락)`
- AD Line: 저장 시작일부터 일별 `상승 - 하락`을 누적
- 비교선: 일간 확산도 20일 평균, AD Line 20일 이동평균
- 직접 수급: 외국인·기관·프로그램 당일 및 5거래일 순매수 거래대금
- 수급 압력: 직전 최대 252거래일 내 5일 순매도 강도 분위수, 최소 60개 관측 필요
- 시각화: KOSPI·확산도, KOSPI·VKOSPI, AD Line·20일선, `1M/3M/YTD/1Y/3Y` 공통 범위와 날짜 커서
- 품질표시: 원천, 마지막 관측일, 최근 종목 수 범위, 실패일, VKOSPI 결합 여부

수집에는 `pykrx`를 사용합니다. KOSPI 전 종목·지수·투자자별 수급·프로그램 매매는 KRX 공개 통계로 조회하므로 계정 설정이 필요하지 않습니다. 18:30 확정치 검증에서 기준일 또는 필수 수급 값이 누락되면 게시하지 않습니다.

```bash
make update-kospi-breadth
```

증분 갱신은 기존 Parquet의 마지막 거래일 다음 날부터 필요한 날짜만 조회합니다. 프로그램 순매수 최초 적재는 KRX 호출 제한을 고려해 최근 80거래일로 제한합니다. 예약 작업은 07:30·12:30에는 직전 EOD, 15:35 이후에는 당일 EOD를 시도하며 KRX가 아직 당일 값을 제공하지 않으면 기존 최신일을 보존합니다.

VKOSPI는 증권플러스 `KOREA-O2901P` 공개 일봉을 500건 단위로 수집합니다. 최초에는 2009년부터 적재하고 이후에는 최근 10일을 중첩 조회해 수정값을 반영합니다. 원천 장애 시 직전 검증 캐시를 보존하고, 결측값을 임의 보간하지 않습니다. KOSPI200 HMM도 이 캐시를 우선 사용하며 연결 실패 시에만 기존 대체 경로로 내려갑니다.

AD Line 절대값은 데이터 저장 시작일에 따라 달라지므로 다른 시작점의 파일끼리 수준을 직접 비교하지 않습니다. 상세 산식과 sanity check는 [KOSPI Market Breadth 운영 가이드](docs/kospi_market_breadth.md)에 정리했습니다.


## M7 Credit Stress Proxy

`M7 Credit Stress Proxy`는 Magnificent 7의 실제 CDS를 추정하지 않습니다. 공개 가격과 금융시장 자료로 아래 변화를 표준화한 관찰지표입니다.

- M7 종목의 QQQ 대비 5일 고유손실
- 최약 구성종목의 QQQ 대비 5일 고유손실
- M7 구성종목의 60일 고점 대비 중간 낙폭
- IGIB·LQD의 IEF 대비 5일 금리중립 약세
- HYG의 LQD 대비 5일 상대약세
- OFR Financial Stress Index

각 구성요소는 당일까지의 최대 756거래일 안에서 rolling percentile로 0~100점화합니다. 최소 252개 관측치와 원래 가중치의 70% 이상이 확보될 때만 종합점수를 산출합니다.

```bash
PYTHONPATH=src python3 -m m7_credit_proxy.pipeline --backfill
PYTHONPATH=src python3 -m m7_credit_proxy.pipeline --update-latest
PYTHONPATH=src python3 -m m7_credit_proxy.pipeline --asof 2026-07-31
```

- 공개 산출물: `data/m7-credit-proxy.json`
- 로컬 시계열: `data/processed/m7_credit_proxy_daily.csv`
- 로컬 구성종목: `data/processed/m7_credit_members_latest.json`
- 로컬 품질현황: `data/quality/m7_credit_source_status.json`
- 원천 캐시: `data/raw/m7_credit_proxy/` · Git 제외

가격 수집은 Stooq 공개 CSV를 먼저 확인합니다. Stooq가 자동요청 검증 화면을 반환하면 현재 대시보드가 이미 사용하는 가격 수집 경로를 대체값으로 사용하고 품질을 `partial`로 표시합니다. OFR과 미국 국채금리는 정부 공식 CSV·XML을 사용합니다. SEC 재무 오버레이는 `.env`의 `SEC_USER_AGENT`가 설정된 경우에만 수집하며 일별 점수에는 포함하지 않습니다.

**본 지표는 CDS 스프레드가 아니며, 공개 시장자료를 이용해 산출한 상대적 신용 스트레스 프록시입니다.**

상세 산식과 운영 제한은 [M7 프록시 방법론](docs/m7_credit_proxy_methodology.md)에 정리했습니다.

시장 페이지의 `시장 의견 검증 일지`는 AI ROI, 지정학·물가, 금리, 옵션 헤지·디레버리징, 중국 메모리 CAPEX 가설을 관측 근거·판정·운영 조치로 나눕니다. 점수가 있는 일지는 구성 지표를 같은 내부 비중으로 날짜별 재합성한 스파크라인을 표시하며, 정보 버튼을 누르면 현재점수·내부 비중·기여점수를 확인할 수 있습니다. 일지 내부 비중은 시장 종합점수 가중치와 분리되며 모든 일지는 검증 단계에서 종합점수 가중치 0을 유지합니다. 전망의 방향을 점수에 선반영하지 않으며, 직접 일별 데이터가 없는 중국 메모리 상장·CAPEX는 별도 점수화를 보류하고 데이터 공백을 그대로 표시합니다.

점수는 최대 2년 히스토리 기준의 레벨, 20개 관측치 변화율, 20일 실현변동성, 252일 고점대비 낙폭을 세 방식으로 표준화한 뒤 가중평균합니다. 주간 SCFI는 4개 관측치 변화를 사용합니다. 첫째는 과거 분포 내 분위수 순위, 둘째는 `z = (현재값 - 평균) / 표준편차`를 정규분포 CDF로 0~100 변환한 값, 셋째는 median/MAD 기반 robust z-score 변환값입니다. 현재 모델은 분위수 40%, z-score 30%, robust z-score 30%로 섞습니다. 운영 환경에서는 동일한 스크립트 구조에서 Yahoo/Naver provider를 KRX, 한국은행 ECOS, 금융투자협회, 내부 외국인 수급/포지션 데이터 provider로 교체하면 됩니다.

지표는 Crash Stress, Overheating, Liquidity, Flow, Macro, AI Semi 하위 리스크 그룹으로 나뉘며, 각 지표와 그룹의 최종 점수 기여도를 함께 저장합니다. Macro 그룹에는 VIX·환율·금리 proxy, FRED 하이일드 OAS 기반 미국 신용스프레드, 미국 금융여건 긴축 압력과 함께 해상운임 비용 충격, 중국 경기·위안화 압력, 원화 환산 에너지 수입비용을 포함합니다. 서로 다른 휴장일과 주기를 가진 시계열은 해당 날짜까지 공개된 직전 값만 사용해 결합합니다. `make backtest-market-risk`는 최근 점수 시계열을 KOSPI 향후 20거래일 최대낙폭과 비교해 진단 결과를 저장하고, `make analyze-stress-episodes`는 과거 고점수 구간의 실제 낙폭과 주요 기여지표를 정리합니다.

홈페이지의 그룹 가중치 카드에는 한글 그룹명과 영문 약칭을 함께 표시합니다. 카드 위에 마우스를 올리거나 정보 버튼에 키보드 초점을 두면 `현재 점수 × 전체 모델 비중 = 종합점수 기여도`를 기여도 내림차순으로 볼 수 있습니다. 가중치가 0인 관찰 전용 지표는 별도로 구분합니다. 하단 개별 지표 카드에도 같은 색상과 그룹명을 표시해 그룹 점수와 구성 지표를 바로 연결합니다.

관찰카드는 최소 한 번의 시계열 안전 OOS 비교에서 기존 점수의 하락 탐지력이나 오경보율을 개선한 경우에만 운영 가중치에 편입합니다. 편입 시에는 전체 가중치를 늘리지 않고 기존 Macro 그룹 안에서 중복되는 환율·변동성·금융여건 비중을 재배분합니다.

갱신 시 `data/market-risk-timeseries.json`도 함께 생성됩니다. 이 파일은 각 시장리스크 지표의 최근 120개 관측치 기준 0~100 점수 흐름을 담고, 홈페이지의 지표 카드 안에서 작은 시계열 차트로 표시됩니다.

홈페이지의 `금리·환율·원자재·운임 방향성` 패널은 `data/naver-marketindex-history.json`을 읽어 미국·한국·일본 금리, 원/달러·USD/JPY·USD/CNY, 에너지·금속, 해상운임의 최근 약 3개월 흐름을 보여줍니다. 설정된 자산은 모두 개별 행에 표시하고, 지속성이 확인된 자산만 상단 요약에 올립니다. 금리는 전일·1주·1개월 변화를 bp로, 나머지 자산은 수익률로 표시하며, 최근 일간 10회 또는 주간 6회의 상승·하락 빈도로 방향 지속성을 판독합니다. 원/달러 상승은 원화 약세, USD/JPY 상승은 엔화 약세로 해석합니다.

각 시장지표는 확정 EOD 시계열과 상세 API의 최신값을 분리합니다. 차트의 과거 구간과 ML·백테스트 입력에는 확정 EOD만 사용하고, 상세 API의 관측일이 EOD보다 새로운 경우에만 방향성 패널의 현재값과 변화율에 잠정값을 사용합니다. 미국·한국 금리는 실시간, 일본 금리와 일부 해외 원자재는 제공처의 지연시간을 함께 표시하며, 원/달러는 하나은행 최신 고시값을 사용합니다. 당일 잠정 구간은 점선과 `상태 HH:MM KST · 잠정` 표식으로 구분합니다. 예약 작업은 전체 계산이 끝난 뒤 게시 직전에 최신값을 한 번 더 조회합니다.

## 로컬 예약 갱신

GitHub Actions의 `schedule` 트리거는 트래픽과 큐 상태에 따라 정해진 시각보다 늦게 실행될 수 있습니다. 정시성이 중요한 운영 갱신은 macOS `launchd`로 로컬 맥에서 실행하고, 결과 JSON만 `main`으로 push하는 방식을 기본으로 사용합니다.

먼저 `.env.example`을 `.env`로 복사하고 아래 값을 확인합니다.

```bash
LOCAL_MARKET_UPDATE_TIMES=07:30,09:00,10:00,11:00,12:00,13:00,14:00,15:00,15:35,18:30
LOCAL_MARKET_UPDATE_MONDAY_TIMES=09:00,10:00,11:00,12:00,13:00,14:00,15:00,15:35,18:30
LOCAL_MARKET_UPDATE_SATURDAY_TIMES=07:30
LOCAL_MARKET_UPDATE_FULL_TIMES=15:35
LOCAL_MARKET_UPDATE_LIVE_TIMES=09:00,10:00,11:00,12:00,13:00,14:00,15:00
LOCAL_MARKET_UPDATE_KRX_TIMES=18:30
LOCAL_MARKET_UPDATE_SCHEDULE_GRACE_MINUTES=10
LOCAL_MARKET_UPDATE_REMOTE=origin
LOCAL_MARKET_UPDATE_BRANCH=main
```

설치 명령은 아래와 같습니다.

```bash
make install-local-market-update
```

설치 후 LaunchAgent는 실제 예약 요일과 시각에만 스크립트를 실행합니다. 국내장 중에는 평일 `09:00`부터 `15:00`까지 매 정각 장중 갱신을 실행합니다. 장중 모드는 KOSPI·KOSDAQ과 금리·환율·원자재·비트코인 등 현재 시장값과 위험점수를 다시 계산하고, FreeSIS 예탁금·신용잔고를 재조회합니다. KRX Breadth·M7·ELS·HMM·ML·스트레스 이력은 직전 확정 산출물을 재사용합니다. 화~금 `07:30`은 미국·유럽장 EOD와 운영 모델 신호를 빠르게 갱신하고, 월요일 `07:30`은 토요일 전체 갱신과 같은 금요일 종가를 반복하므로 생략합니다. 평일 `15:35`는 KRX Breadth와 변경된 Walk-forward fold까지 반영합니다. 평일 `18:30`은 KRX가 오후 6시 이후 제공하는 외국인·기관·프로그램 당일 확정치만 증분 보강하며, ML·HMM·ELS와 다른 시장 원천은 재계산하지 않습니다. 토요일 `07:30`은 캐시를 비운 뒤 전체 OOS 백테스트를 다시 검증합니다. 일요일에는 실행하지 않습니다. 예약 직후 일시적인 시스템 지연은 기본 10분까지 같은 실행으로 인정합니다. 현재 작업 폴더에 README나 설정 파일 변경이 남아 있어도 예약 작업이 막히지 않도록, 스크립트는 `origin/main` 기준의 깨끗한 임시 worktree에서 데이터 갱신, 검증, JSON 커밋·푸시를 처리합니다.

- 장중 정각 갱신에는 FreeSIS 예탁금·신용잔고 증분 재조회도 포함합니다. KB 인증 조회와 대조는 기존 fast/full에서 유지합니다. 원천 요청당 10초·1회로 제한하며, 실패하면 기존 확정 원장과 기준일을 보존하고 `stale-fallback`을 표시합니다. 조회시각을 새로운 관측일로 바꾸지 않습니다.
- 직접 수급 매도압력은 외국인 45%·기관 35%·프로그램 20% 고정 가중합입니다. 당일 원자료·5거래일 누계·분위수 점수가 세 항목 모두 있을 때만 표시합니다. 결측 항목의 비중을 다른 항목에 넘기지 않습니다.
- 당일 수급 미완비 시 `당일 판독 대기`로 표시하고, 직전 완비 점수에는 별도 기준일과 `당일값 아님`을 붙입니다. 홈페이지 요약·충격 분해·오프라인 HTML에도 같은 완비 조건을 적용합니다. 기존 시장리스크 종합점수와 6개 그룹 가중치는 변경하지 않습니다.

특별 거래일 예약:

- `scripts/market_session_schedule.py`에 연도까지 확인한 예외만 등록
- 2026-11-19 수능일: 전체 갱신 `16:35`, KRX 확정치 재조회 `19:30`, 마감 뉴스·사진 `17:10`
- KRX 재조회는 원천 공표시각을 단정한 것이 아니라 기존 장 마감 후 대기 간격을 유지한 일정
- 정규 `.env` 시간은 유지; 다음 날 자동 복귀, 오전·미국장 준비 작업은 변경 없음
- 실행기·지연 감시·운영현황은 같은 날짜별 예외 사용; 장 마감 전 Breadth 당일 EOD 조회 방지
- LaunchAgent 재설치 시 특별일 기동 시각도 추가. 연도 조건은 실행기에서 재확인하므로 다음 해 같은 날짜에 재적용하지 않음
- 별도 운영 뉴스는 `run_session_news.py <기존 뉴스 스크립트> <기존 인자>`로 실행. 본문·인증정보 변경 없이 발송·사전 준비·사진 최신성 기준만 순연

KRX 확정치 작업의 기준일:

- `exchange-calendars`의 `XKRX` 달력으로 휴장일·주말을 제외한 최근 거래일 선택
- 실제 거래일 데이터가 없거나 수급값이 누락된 경우 실패 유지; 저장파일의 마지막 날짜로 임의 후퇴 금지
- 휴장일에도 직전 거래일의 확정치 완비성 확인; 운영현황에 휴장일과 실제 확인 기준일 구분
- 달력 패키지 누락·지원 범위 초과 시 명확한 오류; 임시 휴장 공지는 별도 점검 필요
- 날짜 확인 예: 2026-09-24~27은 추석 휴장으로 2026-09-23 사용 ([공식 월력요항](https://www.kasi.re.kr/kor/post/newsMaterial/32031))

```bash
# Breadth 전용 환경에 거래일 달력 설치
.venv-breadth/bin/python -m pip install 'exchange-calendars>=4.12,<5'

# 원천 조회 없이 기준 거래일 확인
.venv-breadth/bin/python scripts/verify_kospi_flow_final.py --date 2026-09-24 --resolve-date

# 당일 실패 기록이 있는 예약만 재시도; 기존 실패 기록은 별도 보존
bash scripts/run_local_market_update.sh --retry-scheduled-kst=18:30
```

재시도는 원래 예약 시각을 운영현황에 유지하며, 실제 게시 검증 성공 후에만 `.done`을 기록합니다. 완료된 예약·미래 시각·실패 기록이 없는 시각은 재실행하지 않습니다. 시장리스크 점수 산식과 ML·HMM 학습은 변경하지 않습니다.

GitHub fetch/push의 일시적 인증·통신 오류는 최대 3회 시도하며 3초·6초 간격을 둡니다. 계속 실패하면 실패 상태를 유지하고, 호스트 키 검증 오류는 즉시 중단합니다. SSH 키나 인증 방식을 자동 변경하지 않습니다. 실제 원격 브랜치 변경으로 거절된 push만 기존 재검증·재배치 절차를 수행합니다.

국내 주식의 동일 전일 종가가 Yahoo·네이버에서 5% 넘게 다르면 KRX를 추가 조회합니다. KRX 확정 종가가 Yahoo와 일치할 때만 네이버의 해당 종가를 보정하며, 거래량·외국인 보유비중은 그대로 유지합니다. 원래 가격과 조회시각은 snapshot의 `domesticPriceReconciliations`에 보관하고 완비성 보고서에 경고를 남깁니다. KRX 조회 실패·불일치·장중 값은 보정하지 않으며 기존 오류 차단 기준을 유지합니다.

### 미국장 마감 후 야간 사전준비

미국장 EOD 수집과 원천 품질 점검은 별도 LaunchAgent로 실행합니다.

```bash
make install-overnight-market-prepare
```

- 실행 요일: 한국시간 화~토
- 미국 서머타임: `05:40 KST`
- 미국 표준시간: `06:40 KST`
- `launchd`에는 두 시각을 모두 등록하고 `America/New_York` 시간대의 DST 판정과 일치하는 한 번만 실행
- 미국장 마감 직후 제공처의 최종 일봉 확정을 기다리기 위해 10분의 수집 여유를 둠
- 수집 대상: KOSPI·SPX·SOX·VIX·NASDAQ·환율·미국 금리·FRED 신용·금융여건·원자재
- 품질 확인: 필수 원천 실패, 최신 관측일, 행 수 감소, 최근 10일 이전 과거값 수정, 선택 원천 대체 여부
- 산출물: 원자료·원천 메타데이터·시장 시계열 캐시·HMM·ELS·ML 신호·피처·운영 모델·완비성 보고서를 `data/cache/overnight-market-prepare/current`에 후보로 저장
- 게시 제한: 야간 후보는 홈페이지에 직접 게시하지 않음

`07:30` 갱신은 야간의 장기·네이버 시계열 캐시를 시작점으로 사용한 뒤 미국장 원자료를 다시 조회합니다. 결과 해시가 야간 후보와 같을 때만 미리 계산한 피처·모델을 사용하며, 제공처 값이 달라졌으면 기존 경로로 재계산합니다. HMM·ELS 게시본은 07:30 기준으로 다시 생성합니다. 코드 버전·후보 생성시각·체크섬 중 하나라도 맞지 않아도 자동으로 기존 경로를 사용합니다.

야간 실패와 예약 갱신 지연은 `.env`의 `MARKET_OPERATIONS_TELEGRAM_BOT_TOKEN`, `MARKET_OPERATIONS_TELEGRAM_CHAT_IDS`로만 전송합니다. 일반 리스크뉴스의 `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID(S)`로는 대체하지 않아 운영 메시지가 단체 채팅으로 잘못 발송되지 않습니다. 메시지에는 실패 단계·명령·마지막 로그와 Codex에 바로 붙여넣을 점검 문장이 포함됩니다. 성공 메시지는 보내지 않아 알림 피로를 줄입니다.

수동 검증은 아래 명령으로 실행합니다.

```bash
make run-overnight-market-prepare
python3 scripts/send_operations_alert.py \
  --job "야간 준비 테스트" --stage "알림 형식" --exit-code 1 \
  --command "test failure" --log-file logs/overnight-market-prepare.launchd.log --dry-run
```

로그는 `logs/overnight-market-prepare-YYYYMMDD.log`와 `logs/overnight-market-prepare.launchd.log`에 저장됩니다.

게시 직전에는 `scripts/prepare_atomic_publication.py`가 필수 JSON과 오프라인 HTML을 임시 스냅샷에서 먼저 검증합니다.

- 모든 JSON에 동일한 `publication.runId` 부여
- 파일별 SHA-256·크기·원천 생성시각을 `data/publication-manifest.json`에 기록
- fast 갱신에서 승계하는 스트레스 이력·장기 시장 캐시는 `reused`로 명시
- 파일 누락, JSON 손상, 오래된 신규 산출물, pipeline runId 불일치, 체크섬 오류 시 게시 중단
- 검증 통과본만 한 Git 커밋으로 push하며 실패 시 직전 정상 홈페이지 유지

게시 검증은 `scripts/publication_delivery.py`로 통일합니다.

- 로컬·GitHub Actions 모두 manifest에서 커밋 목록을 읽어 신규 지표 파일 누락 방지
- `make test`와 정기 게시에서 `tests/smoke_test.py`의 모든 `test_` 점검 실행
- 커밋 직전 Git 인덱스의 파일 크기·체크섬·실행번호 검사
- 게시 후 홈페이지의 JSON과 오프라인 HTML 전체를 봉인본과 대조한 뒤 완료 처리
- 로컬 게시 확인은 기본 10초 간격 60회. 대기 중 빈 커밋으로 재배포를 요청하지 않아 진행 중인 Pages 배포 취소 방지
- 대기시간을 넘겨도 운영 감시기가 당일 최신 게시 실패 후보를 다시 검증. 늦게 반영된 전체 파일이 일치하면 완료 표식·게시 확인 영수증 복구 후 지연 알림 생략
- 로컬에서 `main`에 푸시하면 `Pages 배포 확인 및 복구`가 해당 커밋의 Pages 배포 결과를 직접 확인
- 빌드 성공 후 배포 단계만 실패하면 45초 뒤에 조건을 다시 확인하고 실패 작업만 1회 재요청. 새 커밋 생성·데이터 재계산 없음
- 후속 정상 갱신이 같은 범위를 포함하면 실패 원장을 `superseded`로 정리. 실제 전체 파일 검증 영수증과 완료 표식이 모두 있어야 하며, 원본 실패 기록 보존·과거 시각의 성공 기록 생성 금지
- GitHub 수동 갱신에도 TrendForce 공식 DRAM 수집 포함
- GitHub 자동 토큰의 push 뒤에는 [Pages 빌드 API](https://docs.github.com/en/rest/pages/pages#request-a-github-pages-build)를 명시적으로 호출하고 게시 완료를 재확인
- 런타임 자동 동기화가 켜진 경우 실행기·운영 감시기를 같은 커밋에서 구문 검증 후 교체
- 갱신 도중 원격 계산 코드·설정·데이터 변경 시 자동 병합 차단; 화면·문서 변경만 재검증 후 허용
- ELS 조회 실패 시 직전 검증본을 명시적 `reused`로 유지하고 원천 관측일 보존

DRAM 방향성 차트는 보관된 과거 가격(`priceHistory`)과 공식 최신 관측을 연결합니다. 같은 날짜에는 공식값을 우선하며, 자동 갱신에서도 과거 이력을 보존합니다. 점수 계산은 공식 수집 이력(`history`)만 사용하므로 가격 그래프 복원이 점수에 영향을 주지 않습니다. 과거 이력의 원천 정보는 내부 추적용으로 보존하고 화면에는 최신값의 TrendForce 출처만 표시합니다. 이력 추가 적재는 `scripts/update_dram_spot_prices.py --import-price-history <JSON 경로>`로 실행할 수 있습니다.

메모리 현물 방향성은 DDR5 16Gb, DDR4 16Gb·8Gb, DDR3 4Gb를 함께 제공합니다. 각 품목의 달러 가격·전일·1주 변동률과 공통 기간 선택에 따른 변동률·스파크라인을 표시하며, 품목별 누락값은 다른 품목 가격으로 대체하지 않습니다.

공식 관측이 최소 21개에 못 미치는 동안에도 시장리스크 카드 목록에 4개 품목의 실제 가격·흐름과 관측 누적 수를 표시합니다. 이 카드는 종합점수·가중치 계산에서 제외하며, 가격 그래프에는 보관 이력을 포함합니다. 공식 이력이 쌓여 점수가 산출되면 기존 관찰 점수 카드로 전환됩니다. 온라인·오프라인 모두 공통 기간 선택과 그룹 필터를 지원합니다.

온라인 최초 로딩은 요청별 15초 제한과 최대 3회 묶음 재조회를 적용합니다. 실행번호가 섞인 게시 데이터를 그대로 표시하지 않으며, 복구되지 않으면 명시적인 새로고침 버튼을 제공합니다. 방향성·과거 진단 상세 데이터의 일시적인 로딩 실패는 해당 영역에서 다시 불러올 수 있습니다.

계산·품질 검증 이후 게시 준비나 배포에서 실패하면 작업폴더를 삭제하지 않고, 복구 기록을 실행기 루트의 `logs/publication-recovery/<runId>.json`에 남깁니다. 복구 기록에는 비밀키를 넣지 않습니다. 원본 실패 이력도 유지합니다.

```bash
# 먼저 검증만 수행; 네트워크 조회·커밋·푸시 없음
python3 scripts/retry_market_publication.py retry "logs/publication-recovery/<runId>.json"

# 이미 늦게 배포됐는지 확인하고 완료 기록만 복구; 데이터 재계산·fetch·push 없음
python3 scripts/retry_market_publication.py retry "logs/publication-recovery/<runId>.json" --verify-only

# 위 검증을 통과한 후보의 게시만 명시적으로 재시도
python3 scripts/retry_market_publication.py retry "logs/publication-recovery/<runId>.json" --publish
```

봉인 전 실패한 후보, 파일이 바뀐 후보, 계산 시작 후 원격 저장소가 바뀐 후보는 재시도에서 차단합니다. 이런 경우 원인을 수정한 전체 갱신이 필요합니다. 게시 재시도 역시 정기 갱신과 같은 잠금을 사용하며, 모든 원격 파일 검증이 끝나야 완료 표식을 기록합니다. 보관된 임시 작업폴더는 운영체제가 정리할 수 있으므로 복구 기록 확인 후 조기에 재시도하고, 복구가 끝난 후보는 경로를 확인한 뒤 수동 정리합니다.

자동 늦은 반영 확인은 `GitHub Pages 확인` 단계의 실패에만 적용하며, 홈페이지 실행번호·체크섬이 다르면 성공으로 간주하지 않습니다. 감시 회차당 후보 1개만 조회하고 정기 갱신 중에는 건너뜁니다. 감시기는 홈페이지 조회 중에는 잠금을 잡지 않고, 완료 기록을 쓰기 직전에 정기 작업과 복구 기록을 다시 확인합니다. 중복 실행은 먼저 시작한 작업의 실행·실패 기록을 보존합니다. 게시 확인 시각은 실제 검증 시각으로 남깁니다.

GitHub에서 `push`를 받으면 해당 커밋의 Pages 작업을 10초 간격으로 최대 19회 조회합니다. 별도로 Pages 실패 이벤트(`workflow_run`)가 도착해도 두 감시 작업은 커밋별로 순차 실행됩니다. 빌드 실패·배포 진행 중·다른 브랜치·외부 저장소·이미 재시도한 작업·더 최신 커밋이 있는 경우에는 재배포를 요청하지 않습니다.

재배포에는 `actions: write` 권한의 기본 토큰을 사용합니다. 재요청 후 같은 실행의 두 번째 시도 결과를 최대 18회 확인합니다. 응답이 끊겨도 재배포 요청을 반복하지 않습니다. 홈페이지의 전체 파일이 검증되어야 로컬 예약 갱신이 완료됩니다. 후속 정상 게시로 복구한 경우 `supersededBy`에 후속 실행번호를 남기고 원래 실패 기록을 보존합니다.

CSI300 원지수의 Yahoo 종가가 지연될 때는 `510300.SS` 추종 ETF를 보강값으로 사용합니다. 보강 구간은 마지막 공통 관측일의 가격비율로 원지수 레벨에 연결하고, 원지수의 마지막 유효일 이후에만 덧붙여 수익률 단절을 막습니다. 보강 사용 여부는 ML 입력 원천 메타데이터에 `supplemented`로 남습니다.

수동으로 같은 갱신을 실행하려면 아래 명령을 사용합니다.

```bash
make run-local-market-update
```

로그는 `logs/local-market-update.log`, 오류 로그는 `logs/local-market-update.err.log`에 저장됩니다. 맥이 잠자기 상태이거나 네트워크/SSH 인증이 불가능하면 해당 시각 갱신은 실패할 수 있으므로 운영 장비는 예약 시각에 깨어 있고 GitHub push 권한이 있어야 합니다.

새 실행의 오류는 `logs/local-market-update-state/<runId>.err.log`에도 저장됩니다. 지연 알림은 예약 날짜·시각과 실행번호가 일치하는 로그를 사용하고 연속된 동일 오류는 횟수로 요약합니다. 해당 로그가 없으면 공용 오류 로그에서 확인할 시간대를 안내합니다.

## 운영현황 콘솔

홈페이지 상단 상태 바와 `운영현황` 탭은 `data/pipeline-status.json`과 `data/data-quality.json`을 읽습니다. 마지막 성공시각, 다음 예약, 데이터 기준일, 시장지표·ML·검증·배포 단계, 원천별 관측일 범위와 최근 성공 이력을 한 화면에서 확인할 수 있습니다.

`scripts/audit_data_completeness.py`는 시장화면 원천 63개와 ML 입력 원천 17개, 장기 캐시, 지표별 시계열, ELS·HMM·ML 산출물의 기준일 정렬을 검사합니다. 휴장일과 주간 통계의 공표 시차는 별도 허용폭을 적용하며, 필수 원천 누락·관측치 부족·날짜 중복·산출물 말단 불일치가 있으면 `--strict` 실행이 실패해 배포를 중단합니다.

예약시각이 됐지만 해당 실행의 새 완료 기록이 아직 없으면 예상 소요시간 동안 `갱신 중`으로 표시합니다. 장중 갱신은 3분, KRX 확정 갱신은 4분, fast는 5분, full은 25분을 기본 예상시간으로 사용하며 여기에 유예시간을 더한 뒤에도 완료 기록이 없으면 `지연`으로 바뀝니다. GitHub Pages는 정적 홈페이지이므로 운영현황은 읽기 전용이며, 수동 재실행은 `make run-local-market-update` 또는 `bash scripts/run_local_market_update.sh --krx`로 수행합니다.

`현재 판정`의 보조 문구는 예약 작업이 진행 중이면 해당 작업을 `전체 갱신` 또는 `빠른 갱신`으로 표시하고 경과시간을 보여줍니다. 실행 중인 예약이 없을 때는 `최근 완료`를 앞에 붙여 마지막 성공 실행의 모드와 소요시간임을 명확히 구분합니다.

`오늘의 예약 실행`은 평일 장중 정각·15:35 전체·18:30 KRX 확정 작업과 토요일 아침 작업을 완료·진행 중·지연·예정으로 나누어 보여줍니다. 완료된 작업은 완료시각과 실제 소요시간을, 예정 작업은 시작까지 남은 시간을 표시합니다. 최근 성공 이력의 모드별 중앙 소요시간을 함께 제공해 평소보다 느린 실행을 판단할 수 있습니다. 예약이 없는 일요일에는 다음 월요일 예약을 대신 보여줍니다.

`scripts/write_pipeline_status.py`는 성공한 예약 실행마다 기존 이력을 최대 30건까지 유지합니다. 실패한 작업은 새 상태 파일을 배포하지 못하더라도 브라우저가 마지막 성공 기록과 현재 예약시각을 비교해 지연으로 판정합니다.

지연 알림도 갱신 범위를 구분합니다. full은 앞선 fast·live를 보완할 수 있지만, live 성공은 fast 실패를 해소하지 않고 KRX 성공은 full 실패를 해소하지 않습니다. KRX 확정치 실패는 확정치 재검증을 수행하는 KRX 작업으로만 해소합니다. 같은 실패의 반복 발송은 기존처럼 한 번으로 제한합니다.

운영현황의 `관찰지표 운영일지`는 시장 의견 검증 일지에서 실제 운영에 필요한 상태, 가중치 편입 여부와 다음 조치만 가져옵니다. 신규 관찰카드는 최소 한 번의 시계열 안전 OOS 검증과 내부 포지션 대조 전까지 `가중치 0`을 유지합니다.

시장카드·문서만 보정해 ML을 재학습하지 않은 작업은 `python3 scripts/write_pipeline_status.py --preserve-current`로 상태 파일을 갱신합니다. 이 모드는 관찰 운영일지·소스·완비성만 새로 쓰고 마지막 성공 실행의 모드·단계·이력은 그대로 유지해 실행하지 않은 ML 작업을 완료로 기록하지 않습니다.

## ELS 5개 기초지수 리스크

`make export-els-index-risk`는 ELS에서 주로 사용하는 SPX, SX5E, NKY, HSCEI, KOSPI200을 각각 0~100점으로 평가합니다. 지수별 점수는 20일 실현변동성 분위수 35%, 252일 고점 대비 낙폭 22%, 20일 하락 모멘텀 18%, 고변동성 상승 과열 15%, 60일 낙폭 6%, 최근 일간 충격 4%로 합성합니다.

Basket 점수는 worst-of 구조를 고려해 가장 위험한 지수 50%, 두 번째 지수 20%, 5개 지수 평균 15%, 지수 간 상관도 15%를 반영합니다. 높은 점수는 투자자에게 낙인 접근 위험이 커졌다는 뜻인 동시에, 증권사 관점에서는 발행 조건 개선 가능성과 기존 북의 순연·헤지 비용 증가 우려가 함께 커졌다는 의미입니다.

장기 일봉은 `data/raw/index_history/`에 자산별 CSV와 적재 메타데이터로 보관합니다. 캐시가 없을 때만 장기 구간을 최초 적재하고, 이후에는 마지막 관측일보다 10일 앞에서 최근 구간만 다시 받아 수정값을 덮어씁니다. ELS 갱신 직후 HMM은 같은 캐시를 재사용하며, 조회 장애가 나면 관측치가 충분한 기존 캐시로 계산을 이어갑니다. 특정 자산을 처음부터 다시 적재해야 할 때는 해당 자산의 CSV와 `.metadata.json`만 삭제하면 됩니다. 이 디렉터리는 Git에는 올리지 않으며 로컬 예약 작업에는 계속 보존되고, 수동 GitHub Actions 실행에서는 `actions/cache`로 이어받습니다.

## ELS 발행기회·헤지부담 맵

기초자산 수익률 표의 `고점 대비 · 252D 종가`는 `(현재 종가 / 최근 252거래일 최고 종가 - 1) × 100`입니다. 홈페이지·오프라인 HTML은 지수 5개와 개별종목 2개, 텔레그램 이미지 표는 기존 지수 5개에 표시합니다. 음수는 고점 아래, 0%는 해당 구간 고점이며 사상 최고가 대비 낙폭·기간 중 최대낙폭과는 다릅니다. 차트 기간 선택과 무관하게 원천 `drawdown252dPct`를 사용하고, 누락값은 `–`로 유지합니다.

홈페이지의 `ELS 발행·헤지` 탭은 위의 단일 리스크 점수를 증권사 관점의 두 축으로 분해합니다. 가로축 `상대 발행기회`는 252일 변동성 분위수 55%, 20일 변동성 수준 30%, 20일/60일 변동성 충격 15%를 반영합니다. 세로축 `헤지부담`은 20일 하락 모멘텀 25%, 252일 고점 대비 낙폭 25%, 20일 변동성 수준 25%, 최근 일간 충격 15%, 지수 동조화 10%를 반영합니다.

판단 구간은 `발행기회`, `선별발행`, `헤지주의`, `발행부담` 네 단계입니다. 변동성이 높아 발행 조건이 개선될 가능성이 있어도 낙폭과 하락 경로가 동시에 크면 기존 북의 순연과 감마·베가 부담을 우선하도록 `헤지주의` 또는 `발행부담`으로 표시합니다.

맵의 `1주`, `1개월`, `3개월` 보기는 각 기초지수가 과거 위치에서 현재 위치까지 이동한 궤적을 같은 좌표계에 표시합니다. `1주` 보기는 최근 5거래일을 기본으로 하며 화살표의 방향과 이동 거리로 단기 모멘텀을 보여줍니다. 과거 점수는 해당 날짜까지 관측된 가격, 실현변동성, 낙폭과 지수 간 상관만 사용하며, 빈 원은 조회 기간의 시작점이고 채운 원은 현재 위치입니다.

페이지 맨 아래의 `스트레스 에피소드 리플레이`는 코로나19 급락, 인플레이션·긴축·강달러, AI 반도체 변동성 등 저장된 시장 스트레스 구간을 선택해 5개 기초지수의 시작·시장 정점·종료 핵심 경로를 비교합니다. 긴 기간의 일별 왕복 움직임은 화면에서 생략하고 세 시점만 부드럽게 연결하지만, 최대 발행기회와 최대 헤지부담은 에피소드 전체 관측치로 계산합니다. 이 화면은 당시까지 공개된 종가지수로 산식을 재계산한 사후 분석이며, 과거 상품별 내재변동성·상관 스마일·기발행 재고와 실제 헤지 포지션을 복원한 결과는 아닙니다.

이 도구는 공개 종가지수의 실현변동성과 낙폭을 이용한 상대평가이며 실제 쿠폰을 추정하지 않습니다. 실제 발행 의사결정에는 만기별 내재변동성, skew·상관 smile, 금리·배당·조달비용, 기발행 재고와 상품별 delta·gamma·vega를 추가해 확인해야 합니다.

## ML Risk-off 패널

ML 패널은 최근 10년 시장 데이터를 다시 수집해 leakage-safe feature, expanding walk-forward 검증, 모델 학습과 최신 예측을 순서대로 수행한 결과입니다. Risk-off 확률은 단순한 약세 확률이 아니라 향후 20영업일의 하락, 낙폭과 고변동성 위험을 함께 반영합니다. 따라서 지수가 상승 중이어도 실현변동성이 높으면 `고변동성 활황`으로 표시되며 확률이 높게 나올 수 있습니다.

모델 아티팩트는 로컬 예약 갱신 또는 수동 GitHub Actions 실행 때마다 다시 생성되고 `data/ml-risk-signal.json`으로 내보냅니다. 대시보드는 ML과 기준모델의 macro F1, risk-off 재현율·정밀도·AUC·Brier score를 함께 표시해 성능 차이를 확인할 수 있게 합니다.

### 모델 운영 모니터링

`모델 검증` 탭은 전체 OOS 누적성능과 최근 성능을 분리합니다.

- 최근 3개월·6개월 AUC, AP, Brier score
- 단순 최근수익률 기준모델 대비 일별·fold 승률
- 실제 급락일과 경보 발생일 비교
- 적중·오경보·미탐 사례
- 예측확률 구간별 실제 급락 빈도
- 표본 부족·주의 관찰·연구용 전환 경고

실제 결과는 예측일 다음 1~5거래일의 KOSPI 최저수익률로 확정합니다. 기준모델 확률은 예측일 현재까지의 5일 수익률만 사용합니다. 최근 3개월에 급락 표본이 3건보다 적으면 자동 강등하지 않고 `표본 부족`으로 표시하며, 충분한 표본에서 AUC·AP·Brier 또는 fold 승률이 명확히 나빠진 경우에만 연구용 전환 경고를 냅니다.

### 날짜 재생·비교

`시점 비교` 탭은 저장된 시계열 범위에서 두 날짜의 시장 종합점수, 5일 급락확률, HMM 레짐과 ELS 부담점수를 동시에 복원합니다.

- 기본 비교: 현재와 5거래일 전
- 에피소드 비교: 스트레스 구간 시작일과 피크일
- 선행 확인: 변화폭이 큰 시장지표 순위
- 동일 화면: 5개 지수 HMM 레짐과 ELS 점수 전후 비교

선택일에 관측치가 없으면 그날까지 공개된 직전 가용값을 사용합니다. 현재 저장된 카드 시계열은 최근 120개 관측치이므로 그보다 오래된 전체 화면은 복원하지 않습니다.

### 카드 원천·산식

시장리스크 카드의 `원천·산식`을 열면 원천 제공처와 티커, 마지막 관측일, 조회시각, EOD·잠정·대체 상태, 관측수, 최대 2년 정규화 방식, 현재 원점수 구성과 종합점수 기여도를 확인할 수 있습니다. `data/market-risk-snapshot.json`의 원천 메타데이터와 `data/data-quality.json`의 완비성 경고를 카드에 직접 연결합니다.

모델링 방식은 한국은행의 FSI/FVI처럼 여러 금융안정 관련 지표를 표준화해 종합지수로 합성하는 접근을 참고했습니다. 자세한 배경은 한국은행의 [FSI와 FVI 설명](https://www.bok.or.kr/portal/bbs/B0000347/view.do?menuNo=201106&nttId=10077975&pageIndex=1)을 참고하면 됩니다.

## Transformer·앙상블 실험실

`ensemble-lab`은 운영 모델과 분리된 challenger 실험입니다. 향후 5거래일 안의 -5%, -10% 급락을 대상으로 RF, Transformer Encoder, 현재 모멘텀 rule과 두 가지 앙상블을 같은 expanding walk-forward 구간에서 비교합니다. 타깃의 미래 5일과 테스트 구간이 겹치지 않도록 각 학습 fold 말단 5일을 제거하며, imputer·scaler·Spearman 피처 선택은 fold의 학습 데이터에만 적합합니다.

Transformer는 MPS·CUDA·CPU를 지원하고 여러 random seed의 확률을 평균할 수 있습니다. `attention`, `last`, `mean` pooling과 BCE·focal loss, 사인 위치 인코딩을 비교할 수 있지만 기본값은 재현 실험에서 더 안정적이었던 위치 인코딩 미사용입니다. 적응 앙상블 가중치는 충분한 이전 OOS fold와 이벤트가 쌓이기 전에는 고정값을 유지합니다.

```bash
PYTHONPATH=src python3 -m kospi_risk.cli ensemble-lab \
  --features data/processed/features.parquet \
  --config configs/base.yaml \
  --max-folds 24 --device mps --seed-count 2 \
  --feature-selection spearman --max-features 40 \
  --moderate-pooling attention --severe-pooling last \
  --report-output reports/research/transformer_ensemble_lab_v2.md
```

결과 보고서는 AP, AUC, Brier, 상위 10% 적중률·이벤트 포착률과 RF 대비 fold 승률을 함께 보여줍니다. 같은 OOS 구간에서 여러 구조를 비교한 선택 편향이 있으므로 운영 대시보드에는 자동 반영하지 않으며, 신규 forward 데이터로 별도 승격 기준을 통과해야 합니다.

## 운영 데이터 소스 전환 후보

현재 구현은 키 없이 테스트 가능한 Yahoo/Naver proxy 중심입니다. 운영 정확도를 높일 때는 아래 공식 데이터로 provider를 교체하는 것이 좋습니다.

- KRX: PER/PBR, 투자자별 매매동향, 공매도, 파생상품 basis
- 한국은행 ECOS: 원/달러 환율, CD/CP/국고채 금리, 금융시장 통계
- 금융투자협회 KOFIA: 회사채 AA-/BBB- 금리, CD/CP 최종호가수익률, 신용융자/예탁금
- 내부 데이터: 포트폴리오 민감도, 외국인·기관 수급, 리스크 한도 소진율

## 텔레그램 리스크 뉴스 브리핑

KB증권, 시장리스크, 사모펀드, 고객 투자상품 리스크 관련 뉴스를 Google News RSS에서 모아 텔레그램으로 발송할 수 있습니다.

1. 텔레그램에서 BotFather로 봇을 만들고 토큰을 받습니다.
2. 봇에게 메시지를 한 번 보낸 뒤, `https://api.telegram.org/bot<토큰>/getUpdates`에서 `chat.id`를 확인합니다.
3. `.env.example`을 `.env`로 복사하고 `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`를 채웁니다.
4. 먼저 미리보기로 기사 수집 결과를 확인합니다.

```bash
python3 scripts/send_risk_news_digest.py --dry-run
```

5. 텔레그램 발송을 테스트합니다.

```bash
make send-news-digest
```

6. macOS LaunchAgent에 매일 08:30 KST 실행으로 등록합니다.

```bash
make install-news-digest
```

발송 시간은 `.env` 또는 실행 환경에서 `NEWS_DIGEST_TIMES=08:30,12:30,15:30`처럼 쉼표로 구분해 바꿀 수 있습니다. 예약 실행은 launchd가 매시 지정 분에 스크립트를 깨우고, 스크립트가 KST 기준 목표 시각일 때만 발송하도록 보호합니다. 키워드는 `config/news_digest_keywords.json`에서 조정합니다. 팀 단체방과 개인방처럼 여러 곳에 동시에 보내려면 `TELEGRAM_CHAT_IDS`에 쉼표로 구분해 추가합니다.

기본값으로 `NEWS_DIGEST_KOREAN_WEB_ONLY=true`가 적용되어 한글 제목 기사만 남기고, 러시아권 도메인이나 키릴 문자가 포함된 원천 매체는 제외합니다.

텔레그램에서 사용자가 직접 호출하려면 polling 봇을 실행합니다.

```bash
make run-news-bot
```

봇 대화창이나 팀 단체방에서 `/news`, `/latest`, `/risk`를 보내면 즉시 최신 브리핑을 답장합니다. 기본적으로 `.env`의 `TELEGRAM_CHAT_ID`, `TELEGRAM_CHAT_IDS`와 일치하는 채팅에서만 반응합니다. 팀 단체방에 봇을 초대하고 그 방에서 `/chatid`를 보내 chat id를 확인한 뒤 `TELEGRAM_CHAT_ID` 또는 `TELEGRAM_CHAT_IDS`에 추가하면, 정시 공지와 사용자 호출을 같은 방에서 함께 쓸 수 있습니다.

## 유지보수 구조

- `data/risk-dashboard.json`: 기준일, 탭, 리스크 섹션, 지표, 운영 기준을 관리합니다.
- `data/market-risk-snapshot.json`: 외부 데이터 갱신 시점의 원천 티커와 산출 지표 스냅샷입니다.
- `data/market-risk-timeseries.json`: 지표별 최근 점수 시계열입니다.
- `data/market-risk-backtest.json`: 최근 점수 구간별 KOSPI 향후 최대낙폭 진단 결과입니다.
- `data/market-stress-episodes.json`: 과거 고위험 구간의 낙폭과 주요 기여지표를 저장합니다.
- `data/market-history-cache.json`: 스트레스 사례 재현에 필요한 시장 히스토리 캐시입니다.
- `data/naver-marketindex-history.json`: 네이버 운임·금속·에너지·채권·국제환율의 확정 이력, 자산별 원천 사용 상태, 상세 API의 실시간·지연·마감 최신 스냅샷을 저장합니다.
- 네이버 조회 시작일이 밀려도 같은 원천·티커·주기의 기존 과거 관측은 수집 목표 개수 내에서 보존합니다. 새 조회 범위는 최신 응답을 우선하며, 과거 이력 보강 시 `live+history_preserved`로 기록합니다. 최신값 조회 실패에 따른 캐시 대체와 구분하며, 3년 범위 검사는 유지하고 실제 저장값이 없으면 임의로 채우지 않습니다.
- `data/els-index-risk.json`: ELS 5개 기초지수와 worst-of basket 리스크를 저장합니다.
- `data/ml-risk-signal.json`: 최신 ML risk-off 신호, 성능지표와 최근 흐름을 저장합니다.
- `data/data-quality.json`: 원천별 완비성·최신성, 캐시 상태와 산출물 정렬 검사 결과를 저장합니다.
- `data/pipeline-status.json`: 예약 스케줄, 최근 성공, 단계별 소요시간, 데이터 소스 신선도와 실행 이력을 저장합니다.
- `data/m7-credit-proxy.json`: M7 신용스트레스 프록시의 공개 점수·구성종목·품질 메타데이터를 저장합니다.
- `data/kb-market-funds.json`: FreeSIS 5년 예탁금·신용잔고·미수금 원장, KB 최신 보강값, 동일일 대조 결과와 관찰점수를 저장합니다.
- `src/risk-model.js`: 점수 계산과 등급 판정 로직입니다.
- `src/app.js`: JSON 데이터를 읽어 화면을 렌더링합니다.
- `src/styles.css`: 대시보드 레이아웃과 시각 스타일입니다.
- `scripts/update_market_risk.py`: 외부 데이터를 가져와 시장리스크 지표를 재계산합니다.
- `src/m7_credit_proxy/pipeline.py`: M7·회사채 ETF·OFR·미 국채·SEC 자료를 검증하고 프록시를 산출합니다.
- `src/kospi_risk/kofia_market_funds.py`: FreeSIS 공개 조회, 백만원 단위 검증, 5년·증분 백필을 담당합니다.
- `src/kospi_risk/kb_market_funds.py`: KB 시장 집계 응답, 동일일 원천 대조, 우선순위 병합과 누수 없는 관찰점수를 담당합니다.
- `scripts/update_kb_market_funds.py`: FreeSIS 과거 원장과 KB 최종일을 결합해 날짜별 원장을 원자적으로 갱신합니다.
- `scripts/export_els_index_risk.py`: ELS 5개 기초지수 및 basket 리스크를 계산합니다.
- `scripts/export_ml_risk_signal.py`: 연구용 ML 결과를 홈페이지용 JSON으로 변환합니다.
- `scripts/audit_data_completeness.py`: 원천·캐시·산출물의 완비성과 최신성을 검사하고 오류 시 배포를 차단합니다.
- `scripts/write_pipeline_status.py`: 홈페이지 운영현황 상태 파일을 생성하고 최근 성공 이력을 누적합니다.
- `scripts/backtest_market_risk.py`: 시장 종합점수의 선행 낙폭 진단을 생성합니다.
- `scripts/analyze_stress_episodes.py`: 과거 스트레스 구간과 기여지표를 분석합니다.
- `scripts/send_risk_news_digest.py`: 키워드별 최신 뉴스를 수집해 텔레그램 브리핑을 발송합니다.

## 신용/유동성 리스크 확장 방법

신용·유동성 리스크 스키마는 향후 확장용으로 데이터에 남아 있지만 홈페이지 탭에서는 숨깁니다. 다시 노출하려면 `src/app.js`의 `visibleBaseTabs` 제외 목록에서 해당 id를 제거한 뒤 아래 순서로 활성화합니다.

1. `data/risk-dashboard.json`에서 `credit` 또는 `liquidity` 탭의 `enabled` 값을 `true`로 바꿉니다.
2. 같은 id를 가진 section의 `status`를 `active`로 바꿉니다.
3. `indicators` 배열에 다음 형태로 지표를 추가합니다.

```json
{
  "id": "credit_spread",
  "name": "신용스프레드 확대",
  "category": "시장가격",
  "value": 62,
  "unit": "score",
  "weight": 0.25,
  "trend": "up",
  "detail": "회사채 AA- 3년 스프레드 3개월 변화율",
  "source": "Credit spread export"
}
```

## 외부 접속 배포

이 프로젝트는 정적 사이트라서 아래 중 하나로 바로 공개할 수 있습니다.

- Hugging Face Spaces: 새 Space를 `Static` 타입으로 만들고 이 폴더를 push합니다.
- GitHub Pages: 저장소에 push한 뒤 Pages source를 root로 지정합니다.

브라우저의 `HTML만 저장` 기능은 권장하지 않습니다. 화면이 JavaScript 모듈, CSS와 여러 JSON 파일을 상대경로로 불러오므로 HTML 한 파일만 전달하면 브라우저 보안정책 때문에 데이터 로딩이나 상호작용이 실패할 수 있습니다. 오프라인 공유는 저장소 전체를 폴더로 전달해 로컬 정적 서버로 열거나, 상호작용이 필요 없는 경우 브라우저에서 PDF로 출력하는 방식이 안전합니다.

`make export-offline`을 실행하면 CSS·JavaScript·현재 JSON 데이터를 모두 포함한 독립형 HTML과 날짜·시간 사본을 `reports/`에 생성합니다. 독립형 파일은 서버 없이 더블클릭으로 열 수 있고 스파크라인 커서, 기간 선택, 탭, 정렬과 상세 펼치기가 동작합니다. 홈페이지의 `오프라인 HTML` 버튼은 예약 갱신 때마다 다시 생성되는 최신 고정 파일을 내려받되, 다운로드 이름에는 데이터 생성 날짜와 시간이 붙습니다.
- Netlify/Vercel: 빌드 명령 없이 publish directory를 프로젝트 루트로 지정합니다.

실제 운영에서는 로컬 예약 갱신기가 화면에서 읽는 `data/*.json`을 갱신하고 commit·push하면, 화면 코드 수정 없이 최신 대시보드를 발행할 수 있습니다. GitHub Actions는 예약 실행이 아니라 수동 백업 실행용으로 남겨 둡니다.

## KOSPI 리스크 Regime Lab

이 저장소에는 `kospi-risk-regime-lab` Python 패키지도 포함되어 있습니다. 한국 주가지수 리스크 관리와 ELS 발행/헤지 환경 점검을 위한 연구용 ML 파이프라인이며, 임의 매매 신호가 아니라 의사결정 보조 지표 생성을 목표로 합니다.

## Field Lab 이스터에그

`Field Lab`과 조형물 화면의 나무 아이콘은 `창밖` 자연 감상 화면으로 연결됩니다. 안개 낀 숲·청록빛 물가·알프스의 실사 영상을 천천히 반복 재생하며, 장면 선택·속도 조절·전체 화면·조작부 자동 숨김을 제공합니다. 영상은 해당 화면을 열 때만 불러오고 다른 탭으로 이동하면 재생을 멈춥니다. 기존 시장 데이터·점수·정기 배치는 변경하지 않습니다. [영상 출처와 구현 안내](docs/nature-lab.md)

메인 화면 기준시각 옆의 작은 눈송이 아이콘을 누르면 독립된 `Field Lab` 화면이 열립니다. `눈` 모드는 GPU 기반 2차원 유체장 위에 눈 입자를 합성하고, 마우스나 포인터가 지나갈 때 유체와 입자가 함께 흩어집니다. 유체 출력은 회사 화면에서도 과도하게 튀지 않도록 채도와 블룸을 낮춘 회청·청록 계열로 표시합니다.

`파도` 모드는 Three.js와 GPU 셰이더로 만든 3D 바다입니다. 네 개의 Gerstner 파동을 합성하되 주 파동의 방향을 왼쪽에서 오른쪽으로 고정했습니다. `스펙트럼` 모드는 Tessendorf 계열 방법을 브라우저에 맞게 축약해 JONSWAP 에너지를 장주기·풍파·단주기 세 대역으로 표본화합니다. 각 성분은 수심을 반영한 분산관계로 시간 전개하고, GPU 꼭짓점 셰이더에서 희소 역푸리에 합성해 수직·수평 변위와 기울기를 계산합니다. 수평 변위의 Jacobian 압축이 큰 마루에는 포말을 표시합니다.

두 해양 모드 모두 포인터가 수면에 닿으면 레이캐스팅으로 해당 3D 좌표를 찾고, 그 주변에만 가우시안 감쇠와 고리형 잔파·반사광을 적용합니다. 데스크톱 3D 뷰포트는 최대 1280×760이며 화면 가장자리에 여백을 둡니다. 모바일에서도 10px 여백을 유지합니다.

`숲` 모드는 뒤로 갈수록 높아지는 산악 지형과 두 겹의 원경 능선 위에 푸른 침엽수를 GPU 인스턴싱으로 배치합니다. 카메라는 약 3~5층 높이에서 골짜기와 양쪽 산비탈을 내려다보며, 가까운 경사면에도 나무를 밀집 배치해 전경이 빈 평지처럼 보이지 않게 합니다. 꼭짓점 셰이더가 나무마다 서로 다른 위상과 바람 세기를 적용하므로 수관이 같은 방향으로 복제되어 움직이지 않습니다. 포인터 주변에는 가우시안 감쇠를 적용한 국지 돌풍이 지나가며, 기본 카메라는 눈에 띄지 않을 정도로 천천히 좌우로 이동합니다.

품질은 기기의 CPU 코어 수, 메모리 힌트와 화면 크기에 따라 자동으로 선택합니다. 3D 수면 메시 분할은 고화질 220×160, 균형 160×116, 절전 96×72이며 스펙트럼 성분은 각각 32개, 24개, 16개입니다. 숲의 나무 수는 같은 품질 순서로 2,400그루, 1,650그루, 950그루입니다. 숲의 상시 바람은 산비탈을 가로지르는 이동성 돌풍 띠와 나무별 잔가지 떨림을 합성하므로 포인터가 없어도 수관의 흐름이 보입니다. 모션 감소 환경에서는 정지 상태로 시작하고, Three.js를 실행할 수 없으면 단순 2차원 장면으로 전환합니다. 스펙트럼 모드는 원문의 512×512 compute-shader FFT를 그대로 복제한 것이 아니라 같은 스펙트럼·분산·변위 수식을 희소 합성한 실시간 시각화이며, 정밀 해양 공학 해석용 모델은 아닙니다.

눈 유체장은 `webgl-fluid` 0.3.9, 3D 바다와 숲은 Three.js 0.185.1을 사용합니다. 두 라이브러리 모두 MIT 라이선스이며 저장소에 버전을 고정해 배포 시 외부 CDN을 호출하지 않습니다. 라이선스 전문은 `src/vendor/`에 보존합니다.

### 설치

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install -e .
```

### 입력 데이터

기본 입력 파일은 `data/raw/market_data.csv`입니다. 필수 컬럼은 `date`, `KOSPI`, `SPX`, `SOX`, `USDKRW`입니다. `VIX`, `VKOSPI`, `NASDAQ`, 수급, basis, skew, 금리, 원자재 등 선택 컬럼은 존재할 때만 feature로 사용하며, 없어도 파이프라인은 실패하지 않습니다.

실제 시장 데이터 소스는 `configs/data_sources.yaml`에서 관리합니다. 장기 이력은 Yahoo Finance를 기본으로 사용하고, KOSPI는 Naver 지수 시계열을 날짜별로 병합해 국내장 최신 구간을 보강합니다. S&P 500, SOX, USD/KRW와 일부 글로벌 선택 지표는 Yahoo Finance를 사용하며, 수집 원천·보강 상태·결측치는 `data/raw/market_data_sources.json`에 기록됩니다.

Backtest는 기본적으로 최근 84개 Walk-forward fold를 사용합니다. fold별 예측은 `data/cache/walk_forward_backtest.joblib`에 로컬 캐시되며, 학습·시험 데이터 내용, fold 경계, 설정 또는 모델 코드가 달라지면 해당 캐시는 자동 무효화됩니다. 새 거래일만 추가된 일반적인 평일에는 마지막 미완료 fold만 다시 계산합니다.

캐시 코드 지문은 모델·검증·피처·타깃·설정·데이터 스키마 의존 파일과 Python·계산 라이브러리 버전으로 제한합니다. DRAM 관찰카드·실험실·모니터링 문구 수정은 과거 fold 재학습을 유발하지 않습니다. 입력값·학습 방식·실행 환경 변경 시에는 기존처럼 재계산합니다. 이 지문 체계 도입 직후 한 번은 이전 캐시가 무효화되며, 점수 산식·가중치·모델 선택 기준은 변경하지 않습니다.

캐시를 사용하지 않는 일회성 검증은 `--no-cache`, 전체 fold를 다시 계산해 캐시를 교체하는 검증은 `--refresh-cache`를 사용합니다. 예약 작업은 평일 증분 계산과 토요일 전체 재검증을 자동으로 구분합니다.

### 실행 순서

```bash
python -m kospi_risk.cli fetch-market-data --source-config configs/data_sources.yaml --output data/raw/market_data.csv --metadata data/raw/market_data_sources.json --min-rows 1500
python -m kospi_risk.cli build-features --input data/raw/market_data.csv --output data/processed/features.parquet --config configs/base.yaml
python -m kospi_risk.cli train --features data/processed/features.parquet --config configs/base.yaml
python -m kospi_risk.cli backtest --features data/processed/features.parquet --config configs/base.yaml --output reports/backtest_report.md
# 전체 재검증은 위 명령 끝에 --refresh-cache 추가
python -m kospi_risk.cli predict-latest --features data/processed/features.parquet --config configs/base.yaml --output reports/latest_signal.csv
python scripts/export_ml_risk_signal.py
```

샘플 데이터로 빠르게 구조만 확인하려면 아래 명령을 대신 사용합니다.

```bash
python -m kospi_risk.cli make-sample-data
```

산출물은 `reports/backtest_report.md`, `reports/latest_signal.csv`, `reports/score_bucket_analysis.csv`, `reports/model_metrics.csv`, `models/model_bundle.joblib`입니다.

### 출력 해석

`latest_signal.csv`는 20영업일 KOSPI 실현변동성 예측치, `risk-on / neutral / risk-off` regime 확률, KOSPI의 S&P 500 및 SOX 대비 20영업일 초과성과 확률, ELS 리스크 점수와 구간을 제공합니다. ELS 점수는 0~30 낮음, 30~60 정상 모니터링, 60~80 상승 리스크, 80~100 스트레스 구간으로 해석합니다. 시각화 파일은 `reports/figures/`에 PNG로 저장됩니다.

### 누수 방지와 한계

Feature는 각 날짜 `t`까지 관측 가능한 rolling return, volatility, correlation, drawdown, optional market 변수만 사용합니다. Target은 `t+1`부터 `t+20`까지의 미래 구간만 사용하며 마지막 20행 target은 학습에서 제외됩니다. 검증은 random split 없이 expanding walk-forward 방식으로 수행합니다. 첫 버전은 해석 가능성과 재현성을 우선한 baseline/Ridge/RandomForest 중심 구현이며, 운영 전에는 KRX, ECOS, KOFIA, 내부 수급/파생 포지션 데이터로 원천을 교체하고 모델 모니터링, feature drift, 휴장일 캘린더, 모델 승인 절차를 추가해야 합니다.

### 테스트

```bash
pytest -q
```

### GitHub Pages 배포

1. GitHub에서 새 repository를 만듭니다. 예: `market-risk-dashboard`
2. 로컬에서 이 프로젝트를 Git 저장소로 초기화하고 push합니다.

```bash
git init
git add .
git commit -m "Initial risk dashboard"
git branch -M main
git remote add origin https://github.com/<username>/<repo>.git
git push -u origin main
```

3. GitHub repository에서 `Settings` → `Pages`로 이동합니다.
4. `Build and deployment`에서 `Deploy from a branch`를 선택합니다.
5. Branch는 `main`, folder는 `/root`로 저장합니다.

배포 URL은 보통 아래 형태입니다.

```text
https://<username>.github.io/<repo>/
```

정시 갱신은 `make install-local-market-update`로 설치한 로컬 LaunchAgent가 담당합니다. `.github/workflows/update-market-risk.yml`은 `workflow_dispatch`만 남겨 두었으므로, GitHub Actions 탭에서 필요할 때 수동으로 같은 갱신을 실행하는 백업 경로로 사용할 수 있습니다.

### 표시·운영 판독 기준

- 방향성: 같은 날짜의 확정값 우선. 잠정값은 확정값보다 최근 날짜이고, 관측시각이 스냅샷 생성시각 기준 36시간 이내일 때만 표시(비트코인은 6시간). 시세 조회 성공만으로 최신값으로 취급하지 않음.
- 오프라인 HTML: 저장 당시의 생성시각으로 판독. 다시 열었다고 당시 잠정값을 새 시세로 재해석하지 않음.
- ELS 수익률: 홈페이지·텔레그램 모두 상승 빨강, 하락 파랑, 소수점 2자리. 3M·6M은 달력 월 기준 및 월말 보정. MTD·YTD 기준 종가가 없으면 결측 유지. 위험점수의 경고색은 별개.
- 데이터 완비성: 결측·중복·관측 수·신선도 검증을 통과한 M7 대체 가격은 안내로 분리. 실제 누락·지연 경고는 유지. 일본·한국 해당 지표는 설치된 거래소 달력 참고, 미지원 시장은 평일 기준 유지. 미국 채권에 미국 주식 휴장일을 적용하지 않음.
- 운영현황: 계산 완료와 홈페이지 게시 확인 분리. `logs/local-market-update-state/delivery/`에 원격 파일 전체 검증 후 실제 시각·전체 소요시간 기록. 정적 사이트 특성상 해당 기록은 **다음 갱신**에 반영. 확인 기록이 없으면 게시시각을 추정하지 않음.
- 시장리스크 점수·가중치·ML 산식은 변경 없음. 완비성 점수는 운영 품질 지표로, 시장 위험점수와 별개.

### 로컬 전용 ELS 상품 점검

```bash
python scripts/build_private_els_check.py
```

- 결과: `reports/private/els-product-check.html`. 공개 Git·게시 묶음·팀 공유용 오프라인 HTML에서 제외.
- 발행기준가·조기상환 기준·낙인 기준 입력 후 최저 기초자산 비율과 기준 대비 여유(%p) 비교.
- 입력값은 브라우저 메모리에만 유지. 네트워크 전송·브라우저 저장 없음. 공개 호스트에서는 입력 차단.
- 종가 기준 조건 점검용. 실제 낙인 이력·장중 터치·평가일 확정·상품 가격·필요 헤지량은 별도 판단.
