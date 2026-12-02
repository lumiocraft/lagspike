#!/usr/bin/env python3
"""lagspike: multi-host latency and loss monitoring without root.

Probes TCP ports and HTTP(S) endpoints (no raw sockets, no privileges),
keeps per-target latency history, and prints loss %, jitter, percentiles and
sparklines. Scriptable: JSON output and exit-code gates for CI and cron.
Standard library only, Python 3.9+.
"""
import argparse
import json
import math
import os
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request

VERSION = "1.1.0"
SPARK = "▁▂▃▄▅▆▇█"


class Target:
    def __init__(self, raw):
        raw = raw.strip()
        if not raw:
            raise ValueError("empty target")
        if raw.startswith("http://") or raw.startswith("https://"):
            try:
                port = urllib.parse.urlsplit(raw).port
            except ValueError:
                raise ValueError("invalid port in %r (want 1-65535)" % raw)
            if port is not None and not 1 <= port <= 65535:
                raise ValueError("invalid port in %r (want 1-65535)" % raw)
            self.kind = "http"
            self.addr = raw
            self.name = raw
        elif ":" in raw and raw.rsplit(":", 1)[1].isdigit():
            port = int(raw.rsplit(":", 1)[1])
            if not 1 <= port <= 65535:
                raise ValueError("invalid port in %r (want 1-65535)" % raw)
            self.kind = "tcp"
            self.addr = raw
            self.name = raw
        else:
            # bare host: probe 443, the port most likely to answer
            self.kind = "tcp"
            self.addr = raw + ":443"
            self.name = raw + ":443"

    def __repr__(self):
        return "Target(%s)" % self.name


def probe_tcp(addr, timeout):
    host, port_s = addr.rsplit(":", 1)
    start = time.monotonic()
    try:
        with socket.create_connection((host, int(port_s)), timeout=timeout):
            pass
        return True, (time.monotonic() - start) * 1000.0, None
    except Exception as exc:
        return False, (time.monotonic() - start) * 1000.0, \
            "%s: %s" % (type(exc).__name__, str(exc)[:60])


def probe_http(addr, timeout):
    start = time.monotonic()
    ctx = ssl.create_default_context()
    req = urllib.request.Request(addr, method="HEAD",
                                 headers={"User-Agent": "lagspike/" + VERSION})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            status = resp.status
        ok = status < 500
        err = None if ok else "HTTP %d" % status
    except urllib.error.HTTPError as exc:
        ok = exc.code < 500
        err = None if ok else "HTTP %d" % exc.code
    except Exception as exc:
        ok = False
        err = "%s: %s" % (type(exc).__name__, str(exc)[:60])
    return ok, (time.monotonic() - start) * 1000.0, err


def probe(target, timeout):
    if target.kind == "http":
        return probe_http(target.addr, timeout)
    return probe_tcp(target.addr, timeout)


def resolve_error(target):
    """Resolve the target's host once up front. None on success, else the reason.

    A target that cannot be resolved was never measured: it is reported as an
    error, not as 100% loss, so CI gates do not confuse "unchecked" with "down".
    Literal IPs never touch DNS here.
    """
    if target.kind == "http":
        parts = urllib.parse.urlsplit(target.addr)
        host = parts.hostname or target.addr
        port = parts.port or (443 if parts.scheme == "https" else 80)
    else:
        host, port_s = target.addr.rsplit(":", 1)
        port = int(port_s)
    try:
        socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        return "%s: %s" % (type(exc).__name__, str(exc)[:80])
    return None


# ------------------------------------------------------------------ stats

def percentile(sorted_vals, pct):
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (len(sorted_vals) - 1) * pct / 100.0
    low = int(rank)
    high = min(low + 1, len(sorted_vals) - 1)
    frac = rank - low
    return sorted_vals[low] * (1 - frac) + sorted_vals[high] * frac


def stdev(vals):
    if len(vals) < 2:
        return 0.0
    mean = sum(vals) / len(vals)
    return (sum((v - mean) ** 2 for v in vals) / (len(vals) - 1)) ** 0.5


def summarize(results):
    """results: list of (ok, ms). Returns stats dict."""
    sent = len(results)
    got = [ms for ok, ms in results if ok]
    loss = 100.0 * (sent - len(got)) / sent if sent else 0.0
    srt = sorted(got)
    return {
        "sent": sent,
        "recv": len(got),
        "loss": loss,
        "min": srt[0] if srt else None,
        "avg": (sum(got) / len(got)) if got else None,
        "p95": percentile(srt, 95),
        "max": srt[-1] if srt else None,
        "jitter": stdev(got),
    }


def sparkline(results, width=20):
    recent = results[-width:]
    vals = [ms for ok, ms in recent if ok]
    top = max(vals) if vals else 1.0
    top = top or 1.0
    out = []
    for ok, ms in recent:
        if not ok:
            out.append("✕")
        else:
            idx = int(round((ms / top) * (len(SPARK) - 1)))
            out.append(SPARK[max(0, min(idx, len(SPARK) - 1))])
    return "".join(out)


# ------------------------------------------------------------------ output

class Palette:
    def __init__(self, enabled):
        self.enabled = enabled

    def _w(self, code, t):
        return "\x1b[%sm%s\x1b[0m" % (code, t) if self.enabled else t

    def red(self, t): return self._w("31", t)
    def yellow(self, t): return self._w("33", t)
    def green(self, t): return self._w("32", t)
    def accent(self, t): return self._w("1;33", t)
    def dim(self, t): return self._w("90", t)
    def bold(self, t): return self._w("1", t)


def fmt_ms(v):
    if v is None:
        return "-"
    return "%.0f" % v if v >= 10 else "%.1f" % v


def render(all_results, pal, errors=None):
    lines = [pal.bold("lagspike")]
    w = max([26] + [len(n) for n, _ in all_results])
    header = ("%-" + str(w) + "s %-4s %-7s %-7s %-7s %-7s %-7s %-8s %s") % (
        "TARGET", "SENT", "LOSS", "MIN", "AVG", "P95", "JITTER", "LAST", "RECENT (ms)")
    lines.append(header)
    row = "%-" + str(w) + "s %-4s %s %-7s %-7s %-7s %-7s %s %s"
    lines.append("-" * (len(header) + 6))
    for name, results in all_results:
        if errors and name in errors:
            lines.append(row % (
                name, "-", "-".ljust(7), "-", "-", "-", "-", pal.red("ERROR".ljust(8)),
                pal.dim(errors[name])))
            continue
        st = summarize(results)
        if st["loss"] == 100.0:
            health = pal.red("DOWN".ljust(8))
        elif st["loss"] > 0:
            health = pal.yellow("FLAKY".ljust(8))
        else:
            health = pal.green("OK".ljust(8))
        loss_s = ("%.0f%%" % st["loss"]).ljust(7)
        if st["loss"] > 0:
            loss_s = pal.yellow(loss_s)
        lines.append(row % (
            name, st["sent"], loss_s, fmt_ms(st["min"]), fmt_ms(st["avg"]),
            fmt_ms(st["p95"]), fmt_ms(st["jitter"]), health, pal.accent(sparkline(results))))
    return "\n".join(lines)


# ------------------------------------------------------------------ cli

def run_round(targets, timeout):
    return [(t.name, probe(t, timeout)[:2]) for t in targets]


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="lagspike",
        description="Multi-host latency and loss monitoring without root: "
                    "TCP and HTTP probes, sparklines, JSON, CI gates.")
    p.add_argument("--version", action="version", version="lagspike " + VERSION)
    p.add_argument("targets", nargs="+",
                   help="host:443, https://url, or bare host (probes 443)")
    p.add_argument("-c", "--count", type=int, default=10,
                   help="probes per target (default: 10)")
    p.add_argument("-i", "--interval", type=float, default=0.5,
                   help="seconds between rounds (default: 0.5)")
    p.add_argument("--timeout", type=float, default=3.0)
    p.add_argument("--json", action="store_true")
    p.add_argument("--fail-if-loss", type=float, default=None, metavar="PCT",
                   help="exit 1 if any target loses more than PCT percent")
    p.add_argument("--fail-if-slow", type=float, default=None, metavar="MS",
                   help="exit 1 if any target's p95 exceeds MS")
    p.add_argument("--no-color", dest="color", action="store_false")
    args = p.parse_args(argv)

    if args.count < 1:
        print("lagspike: --count must be at least 1", file=sys.stderr)
        return 2
    if not math.isfinite(args.interval) or args.interval < 0:
        print("lagspike: --interval must be a finite number >= 0", file=sys.stderr)
        return 2
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        print("lagspike: --timeout must be a finite number greater than 0",
              file=sys.stderr)
        return 2

    try:
        targets = [Target(t) for t in args.targets]
    except ValueError as exc:
        print("lagspike: %s" % exc, file=sys.stderr)
        return 2

    errors = {}
    for t in targets:
        why = resolve_error(t)
        if why:
            errors[t.name] = why
    active = [t for t in targets if t.name not in errors]

    history = {t.name: [] for t in targets}
    for rnd in range(args.count):
        for name, (ok, ms) in run_round(active, args.timeout):
            history[name].append((ok, ms))
        if rnd < args.count - 1:
            time.sleep(args.interval)

    all_results = [(t.name, history[t.name]) for t in targets]

    if args.json:
        out = {}
        for name, res in all_results:
            out[name] = {"error": errors[name]} if name in errors else {k: (round(v, 3) if isinstance(v, float) else v) for k, v in summarize(res).items()}
        print(json.dumps({
            "version": VERSION,
            "targets": out,
        }, indent=2))
    else:
        tty = sys.stdout.isatty() if hasattr(sys.stdout, "isatty") else False
        pal = Palette(args.color and (tty or os.environ.get("LAGSPIKE_FORCE_COLOR") == "1"))
        print(render(all_results, pal, errors))

    if errors:
        return 2  # some targets were never measured; the run did not complete
    for name, res in all_results:
        st = summarize(res)
        if args.fail_if_loss is not None and st["loss"] > args.fail_if_loss:
            return 1
        if args.fail_if_slow is not None and st["p95"] is not None \
                and st["p95"] > args.fail_if_slow:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
