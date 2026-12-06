"""Single-file HTML report: the operator-facing view of one pricing run."""

from __future__ import annotations

import html
from datetime import datetime, timezone
from decimal import Decimal
from typing import Sequence

from .dataset import Dataset
from .engine import BatchResult
from .numeric import format_price
from .selfcheck import Check

CSS = """
:root{--ink:#101828;--muted:#5b6577;--line:#e4e7ec;--accent:#1c4ed8;--ok:#0f7b47;--bad:#b42318;--bg:#f7f8fa;--panel:#fff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
header{background:#0b1220;color:#eaeef7;padding:28px 40px 24px}
header .eyebrow{font:600 11px/1 ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.14em;text-transform:uppercase;color:#8fa3c8}
header h1{margin:8px 0 6px;font-size:26px;font-weight:650;letter-spacing:-.01em}
header p{margin:0;color:#a9b6cf;font-size:13.5px}
main{padding:26px 40px 60px;max-width:1280px;margin:0 auto}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px;margin-bottom:26px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px 18px}
.card .label{font:600 10.5px/1.3 ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.1em;text-transform:uppercase;color:var(--muted)}
.card .value{font-size:23px;font-weight:650;margin-top:7px;letter-spacing:-.02em}
.card .note{font-size:12px;color:var(--muted);margin-top:4px}
section{margin-bottom:30px}
h2{font-size:15px;font-weight:650;margin:0 0 12px;letter-spacing:.01em}
h2 span{font-weight:450;color:var(--muted);font-size:12.5px;margin-left:8px}
table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow:hidden;font-size:13px}
th{text-align:left;padding:9px 12px;background:#f1f3f7;font:600 10.5px/1.3 ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);border-bottom:1px solid var(--line)}
td{padding:8px 12px;border-bottom:1px solid #f0f2f5;font-variant-numeric:tabular-nums}
tr:last-child td{border-bottom:none}
td.num,th.num{text-align:right}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px}
.pill{display:inline-block;padding:1px 8px;border-radius:999px;font:600 10.5px/1.7 ui-monospace,monospace;letter-spacing:.06em}
.pill.ok{background:#e6f6ed;color:var(--ok)}
.pill.bad{background:#fdecea;color:var(--bad)}
.two{display:grid;grid-template-columns:1.15fr .85fr;gap:22px}
@media(max-width:900px){.two{grid-template-columns:1fr}main,header{padding-left:20px;padding-right:20px}}
footer{color:var(--muted);font-size:12px;border-top:1px solid var(--line);padding-top:14px;margin-top:8px}
.bar{height:9px;background:#dbe2ef;border-radius:4px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--accent)}
"""


def _esc(value: object) -> str:
    return html.escape(str(value))


def _money(paise: Decimal) -> str:
    with_value = paise / Decimal(100)
    return f"{with_value:,.2f}"


def _duration_histogram(batch: BatchResult) -> list[tuple[str, int]]:
    edges = [Decimal("1"), Decimal("3"), Decimal("5"), Decimal("7"), Decimal("10"), Decimal("15")]
    labels = ["<1y", "1-3y", "3-5y", "5-7y", "7-10y", "10-15y", "15y+"]
    counts = [0] * len(labels)
    for item in batch.results:
        bucket = len(labels) - 1
        for index, edge in enumerate(edges):
            if item.duration < edge:
                bucket = index
                break
        counts[bucket] += 1
    return list(zip(labels, counts))


def render_report(
    *,
    dataset: Dataset,
    batch: BatchResult,
    checks: Sequence[Check],
    benchmarks: dict | None = None,
    title: str = "Yubi Campus Challenge — Problem 1: High-Precision Bond Pricing Engine",
) -> str:
    portfolio = batch.portfolio
    total_checks = len(checks)
    passed = sum(1 for c in checks if c.passed)
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    engine_block = (benchmarks or {}).get("engine", {})
    latency = (benchmarks or {}).get("latency_microseconds", {})
    baseline = (benchmarks or {}).get("cold_path_baseline", {})
    fast = (benchmarks or {}).get("fast_path", {})
    scenario = (benchmarks or {}).get("scenario_pnl_paise", {})
    max_mv = max((item.position_value_paise for item in batch.results), default=Decimal(1))

    histogram = _duration_histogram(batch)
    hist_max = max((count for _, count in histogram), default=1)

    def hist_rows() -> str:
        rows = []
        for label, count in histogram:
            width = (count / hist_max) * 100 if hist_max else 0
            rows.append(
                f'<tr><td class="mono">{label}</td>'
                f'<td class="num">{count}</td>'
                f'<td><div class="bar"><i style="width:{width:.1f}%"></i></div></td></tr>'
            )
        return "".join(rows)

    def check_rows() -> str:
        rows = []
        for check in checks:
            pill = "ok" if check.passed else "bad"
            label = "PASS" if check.passed else "FAIL"
            rows.append(
                f'<tr><td class="mono">{_esc(check.name)}</td>'
                f'<td><span class="pill {pill}">{label}</span></td>'
                f'<td>{_esc(check.detail)}</td></tr>'
            )
        return "".join(rows)

    top = sorted(batch.results, key=lambda item: item.position_value_paise, reverse=True)[:14]

    def bond_rows() -> str:
        rows = []
        for item in top:
            rows.append(
                "<tr>"
                f'<td class="mono">{_esc(item.instrument_id)}</td>'
                f"<td>{_esc(item.issuer)}</td>"
                f'<td class="num mono">{format_price(item.clean_price)}</td>'
                f'<td class="num mono">{format_price(item.yield_to_maturity * Decimal(100))}%</td>'
                f'<td class="num mono">{format_price(item.z_spread_bp)}</td>'
                f'<td class="num mono">{format_price(item.duration)}</td>'
                f'<td class="num mono">{_money(item.position_value_paise)}</td>'
                f'<td class="num mono">{format_price(item.dv01_paise)}</td>'
                "</tr>"
            )
        return "".join(rows)

    benchmark_rows = ""
    if benchmarks:
        benchmark_rows = f"""
        <section>
          <h2>Empirical benchmarks <span>same host, same process</span></h2>
          <table>
            <thead><tr><th>Workload</th><th class="num">Instruments</th><th class="num">Throughput</th><th class="num">µs / bond</th><th>Note</th></tr></thead>
            <tbody>
              <tr><td>Exact decimal128 path (authoritative)</td><td class="num">{engine_block.get('bonds', 0):,}</td>
                  <td class="num mono">{engine_block.get('bonds_per_second', 0):,.0f} /s</td>
                  <td class="num mono">{engine_block.get('microseconds_per_bond', 0):,.0f}</td>
                  <td>full analytics: clean, YTM, z-spread, duration, convexity, DV01</td></tr>
              <tr><td>float64 screening path</td><td class="num">{fast.get('bonds', 0):,}</td>
                  <td class="num mono">{fast.get('bonds_per_second', 0):,.0f} /s</td>
                  <td class="num mono">—</td>
                  <td>{fast.get('speedup_vs_exact', 0):,.1f}× faster; max price diff {fast.get('max_price_diff', 0):.2E}</td></tr>
              <tr><td>Cold-path baseline (no plan cache, 64-step bisection)</td><td class="num">{baseline.get('bonds', 0):,}</td>
                  <td class="num mono">{baseline.get('bonds_per_second', 0):,.0f} /s</td>
                  <td class="num mono">—</td>
                  <td>{baseline.get('speedup', 0):,.1f}× slower than the engine</td></tr>
            </tbody>
          </table>
        </section>"""

    latency_block = ""
    if latency:
        latency_block = f"""
        <section>
          <h2>Latency distribution <span>{latency.get('samples', 0)} single-bond quotes, steady state</span></h2>
          <div class="grid">
            <div class="card"><div class="label">p50</div><div class="value">{latency.get('p50', 0):,.0f} µs</div><div class="note">median quote</div></div>
            <div class="card"><div class="label">p95</div><div class="value">{latency.get('p95', 0):,.0f} µs</div><div class="note">tail</div></div>
            <div class="card"><div class="label">p99</div><div class="value">{latency.get('p99', 0):,.0f} µs</div><div class="note">worst 1%</div></div>
            <div class="card"><div class="label">max</div><div class="value">{latency.get('max', 0):,.0f} µs</div><div class="note">slowest single bond</div></div>
            <div class="card"><div class="label">PV @ −100bp</div><div class="value">{_money(Decimal(str(scenario.get('down_100bp', 0))))}</div><div class="note">portfolio mark change</div></div>
            <div class="card"><div class="label">PV @ +100bp</div><div class="value">{_money(Decimal(str(scenario.get('up_100bp', 0))))}</div><div class="note">portfolio mark change</div></div>
          </div>
        </section>"""

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(title)}</title><style>{CSS}</style></head>
<body>
<header>
  <div class="eyebrow">Yubi Engineering Campus Challenge · Problem 1</div>
  <h1>High-Precision Bond Pricing Engine</h1>
  <p>Deterministic decimal128 valuation · settlement {_esc(batch.settlement)} · curve {_esc(dataset.market.curve.label)}
     · {batch.count:,} instruments · generated {_esc(generated)}</p>
</header>
<main>
  <div class="grid">
    <div class="card"><div class="label">Instruments priced</div><div class="value">{batch.count:,}</div>
      <div class="note">{batch.periods_total:,} coupon periods projected</div></div>
    <div class="card"><div class="label">Portfolio dirty value</div><div class="value">{_money(portfolio.market_value_paise)}</div>
      <div class="note">clean {_money(portfolio.clean_value_paise)}</div></div>
    <div class="card"><div class="label">Portfolio DV01</div><div class="value">{_money(portfolio.dv01_paise)}</div>
      <div class="note">per 1bp parallel shift</div></div>
    <div class="card"><div class="label">Weighted duration</div><div class="value">{format_price(portfolio.weighted_duration)}</div>
      <div class="note">years, market-value weighted</div></div>
    <div class="card"><div class="label">Weighted yield</div><div class="value">{format_price(portfolio.weighted_yield * Decimal(100))}%</div>
      <div class="note">continuous ACT/365</div></div>
    <div class="card"><div class="label">Invariants</div><div class="value">{passed}/{total_checks}</div>
      <div class="note">{'all checks green' if passed == total_checks else 'attention required'}</div></div>
  </div>

  <section>
    <h2>Invariant verification <span>run against this dataset, in this process</span></h2>
    <table><thead><tr><th>Check</th><th>Status</th><th>Evidence</th></tr></thead>
    <tbody>{check_rows()}</tbody></table>
  </section>

  {benchmark_rows}
  {latency_block}

  <section class="two">
    <div>
      <h2>Largest positions <span>by dirty market value</span></h2>
      <table>
        <thead><tr><th>Instrument</th><th>Issuer</th><th class="num">Clean</th><th class="num">YTM</th>
        <th class="num">z-spread</th><th class="num">Dur.</th><th class="num">Value</th><th class="num">DV01</th></tr></thead>
        <tbody>{bond_rows()}</tbody>
      </table>
    </div>
    <div>
      <h2>Duration profile</h2>
      <table><thead><tr><th>Bucket</th><th class="num">Bonds</th><th>Distribution</th></tr></thead>
      <tbody>{hist_rows()}</tbody></table>
      <h2 style="margin-top:22px">Determinism</h2>
      <table><tbody>
        <tr><td>Result digest (SHA-256)</td><td class="mono">{_esc(batch.output_hash)}</td></tr>
        <tr><td>Batch elapsed</td><td class="mono">{batch.elapsed_ns / 1e6:,.0f} ms</td></tr>
        <tr><td>Arithmetic context</td><td class="mono">decimal128 · ROUND_HALF_EVEN · traps on</td></tr>
      </tbody></table>
    </div>
  </section>

  <footer>
    Prices per 100 units of face value. DV01 in currency units per 1bp. Yield is continuously
    compounded, ACT/365 from settlement. Re-run with <span class="mono">python run.py</span> to
    reproduce this report and the digest above byte-for-byte.
  </footer>
</main></body></html>"""
