# Problem 1 — High-Precision Bond Pricing Engine

Candidate Name: Ayushi Chauhan
Institution Institution & Roll Identifier: [VIT Bhopal University | 23BAI10370] Roll Identifier: VIT Bhopal University | 23BAI10370
GitHub Repository Link: https://github.com/Ayushi-2564/yubi-challenge-bond-pricing
Target Commit Hash: e3a51c12321e3b55979c984e57bae724d9fe40fc

## 1. Problem Definition

A desk prices hundreds of bonds a second off a live curve and must reproduce any past number
exactly. Pricing is an auditable calculation: parse a term sheet, project cash flows under
named conventions, discount on a zero curve, solve back for yield and spread.

## 2. Solution Approach with usecase

1. `python run.py` loads or generates a market file (curve, calendar, settlement lag, term sheets).
2. Term sheets validate first, reporting every defect at once.
3. Each schedule is projected once: unadjusted accrual dates, adjusted payments, stubs, EOM, amortisation.
4. Price off the curve with a continuous credit spread: clean, dirty, accrued.
5. Solve yield and z-spread with a safeguarded Newton iteration.
6. Derive duration, convexity and DV01 analytically, plus key-rate buckets and ±100bp P&L.
7. Emit JSON, an HTML report and a SHA-256 run digest.

Trade-offs: decimal128 over floats (reproducibility over speed); unadjusted accrual with
adjusted payment (accrual continuity across rolls); one continuously-compounded yield, making
the objective smooth and exactly invertible.

## 3. User Interface Design

A CLI plus a self-contained report. `python run.py` prints settlement, curve, value, DV01,
duration, throughput, digest and the invariant table, then writes `out/report.html` and
`out/results.json`. Sub-commands: `price`, `verify`, `bench`, `curve`, `demand`, `synth`.

## 4. System Architecture & Technical Approach

Cash flow i pays C_i at t_i: P = Σ C_i·DF(t_i)·exp(-s·t_i). Accrued is the day-count fraction
from period start to settlement times the coupon. Yield solves P(y) = Σ C_i·e^(-y·t_i);
z-spread solves the same objective against the curve. Duration = Σ t_i·w_i, convexity =
Σ t_i²·w_i, DV01 = P·duration·10⁻⁴, each checked against central differences. Demand is
iso-elastic, q(p) = q0·(p/p0)^-e, giving a closed-form clearing price for a block.

An immutable `InstrumentPlan` holds periods, exact `Fraction` year fractions, integer-paise
coupons and cash flows, built once, so pricing reduces to two arrays. Discount factors are a
recurrence, DF_i = DF_(i-1)·exp(-Δz_i), so transcendentals track distinct period steps rather
than tenor. One fixed 34-digit context with traps enabled makes the digest reproducible.

## 5. Invariants, Concurrency & Edge Conditions

`verify` proves, on any dataset: identical digests across runs, caller decimal
contexts, input order and thread counts; yield repricing within 1e-7 per 100; z-spread
re-application within 1e-12 relative; price strictly decreasing in yield; positive convexity;
0 ≤ accrued ≤ coupon, exactly zero on coupon dates; payment dates increasing, on business days,
within seven days of accrual end; amortisation repaying face exactly in integer paise;
decimal128 and float64 backends agreeing to 1e-6 per 100.

Edge cases: leap-day maturities, month-end schedules with and without EOM, stubs, single-period
and 30-year zeros, negative yields, settlement after maturity, unreachable prices, percentage
coupons, unsupported frequencies, duplicate identifiers.

## 6. Empirical Benchmarks & Performance Metrics

1,000 instruments, single process, Windows 11, CPython 3.12.4:

| Workload | Throughput | Latency |
| --- | --- | --- |
| Exact decimal128 | 253 bonds/s | p50 3.25 ms, p99 12.4 ms |
| float64 screening | 6,814 bonds/s (26.9×) | max deviation 5.7e-14 per 100 |
| Cold-path baseline | 45 bonds/s (5.6× slower) | not applicable |

Full pipeline 40.5 s. Portfolio value 19,232,506.03, DV01 11,363.42, duration 5.91 years;
−100bp gains 1,199,203 where +100bp loses 1,072,441, so convexity is visible in the P&L.
Caveat: this interpreter lacks libmpdec, so `exp` costs ~25 µs against ~1.5 µs on standard
builds; the recurrence keeps one transcendental per distinct step.

## 7. Trade-Off Analysis & Scalability Limits

Space for speed: plan and discount-factor caches trade memory for reuse. Exactness for
throughput: float is a filter, never the authority. At 10× load the bottleneck is transcendental
evaluation in the solvers, then the GIL. Remediation: a process pool sharded by instrument range,
then a native kernel behind the same plan contract.

## 8. AI Assistance Audit Log

Utilities: a general-purpose coding assistant (LLM) for scaffolding, review and test
authoring; no AI runs in the engine. Two defects it produced:

1. **Solver oscillation.** The generated solver reset its bracket each iteration but accepted
   any Newton step inside it. On convex curves the steps straddled the root and shrank the
   interval ~10% per pass, so a spread solve burned 160 iterations at residual 0.016 paise.
   Diagnosis: alternating iterates (+0.045, −0.039, +0.043). Fix: accept a step only if
   bracketed and halving, else bisect; seed from coupon or credit spread.
2. **Compounded spread.** The recurrence applied the spread to absolute time instead of the
   time increment, compounding it once per cash flow: 0.2% price error at 17 flows, 3.4× at
   128. Caught by the decimal-vs-float parity invariant (72 per 100). Fix: carry absolute times
   for the derivative and increments for the recurrence.
