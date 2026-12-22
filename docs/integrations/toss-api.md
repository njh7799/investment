# 토스증권 Open API 연동

토스증권 연동은 [공식 문서](https://developers.tossinvest.com/docs)와 [공식 OpenAPI 명세](https://openapi.tossinvest.com/openapi-docs/latest/openapi.json)를 기준으로 한다.

## 설정과 실행

`.env.example`을 루트 `.env`로 복사하고 Client ID와 Client Secret을 설정한다. `.env`는 Git에서 제외된다.

```bash
cp .env.example .env
```

```dotenv
TOSS_CLIENT_ID=발급받은_Client_ID
TOSS_CLIENT_SECRET=발급받은_Client_Secret
```

토스증권 WTS의 Open API 설정에서 현재 공인 IP를 허용한 뒤 실행한다.

```bash
python scripts/toss_api.py
```

## API 규칙

- 인증은 OAuth 2.0 Client Credentials Grant를 사용한다.
- 계좌 목록은 `GET /api/v1/accounts`로 조회한다.
- 계좌별 API의 `X-Tossinvest-Account` 헤더에는 `accountNo`가 아닌 계좌 목록 응답의 `accountSeq`를 사용한다.
- 보유주식은 `GET /api/v1/holdings`, 원화·달러 현금 매수 가능 금액은 `GET /api/v1/buying-power`로 조회한다.
- `cashBuyingPower`는 예수금이 아니라 미수거래를 제외한 통화별 현금 매수 가능 금액으로 표현한다.

## 시장 데이터

- QQQ, TQQQ, SPY 일봉은 `GET /api/v1/candles`에 `interval=1d`, `adjusted=true`를 지정해 조회한다.
- 한 응답은 최대 200개 봉이므로 `nextBefore`가 없어질 때까지 페이지를 순회한다.
- `adjusted=true`는 액면분할을 반영하지만 현금배당을 과거 가격에 소급하지 않는다. 백테스트는 별도 배당 현금도 더하지 않는다.
- `MARKET_DATA_CHART` 한도는 실제 응답의 `X-RateLimit-*` 헤더를 기준으로 한다. 2026년 10월 28일 확인한 한도는 초당 20회였고, 수집기는 여유를 두어 초당 10회로 제한한다. 429 응답 시 `Retry-After` 또는 `X-RateLimit-Reset` 이후 재시도한다.
- 응답에 포함될 수 있는 진행 중 당일 봉은 제외하고, Nasdaq 장 마감 후 2시간이 지난 거래일까지 저장한다.
- IXIC와 나머지 미국 상장 ETF는 Yahoo Finance 원시 OHLC를 사용한다.

## 보안

- Client ID와 Client Secret은 루트 `.env`에서만 읽는다.
- 실제 자격증명, access token과 전체 계좌번호를 코드, 문서, 로그, 테스트 fixture나 커밋에 남기지 않는다.
- 실시간 계좌 응답은 사용자가 저장을 요청하지 않으면 파일로 기록하지 않는다.
- 계좌번호는 기본적으로 끝 네 자리만 남기고 마스킹한다.

미국 정규장 개장 시 실계좌와 호가로 수행하는 [읽기 전용 모의 운용](paper-open.md)은 주문 전송 경로를 차단한다.
