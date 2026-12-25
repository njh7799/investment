# 공개 투자 모델 조사 목록

조사일은 2026년 8월 3일이다. 1차 배치는 결과를 확인하기 전에 아래 모델과 파라미터로 고정했다. QQQ 또는 달력으로 신호를 계산하고 TQQQ·현금만 운용했다.

| 모델 | 계열 | 기본 규칙 | 출처·해석 | 처리 |
| --- | --- | --- | --- | --- |
| Faber 10개월 SMA | 추세 | 월말 종가 > 10개월 SMA | [Faber 원문](https://mebfaber.com/wp-content/uploads/2016/05/SSRN-id962461.pdf) | 백테스트 |
| 200일 SMA | 추세 | 종가 > 200일 SMA | Faber 규칙의 일별 근사 | 백테스트 |
| Golden Cross | 추세 | 50일 SMA > 200일 SMA | Brock·Lakonishok·LeBaron(1992) 이동평균 규칙 | 백테스트 |
| 12개월 절대모멘텀 0% 변형 | 모멘텀 | 월말 12개월 수익률 > 0 | Antonacci의 방향 개념을 TQQQ·0% 현금에 적용한 내부 변형 | 백테스트; 원전 Parity 아님 |
| 12개월 TSMOM long/cash 변형 | 모멘텀 | 12개월 수익률의 부호 | [Moskowitz·Ooi·Pedersen](https://w4.stern.nyu.edu/facdir/lpederse/papers/TimeSeriesMomentum.pdf)의 방향 신호만 차용 | 위 변형과 중복; 원전 TSMOM 아님 |
| Turtle System 2 | 돌파 | 55일 고가 진입·20일 저가 청산 | [Turtle 규칙](https://www.turtletrader.com/rules/) | 단일 자산 long/cash로 적용 |
| Halloween | 계절성 | 11–4월 투자 | [Bouman·Jacobsen](https://www.aeaweb.org/articles?id=10.1257%2F000282802762024683) | 백테스트 |
| Turn of the Month | 계절성 | 월 말일·월 첫 3거래일 | Lakonishok·Smidt(1988) | 백테스트 |
| MACD | 추세 | EMA 12–26·신호 9 | Gerald Appel 표준 설정 | 백테스트 |
| Connors RSI(2) | 평균회귀 | RSI(2)<10 진입·종가>5일 SMA 청산 | Connors·Alvarez | 백테스트 |
| IXIC 3% 규칙 | 시장 상태 | IXIC 급락·TQQQ ZigZag 구간 | [저장소 규칙](../strategies/ixic-three-percent-rule/) | 전용 상태 엔진·공통 체결 규칙 |
| VR 5.0 거치식 | 가치 리밸런싱 | 10거래일·G=10·±15% | [저장소 비교 프로필](../strategies/value-rebalancing/) | 종가 밴드 신호·다음 시가 체결 |
| CPPI | 포트폴리오 보험 | 쿠션×배수 | Black·Perold | 재현 불가: 원전이 배수·플로어를 단일 기본값으로 고정하지 않음 |
| Bollinger Bands | 돌파·평균회귀 | 20일·2σ 밴드 | John Bollinger | 재현 불가: 밴드 자체는 매매 규칙이 아님 |

Antonacci 원전 Parity Portfolio는 미국주식·장기국채·미국신용채·REIT·금 각 20%에 대해 12개월 총수익이 같은 기간 90일 T-bill 총수익보다 높을 때만 해당 슬리브를 보유한다. 1차의 `>0` TQQQ 변형은 T-bill hurdle·5자산·T-bill 대피수익을 모두 생략했으므로 원전 재현이 아니다. MOP TSMOM 원전도 55/58개 국제 선물·포워드의 excess return 부호로 long/short하고 EWMA 변동성으로 스케일하는 전략이다. 1차 모델은 그 방향 신호를 TQQQ long/cash로 축약했기 때문에 절대모멘텀 변형과 중복된 것이다. Turtle의 복수 선물·ATR 포지션 사이징도 1차 제약과 달라 제외했다.

2026년 8월 13일 독립 원전 재검증에서 Antonacci Parity는 현재 자산 목록에 없는 실제 90일 T-bill 총수익이 신호와 대피 수익 모두에 필수라 `재현 불가`로 판정했다. SHY나 0% 현금으로 바꾸면 새 변형이다. MOP 원전은 선물 연속 excess return, 계약 롤, 통화 포워드와 채권 듀레이션 정규화가 필요해 ETF로 재현할 수 없다. 논문 본문의 58개 계약 주장과 Appendix에서 열거되는 55개 사이에도 불일치가 있어 공개 원문만으로 정확한 전체 우주를 확정할 수 없다.

## 2차 배치: BLL 기술적 규칙 사전 정의 집합

[Brock·Lakonishok·LeBaron(1992)](https://doi.org/10.1111/j.1540-6261.1992.tb04681.x)이 논문에서 대중적인 규칙으로 미리 선택한 집합을 그대로 등록했다. VMA는 `(1,50)`, `(1,150)`, `(5,150)`, `(1,200)`, `(2,200)`을 각각 밴드 0%와 1%로 실행한다. TRB는 직전 50·150·200일 최고·최저 종가 돌파를 사용한다.

- VMA 매수: 단기 SMA가 장기 SMA의 `1 + band`보다 큼
- VMA 매도: 단기 SMA가 장기 SMA의 `1 - band`보다 작음
- 밴드 안에서는 새로운 신호가 없으므로 직전 보유 상태 유지
- TRB 매수·매도: 현재 종가가 현재일을 제외한 직전 N일 최고·최저 종가를 돌파
- 원전의 매도/공매도 상태는 현금으로 바꾸고 QQQ 신호로 TQQQ를 운용

따라서 이 배치는 원전의 수익률 검정 자체를 재현하는 것이 아니라, 원전에 사전 정의된 신호를 저장소의 long/cash 체결 규칙에 이식한 비교다. 기존 `sma_200`은 VMA `(1,200,0%)`와 같아 2차 결과에서 중복 여부를 확인하되 별도 모델로 다시 세지 않는다.

## 3차 배치: 다중자산

| 모델 | 계열 | 공개 기본 규칙 | 처리 |
| --- | --- | --- | --- |
| Faber GTAA 5 | 전술적 자산배분 | 5자산 각 20%, 월말 10개월 SMA | DBC ETF 프록시로 백테스트 |
| Global Equities Momentum | 듀얼 모멘텀 | 미국/미국 외 12개월 상대·절대 모멘텀, 약세 시 종합채권 | ETF 프록시·현금수익률 0으로 백테스트 |
| Moreira–Muir VMP | 변동성 관리 | 직전 월 실현분산의 역수로 익스포저 조절 | 재현 불가: 전체 표본으로 정하는 스케일 상수는 미래정보이며 long-only 상한도 없음 |
| Harvey 외 변동성 타기팅 | 변동성 관리 | 변동성 목표에 맞춰 익스포저 조절 | 재현 불가: 단일 공식 목표·상한을 기본값으로 제시하지 않음 |
| Protective Asset Allocation PAA2 | 방어적 모멘텀 | N12 SMA(12), Top6, breadth 6, 원문 IEF | 4차 배치에서 SHY/IEF 상대선택 변형을 백테스트 |
| 일반 risk parity | 위험 배분 | 위험기여 균등화 | 재현 불가: 보편적인 단일 추정창·공분산·자산 우주가 없음 |

정확한 ETF 프록시와 공통기간, 원전 차이는 [3차 배치 보고서](batches/03-multi-asset-allocation.md)에 기록한다.

PAA2의 12개 위험자산, 방어비중 공식과 실제 ETF 적용 결과는 [4차 배치 보고서](batches/04-paa2.md)를 따른다.

## 5차 배치: 이동평균 내부 확장

기존 200일 SMA, Golden Cross와 BLL VMA의 추가 검증으로 53개 이동평균 신호를 사전 고정했다. QQQ 신호로 TQQQ·현금을 운용하는 단독형 106개와 QQQ·TQQQ 신호를 VO의 비중 상한·하한·증감 확인에 결합한 352개를 비교했다.

이는 새로운 공개 모델의 원전 재현이 아니라 기존 이동평균 아이디어의 내부 견고성 검사다. 정확한 조합과 결과는 [5차 배치 보고서](batches/05-moving-average-vo.md)를 따른다.

## 6차 배치: VAA와 DAA

| 모델 | 계열 | 공개 기본 규칙 | 처리 |
| --- | --- | --- | --- |
| Vigilant Asset Allocation G4 | 방어적 듀얼 모멘텀 | G4 전체의 13612W 부호로 위험/방어 전환, Top1 | ETF 프록시로 백테스트 |
| Defensive Asset Allocation G12 | 카나리·상대 모멘텀 | EEM/AGG 카나리 비례 방어, G12 Top2 | ETF 프록시로 백테스트 |

두 모델 모두 월말 신호와 다음 거래일 시가 체결로 실행했다. 원문의 VWO/BND는 EEM/AGG로 대체했으며 정확한 규칙과 결과는 [6차 배치 보고서](batches/06-defensive-allocation.md)를 따른다.

## 7차 배치: 블라인드 공개 모델 탐색

| 모델 | 계열 | 공개 기본 규칙 | 처리 |
| --- | --- | --- | --- |
| Flexible Asset Allocation | 다중요인 전술배분 | 4개월 수익·변동성·상관 순위 1/0.5/0.5, Top3, 절대모멘텀 SHY | ETF 대체형 백테스트 |

블라인드 탐색이 함께 제안한 GTAA-5와 PAA2는 기존 3·4차와 중복이었다. 원전 재검증 결과 GTAA의 GSCI를 기존 연구가 DBC로 대체했고, 원문 PAA2의 방어자산은 IEF 단독이지만 기존 4차는 SHY/IEF 상대선택 변형을 적용했음을 명확히 했다. FAA의 정확한 계산 관례와 결과는 [7차 배치 보고서](batches/07-flexible-asset-allocation.md)를 따른다.

## 9차 배치: ERC 수치 재현성

| 모델 | 계열 | 공개 규칙 | 처리 |
| --- | --- | --- | --- |
| Antonacci Equities Dual Momentum | 듀얼 모멘텀 | 미국/해외 12개월 승자를 같은 기간 T-bill과 비교 | 재현 불가: 허용 데이터에 T-bill hurdle 없음 |
| ERC 8-ETF 변형 | 위험 배분 | 252일 표본 공분산, 월말 동일 위험기여 | 첫 신호에서 사전등록 수치 허용오차 실패 |

ERC 논문은 1년 일별 공분산과 월말 리밸런싱을 이론의 보편적 기본값이 아니라 세 실증 예시의 공통 관례로 사용했다. 13계열 글로벌 예시를 8개 ETF로 축약하면 위험예산과 공분산 구조가 모두 달라지므로 원문 포트폴리오 재현으로 부르지 않는다. 정확한 사전등록과 실패 결과는 [9차 배치 보고서](batches/09-erc-8etf.md)를 따른다.

## 10차 배치: Permanent Portfolio

| 모델 | 계열 | 공개 기본 규칙 | 처리 |
| --- | --- | --- | --- |
| Harry Browne Permanent Portfolio | 영구 자산배분 | 주식·장기 국채·금·현금 각 25%, 연례 점검에서 15% 미만 또는 35% 초과 시 전부 25% 복원 | SPY/TLT/GLD/SHY 대체형이 독립 게이트를 통과해 외부 참고 전략으로 승격 |

블라인드 탐색이 함께 제안한 GTAA-5와 VAA-G4는 기존 3차·6차 연구와 중복이었다. 기존 3차의 `permanent_25`는 초기 25% 배분 뒤 보유하는 정적 비교군으로, Browne의 연례 15/35 리밸런싱 규칙과 다르다. 정확한 규칙과 결과는 [10차 배치 보고서](batches/10-permanent-portfolio.md)를 따른다.

## 자동 탐색 6회차: LAA와 AAA 재현성

| 모델 | 계열 | 공개 규칙 | 처리 |
| --- | --- | --- | --- |
| Keller Lethargic Asset Allocation | 경제·추세 혼합 배분 | IWD·GLD·IEF 각 25%, 나머지 25%는 실업률·SPY 추세에 따라 QQQ/SHY | 재현 불가: IWD와 당시 공개 UNRATE vintage 부재 |
| Butler 외 Adaptive Asset Allocation | 모멘텀·최소분산 | 다중자산 6개월 모멘텀 선택 후 최소분산 | 재현 불가: 저자 최종 알고리즘·공분산·solver 관례 미공개 |

LAA 최종형은 전월 실업률이 전월까지 12개월 평균보다 높고 월말 SPY가 현재 포함 10개월 SMA보다 낮을 때만 QQQ 25%를 SHY로 바꾸며, 전체 네 슬리브를 매월 25%로 재조정한다. 그러나 논문은 FRED 최신 계열을 한 달 지연해 사용했을 뿐 ALFRED 실시간 빈티지와 개정치 동결 절차를 정의하지 않는다. 최신 수정치를 과거 발표일에 적용하면 미래정보가 되며 IWD를 IWM 등으로 바꾸면 가치주 슬리브의 정체성도 훼손된다.

AAA 논문의 Top5 동일비중과 역변동성은 중간 예시이고, 2013년 Exhibit 5의 Top5 최소분산도 저자가 최종형으로 권고하지 않았다. 2015년판은 `6개월 모멘텀이 단면 평균 이상`인 자산으로 표현이 바뀌었고 공분산 창, 제약, solver와 체결을 고정하지 않는다. 국제 REIT 자료도 없어 현재 ETF만으로 원문 포트폴리오를 재현할 수 없다. 규칙과 입력이 공개되면 결과 실행 전에 별도 사전등록한다.

## 자동 탐색 7회차: 7Twelve와 Worldwide Ultimate Buy & Hold

| 모델 | 계열 | 공개 규칙 | 처리 |
| --- | --- | --- | --- |
| Craig Israelsen 7Twelve Core | 12슬리브 전략적 자산배분 | 미국 대·중·소형주, 선진국·신흥국, REIT, 천연자원주, 원자재, 미국 종합채, TIPS, 국제채, 현금 각 1/12; 연례 재조정 | 재현 불가: 중형주·천연자원주·TIPS·국제채 자료 부재 |
| Paul Merriman Worldwide Ultimate Buy & Hold | 글로벌 팩터 자산배분 | 미국 대형 혼합·가치, 소형 혼합·가치, REIT와 국제 대형 혼합·가치, 소형 혼합·가치, 신흥국 각 10% | 재현 불가: 미국 대형가치·소형가치 및 국제 가치·소형 슬리브 자료 부재 |

7Twelve의 12개 슬리브는 [저자 공식 소개 자료](https://www.7twelveportfolio.com/Downloads/7Twelve-Model-Intro.pdf)에 제시된 Core 구조다. 현재 자료의 SPY·IWM·EFA·EEM·VNQ·DBC·AGG·SHY만으로는 서로 다른 네 필수 슬리브를 보존할 수 없다. 특히 IWM을 중형주와 소형주에 중복 사용하거나 DBC를 천연자원 주식에도 쓰는 것은 분산 구조를 바꾸므로 원형 재현으로 보지 않는다.

Merriman의 [공식 Ultimate Buy & Hold 자료](https://www.paulmerriman.com/ultimate-buy-and-hold-2026)는 혼합/가치와 대형/소형을 별도 슬리브로 유지하는 구조다. SPY·IWM·EFA로 가치 및 국제 소형 슬리브까지 대체하면 팩터 분산이라는 전략 정체성이 사라진다. 두 후보 모두 규칙 자체는 단순하지만 현재 허용 자료로는 정확한 자산 노출을 만들 수 없어 사전등록과 백테스트를 수행하지 않았다. 누락 ETF 또는 동등한 총수익 지수가 추가되면 결과를 보기 전에 별도 사전등록한다.

## 자동 탐색 9회차: 개별종목·재무 데이터 전략

| 모델 | 계열 | 공개 규칙 | 처리 |
| --- | --- | --- | --- |
| Piotroski F-score | 펀더멘털 가치 | 고 BM 기업에 9개 재무 건전성 신호 적용 | 재현 불가: 재무제표·장부가·공시시점·개별종목 부재 |
| Gatev–Goetzmann–Rouwenhorst pairs | 통계적 차익거래 | 12개월 형성, 거리 최소 20쌍, 2σ 진입, 6개월 거래 | 재현 불가: CRSP 개별종목 유니버스·상장폐지/거래가능성 자료 부재 |
| Dogs of the Dow | 배당 가치 | 당시 DJIA 중 고배당 10종목 동일가중·연례 교체 | 재현 불가: 역사적 DJIA 구성과 종목별 배당 자료 부재 |

[Piotroski 원전 안내](https://www.gsb.stanford.edu/faculty-research/publications/value-investing-use-historical-financial-statement-information), [GGR 원전](https://www.nber.org/papers/w7032)과 [S&P DJI의 Dogs 설명](https://www.spglobal.com/spdji/en/education/article/modern-dogs-introducing-the-dow-jones-us-high-dividend-10-index/)을 독립 검증했다. 세 모델 모두 규칙의 핵심은 공개돼 있으나 현재의 ETF OHLC만으로 필요한 원형 유니버스와 시점가용 입력을 만들 수 없다. ETF 소수 종목에 규칙을 적용하는 것은 별도 변형이므로 사전등록과 결과 실행을 하지 않았다.

## 자동 탐색 10회차: 옵션 인컴 지수

| 모델 | 계열 | 공개 규칙 | 처리 |
| --- | --- | --- | --- |
| Cboe BXM BuyWrite | 커버드콜 | S&P 500 보유와 월별 ATM SPX 콜 매도 | 재현 불가: 옵션 호가·VWAP·SOQ 정산 자료 부재 |
| Cboe PUT PutWrite | 담보부 풋매도 | T-bill 담보와 월별 ATM SPX 풋 매도 | 재현 불가: 옵션 가격·정산 및 T-bill 할인율·담보 자료 부재 |

[Cboe BXM 방법론](https://cdn.cboe.com/api/global/us_indices/governance/BXR_Methodology.pdf)과 [Cboe PUT 방법론](https://cdn.cboe.com/api/global/us_indices/governance/Cboe_SP_500_PutWrite_Indices_Methodology.pdf)을 검증했다. 두 전략은 SPY 가격만으로 옵션 프리미엄을 추정하면 핵심 손익을 임의 생성하게 되므로 ETF OHLC 변형으로 실행하지 않는다. 함께 검토한 managed-futures 추세추종은 기존 MOP 원전 재현 불가 기록과 중복이다.

## 자동 탐색 11회차: IBS와 Connors RSI 25

| 모델 | 계열 | 공개 규칙 | 처리 |
| --- | --- | --- | --- |
| Pagonidis IBS | 일중 평균회귀 | IBS≤0.2 종가 매수, IBS≥0.8 종가 공매도, 다음 종가 청산 | 재현 불가: 원문의 당일 종가 진입을 다음 시가로 바꾸면 1일 효과의 측정 구간이 달라짐 |
| Connors RSI 25 | 단기 평균회귀 | SPY>200일 SMA, RSI(4)<25 1 unit 매수, <20 추가, >55 청산 | 재현 불가: 공개 규칙에서 1 unit의 자본 대비 비중을 단일 수치로 확정하지 못함 |

[IBS 원문](https://qusma.com/wp-content/uploads/2013/09/The-IBS-Effect-Mean-Reversion-in-Equity-ETFs1.pdf)은 `IBS=(C-L)/(H-L)`와 포함 경계·1거래일 long/short 시험을 명시하지만 신호일 종가 체결이 전략 정의에 결합돼 있다. 저장소의 다음 거래일 시가 체결로 옮기면 원전의 종가-다음 종가 수익이 아니라 다음 시가-다음 종가 수익을 측정한다. `H=L` 처리도 미정이다.

[Connors 공식 공개 규칙](https://connorsresearch.com/connors-research-traders-journal-volume-1-does-mean-reversion-still-work/)은 RSI 기간과 진입·추가·청산 경계를 고정하지만, 공개 페이지에서 `1 unit`의 자본 비율과 최대 총노출을 재현 가능한 수치로 확정하지 못했다. 임의로 50%씩 두 번 매수하지 않고 사전등록과 결과 실행을 생략한다.

## 11차 배치: 조던 나스닥 -3% 규칙

| 모델 | 계열 | 사전등록 규칙 | 처리 |
| --- | --- | --- | --- |
| 2020년 책 계열 공개 프록시 | 급락 후 위험회피 | IXIC -3% 후 QQQ→TLT, 1개월/2개월 또는 8연속 상승 후 복귀 | 공개자료 공백을 고정한 프록시; 독립 목적 미달 |
| TQQQ 전량회피 | 시장 상태 | 정상 100%, 공황·대공황 0% | 견고성 비교 |
| TQQQ 레버리지 등가 | 시장 상태 | 정상 100%, 공황 1/3, 대공황 0% | 최근·롤링·VO 게이트 실패, 연구 기록 |
| TQQQ 2/3 | 시장 상태 | 정상 100%, 공황 2/3, 대공황 0% | 견고성 비교; 사후 선택 금지 |

2018년 공개 원형은 장기 세계 1등주를 -3% 날에도 매도하지 않았고, 널리 알려진 전량매도 규칙은 2020년 책 계열이다. 말뚝박기·리밸런싱·V자 반등은 이후 파라미터가 바뀐 별도 변형이라 제외했다. 기존 IXIC 3% 실행 전략은 같은 시장 상태에 TQQQ ZigZag·ATR·하락 구간 배분을 결합한 모델이므로 단순형과 직접 비교하되 중복 모델로 치환하지 않았다. 정확한 출처·가정과 결과는 [11차 배치 보고서](batches/11-jordan-ixic-three-percent.md)를 따른다.

## 13·14차 배치: VO 급반등·연속 상승 내부 확장

| 모델군 | 계열 | 사전등록 규칙 | 처리 |
| --- | --- | --- | --- |
| 온라인 저점 반등 + E 손절 | VO addon | 누적저점에서 10·15·20% 반등, 실제 다음 시가 아래 종가에서 추가 비중 제거 | 반복 손절로 전체 MDD·TUW 실패 |
| 5일 급등 + E 손절 | VO addon | TQQQ 5일 10·15·20% 상승 진입, 실제 매수가 손절 | 닷컴 방어·롤링 최악 실패 |
| 최근 고점·5/20 돌파 + E 손절 | VO addon | 상승률·고점 결합 또는 새 5/20 상향돌파 | 5/20 CAGR 개선에도 위험 화면 실패 |
| QQQ·TQQQ 연속 상승 + E 손절 | VO addon | 2·3·5개 엄격한 양의 일수익, 손절 뒤 새 streak 필요 | 5일형 위험 근접, 수익·롤링 실패 |
| 연속 상승 + 누적수익 + E 손절 | VO addon | QQQ/TQQQ streak와 QQQ 2·3% 또는 TQQQ 6·9% 결합 | 승격 실패 |

두 배치는 최근 VO 부진을 본 뒤 설계한 내부 규칙이며 공개 전략 재현이나 미관측 검증이 아니다. 최초의 잘못된 저점/latch 종료 결과는 폐기하고, 실제 다음 시가 E 손절로 교정해 25개를 재실행했다. 정확한 사전등록과 결과는 [13차](batches/13-vo-rebound-entry.md)와 [14차](batches/14-vo-consecutive-up.md) 보고서를 따른다.

## 15차 배치: VO V자 반등 참여 제어

| 모델군 | 역할 | 규칙 | 처리 |
| --- | --- | --- | --- |
| 구간당 1회 | VO addon | 빠른 신호 뒤 고변동성 구간에서 한 번만 추가 참여 | 원래 화면 실패; 사용자 공격형 프로필에서 5/20형 선택 후보 |
| 쿨다운·한시 참여 | VO addon | 손절 뒤 20·60일 대기 또는 10·20일 보유 | 수익 개선형도 위험 게이트 실패 |
| 추적손절·단계 진입 | VO addon | 이익 보호 또는 +25→50%p 확인 진입 | 반복 손실·지연으로 승격 실패 |

13·14차를 본 뒤 설계한 회고적 후속 연구다. 원래 사전 화면에서는 24개 모두 탈락했다. 이후 사용자가 MDD 허용을 5%p로 높인 별도 공격형 프로필에서는 5/20 상향돌파 구간당 1회형을 선택 addon 후보로 분류했고, 2026-11-07부터 현재 운용과 일일 알림에서 활성화했다.

## 17차 배치: TQQQ·QQQ·현금 고정비중

| 모델군 | 계열 | 사전등록 규칙 | 처리 |
| --- | --- | --- | --- |
| 달력 constant-mix | 고정 자산배분 | 10%p 전체 비중 격자, 일·주·월·분기·연말 복원과 무리밸런싱 | 연 1회가 대표 비율에서 우세; 연구 기록 |
| 이탈 밴드 constant-mix | 고정 자산배분 | 매일 확인, TQQQ·QQQ 목표에서 5·10·20%p 이탈 시 전체 복원 | 20%p 일부 영역이 QQQ보다 개선했으나 희소 사건·임계값 민감성으로 미승격 |

Perold·Sharpe의 constant-mix 원리와 ProShares의 레버리지 포지션 리밸런싱 자료를 독립 검증했다. TQQQ/QQQ 또는 TQQQ/현금 50:50을 표준 최적값으로 정한 권위 있는 원전은 없으므로 전체 simplex와 해석 가능한 1/3·1/2·2/3 기준점을 결과 전에 등록했다. 50:50 두 유형은 전체 MDD가 -87%~-97%로 깊었고, 일·주간 거래는 연간보다 수익·손실·회복과 비용이 모두 불리했다. 정확한 결과는 [17차 배치 보고서](batches/17-fixed-weight-leveraged-allocation.md)를 따른다.

## 18차 비레버리지 ETF 조사 · 2026-12-24

[신호와 원전](preregistrations/unlevered-toss.yaml) · [선택 실험](preregistrations/unlevered-selection.yaml) · [독립 평가](batches/18-unlevered-toss.md)

- 1·5차 Faber, 이동평균, 12개월 절대모멘텀, Halloween과 신호가 겹친다. 이번에는 QQQ 또는 SPY 자체를 거래했다. 17차의 QQQ·현금 고정비중은 비교군으로만 재사용했다.
- 1차 Connors와 다른 TPS 분할매수, 20일 양방향 채널의 롱·현금 대체, Calhoun 청산 규칙, Supertrend, SPXAV10P의 ETF 대체를 구분했다. Moreira–Muir는 고정 상수와 100% 상한, GEM은 미국 주식 두 종목과 현금으로 변형해 원전 재현 판정을 바꾸지 않았다.
- 자체 설계는 고저폭·하방 위험·고점 이탈·양봉 비율·야간과 장중 수익·분할 진입, 업종 순환·최소분산·금과 국채 분산, 전년도까지 5년 순위와 규칙 평균·중앙값을 다뤘다. 비교군과 인접 설정은 별개의 신규 공개 전략으로 집계하지 않는다.

## VO 조정과 미국 시장 탐색

- [19차](batches/19-vo-frontier.md) · [VO 조정 27계열](preregistrations/vo-frontier.yaml) × 3설정. 18차의 변동성·양봉·고점 신호를 기존 VO 비중 결정, 5/20 추가 참여에 적용한 자체 변형. 기존 VO나 QQQ 단독 신호를 신규 공개 전략으로 집계하지 않는다.
- [20차](batches/20-us-lab.md) · [독립 질문과 적용 범위](preregistrations/us-lab.yaml). SPY 장중·야간, 거시환경·발표 일정, 적립·인출·투자 지연, 일일 재설정, 업종 분산·회복 진단. 업종 9종과 SPY로 월 균등·보유 비교군을 포함한 36개 포트폴리오. 기존 모멘텀과 균등 배분 원리를 사용한 실험도 포함한다.

## 21차 위험 신호 후속 검증

[등록](preregistrations/us-stress.yaml) · [후속 검증](preregistrations/us-stress-audit.yaml) · [보충 시점](preregistrations/us-stress-timing.yaml) · [결과](batches/21-us-stress.md)

19·20차의 양봉·추세·업종 통계에 옵션 기간구조·금리·복합 경계를 적용한 14계열, 42개 신호와 네 가지 사용법을 평가했다. 5/20은 실제 진입 체결과 재시도 상태를 구분했다. 발표·생활비·적립·민감도 대조는 독립 공개 모델 수에 합산하지 않는다.
