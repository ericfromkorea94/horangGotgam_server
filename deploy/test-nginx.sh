#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
cleanup() {
    if [[ -f "$tmp/nginx.pid" ]]; then
        nginx -p "$tmp" -c nginx.conf -s quit
    fi
    rm -rf "$tmp"
}
trap cleanup EXIT
prod=api.ericfromkorea.com
dev=api.dev.ericfromkorea.com
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=$prod" \
    -addext "subjectAltName=DNS:$prod,DNS:$dev" \
    -keyout "$tmp/privkey.pem" -out "$tmp/fullchain.pem" 2>/dev/null
{
    echo 'pid nginx.pid; error_log stderr; events {} http {'
    echo 'access_log off; client_body_temp_path body; proxy_temp_path proxy;'
    echo 'fastcgi_temp_path fastcgi; uwsgi_temp_path uwsgi; scgi_temp_path scgi;'
    echo 'server { listen 127.0.0.1:15444 ssl default_server; ssl_reject_handshake on; return 444; }'
    sed -e 's/192.168.1.101:10443/127.0.0.1:15444/' -e 's/192.168.1.101:10480/127.0.0.1:15081/' \
        -e '/listen \[::\]/d' -e 's/listen 443 ssl/listen 127.0.0.1:15443 ssl/' \
        -e 's/listen 80;/listen 127.0.0.1:15080;/' \
        -e "s|/etc/letsencrypt/live/horang-api|$tmp|g" \
        -e "s|/etc/nginx/snippets|$PWD|g" horang-http.conf horang-https.conf
    echo '}'
} > "$tmp/nginx.conf"
nginx -p "$tmp" -c nginx.conf -t
nginx -p "$tmp" -c nginx.conf
python3 - "$tmp/fullchain.pem" <<'PY'
from pathlib import Path
import json, socket, ssl, http.client, sys
ctx = ssl.create_default_context(cafile=sys.argv[1])
prod, dev = "api.ericfromkorea.com", "api.dev.ericfromkorea.com"

def check(host, path, status, method="GET", data=None, headers=None, port=15443):
    client = http.client.HTTPSConnection(host, port, context=ctx, timeout=6)
    client.sock = ctx.wrap_socket(socket.create_connection(("127.0.0.1",port),6), server_hostname=host)
    client.request(method, path, json.dumps(data) if data else None,
                   {"Content-Type":"application/json", **(headers or {})})
    res = client.getresponse()
    assert res.status == status, (host, path, res.status)
    content = res.read()
    client.close()
    print(host, method, path, status)
    return content

check(prod, "/horang/store-config", 200, port=15444)
try:
    check(dev, "/horang/store-config", 200, port=15444)
except ssl.SSLError as exc:
    assert "UNRECOGNIZED_NAME" in exc.reason, exc
    print("External development TLS rejected")
else:
    raise AssertionError("Development API exposed on WAN")
for host in (prod,dev):
    assert json.loads(check(host,"/horang/store-config",200))["productType"] in ("gotgam","durup")
    check(host,"/store-config",404)
    check(host,"/horang/public/env.js",404)
    check(host,"/horang/get-all-data",401)
    check(host,"/horang/update-order",401,"POST")
    check(host,"/horang/admin/store-settings",401)
    check(host,"/horang/admin/store-settings",401,"POST")
    check(host,"/horang/admin/store-settings/check",401,"POST")
    check(host,"/horang/admin/store-settings/other",404)
    check(host,"/horang/check-order",200,"OPTIONS",headers={"Origin":"https://example.org","Access-Control-Request-Method":"POST"})
pw = next(line.partition("=")[2] for line in Path(".env").read_text().splitlines() if line.startswith("ADMIN_PASSWORD="))
token = json.loads(check(dev,"/horang/admin/login",200,"POST",{"password":pw}))["token"]
auth = {"Authorization":"Bearer "+token}
check(dev,"/horang/get-all-data?formattedDate=1/1",200,headers=auth)
check(prod,"/horang/get-all-data?formattedDate=1/1",401,headers=auth)
PY
