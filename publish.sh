#!/bin/bash
# Export sanitized netprobe statistics and push only the generated JSON files.
set -euo pipefail

export LC_ALL=C
export TZ=Asia/Tokyo
export GIT_TERMINAL_PROMPT=0
export GIT_SSH_COMMAND="${GIT_SSH_COMMAND:-/usr/bin/ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 -o ServerAliveCountMax=2}"

# System commands
readonly PYTHON="${NETPROBE_PYTHON:-$HOME/.venvs/netprobe/bin/python}"
readonly GIT="${NETPROBE_GIT:-/usr/bin/git}"

# Configuration (override with environment variables if necessary)
readonly BASE="${NETPROBE_BASE:-$HOME/netprobe}"
readonly ANALYSIS="${NETPROBE_ANALYSIS:-$HOME/netprobe-analysis}"
readonly DASHBOARD="$BASE/dashboard"
readonly DATA="$DASHBOARD/data"
readonly REMOTE=origin
readonly BRANCH=main

readonly -a JSON_FILES=(data/ping.json data/http.json data/status.json)

MODE="${1:---publish}"
if [ "$#" -gt 1 ]; then
    echo "Usage: $0 [--prepare | --publish]" >&2
    exit 2
fi

case "$MODE" in
    --prepare|--publish) ;;
    *)
        echo "Usage: $0 [--prepare | --publish]" >&2
        exit 2
        ;;
esac

if [ ! -x "$PYTHON" ]; then
    echo "ERROR: Cannot execute $PYTHON" >&2
    exit 1
fi

for csv in ping-summary.csv http-summary.csv; do
    if [ ! -s "$ANALYSIS/$csv" ]; then
        echo "ERROR: Missing or empty $ANALYSIS/$csv" >&2
        exit 1
    fi
done

# Refuse to operate in a parent repository or on another branch.
if [ "$MODE" = "--publish" ]; then
    if [ ! -x "$GIT" ]; then
        echo "ERROR: Cannot execute $GIT" >&2
        exit 1
    fi
    if [ ! -d "$DASHBOARD" ]; then
        echo "ERROR: Clone or initialize the dashboard repository first." >&2
        exit 1
    fi
    if ! TOP=$("$GIT" -C "$DASHBOARD" rev-parse --show-toplevel 2>/dev/null); then
        echo "ERROR: $DASHBOARD is not a Git repository." >&2
        exit 1
    fi
    if [ "$(cd "$TOP" && pwd -P)" != "$(cd "$DASHBOARD" && pwd -P)" ]; then
        echo "ERROR: Dashboard must be its own Git repository." >&2
        exit 1
    fi
    if [ "$("$GIT" -C "$DASHBOARD" symbolic-ref --quiet --short HEAD)" != "$BRANCH" ]; then
        echo "ERROR: Expected branch $BRANCH in $DASHBOARD." >&2
        exit 1
    fi
    if ! "$GIT" -C "$DASHBOARD" remote get-url "$REMOTE" >/dev/null; then
        echo "ERROR: Configure remote $REMOTE first." >&2
        exit 1
    fi
fi

# Construct explicitly allow-listed JSON; never copy original CSV files.
"$PYTHON" - "$ANALYSIS" "$DATA" <<'PY'
import csv
import json
import math
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

src, dst = map(Path, sys.argv[1:])

# Allow-list target IDs; additions do not change the JSON object schema.
PING_TARGETS = {"router", "4", "4-google", "6", "6-google"}
PING_FIELDS = (
    "transmitted", "received", "parsed", "loss_pct", "mean_ms", "stdev_ms",
    "min_ms", "p50_ms", "p95_ms", "p99_ms", "max_ms",
)
HTTP_FIELDS = (
    "http_code", "bytes", "exit_code", "dns_ms", "tcp_ms", "tls_ms",
    "wait_ms", "body_ms", "total_ms",
)
INTEGER_FIELDS = {"transmitted", "received", "parsed", "http_code", "bytes", "exit_code"}

def number(value, integer=False):
    if value is None or not value.strip():
        return None
    x = float(value)
    if not math.isfinite(x):
        return None
    if integer:
        if not x.is_integer():
            raise ValueError(f"Expected integer, got {value!r}")
        return int(x)
    return round(x, 3)

def timestamp(value):
    t = datetime.fromisoformat(value)
    if t.tzinfo is None:
        raise ValueError("Timestamp must include timezone")
    return t.isoformat()

def read_csv(name, required):
    path = src / name
    before = path.stat()
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        missing = set(required) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{name}: missing columns {sorted(missing)}")
        rows = list(reader)
    after = path.stat()
    if (before.st_mtime_ns, before.st_size, before.st_ino) != (
        after.st_mtime_ns, after.st_size, after.st_ino
    ):
        raise ValueError(f"{name} changed while being read; retry after analysis")
    if not rows:
        raise ValueError(f"{name}: no observations")
    return rows

def numeric_fields(row, fields):
    return {k: number(row[k], k in INTEGER_FIELDS) for k in fields}

ping = []
for row in read_csv("ping-summary.csv", ("timestamp", "target", *PING_FIELDS)):
    if row["target"] not in PING_TARGETS:
        raise ValueError("Unknown ping target")
    ping.append({
        "timestamp": timestamp(row["timestamp"]),
        "target": row["target"],
        **numeric_fields(row, PING_FIELDS),
    })

http = []
for row in read_csv(
    "http-summary.csv",
    ("timestamp", "protocol", "ok", "total", "redirect", *HTTP_FIELDS),
):
    if row["protocol"] not in ("IPv4", "IPv6"):
        raise ValueError("Unknown HTTP protocol")
    ok = row["ok"].strip().lower()
    if ok not in ("true", "false"):
        raise ValueError("Unknown HTTP success flag")
    # Use the original cumulative curl seconds, including failed requests.
    def millis(value):
        if value is None or not value.strip():
            return None
        seconds = float(value)
        return round(seconds * 1000, 3) if math.isfinite(seconds) else None
    http.append({
        "timestamp": timestamp(row["timestamp"]),
        "protocol": row["protocol"],
        "ok": ok == "true",
        **numeric_fields(row, HTTP_FIELDS),
        "elapsed_ms": millis(row["total"]),
        "redirect_ms": millis(row["redirect"]),
    })

def sort_rows(rows, group):
    rows.sort(key=lambda r: (datetime.fromisoformat(r["timestamp"]), r[group]))
    keys = [(r["timestamp"], r[group]) for r in rows]
    if len(keys) != len(set(keys)):
        raise ValueError(f"Duplicate timestamp / {group} in data")

sort_rows(ping, "target")
sort_rows(http, "protocol")

# These are measurement timestamps, not publication timestamps.
# Identical measurements yield byte-identical JSON, enabling no-op commits.
status = {
    "schema_version": 1,
    "first_measurement": ping[0]["timestamp"],
    "latest_measurement": ping[-1]["timestamp"],
    "latest_http_measurement": http[-1]["timestamp"],
    "ping_rows": len(ping),
    "http_rows": len(http),
    "sessions": len({r["timestamp"] for r in ping}),
}

dst.mkdir(parents=True, exist_ok=True)
for filename, obj in (("ping.json", ping), ("http.json", http), ("status.json", status)):
    # Serialize completely, then atomically replace each file in the same directory.
    payload = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
    fd, tmp = tempfile.mkstemp(dir=dst, prefix=f".{filename}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst / filename)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

print(f"Prepared {status['sessions']} sessions; latest={status['latest_measurement']}")
PY

if [ "$MODE" = "--prepare" ]; then
    echo "Prepared JSON locally (no Git operations): $DATA"
    exit 0
fi

cd "$DASHBOARD"

# Stage and commit only managed files, never the entire working tree.
"$GIT" add -- "${JSON_FILES[@]}"
if "$GIT" diff --cached --quiet -- "${JSON_FILES[@]}"; then
    echo "No new measurement data to commit."
else
    "$GIT" commit --only -m "Update netprobe measurements" -- "${JSON_FILES[@]}"
fi

# Always push, even on a no-op commit: an earlier push might have failed.
# Do not force-push or automatically pull/merge from the network.
"$GIT" push "$REMOTE" "HEAD:refs/heads/$BRANCH"
echo "Publication push completed."
