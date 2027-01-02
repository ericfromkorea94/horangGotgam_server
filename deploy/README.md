# 해청농원 API 배포

| 환경 | 공개 경로 | 업스트림 | 저장소 |
|---|---|---|---|
| 운영 | https://api.ericfromkorea.com/horang | 127.0.0.1:5008 | Google Sheets, MongoDB |
| 개발 | https://api.dev.ericfromkorea.com/horang | 127.0.0.1:5009 | 별도 Docker 볼륨의 SQLite |

개발 HTTPS는 LAN, Tailscale, 루프백 주소에서만 허용한다. 프록시 앞에서 외부 요청을 LAN 주소로 변환하면 IP 제한이 무효화될 수 있다. 개발 이미지 인식은 컨테이너의 Tesseract만 사용한다. 운영은 기존 루트 Compose 설정을 유지한다.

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
