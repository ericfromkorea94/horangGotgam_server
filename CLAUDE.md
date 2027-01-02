# 해청농원 주문 API

`horangApp_admin.py`가 Flask 진입점이다. Gunicorn 워커 두 개를 사용한다. 운영 주문은 Google Sheets, 판매 설정은 MongoDB에 보관한다. 개발에서는 별도 SQLite 볼륨을 사용한다.

## 실행과 설정

워크스페이스 루트에서 실행한다. 운영은 `be/.env`에 `MONGO_USER`, `MONGO_PWD`, `MONGO_CLUSTER`, `MONGO_DB`, `SHEET_ID`, `SHEET_ID_DURUP`, `PRODUCT_TYPE`, `ADMIN_PASSWORD`, `ADMIN_SECRET`을 설정한다. 두 상품은 `SHEETS_CREDENTIALS`로 지정한 서버 인증을 공유한다. 운영은 X.509 Workload Identity Federation을 사용하며 기존 서비스 계정 JSON도 지원한다. [인증서 갱신과 전환 절차](deploy/README.md#운영-google-sheets-인증)를 따른다. 인증 파일은 커밋하지 않는다.

```sh
docker compose up -d --build be
docker compose run --rm --no-deps be python -m unittest test_orders test_store_settings
```

- 초기 판매 연결은 `PRODUCT_TYPE`, `SHEET_ID`(곶감, 응답 탭), `SHEET_ID_DURUP`(두릅, 설문지 응답 탭)을 따른다. 관리자 홈의 **판매 연결**에서 상품, 문서 주소 또는 ID, 탭 이름을 저장하면 모든 워커가 재시작 없이 전환된다. 웹에서 저장한 값이 우선한다. 서버 기본값으로 되돌리려면 ‘서버 기본값 불러오기’ 후 저장한다.
- 관리자 비밀번호와 서명 키는 서버 환경변수로만 설정한다. `ADMIN_SECRET`은 `openssl rand -hex 32`로 환경별로 다르게 만들고 워커 간에는 동일하게 유지한다. 로그인 실패는 워커당 분당 5회까지 허용한다. 토큰 유효 기간은 1시간이다.
- 이미지 인식은 기본적으로 컨테이너에서 Tesseract로 처리한다. 운영에서 전용 Vision 키를 지정한 경우에만 Google Vision을 사용한다. 인식 결과는 관리자가 검토한다.
- 운영 포트는 127.0.0.1의 5008, 개발 포트는 5009다. [Nginx와 개발 컨테이너](deploy/README.md)를 참조한다. 모의 주문은 개발 환경에서만 진행한다.

## API

| 메서드 | 경로 | 용도 |
|---|---|---|
| GET | `/store-config` | 상품, 가격, 최소·최대 수량과 배송비 |
| GET | `/load-order` | 위 항목과 판매 연도, 마감 여부, 발송일, 주문 가능 수량 |
| POST | `/submit-order`, `/submit-order-durup` | 곶감 또는 두릅 접수 |
| POST | `/check-order` | 주문자 이름과 전체 전화번호 또는 주문번호와 연락처 끝 네 자리 |
| POST | `/admin/login` | 비밀번호를 확인하고 토큰 발급 |
| GET, POST | `/admin/store-settings` | 관리자 판매 상품과 상품별 시트 연결 조회·저장 |
| POST | `/admin/store-settings/check` | 문서 제목, 탭 이름, 열 수와 보호 범위 확인 |
| POST | `/admin/order`, `/image-text` | 관리자 수기 주문과 이미지 인식 |
| GET | `/get-all-data`, `/count-box` | 관리자 포장 목록과 수량 집계 |
| POST | `/update-order`, `/add-date`, `/delete-date` | 관리자 판매 설정과 발송일 관리 |

관리자 전용 요청에는 `Authorization: Bearer <token>`을 보낸다. 고객 조회 본문은 `{name, phoneNumber}` 또는 `{orderNumber, phoneNumber}` 형식이다. 같은 이름이나 주문번호의 조회는 분당 12회까지 허용한다. 고객 응답에는 마스킹한 이름과 연락처를 사용하며 상세 주소는 제외한다.

## 판매 연결

- 운영은 `/app/.runtime/store-settings.sqlite3`, 개발은 `/data/store-settings.sqlite3`를 보존한다. 운영은 현재 단일 호스트의 바인드 마운트를 사용한다. 개발의 문서와 탭은 SQLite 내에서 주문을 구분하는 용도다.
- 관리자만 문서 주소, 탭 이름과 편집자로 공유할 계정 주소를 볼 수 있다. 저장 요청에는 `productType`, `sheets`(곶감 `gotgam`과 두릅 `durup`의 각 `url`·`tab`), 마지막으로 읽은 `version`만 보낸다. 연결 확인은 `productType`과 `sheet`를 받는다. 새 연결 또는 판매 전환 시 서버가 메타데이터를 다시 읽는다. 쓰기 시험을 하지 않으므로 편집 권한과 열 순서는 직접 확인한다.
- 접수 중에는 판매 연결의 읽기 트랜잭션을 유지한다. 변경이 겹쳐 저장이 거절되면 최신 설정을 다시 불러온다. 판매 대상이 바뀌면 `/load-order`의 `storeVersion`이 바뀐다. 이 값을 주문 요청과 포장 목록 조회에 함께 보내면 이전 화면의 요청은 409로 거절된다.
- 기존 주문은 원래 문서에 남는다. 주문 조회와 포장 목록은 선택한 상품의 현재 탭을 사용한다. 메뉴 관리의 판매 연도와 접수 여부는 공통으로 유지된다.

## 주문과 재시도

- 가격과 배송 정책은 `orders.py`에서 변경한다. 곶감은 상품 합계가 5만 원 미만이면 배송비 4천 원을 더한다. 두릅은 별도 배송비가 없고 곁순두릅은 최소 2kg이다. 곶감 수량 설정은 주문 한 건당 최대치다.
- 서버가 접수 직전에 마감, 날짜, 수량, 가격과 연락처를 검증한다. 곶감의 발송일과 요일은 관리자 설정 `currentYear`를 따른다. 두릅은 즉시배송으로 처리한다.
- 클라이언트는 주문마다 무작위 32자리 소문자 16진수 `requestId`를 발급해 재시도 시 재사용한다. 응답의 `orderNumber`와 `totalAmount`는 서버에서 정한다. 주문번호는 `HG-XXXX-XXXX-XXXX-XXXX` 형식이다.
- `order_requests.py`가 워커 간 접수를 조정한다. 운영은 `/app/.runtime/order-requests.sqlite3`, 개발은 `/data/order-requests.sqlite3`를 유지한다. 컨테이너를 재생성할 때 이 디렉터리와 서명 키가 유지돼야 기존 요청을 식별할 수 있다. 여러 호스트에 수평 확장할 때는 공유 저장소가 필요하다.
- 시트 쓰기가 중간에 끊기면 120초 동안 재접수를 보류한다. 이후 시트의 주문번호를 확인해 접수 결과를 반환하거나 기존 번호로 재시도한다. 주문 요청과 조회 입력 원문은 로그에 남기지 않는다.
- `sheet_rows.py`에서 시트 열 순서를 관리한다. C열은 주문번호, H·J열은 문자열 전화번호다. 상품 합계·배송비·총액은 곶감 U·V·W열, 두릅 R·S·T열을 사용한다. 기존 행은 조회 시에만 전화번호와 금액을 보정한다.
