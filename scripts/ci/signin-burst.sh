#!/usr/bin/env bash
# Sign-in burst (HMS-R025): runs the HMS nginx site with a stand-in for the API and checks its limits from one address.
# 50 people can sign in at the same moment and 100 open pages can renew their session; a flood of sign-ins is refused.
# Also checks that every kind of answer carries the security headers (HMS-R055).
# Needs nginx, openssl, curl and python3. Uses its own ports and folder; does not touch an installed nginx.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
work="$(mktemp -d)"
https=18443; http=18080; api=18100
finish() {
    [ -s "$work/nginx.pid" ] && kill "$(cat "$work/nginx.pid")" 2>/dev/null || true
    [ -n "${stub:-}" ] && kill "$stub" 2>/dev/null || true
    rm -rf "$work"
}
trap finish EXIT

openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost -keyout "$work/key.pem" -out "$work/cert.pem" 2>/dev/null
sed "s/127\.0\.0\.1:8100/127.0.0.1:$api/" infra/nginx/hms-proxy.conf > "$work/hms-proxy.conf"
sed -e "s/HMS_DOMAIN/localhost/g; s/listen 80;/listen 127.0.0.1:$http;/; s/listen 443 ssl/listen 127.0.0.1:$https ssl/; /listen \[::\]/d" \
    -e "s#/etc/letsencrypt/live/localhost/fullchain.pem#$work/cert.pem#; s#/etc/letsencrypt/live/localhost/privkey.pem#$work/key.pem#" \
    -e "s#/etc/nginx/hms-proxy.conf#$work/hms-proxy.conf#; s#/etc/nginx/hms-headers.conf#$work/hms-headers.conf#; s#/var/log/nginx#$work#; s#/var/www/hms#$work#" \
    infra/nginx/hms-site.conf.example > "$work/site.conf"
cp infra/nginx/hms-headers.conf "$work/"
mkdir "$work/assets"; echo '<!doctype html>' > "$work/index.html"; echo '1' > "$work/assets/app.js"
cat > "$work/nginx.conf" <<CONF
pid $work/nginx.pid;
error_log $work/error.log;
events {}
http {
    access_log off;   # nginx opens its own /var/log/nginx otherwise, which needs root
    client_body_temp_path $work/t1; proxy_temp_path $work/t2; fastcgi_temp_path $work/t3;
    uwsgi_temp_path $work/t4; scgi_temp_path $work/t5;
    include $work/site.conf;
}
CONF
cat > "$work/api.py" <<'PY'
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Api(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()
    def log_message(self, *args): pass

class Server(ThreadingHTTPServer):
    request_queue_size = 512

Server(("127.0.0.1", int(sys.argv[1])), Api).serve_forever()
PY
python3 "$work/api.py" "$api" & stub=$!
nginx -e "$work/error.log" -p "$work" -c "$work/nginx.conf"
sleep 1

# HMS-R055: the page, its scripts and the API. A location with its own add_header loses those of the server block.
for path in / /doctor/queue /assets/app.js /api/v1/patients; do
    headers="$(curl -sk -o /dev/null -D - "https://localhost:$https$path" | tr -d '\r')"
    for name in Strict-Transport-Security X-Content-Type-Options X-Frame-Options Referrer-Policy Content-Security-Policy; do
        grep -qi "^$name: " <<< "$headers" || { echo "$path has no $name"; exit 1; }
    done
    policy="$(grep -i '^Content-Security-Policy: ' <<< "$headers")"
    grep -q "script-src 'self' https://\*.razorpay.com;" <<< "$policy" || { echo "$path allows other scripts: $policy"; exit 1; }
done

# count <path> <requests>: how many were let through
count() {
    seq "$2" | xargs -P 25 -I{} curl -sk -o /dev/null -w '%{http_code}\n' -X POST -d '{}' "https://localhost:$https$1" | grep -c '^200$' || true
}
signed_in="$(count /api/v1/auth/login 50)"
renewed="$(count /api/v1/auth/refresh 100)"
flood="$(count /api/v1/auth/login 300)"
echo "signed in at once: $signed_in of 50; sessions renewed: $renewed of 100; let through in a flood of 300 sign-ins: $flood"
[ "$signed_in" = 50 ] && [ "$renewed" = 100 ] && [ "$flood" -lt 100 ]
