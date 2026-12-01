# lumio-pingwatch

**Multi-host latency and loss monitoring without root.**

One Python file, standard library only. Probe TCP ports and HTTP(S) endpoints, watch loss %,
jitter, percentiles and sparklines build up in your terminal, or wire it into CI with
exit-code gates. No raw sockets, no privileges, nothing to install.

```sh
curl -LO https://github.com/lumiocraft/lumio-pingwatch/releases/latest/download/lumio-pingwatch.pyz && chmod +x lumio-pingwatch.pyz
./lumio-pingwatch.pyz example.com:443 -c 10   # needs only Python 3.9+
```

![pingwatch monitoring four targets](docs/watch.png)

[![CI](https://github.com/lumiocraft/lumio-pingwatch/actions/workflows/ci.yml/badge.svg)](https://github.com/lumiocraft/lumio-pingwatch/actions/workflows/ci.yml)
[![release](https://img.shields.io/github/v/release/lumiocraft/lumio-pingwatch?color=d97706)](https://github.com/lumiocraft/lumio-pingwatch/releases)
[![license: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![python: 3.9+](https://img.shields.io/badge/python-3.9%2B-d97706.svg)](https://www.python.org)

## Why pingwatch

Inspired by [gping](https://github.com/orf/gping) (11k+ stars), which made ping beautiful.
pingwatch takes the same idea to places ICMP ping can't go: hosts behind firewalls that drop
ICMP, exact application ports, and HTTP health endpoints - and it never needs root or
setuid, so it runs in any container or CI runner.

| | gping | lumio-pingwatch |
|---|---|---|
| Probe type | ICMP echo | TCP connect and HTTP HEAD |
| Needs root/setuid | often | never |
| Per-port checks (db:5432) | no | yes |
| HTTP health endpoints | no | yes |
| Jitter + p95 | no | yes |
| CI gates (loss/latency) | no | `--fail-if-loss`, `--fail-if-slow` |
| JSON output | no | yes |
| Runtime | Rust binary | one Python file |

## Install

```sh
curl -LO https://github.com/lumiocraft/lumio-pingwatch/releases/latest/download/lumio-pingwatch.pyz
chmod +x lumio-pingwatch.pyz
```

Verify the download against the checksums published with the release:

```sh
curl -LO https://github.com/lumiocraft/lumio-pingwatch/releases/latest/download/SHA256SUMS.txt
sha256sum -c SHA256SUMS.txt --ignore-missing
```

Or copy `pingwatch.py`. It is the whole program.

## Usage

```sh
pingwatch edge-fra:443 10.0.0.8:5432 https://shop.example.com/health
pingwatch example.com -c 30 -i 0.2        # bare host probes 443
pingwatch db:5432 --json | jq .targets
pingwatch api:8080 --fail-if-loss 5 --fail-if-slow 250   # CI gate
```

Each probe round measures every target; the table shows sent count, loss %, min/avg/p95,
jitter (stdev), current health (OK / FLAKY / DOWN) and a latency sparkline per target.

Exit codes: `0` healthy, `1` a gate tripped, `2` bad usage or a target that could not be
measured at all. Errors outrank gates: a run with any `ERROR` target exits 2 even when a
gate also tripped. A target whose host does not resolve is reported as `ERROR` (with the
reason, and an `error` field in JSON), never as 100% loss: unchecked is not the same as
down, and `--fail-if-loss` does not trip on a target that was never probed. Cron-friendly
one-shot checks:

```cron
*/5 * * * * pingwatch db:5432 -c 4 --fail-if-loss 25 || ./alert.sh database
```

## Limits

- HTTP probes count any response below 500 as up: a 404 means the server answered.
- `--fail-if-slow` alone never fires for a fully down target (there is no latency to
  measure, so p95 is null). Pair it with `--fail-if-loss` to catch down targets.
- IPv6 literals are not supported; target parsing splits host and port at the last colon.
- Probes run sequentially, one round at a time: wall-clock is roughly
  count x (sum of every target's probe time + interval). DNS resolution uses the OS
  resolver and its own timeouts, not `--timeout`.

## Development

```sh
python3 -m unittest discover -s tests   # 30 tests, local servers only
python3 scripts/make_demo.py            # regenerate docs/ captures
```

The screenshot and GIF in `docs/` are renders of a real `pingwatch` run against local demo
services (including a deliberately flaky one) built by `scripts/make_demo.py`.

Contributions are welcome: open an issue first for anything bigger than a bug fix, keep the
tool dependency-free, and add a test with each change.

## License

MIT - see [LICENSE](LICENSE).
