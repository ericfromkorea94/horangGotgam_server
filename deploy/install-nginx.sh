#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
[[ $EUID == 0 ]] || { echo 'Run with sudo' >&2; exit 1; }
public_ip=${HORANG_PUBLIC_IP:-$(dig +short @1.1.1.1 api.ericfromkorea.com A | head -n1)}
[[ $public_ip =~ ^[0-9]+([.][0-9]+){3}$ ]] || { echo 'Check the public A record' >&2; exit 1; }
for name in api.ericfromkorea.com api.dev.ericfromkorea.com; do
    if ! dig +short @1.1.1.1 "$name" A | grep -Fxq "$public_ip"; then
        echo "Check public DNS for $name first" >&2
        exit 1
    fi
done
nginx -t
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
http=/etc/nginx/conf.d/horang-http.conf
https=/etc/nginx/conf.d/horang-https.conf
snippet=/etc/nginx/snippets/horang-api.conf
apply_config() {
    local dest
    for dest in "$@"; do
        if [[ -f $dest ]]; then cp -p "$dest" "$tmp/"; fi
        install -m 644 "${dest##*/}" "$dest"
    done
    if nginx -t && systemctl reload nginx; then return; fi
    for dest in "$@"; do
        if [[ -f $tmp/${dest##*/} ]]; then
            cp -p "$tmp/${dest##*/}" "$dest"
        else
            rm -f "$dest"
        fi
    done
    nginx -t && systemctl reload nginx
    exit 1
}
mkdir -p /var/www/letsencrypt/.well-known/acme-challenge
apply_config "$http"
certbot certonly --non-interactive --webroot -w /var/www/letsencrypt \
    --cert-name horang-api --keep-until-expiring \
    -d api.ericfromkorea.com -d api.dev.ericfromkorea.com
apply_config "$snippet" "$https"
install -d /etc/letsencrypt/renewal-hooks/deploy
cat >/etc/letsencrypt/renewal-hooks/deploy/horang-api <<'HOOK'
#!/bin/sh
if [ "$RENEWED_LINEAGE" = /etc/letsencrypt/live/horang-api ]; then
    nginx -t && systemctl reload nginx
fi
HOOK
chmod 755 /etc/letsencrypt/renewal-hooks/deploy/horang-api
for name in api.ericfromkorea.com api.dev.ericfromkorea.com; do
    curl -fsS --retry 4 --retry-delay 1 --retry-all-errors --max-time 5 --resolve "$name:443:127.0.0.1" "https://$name/horang/store-config"
done
