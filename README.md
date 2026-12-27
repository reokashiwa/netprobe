# netprobe

**A lightweight, dual-stack network observatory for macOS.**

netprobe continuously measures the quality of an Internet connection from the
end user's perspective. It combines local gateway measurements, IPv4 and IPv6
reachability tests, and HTTPS transaction timings to make intermittent network
problems visible over time.

The goal is not to measure peak bandwidth, but to answer a different question:
**when the Internet feels slow, what is actually happening?**

[Live dashboard](https://reokashiwa.github.io/netprobe-dashboard/) ·
[Dashboard repository](https://github.com/reokashiwa/netprobe-dashboard)

## Features

- Periodic, low-volume active measurements over IPv4 and IPv6.
- Local gateway measurements to help distinguish local-network problems from
  upstream problems.
- Per-packet RTT logs for latency distributions, tail latency, and packet loss.
- HTTPS measurements with DNS, TCP, TLS, time-to-first-byte (TTFB), and
  transfer timing.
- Routing snapshots to identify changes in the selected interface and gateway.
- Offline statistical analysis and visualization of historical observations.
- Optional publication of aggregate metrics to a static GitHub Pages dashboard.

## Architecture

```mermaid
flowchart LR
    subgraph Network["Measurement targets"]
        R["Local gateway"]
        V4["IPv4 Internet"]
        V6["IPv6 Internet"]
        H["HTTPS endpoint"]
    end
    subgraph Host["macOS measurement host"]
        P["probe.sh"]
        L[("Raw logs and HTTP CSV")]
        A["analyze_netprobe.py"]
        S[("Summary CSVs and plots")]
        E["publish.sh"]
    end
    G["Dashboard repository"]
    W["GitHub Pages"]
    R --> P
    V4 --> P
    V6 --> P
    H --> P
    P --> L
    L --> A
    A --> S
    S --> E
    E -->|"Allow-listed JSON"| G
    G --> W
```

Measurement, analysis, and publication are deliberately separated. Raw
observations stay on the measurement host, while the public dashboard receives
only selected aggregate measurements.

The dashboard is maintained in a separate repository. Its frontend uses HTML,
CSS, and JavaScript, with no application server, database, or external
JavaScript dependencies.

## Measurement methodology

The default measurement interval is one hour, scheduled using
macOS `launchd`. The targets below reflect the original deployment and can be
changed in the measurement script.

| Target | Protocol | Measurement |
| --- | --- | --- |
| `192.168.100.1` | IPv4 | ICMP echo to the local gateway |
| `1.1.1.1` | IPv4 | ICMP echo to Cloudflare |
| `8.8.8.8` | IPv4 | ICMP echo to Google |
| `2606:4700:4700::1111` | IPv6 | ICMPv6 echo to Cloudflare |
| `2001:4860:4860::8888` | IPv6 | ICMPv6 echo to Google |
| `https://www.google.com/` | IPv4 | HTTPS transaction using `curl -4` |
| `https://www.google.com/` | IPv6 | HTTPS transaction using `curl -6` |

Each ICMP measurement sends 100 echo requests at 200 ms intervals. The ICMP
tests run in parallel, followed by the two HTTPS tests. HTTPS requests follow
redirects and use a 5-second connection timeout and a 20-second overall
timeout.

Cloudflare and Google Public DNS provide a two-by-two comparison of
provider and address family. Together with the local gateway, these form
five ICMP series. The analyzer, JSON exporter, and dashboard support all
five targets; earlier sessions without the added targets are treated as
missing measurements, not as packet loss.

Observations retain their original timestamps with time-zone information.
The supplied scripts and dashboard use Japan Standard Time (JST, UTC+09:00).

### Metrics

| Category | Recorded or derived values |
| --- | --- |
| Reachability | Transmitted/received packets, packet loss |
| Latency | Minimum, mean, median (P50), P95, P99, maximum, standard deviation |
| Routing | Outgoing interface and gateway |
| HTTPS | Remote address, HTTP status, download size, curl exit code |
| Timing | DNS resolution, TCP setup, TLS setup, TTFB, redirect and total time |
| Derived HTTPS phases | DNS, TCP, TLS, request/response wait, body transfer |

The original curl timing fields are cumulative. The analysis derives individual
phase durations by subtraction only for successful, non-redirected requests
with consistent timings. Successful HTTPS measurements require a curl exit
code of zero and a 2xx HTTP status. Failed requests remain identifiable; they
are not represented as zero-millisecond successes.

Packet loss is calculated from the reported transmitted and received counts.
Latency quantiles are calculated from successfully received, uniquely numbered
echo replies. Unavailable values are kept missing, rather than silently
converted to zero.

## Getting started

### Requirements

- macOS with Bash, `route`, `ping`, and `ping6`
- curl
- An IPv4 and/or IPv6 Internet connection
- Python 3.9 or later with NumPy, pandas, and Matplotlib for analysis
- Git and non-interactive GitHub authentication for optional publication

The collector uses macOS-specific command paths and output formats.
Linux and other operating systems are not currently supported without
adaptation.

### 1. Obtain and configure the scripts

```sh
git clone https://github.com/reokashiwa/netprobe.git
cd netprobe

mkdir -p "$HOME/netprobe"
cp probe.sh analyze_netprobe.py publish.sh "$HOME/netprobe/"
```

For the full pipeline, place the companion scripts
`analyze_netprobe.py` and `publish.sh` in the same runtime directory.
The collector can also be used independently of either companion script.

Review the configuration at the beginning of `probe.sh` before running it:

- `BASE`: runtime and measurement directory (default `$HOME/netprobe`; override with `NETPROBE_BASE`)
- `ROUTER`: local gateway address
- `TARGET4` and `TARGET6`: Cloudflare ICMP targets
- `TARGET4_GOOGLE` and `TARGET6_GOOGLE`: Google ICMP targets
- HTTPS target URL
- `PING_COUNT` and `PING_INTERVAL`
- Absolute paths to system commands, particularly curl

The original installation uses MacPorts curl at `/opt/local/bin/curl`.
Adjust the command path to match your environment; macOS also provides
`/usr/bin/curl`.

Keep the source checkout separate from the runtime directory. This avoids
accidentally committing observations and helps with macOS privacy restrictions
when scheduled jobs need access to their scripts and logs.

### 2. Run a measurement

```sh
/bin/bash "$HOME/netprobe/probe.sh"
```

Check `~/netprobe/http.csv` and the latest timestamped directory under
`~/netprobe/logs/`. Preserve individual ping replies; do not use
`ping -q` if you intend to calculate latency quantiles later.

### 3. Analyze the observations

Create a dedicated Python environment. Use an installed Python 3 interpreter
appropriate for your system.

```sh
python3 -m venv "$HOME/.venvs/netprobe"
"$HOME/.venvs/netprobe/bin/python" -m pip install numpy pandas matplotlib

"$HOME/.venvs/netprobe/bin/python" \
    "$HOME/netprobe/analyze_netprobe.py" \
    "$HOME/netprobe" \
    --out "$HOME/netprobe-analysis"
```

The analyzer accepts either a measurement directory or a compatible
`tar.gz` archive. Archives are read without extraction.

Generated outputs:

| File | Contents |
| --- | --- |
| `ping-summary.csv` | Per-session ICMP statistics |
| `ping-packets.csv` | Individual successful echo replies |
| `routes.csv` | IPv4 and IPv6 routing snapshots, differentiated by target ID |
| `http-summary.csv` | HTTPS results and derived phase timings |
| `netprobe-overview.png` | RTT, loss, HTTPS and empirical RTT distributions |
| `netprobe-rtt-quantiles.png` | Per-session latency quantiles |
| `netprobe-http-phases.png` | IPv4/IPv6 HTTPS phase comparisons |

## Publishing a dashboard

Publication is optional and independent of measurement. For a new deployment:

1. Create a separate Git repository for the dashboard, check it out at
   `~/netprobe/dashboard/`, and configure `origin` and branch `main`.
2. Copy the frontend files from the
   [dashboard repository](https://github.com/reokashiwa/netprobe-dashboard):
   `index.html`, `style.css`, `dashboard.js`, and `.nojekyll`.
   Use your own measurement data and adapt the site-specific labels and
   event-marker configuration.
3. Generate the public JSON files after running the analyzer.

```sh
/bin/bash "$HOME/netprobe/publish.sh" --prepare
```

The `--prepare` option generates JSON locally without committing or pushing.
Inspect the output under `~/netprobe/dashboard/data/` before making it public.

Preview the site locally:

```sh
cd "$HOME/netprobe/dashboard"
"$HOME/.venvs/netprobe/bin/python" -m http.server 8000 --bind 127.0.0.1
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/) in a browser.

Commit and push the frontend files once. Then enable GitHub Pages for the
dashboard repository using the `main` branch and the root directory as the
publishing source, if supported by the repository's plan and visibility.

Update the published measurements with:

```sh
/bin/bash "$HOME/netprobe/publish.sh" --publish
```

The publisher stages and commits only the three managed JSON files:

- `data/ping.json` — aggregate ICMP measurements
- `data/http.json` — aggregate HTTPS measurements
- `data/status.json` — schema version, observation timestamps and counts

Unchanged data does not cause an unnecessary commit. A push is still attempted
so that previously committed but unpublished data can be delivered. The script
does not force-push or automatically merge remote changes.

The dashboard supports multiple historical time windows, latency quantile
selection, packet loss, HTTPS timing, missing-sample visualization, and a
freshness indicator.

## Scheduled operation

The reference deployment uses three macOS LaunchAgents under
`~/Library/LaunchAgents/`:

| Label | Minute of each hour (JST) | Task |
| --- | ---: | --- |
| `jp.reo.netprobe` | 00 | Collect measurements |
| `jp.reo.netprobe.analyze` | 05 | Regenerate statistics and plots |
| `jp.reo.netprobe.publish` | 10 | Export JSON and publish |

The `jp.reo.netprobe.*` labels are used in the reference deployment. Users may
choose their own reverse-DNS namespace to avoid naming conflicts.

In each property list, use `StartCalendarInterval` with the corresponding
`Minute` value. Set `ProgramArguments` to the absolute executable and script
paths used in the manual commands above. Include separate
`StandardOutPath` and `StandardErrorPath` entries for troubleshooting.

For example, after creating and validating the collector's property list:

```sh
plutil -lint "$HOME/Library/LaunchAgents/jp.reo.netprobe.plist"

launchctl bootstrap "gui/$(id -u)" \
    "$HOME/Library/LaunchAgents/jp.reo.netprobe.plist"

launchctl kickstart "gui/$(id -u)/jp.reo.netprobe"
launchctl print "gui/$(id -u)/jp.reo.netprobe"
```

Apply the same procedure to the analysis and publication agents. For a
modified property list, unload the existing agent with `launchctl bootout`
before bootstrapping it again.

Use a dedicated local runtime directory rather than a protected Documents
folder for unattended jobs. Verify that Git authentication works without
interactive input in the launchd environment.

A LaunchAgent runs in a logged-in user's session. Keep the measurement host
awake and connected for continuous observations. Calendar scheduling uses the
host's local time zone; exporting `TZ` in a script controls its timestamps,
not the scheduler itself. Staggered schedules provide convenient separation
but do not guarantee that an upstream task has finished; a serial workflow
with explicit success checks is preferable if strict ordering is required.

## Data layout

```text
~/netprobe/
├── probe.sh
├── analyze_netprobe.py
├── publish.sh
├── http.csv
├── logs/
│   └── YYYYMMDD-HHMMSS/
│       ├── timestamp.txt
│       ├── route4.txt
│       ├── route4-google.txt
│       ├── route6.txt
│       ├── route6-google.txt
│       ├── ping-router.txt
│       ├── ping4.txt
│       ├── ping4-google.txt
│       ├── ping6.txt
│       ├── ping6-google.txt
│       ├── curl4-error.txt
│       └── curl6-error.txt
└── dashboard/                 # separate Git repository
    ├── index.html
    ├── style.css
    ├── dashboard.js
    ├── .nojekyll
    └── data/
        ├── ping.json
        ├── http.json
        └── status.json

~/netprobe-analysis/
├── *.csv
└── *.png
```

Additional diagnostic probes may produce additional files in each observation
directory. The source repository should contain scripts and documentation,
not the runtime logs, generated analysis, or dashboard Git repository.

## Interpreting the measurements

netprobe is intended for longitudinal observation and troubleshooting, not
for attributing faults automatically.

- **Gateway vs. Internet:** a stable gateway RTT with degraded external RTT
  suggests an upstream issue, but does not identify the faulty hop.
- **IPv4 vs. IPv6:** differences can expose protocol-specific degradation,
  including problems along an IPv4-over-IPv6 path. They do not by themselves
  establish that a tunnel or provider is responsible.
- **ICMP vs. HTTPS:** ICMP can be filtered, rate-limited, or deprioritized.
  Loss to one ICMP target does not prove that all Internet traffic is lost.
  The HTTPS tests and alternate ICMP targets provide complementary evidence.
- **Tail latency:** with at most 100 replies per session, P99 is close to the
  maximum. When many packets are lost, latency percentiles describe only the
  surviving replies.
- **Sampling:** an hourly observation represents a short measurement window,
  not the whole hour. Missing observations are not equivalent to either zero
  loss or complete outage.
- **Endpoint variability:** anycast, CDN selection, caching, and route changes
  can affect results. The IPv4 and IPv6 HTTPS tests are sequential, not
  simultaneous.

This project does not measure achievable throughput, continuous availability,
or the Internet connection's advertised line rate.

## Privacy and public data

Raw logs may contain IP addresses, interface names, local routing information,
and error messages. Keep these files private unless you have reviewed them.

The publisher uses an explicit field allow-list and excludes raw logs,
remote IP addresses, and routing snapshots. Aggregate values and timestamps
can nevertheless reveal the timing and quality of a connection. Review the
JSON files, repository contents, and Git history before public deployment.

## Project status

netprobe began as a practical tool for investigating intermittent degradation
on a dual-stack residential fiber connection. Its design is intentionally small:
a collector, an offline analyzer, and an optional static dashboard.

Possible next steps include centrally configurable targets, additional
measurement types, measurement schema versioning
beyond the existing dashboard schema, and tighter integration between
scheduled stages.
