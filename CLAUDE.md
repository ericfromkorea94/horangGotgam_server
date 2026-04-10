# CLAUDE.md — be

해청농원 주문 백엔드. Flask + gunicorn, 2-worker sync. 주문/재고/날짜 관리는 Google Sheets, 주문 조회 일부는 MongoDB, 주문서 OCR(관리자용)은 Google Cloud Vision.

---

## 핵심 개념

- **진입 모듈**: `horangApp_admin.py` (Flask app). 스토어프론트 엔드포인트 + admin 엔드포인트가 한 앱에 공존.
- **Sheet ID**: 환경변수 `SHEET_ID` (곶감), `SHEET_ID_DURUP` (두릅). 컨테이너 기동 시점에 로드됨 → `.env` 변경 시 **재기동 필수**.
- **데이터 저장소**: 주문 append는 Google Sheets, 주문 조회 캐시/체크는 MongoDB(`MONGO_*` env), OCR은 `google_ocr.py`.
- **인증**: `auth/horang-gotgam-*.json` (GCP 서비스 계정 키). gitignored.

---

## 로컬 실행 (docker compose)

프로젝트 루트(`/home/son/prj/horangGotgam`)의 `docker-compose.yml` 사용:

```bash
# be/.env 필요 (MONGO_*, SHEET_ID, SHEET_ID_DURUP)
docker compose up -d --build
docker logs -f horang_be
# → http://127.0.0.1:5008
```

컨테이너 이름: `horang_be`. 포트: `127.0.0.1:5008:5008`. 볼륨 마운트: `./be:/app`.

---

## 엔드포인트 요약

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/load-order` | 재고·가용 날짜 로드 (곶감) |
| POST | `/submit-order` | 곶감 주문 시트 append |
| POST | `/submit-order-durup` | 두릅 주문 시트 append |
| GET | `/check-order?name&phoneNumber` | 주문 조회 |
| POST | `/update-order` | 관리자: 재고/설정 업데이트 |
| POST | `/add-date`, `/delete-date` | 관리자: 날짜 관리 |
| POST | `/image-text` | 관리자: 주문서 이미지 OCR |

---

## 주문 Payload (durup 기준, FE `submit-order.js:buildFormData` 참조)

```json
{
  "productType": "durup",
  "sheetName": "설문지 응답",
  "reserveDate": "즉시배송",
  "send_name": "...", "send_contact": "010...",
  "rcv_name": "...", "rcv_contact": "010...", "rcv_address": "...",
  "request_etc": "", "request_delivery": "",
  "durup1": "1", "durup2": "",
  "totalAmount": 29000
}
```

- `totalAmount`는 FE `calculateTotal()`에서 상품합계 + 배송비(50,000원 미만 시 4,000원 가산)까지 계산한 값. **BE는 배송비 재계산을 하지 않고 받은 값 그대로 시트에 기록**.
- 곶감 payload는 `product1~product5` + `reserveDate`(날짜 지정) 사용, 두릅은 `durup1`(산두릅) + `durup2`(곁순두릅) + `reserveDate: "즉시배송"` 고정.

---

## 자주 건드리는 파일

| 목적 | 파일 |
|---|---|
| 엔드포인트 / 라우팅 | `horangApp_admin.py` |
| 시트 append/조회 로직 (곶감+공용) | `google_sheets.py` |
| 시트 durup 전용 (legacy) | `google_sheets_durup.py` |
| OCR | `google_ocr.py` |
| MongoDB | `mongo_server.py` |
| 의존성 | `requirements.txt` |
| 컨테이너 | `Dockerfile` |

---

## 주의사항

- `.env`, `auth/` 모두 gitignored. 시트 ID·서비스 계정 키 노출 금지.
- `SHEET_ID_DURUP` 등 env 변경은 컨테이너 재기동이 있어야 반영됨 (`os.environ[...]` 모듈 로드 시점 1회만 읽음).
- `google_sheets.append_data`는 `productType` 필드로 곶감/두릅 행 포맷을 분기. 시트의 컬럼 순서와 **하드 커플링**되어 있으므로 시트 구조 변경 시 양쪽 동기화 필요.
- `Dockerfile`·`docker-compose.yml`은 be/.gitignore에 포함되어 있어 be 레포 자체에는 트래킹되지 않음 (루트 `docker-compose.yml`이 프로젝트 수준 오케스트레이션 담당).
- 시트 쓰기는 외부 시스템에 대한 실제 기록이므로, 테스트 주문 전송 시 식별 가능한 문자열(예: "테스트주문", "실제배송금지")을 넣어 나중에 정리 쉽게.
