#!/bin/bash

export LC_ALL=C
export TZ=Asia/Tokyo
export PATH=/usr/bin:/bin:/usr/sbin:/sbin

# System commands
readonly ROUTE=/sbin/route
readonly PING=/sbin/ping
readonly PING6=/sbin/ping6
readonly CURL=/opt/local/bin/curl

# Configuration
readonly BASE="${NETPROBE_BASE:-$HOME/netprobe}"
readonly ROUTER="192.168.100.1"
readonly TARGET4="1.1.1.1"
readonly TARGET4_GOOGLE="8.8.8.8"
readonly TARGET6="2606:4700:4700::1111"
readonly TARGET6_GOOGLE="2001:4860:4860::8888"
readonly HTTPS_GOOGLE_URL="https://www.google.com/"
readonly PING_COUNT=100
readonly PING_INTERVAL=0.2

# Measurement timestamp
STAMP=$(date '+%Y-%m-%dT%H:%M:%S%z')
DIR="$BASE/logs/$(date '+%Y%m%d-%H%M%S')"

for cmd in "$ROUTE" "$PING" "$PING6" "$CURL"; do
    if [ ! -x "$cmd" ]; then
        echo "ERROR: Cannot execute $cmd" >&2
        exit 1
    fi
done

mkdir -p "$DIR" || {
    echo "ERROR: Cannot create directory: $DIR" >&2
    exit 1
}

# 測定時刻とルーティング情報
echo "$STAMP" > "$DIR/timestamp.txt"

"$ROUTE" -n get "$TARGET4" \
    > "$DIR/route4.txt" 2>&1

"$ROUTE" -n get "$TARGET4_GOOGLE" \
    > "$DIR/route4-google.txt" 2>&1

"$ROUTE" -n get -inet6 "$TARGET6" \
    > "$DIR/route6.txt" 2>&1

"$ROUTE" -n get -inet6 "$TARGET6_GOOGLE" \
    > "$DIR/route6-google.txt" 2>&1

# ICMP測定（5系統を並行実行）
"$PING" -i "$PING_INTERVAL" -c "$PING_COUNT" "$ROUTER" \
    > "$DIR/ping-router.txt" 2>&1 &

"$PING" -i "$PING_INTERVAL" -c "$PING_COUNT" "$TARGET4" \
    > "$DIR/ping4.txt" 2>&1 &

"$PING" -i "$PING_INTERVAL" -c "$PING_COUNT" "$TARGET4_GOOGLE" \
    > "$DIR/ping4-google.txt" 2>&1 &

"$PING6" -i "$PING_INTERVAL" -c "$PING_COUNT" "$TARGET6" \
    > "$DIR/ping6.txt" 2>&1 &

"$PING6" -i "$PING_INTERVAL" -c "$PING_COUNT" "$TARGET6_GOOGLE" \
    > "$DIR/ping6-google.txt" 2>&1 &

wait

# HTTPS測定結果のCSV
CSV="$BASE/http.csv"

if [ ! -f "$CSV" ]; then
    echo "timestamp,protocol,remote_ip,http_code,bytes,dns,tcp,tls,ttfb,redirect,total,exit_code" > "$CSV"
fi

for v in 4 6; do
    RESULT=$("$CURL" -q "-$v" -L -sS \
        --connect-timeout 5 \
        --max-time 20 \
        -o /dev/null \
        -w '%{remote_ip},%{http_code},%{size_download},%{time_namelookup},%{time_connect},%{time_appconnect},%{time_starttransfer},%{time_redirect},%{time_total}' \
        "$HTTPS_GOOGLE_URL" \
        2>"$DIR/curl${v}-error.txt")

    RC=$?

    printf '%s,IPv%s,%s,%s\n' \
      "$STAMP" "$v" "$RESULT" "$RC" >> "$CSV"
done
