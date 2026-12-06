# yubi-challenge-bond-pricing

**Yubi Engineering Campus Challenge — Problem 1: High-Precision Bond Pricing Engine**

A deterministic, high-throughput fixed-income pricing engine written in pure Python with
**zero third-party runtime dependencies**. Every monetary value is an integer number of
paise, every price is computed in `decimal128`, and the whole result set carries a SHA-256
digest that is reproducible across processes, hosts and thread counts.

**Live report:** <https://ayushi-2564.github.io/yubi-challenge-bond-pricing/> - a static
snapshot of a complete `python run.py` run (KPIs, invariant table, benchmarks, positions),
served by GitHub Pages from `docs/`. It is plain HTML with no external requests, no server
and no database, so it loads unchanged on any host, at any date.

---

## One-command execution

```bash
python run.py
```

That is the entire setup: no virtualenv, no `pip install`, no network access, no build step.
It generates a deterministic sample market, prices 1,000 instruments, runs the invariant
suite, benchmarks the engine and writes an HTML report — in well under three minutes on a
laptop CPU.

Equivalent entry points:

```bash
make run                                  # same thing via make
docker build -t yubi-bond . && docker run --rm yubi-bond   # pinned container
python -m yubi_bond run                   # after `pip install -e .`
```

Artefacts land in `out/`:

| File | Contents |
| --- | --- |
| `out/report.html` | self-contained operator report: KPIs, invariant table, benchmarks, largest positions, duration profile |
| `out/results.json` | full per-instrument analytics plus the batch digest |
| `out/benchmark.json` | throughput, latency percentiles, backend comparison, scenario P&L |

Other commands:

```bash
python run.py verify                  # invariants only; non-zero exit on violation
python run.py price --input data/sample_market.json --out out/prices.json
python run.py bench --bonds 5000      # benchmark suite
python run.py curve --bonds 1         # zero curve + implied forwards
python run.py demand --elasticity 2.5 --offered 4000000
python run.py synth --bonds 500 --seed 99 --out data/stress.json
python -m unittest discover -s tests -t .    # 144 tests
```

---

## What the engine does

| Capability | Implementation |
| --- | --- |
| Term sheets | fixed-coupon bullets, zero-coupon, amortising (percentage schedule), step dates, first stubs, EOM rule |
| Coupon frequencies | annual, semi-annual, quarterly, monthly (and 3/6-month) |
| Day counts | `ACT/ACT` (ISDA), `ACT/365F`, `ACT/360`, `30/360 US`, `30E/360`, `30E/360 ISDA` — all in exact `Fraction` arithmetic |
| Calendars | rule-generated US-SIFMA and IN-NSE holiday sets (no lookup tables), custom date lists |
| Roll conventions | `NONE`, `F`, `MF`, `P`, `MP` |
| Curves | continuously-compounded zero curve; log-linear discount factors (flat forwards) or linear-zero; flat-forward extrapolation; parallel shifts and per-pillar bumps |
| Pricing | clean / dirty / accrued, curve discounting with a continuous credit spread, yield-to-maturity and z-spread solves |
| Risk | analytic duration and convexity, DV01, key-rate DV01 profile, ±100bp scenario P&L |
| Demand | constant-elasticity demand curve, clearing price for a block offer, price impact in bp and the equivalent yield shift |

---

## Architectural execution flow

```
             data/*.json  ──┐
   synthetic.py (seeded) ──┤
                            ▼
                    dataset.py  ──► MarketData (curve, calendar, T+n settlement)
                            │                    │
                            ▼                    │
                    termsheet.py (validation)    │
                            │                    │
                            ▼                    │
   schedule.py ──► periods ──┤                   │
   daycount.py ──────────────┤                   │
   calendar.py ──────────────┤                   │
                            ▼                    ▼
                  pricer.InstrumentPlan.build()  (once per instrument)
                            │
        ┌───────────────────┼────────────────────┐
        ▼                   ▼                    ▼
  curve_basis()       flat_basis()        cash flows
  (z increments)      (ACT/365 times)
        │                   │
        ▼                   ▼
  pricer._walk_curve   pricer._walk_flat   ← one exp per distinct step
        │  (PV, dPV, DFs)    │
        ▼                   ▼
  z-spread solve       yield solve  (safeguarded Newton + bracket)
        └─────────┬─────────┘
                  ▼
          pricer.analyse() ──► BondAnalytics (clean, dirty, YTM, z-spread, duration, convexity, DV01)
                  ▼
          engine.price_batch() ──► BatchResult (+ SHA-256 digest, portfolio aggregation)
                  ▼
        selfcheck.run_invariants()  ──► report.render_report()
```

Three deliberate decisions drive the whole design:

1. **Project once, price many times.** Schedule generation, business-day rolls and day-count
   fractions are computed once per instrument into an `InstrumentPlan`; quoting then only
   touches discounting.
2. **Discount factors are a recurrence, not per-flow exponentials.** `DF_i = DF_{i-1} ·
   exp(-Δz_i)`, so the transcendental count depends on the number of *distinct* period
   increments, not on the instrument's tenor.
3. **One fixed arithmetic context.** `decimal128`, `ROUND_HALF_EVEN`, traps on, entered
   explicitly by every public entry point, so an ambient `getcontext()` cannot change a result.

---

## Repository layout

```
yubi-challenge-bond-pricing/
├── README.md                  # this file: execution flow and run commands
├── SUBMISSION.md              # problem definition, approach, engineering write-up
├── Dockerfile                 # pinned production container, self-testing build
├── Makefile                   # make run / test / verify / bench / docker
├── pyproject.toml             # pinned build requirement, zero runtime dependencies
├── run.py                     # zero-install entry point
├── data/sample_market.json    # 24-instrument sample dataset (input schema example)
├── src/yubi_bond/
│   ├── numeric.py             # decimal128 context, paise quantisation, exactness decorator
│   ├── errors.py              # typed error hierarchy
│   ├── daycount.py            # exact day-count conventions
│   ├── calendar.py            # rule-based holidays + roll conventions
│   ├── schedule.py            # coupon schedule construction
│   ├── termsheet.py           # term-sheet parsing + validation
│   ├── curve.py               # zero curve, flat yield curve, shifts/bumps
│   ├── pricer.py              # cash-flow projection, discounting, solvers, risk
│   ├── demand.py              # price elasticity of demand
│   ├── dataset.py             # market data + instrument file loading
│   ├── engine.py              # batch pricing, aggregation, determinism digest
│   ├── fastpath.py            # float64 screening backend + parity check
│   ├── baseline.py            # cold-path reference pricer (benchmark baseline)
│   ├── bench.py               # throughput / latency / scenario benchmarks
│   ├── synthetic.py           # deterministic sample market generator
│   ├── selfcheck.py           # invariant harness (also exposed as `verify`)
│   ├── report.py              # single-file HTML report
│   └── cli.py                 # command-line interface
└── tests/                     # 144 tests: unit, edge-case, invariant, CLI
```

---

## Data contract (for out-of-sample evaluation)

Any JSON file matching this schema can be priced with `--input`. Everything is a **decimal
string**; dates are ISO-8601.

```json
{
  "schema_version": 1,
  "market": {
    "as_of": "2026-12-06",
    "settlement_lag_days": 1,
    "currency": "INR",
    "calendar": { "name": "IN-NSE" },
    "curve": {
      "anchor": "2026-12-06",
      "interpolation": "log_linear_df",
      "pillars": [
        { "tenor_years": "0.5", "rate": "0.0650" },
        { "tenor_years": "10",  "rate": "0.0708" }
      ]
    }
  },
  "bonds": [
    {
      "instrument_id": "YUBI_FIN_01-00001",
      "issuer": "Yubi Finance Ltd",
      "coupon_rate": "0.0725",
      "frequency": 2,
      "issue_date": "2024-06-15",
      "maturity": "2034-06-15",
      "day_count": "ACT/ACT",
      "business_day_convention": "MF",
      "credit_spread_bp": "85",
      "face_paise": 10000,
      "units": 25,
      "eom": false,
      "amortization": [{ "after_coupon": 8, "percent": "20" }]
    }
  ]
}
```

Invalid inputs are rejected with a `ValidationError` that lists every problem found, rather
than an exception from deep inside the pricer. Curves are interpolated in `z = r·t`
(piecewise-flat forwards) by default; `linear_zero` is available for legacy parity.

---

## Invariants

`python run.py verify` (and `tests/`) prove the following on the dataset you supply:

| Invariant | Statement |
| --- | --- |
| Determinism | two runs produce the same SHA-256 digest |
| Context independence | a 9-digit ambient decimal context cannot change results |
| Order independence | the digest does not depend on submission order |
| Thread parity | 4-thread results hash-identical to serial |
| Yield round-trip | repricing at the solved yield reproduces the clean price to < 1e-7 per 100 |
| z-spread consistency | re-applying the solved spread reproduces the dirty value to < 1e-12 relative |
| Monotone price/yield | price strictly decreases with yield at ±100bp for every sampled bond |
| Positive convexity | `d²P/dy² > 0` for every instrument |
| Accrual bounds | `0 ≤ accrued ≤ coupon`; exactly zero on a coupon date |
| Schedule integrity | payment dates strictly increase, fall on business days, sit within 7 days of accrual end |
| Principal conservation | amortisation repays the face value exactly in integer paise |
| Backend parity | decimal128 and float64 prices agree to < 1e-6 per 100 (yields < 1e-9) |

---

## Performance

Measured with `python run.py` on 1,000 instruments (see `out/benchmark.json` for the run you
reproduce; numbers vary by host):

| Workload | Throughput | Latency | Note |
| --- | --- | --- | --- |
| Exact `decimal128` path (authoritative) | ~220 bonds/s | p50 ≈ 3.7 ms, p99 ≈ 14.3 ms | clean, YTM, z-spread, duration, convexity, DV01 |
| float64 screening path | ~6,100 bonds/s | — | ~27× faster, max price deviation ≈ 6e-14 |
| Cold-path baseline (no plan cache, 64-step bisection) | ~40 bonds/s | — | the engine is ~5.6× faster |

The host that produced these numbers runs a CPython 3.12 build **without the libmpdec C
accelerator** (`import _decimal` fails), where `Decimal.exp` costs ~25 µs instead of ~1.5 µs.
That constant factor dominates the exact path; the recurrence-based discounting above exists
precisely so the engine performs one transcendental per distinct period step rather than one
per cash flow. Standard `python:*` Docker images ship the C accelerator.

---

## Tests

```bash
python -m unittest discover -s tests -t .     # 144 tests, ~6 s
```

* `test_daycount` / `test_calendar` / `test_schedule` — convention maths, holiday rules, rolls, stubs, EOM
* `test_pricing` — par identity, zero-coupon discounting, solver round-trips, DV01 vs finite differences, z-spread recovery, flat-curve equivalence
* `test_invariants` — determinism, thread parity, repricing, convexity, principal conservation
* `test_edge_cases` — leap days, month ends, stubs, single-period bonds, matured instruments, malformed term sheets
* `test_engine` / `test_cli` — aggregation, JSON contract, and the documented CLI paths end to end

---

## Known limits and trade-offs

* **One curve at a time.** Cross-currency and OIS-discounting with a separate forecast curve
  are not modelled; the discounting abstraction is a single `DF(t)` provider.
* **Accrual on unadjusted dates, payment on adjusted dates** (ISDA style). This is a stated
  convention, not an accident: it keeps accrual continuous across holiday rolls, at the cost
  of a small difference from "street convention" bonds that accrue on adjusted dates.
* **Yield is continuously compounded on ACT/365.** A single, documented definition keeps the
  solver smooth and the round-trip invariant exact; semi-annual street quotes would need a
  second quoting convention.
* **Key-rate buckets are diagnostic.** Under piecewise-flat forwards, local pillar bumps do
  not sum exactly to a parallel shift, so parallel DV01 is taken from the analytic duration.
* **Threads prove determinism, not speed.** CPython's GIL means `--workers` does not increase
  throughput; the scaling path is a process pool or a native kernel (see SUBMISSION.md §7).
* **No callable/puttable bonds, no credit-default modelling, no OAS calibration.** Those need
  an option model and a calibration dataset that the brief does not supply.
