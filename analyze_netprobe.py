#!/usr/bin/env python3
"""Analyze netprobe hourly logs (directory or tar.gz), without extracting archives."""
import argparse
import io
import re
import tarfile
from pathlib import Path
from zoneinfo import ZoneInfo

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import numpy as np
import pandas as pd

JST = ZoneInfo("Asia/Tokyo")
# Keep the existing target IDs for compatibility with historical CSVs.
# Google target IDs match the suffixes of their ping and route log files.
TARGETS = {
    "router": ("RTX1300", "#64748b"),
    "4": ("Cloudflare IPv4", "#0072b2"),
    "4-google": ("Google IPv4", "#009e73"),
    "6": ("Cloudflare IPv6", "#d55e00"),
    "6-google": ("Google IPv6", "#7c3aed"),
}
ROUTE_PROTOCOLS = {"4": "IPv4", "4-google": "IPv4", "6": "IPv6", "6-google": "IPv6"}
PHASES = {"dns_ms": ("DNS", "#94a3b8"), "tcp_ms": ("TCP", "#56b4e9"),
          "tls_ms": ("TLS", "#0072b2"), "wait_ms": ("Request/TTFB", "#e69f00"),
          "body_ms": ("Body transfer", "#009e73")}
RTT = re.compile(r"icmp_seq[= ](\d+).*?time[=<]([\d.]+)\s*ms")
COUNTS = re.compile(r"(\d+) packets transmitted,\s*(\d+) packets received")
SESSION = re.compile(r"^logs/(\d{8}-\d{6})/timestamp\.txt$")
plt.rcParams.update({"font.size": 10, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.grid": True,
                     "grid.alpha": .2, "axes.axisbelow": True,
                     "figure.facecolor": "white", "savefig.facecolor": "white",
                     "lines.markersize": 4})

def load(source):
    if source.is_dir():
        return {str(p.relative_to(source)): p.read_text(errors="replace")
                for p in source.rglob("*") if p.is_file()
                and (p.name == "http.csv" or p.suffix == ".txt")}
    with tarfile.open(source, "r:*") as tar:
        files = {}
        for m in tar.getmembers():
            if m.isfile() and (m.name.endswith(".txt") or m.name.endswith("/http.csv")
                               or m.name == "http.csv"):
                f = tar.extractfile(m)
                if f:
                    files[m.name.removeprefix("./")] = f.read().decode(errors="replace")
        # Also support an archive with a single leading netprobe directory.
        http = [k for k in files if k == "http.csv" or k.endswith("/http.csv")]
        if len(http) != 1:
            raise ValueError("Expected exactly one http.csv")
        prefix = http[0][:-len("http.csv")]
        return {k[len(prefix):]: v for k, v in files.items() if k.startswith(prefix)}

def parse(files):
    rows, packets, route_rows = [], [], []
    for key in sorted(files):
        if not SESSION.match(key):
            continue
        base = key.rsplit("/", 1)[0]
        ts = pd.to_datetime(files[key].strip(), utc=True).tz_convert(JST)
        for target, protocol in ROUTE_PROTOCOLS.items():
            raw = files.get(f"{base}/route{target}.txt", "")
            def field(name):
                m = re.search(r"^\s*" + name + r":\s*(\S+)", raw, re.M)
                return m.group(1) if m else ""
            route_rows.append(dict(timestamp=ts, protocol=protocol,
                interface=field("interface"), gateway=field("gateway"), target=target))
        for target in TARGETS:
            name = "ping-router.txt" if target == "router" else f"ping{target}.txt"
            # Missing log: the target was not measured (e.g. earlier sessions
            # before Google was added). Distinguish it from 100% packet loss,
            # which has a valid transmitted count and zero received replies.
            raw = files.get(f"{base}/{name}")
            counts = COUNTS.search(raw or "")
            unique = {}
            for seq, value in RTT.findall(raw or ""):
                unique.setdefault(int(seq), float(value))
            a = np.array(list(unique.values()), dtype=float)
            n_tx, n_rx = map(int, counts.groups()) if counts else (np.nan, np.nan)
            stats = np.percentile(a, [0, 50, 95, 99, 100]) if len(a) else [np.nan]*5
            rows.append(dict(timestamp=ts, target=target, transmitted=n_tx, received=n_rx,
                parsed=len(a) if raw is not None else np.nan,
                loss_pct=100*(n_tx-n_rx)/n_tx if n_tx>0 else np.nan,
                mean_ms=np.mean(a) if len(a) else np.nan,
                stdev_ms=np.std(a) if len(a) else np.nan,
                **dict(zip(("min_ms","p50_ms","p95_ms","p99_ms","max_ms"),stats))))
            packets += [dict(timestamp=ts,target=target,icmp_seq=s,rtt_ms=r) for s,r in unique.items()]
    ping = pd.DataFrame(rows).sort_values(["timestamp","target"])
    pkt = pd.DataFrame(packets, columns=["timestamp","target","icmp_seq","rtt_ms"])
    routes = pd.DataFrame(route_rows)
    http = pd.read_csv(io.StringIO(files["http.csv"]))
    http["timestamp"] = pd.to_datetime(http["timestamp"], utc=True).dt.tz_convert(JST)
    http = http.sort_values(["timestamp","protocol"]).reset_index(drop=True)
    for k in ("dns","tcp","tls","ttfb","redirect","total","exit_code","http_code","bytes"):
        http[k] = pd.to_numeric(http[k], errors="coerce")
    http["ok"] = http.exit_code.eq(0) & http.http_code.between(200,299)
    # curl values are cumulative and multi-request redirects complicate subtraction.
    phase_ok = http.ok & http.redirect.eq(0) & http.dns.ge(0) & http.tcp.ge(http.dns) & http.tls.ge(http.tcp) & http.ttfb.ge(http.tls) & http.total.ge(http.ttfb)
    for col, val in zip(PHASES, (http.dns, http.tcp-http.dns, http.tls-http.tcp,
                               http.ttfb-http.tls, http.total-http.ttfb)):
        http[col] = (1000*val).where(phase_ok)
    http["total_ms"] = (http.total*1000).where(http.ok)
    return ping, pkt, routes, http

def clock(ax):
    locator = mdates.AutoDateLocator(tz=JST, minticks=4, maxticks=8)
    ax.xaxis.set_major_locator(locator)
    formatter = mdates.ConciseDateFormatter(locator, tz=JST)
    ax.xaxis.set_major_formatter(formatter)
    ax.set_xlabel("JST")

def time_line(ax, data, col, color, label, **kw):
    ax.plot(data.timestamp, data[col], marker="o", lw=1.5, color=color, label=label, **kw)

def mean(ax, p):
    for key, (label, color) in TARGETS.items():
        d = p[p.target==key]
        time_line(ax,d,"mean_ms",color,label)
    ax.set(title="Mean RTT",ylabel="RTT (ms)",ylim=(0,None))
    clock(ax); ax.legend(ncol=2, fontsize=9, loc="upper left")

def loss(ax,p):
    for key,(label,color) in TARGETS.items():
        time_line(ax,p[p.target==key],"loss_pct",color,label, alpha=.85)
    ax.set(title="ICMP packet loss",ylabel="Loss (%)",ylim=(-.08,max(1.15,p.loss_pct.max()*1.18)))
    clock(ax); ax.legend(ncol=2, fontsize=9, loc="upper left")

def ecdf(ax,pkt):
    for key,(label,color) in TARGETS.items():
        v=np.sort(pkt.loc[pkt.target==key,"rtt_ms"].values)
        if len(v):
            ax.step(v,100*np.arange(1,len(v)+1)/len(v),where="post",label=label,color=color,lw=1.7)
    ax.set(title="Pooled RTT distribution (successful replies)", xlabel="RTT (ms, log scale)", ylabel="Cumulative (%)", xscale="log",ylim=(0,101))
    ax.legend(loc="lower right",fontsize=9)

def https(ax,h):
    for v in ("4","6"):
        # The HTTPS endpoint is Google for both families. Do not reuse
        # Cloudflare-specific ICMP labels in this independent measurement.
        label, color = "IPv"+v, TARGETS[v][1]
        d=h[h.protocol=="IPv"+v]
        time_line(ax,d,"total_ms",color,label)
        failed=d[~d.ok]
        if len(failed):
            ax.scatter(failed.timestamp,[0]*len(failed),color=color,marker="x",s=55,label=label+" failure")
    ax.set(title="Google HTTPS total time",ylabel="Time (ms)",ylim=(0,None))
    clock(ax); ax.legend(fontsize=9,ncol=2,loc="upper left")

def phase(ax,h,v):
    d=h[h.protocol=="IPv"+v]
    x=mdates.date2num(d.timestamp.to_list())
    # Prevent overlap when a manual run is close to a scheduled run.
    if len(x)>1:
        gap=np.diff(x)
        typical=np.median(gap[gap>0]) if np.any(gap>0) else 1/24
        width=.72*np.minimum(np.minimum(np.r_[typical,gap],np.r_[gap,typical]),typical)
    else:
        width=.03
    bottom=np.zeros(len(d))
    for col,(label,color) in PHASES.items():
        a=d[col].to_numpy()
        ax.bar(x,a,bottom=bottom,width=width,label=label,color=color,linewidth=0)
        bottom+=np.nan_to_num(a)
    incomplete=d[d.dns_ms.isna()]
    if len(incomplete):
        ax.scatter(incomplete.timestamp,[0]*len(incomplete),marker="x",color="#444",label="Breakdown unavailable")
    ax.set(title="IPv"+v+" HTTPS phase duration",ylabel="Time (ms)",ylim=(0,None))
    clock(ax)

def save(fig,path):
    fig.savefig(path,dpi=180,bbox_inches="tight",pad_inches=.18)
    plt.close(fig)

def render(p,pkt,h,out):
    start,end=p.timestamp.min(),p.timestamp.max()
    span=f"{start:%Y-%m-%d %H:%M} – {end:%Y-%m-%d %H:%M} JST | {p.timestamp.nunique()} sessions"
    fig,ax=plt.subplots(3,2,figsize=(13.2,11.0),layout="constrained")
    fig.suptitle("Home network probe  |  "+span,fontsize=15,fontweight="bold")
    mean(ax[0,0],p); https(ax[0,1],h); ecdf(ax[1,0],pkt); loss(ax[1,1],p)
    phase(ax[2,0],h,"4"); phase(ax[2,1],h,"6")
    lim=max(ax[2,0].get_ylim()[1],ax[2,1].get_ylim()[1])
    for a in ax[2]: a.set_ylim(0,lim)
    ax[2,0].legend(fontsize=8,ncol=3,loc="upper left")
    save(fig,out/"netprobe-overview.png")

    fig,ax=plt.subplots(len(TARGETS),1,figsize=(12,3*len(TARGETS)),sharex=True,layout="constrained")
    fig.suptitle("RTT quantiles by measurement session | "+span,fontsize=14)
    for a,(key,(label,color)) in zip(ax,TARGETS.items()):
        d=p[p.target==key]
        a.fill_between(d.timestamp,d.min_ms,d.max_ms,color=color,alpha=.10,label="Min–max")
        for col,l,style in [("p50_ms","Median","-"),("mean_ms","Mean","--"),("p95_ms","P95","-."),("p99_ms","P99",":")]:
            time_line(a,d,col,color,l,linestyle=style)
        a.set(title=label,ylabel="RTT (ms)",ylim=(0,None))
        if not d.mean_ms.notna().any():
            a.text(.5, .5, "No RTT samples", transform=a.transAxes,
                   ha="center", va="center", color="#64748b")
        a.legend(ncol=5,loc="upper right",fontsize=9)
    clock(ax[-1]); save(fig,out/"netprobe-rtt-quantiles.png")
    # Same y-scale makes IPv4 and IPv6 phase figures directly comparable.
    fig,ax=plt.subplots(2,1,figsize=(12,6.5),sharex=True,sharey=True,layout="constrained")
    fig.suptitle("HTTPS phase breakdown | "+span,fontsize=14)
    phase(ax[0],h,"4"); phase(ax[1],h,"6")
    upper=h[list(PHASES)].sum(axis=1,min_count=len(PHASES)).max()
    if pd.notna(upper): ax[0].set_ylim(0,upper*1.10)
    ax[0].legend(ncol=5,fontsize=9,loc="upper left")
    clock(ax[1]); save(fig,out/"netprobe-http-phases.png")

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source",type=Path,help="netprobe directory or tar.gz archive")
    ap.add_argument("--out",type=Path,default=Path("netprobe-analysis"))
    args=ap.parse_args()
    p,pkt,r,h=parse(load(args.source))
    args.out.mkdir(parents=True,exist_ok=True)
    for name,df in (("ping-summary",p),("ping-packets",pkt),("routes",r),("http-summary",h)):
        df.to_csv(args.out/(name+".csv"),index=False)
    render(p,pkt,h,args.out)
    print(f"{p.timestamp.nunique()} sessions; {len(pkt)} parsed RTTs; {len(h)} HTTPS rows")
    for key,(label,_) in TARGETS.items():
        v=pkt.loc[pkt.target==key,"rtt_ms"]
        d=p[p.target==key]
        if not d.parsed.notna().any():
            print(f"{label}: not measured (no log files)")
            continue
        print(f"{label}: tx={d.transmitted.sum(min_count=1):g}, rx={d.received.sum(min_count=1):g}, "
              f"mean={v.mean():.3f}, median={v.median():.3f}, "
              f"p95={v.quantile(.95):.3f}, p99={v.quantile(.99):.3f}, max={v.max():.3f} ms")
    print(h.groupby("protocol").total_ms.agg(["count","min","median","mean","max"]).round(3))
if __name__=="__main__":
    main()
