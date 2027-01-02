# 해청농원 API 배포

| 환경 | 공개 경로 | 업스트림 | 저장소 |
|---|---|---|---|
| 운영 | https://api.ericfromkorea.com/horang | 127.0.0.1:5008 | Google Sheets, MongoDB |
| 개발 | https://api.dev.ericfromkorea.com/horang | 127.0.0.1:5009 | 별도 Docker 볼륨의 SQLite |

개발 HTTPS는 LAN, Tailscale, 루프백 주소에서만 허용한다. 프록시 앞에서 외부 요청을 LAN 주소로 변환하면 IP 제한이 무효화될 수 있다. 개발 이미지 인식은 컨테이너의 Tesseract만 사용한다. 운영은 기존 루트 Compose 설정을 유지한다.

## 운영 Google Sheets 인증

곶감과 두릅은 같은 서비스 계정으로 Sheets API를 호출한다. `be/.env`의 `SHEETS_CREDENTIALS=./auth/horang-wif.json`이 컨테이너 안에서 읽을 설정 파일을 지정한다. 관리자 **판매 연결**에 표시되는 계정에 두 문서를 각각 편집자로 공유한다. 상품이나 문서만 바꿀 때는 웹에서 설정하면 된다.

- [Google의 X.509 인증 설정](https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-x509-certificates)에 따라 전용 발급자와 서버 인증서를 사용한다. 서버 인증서의 CN을 `google.subject`에 매핑하고 CN과 URI가 일치하는 경우만 허용한다. 해당 주체에만 주문용 서비스 계정의 `roles/iam.workloadIdentityUser`를 부여한다. 운영 앱의 OAuth 범위는 Sheets 하나다.
- `be/auth/`와 하위 디렉터리 권한은 700, 인증 파일 권한은 600으로 유지한다. `horang-wif.json`은 `/app/auth/horang-wif/certificate-config.json`을 참조한다. 이 파일이 지정하는 `client.pem`과 `client.key`가 모두 필요하다. 설정과 키를 Git, 이미지, 브라우저에 넣지 않는다.
- 단기 액세스 토큰은 워커별로 재사용하고 자동으로 갱신한다. 서버 인증서 만료일은 워크스페이스 루트에서 `openssl x509 -in be/auth/horang-wif/client.pem -noout -enddate`로 확인한다. 최초 발급분은 2030년 1월 1일 UTC에 만료된다.

### 갱신과 복구

1. 만료 전에 새 전용 CA와 동일한 CN 및 URI를 가진 서버 인증서를 발급한다. 최초 CA의 개인 키는 보관하지 않았다. 기존 신뢰 앵커를 유지한 채 새 CA의 공개 인증서를 제공자에 추가한다.
2. 새 인증서, 개인 키, 인증 설정에 별도 경로를 사용한다. 새 설정을 지정한 일회성 컨테이너에서 두 문서의 탭과 편집자 공유 상태를 확인한다. 기존 설정은 검증이 끝날 때까지 보관한다.
3. `be/.env`의 `SHEETS_CREDENTIALS`만 새 경로로 변경하고 워크스페이스 루트에서 `docker compose up -d --build --wait be`를 실행한다. 관리자 **판매 연결**에서 계정 주소와 두 상품의 **연결 확인** 결과를 점검한다. 이 확인은 시트에 행을 쓰지 않으므로 편집자 권한은 문서 공유 설정에서 따로 확인한다.
4. 문제가 생기면 이전 인증 설정 경로를 지정하고 같은 명령으로 컨테이너를 재생성한다. 이전 서비스 계정 JSON도 명시적으로 지정할 수 있다. 갱신이 검증되면 사용하지 않는 신뢰 앵커와 권한을 정리한다.

## 개발 컨테이너

워크스페이스 루트에서 실행한다. 최초 설치 시에만 be/deploy/.env에 PRODUCT_TYPE, ADMIN_PASSWORD, ADMIN_SECRET을 작성한다. ADMIN_SECRET은 운영과 별개로 openssl rand -hex 32로 생성한다. 이 파일에는 Google 또는 MongoDB 접속 정보를 넣지 않는다.

```sh
docker compose -f be/deploy/compose.dev.yml up -d --build
curl -fsS http://127.0.0.1:5009/store-config
be/deploy/test-nginx.sh
```

판매 상품과 문서 연결은 관리자 홈의 판매 연결에서 변경한다. 운영의 `be/.runtime`과 개발의 `dev-data` 볼륨에는 주문 재시도 기록과 판매 연결 설정이 들어 있으므로 재배포할 때 유지한다. 개발에서 시트 주소를 바꾸면 SQLite의 모의 주문 저장 위치만 바뀐다. Nginx는 `horang-api.conf`에 등록된 `/horang/admin/store-settings`와 `/horang/admin/store-settings/check`를 양쪽 환경에 전달한다.

개발 이미지는 빌드한 코드만 포함한다. 운영 Compose는 be 폴더를 마운트하므로 운영 서버에서 개발 브랜치를 직접 전환하지 않는다. 별도 작업 디렉터리를 사용한다.

## 호스트 Nginx

1. Namecheap A 레코드 api, api.dev를 80, 443 포트가 전달되는 서버의 공인 IP로 설정한다. 두 레코드가 같아야 한다. 특정 주소와 일치하는지 확인하려면 설치 시 HORANG_PUBLIC_IP를 지정한다.
2. DNS 반영 후 기존 Certbot 계정이 있는 서버에서 아래 명령을 실행한다. HTTP 인증 경로를 설치한 뒤 인증서를 발급하고 HTTPS 설정과 갱신 후 reload 훅을 설치한다.
3. 외부망에서 운영 /horang/store-config가 200인지, 개발은 TLS 연결이 차단되는지 확인한다. 내부에서는 두 주소 모두 200이어야 한다.
4. HTTPS 확인 후 Vercel 프론트엔드를 재배포한다. 명시적인 API_BASE_URL 설정이 있으면 빌드 기본값보다 우선한다.

```sh
sudo bash be/deploy/install-nginx.sh
```

설정 해제 시 /etc/nginx/conf.d/horang-http.conf와 horang-https.conf만 conf.d 밖으로 옮기고 sudo nginx -t 후 sudo systemctl reload nginx를 실행한다. 인증서를 계속 갱신하려면 HTTP 인증 경로를 유지한다.


## 이 서버의 DNS와 포트 전달

공유기는 WAN 80과 443을 서버의 10480과 10443으로 전달하며 NAT 루프백을 사용하지 않는다. 외부 HTTP에서 두 호스트에 대해 인증서 검증 경로를 허용한다. 10443은 운영 API만 제공한다. 개발 도메인은 외부 HTTPS 리스너에 등록하지 않는다.

LAN 및 Tailscale DNS에서는 두 이름 모두 서버의 내부 주소로 응답한다. 내부 HTTPS는 기본 포트 443을 사용한다. 공인 주소 확인 시에는 공유기 DNS 대신 Namecheap 권한 서버를 질의한다.
