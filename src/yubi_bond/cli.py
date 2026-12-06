"""Command-line interface: one command runs the whole solution end to end."""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from decimal import Decimal
from pathlib import Path

from . import __version__
from .bench import run_benchmarks
from .dataset import Dataset
from .demand import DemandCurve, quote_with_impact
from .engine import PricingEngine
from .errors import YubiError
from .numeric import format_price
from .report import render_report
from .selfcheck import all_passed, run_invariants
from .synthetic import generate_dataset

BANNER = (
    f"yubi-bond {__version__} | Problem 1 - High-Precision Bond Pricing Engine\n"
    "decimal128 | exact day counts | safeguarded Newton solvers | zero runtime dependencies"
)


def _write(path: Path, payload: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload, encoding="utf-8")
    return path


def _load(args) -> Dataset:
    if args.input:
        return Dataset.from_json(args.input)
    return generate_dataset(args.bonds, seed=args.seed)


def _print_summary(dataset: Dataset, engine: PricingEngine, batch, checks, elapsed: float, out_dir: Path) -> None:
    print()
    print(f"  settlement          {batch.settlement}   (T+{dataset.market.settlement_lag_days}, {dataset.market.calendar.name})")
    print(
        f"  curve               {dataset.market.curve.label} | "
        f"{len(dataset.market.curve.pillars)} pillars | {dataset.market.curve.interpolation}"
    )
    print(f"  instruments         {batch.count:,}")
    print(f"  portfolio dirty     {batch.portfolio.market_value_paise / Decimal(100):,.2f}")
    print(f"  portfolio DV01      {batch.portfolio.dv01_paise / Decimal(100):,.2f}")
    print(f"  weighted duration   {format_price(batch.portfolio.weighted_duration)} y")
    print(f"  throughput          {batch.bonds_per_second:,.0f} bonds/s")
    print(f"  digest              {batch.output_hash[:32]}...")
    print()
    print("  invariants")
    for check in checks:
        print(f"    {'PASS' if check.passed else 'FAIL'}  {check.name:<34} {check.detail}")
    print()
    print(f"  artefacts           {out_dir / 'report.html'}")
    print(f"                      {out_dir / 'results.json'}")
    if (out_dir / "benchmark.json").exists():
        print(f"                      {out_dir / 'benchmark.json'}")
    print(f"  total wall clock    {elapsed:.1f}s")
    print()


def cmd_run(args) -> int:
    started = time.perf_counter()
    print(BANNER)
    dataset = _load(args)
    print(f"\n  loading {len(dataset.bonds):,} instruments ...")
    engine = PricingEngine(dataset.market)
    engine.load(dataset)
    batch = engine.price_batch(dataset.bonds, workers=args.workers)

    print("  verifying invariants ...")
    checks = run_invariants(dataset, engine, sample=args.sample, workers=max(2, args.workers))

    benchmarks = None
    if not args.skip_bench:
        print("  benchmarking ...")
        benchmarks = run_benchmarks(
            dataset,
            engine,
            workers=args.workers,
            throughput_bonds=min(args.bench_bonds, len(dataset.bonds)),
            baseline_bonds=min(400, len(dataset.bonds)),
            latency_bonds=min(200, len(dataset.bonds)),
        )

    out_dir = Path(args.out)
    results_path = _write(
        out_dir / "results.json",
        json.dumps(
            {
                "engine": f"yubi-bond {__version__}",
                "problem": 1,
                "market": dataset.market.curve.to_mapping(),
                "batch": batch.to_mapping(),
            },
            indent=2,
        ),
    )
    if benchmarks is not None:
        _write(out_dir / "benchmark.json", json.dumps(benchmarks, indent=2))
    _write(
        out_dir / "report.html",
        render_report(dataset=dataset, batch=batch, checks=checks, benchmarks=benchmarks),
    )

    elapsed = time.perf_counter() - started
    _print_summary(dataset, engine, batch, checks, elapsed, out_dir)
    _ = results_path
    return 0 if all_passed(checks) else 1


def cmd_price(args) -> int:
    dataset = _load(args)
    engine = PricingEngine(dataset.market)
    batch = engine.price_batch(dataset.bonds, workers=args.workers)
    payload = {"batch": batch.to_mapping()}
    if args.detail:
        payload["key_rate_profile"] = {
            bond.instrument_id: [
                {"tenor_years": str(tenor), "dv01_paise": format_price(value)}
                for tenor, value in engine.key_rate_profile(bond)
            ]
            for bond in dataset.bonds[: args.detail]
        }
    out = Path(args.out)
    _write(out, json.dumps(payload, indent=2))
    print(f"{batch.count} instruments -> {out}  ({batch.bonds_per_second:,.0f} bonds/s)")
    return 0


def cmd_bench(args) -> int:
    dataset = _load(args)
    engine = PricingEngine(dataset.market)
    engine.load(dataset)
    stats = run_benchmarks(
        dataset,
        engine,
        workers=args.workers,
        throughput_bonds=min(args.bench_bonds, len(dataset.bonds)),
        baseline_bonds=min(args.baseline_bonds, len(dataset.bonds)),
    )
    text = json.dumps(stats, indent=2)
    if args.out:
        _write(Path(args.out), text)
    print(text)
    return 0


def cmd_verify(args) -> int:
    dataset = _load(args)
    engine = PricingEngine(dataset.market)
    engine.load(dataset)
    checks = run_invariants(dataset, engine, sample=args.sample)
    width = max(len(c.name) for c in checks)
    for check in checks:
        print(f"{'PASS' if check.passed else 'FAIL'}  {check.name:<{width}}  {check.detail}")
    ok = all_passed(checks)
    print("\nall invariants hold" if ok else "\nINVARIANT VIOLATION")
    return 0 if ok else 1


def cmd_synth(args) -> int:
    dataset = generate_dataset(args.bonds, seed=args.seed, as_of=date.fromisoformat(args.as_of))
    out = Path(args.out)
    dataset.write(out)
    print(f"wrote {len(dataset.bonds)} instruments -> {out}")
    return 0


def cmd_demand(args) -> int:
    demand = DemandCurve(
        reference_price=Decimal(args.price),
        reference_quantity=Decimal(args.quantity),
        elasticity=Decimal(args.elasticity),
    )
    quote = quote_with_impact(
        fair_clean=Decimal(args.price),
        fair_yield=Decimal(args.yield_rate),
        demand=demand,
        offered_quantity=Decimal(args.offered),
        yield_sensitivity=Decimal(args.sensitivity),
    )
    print(json.dumps(quote.to_mapping(), indent=2))
    return 0


def cmd_curve(args) -> int:
    dataset = _load(args)
    curve = dataset.market.curve
    print(f"{curve.label} | anchor {curve.anchor} | {curve.interpolation}")
    print(f"{'tenor':>8} {'zero %':>10} {'DF':>14} {'fwd %':>10}")
    previous = Decimal(0)
    for index, pillar in enumerate(curve.pillars):
        forward = curve.forward_rate(previous, pillar.tenor_years) if index else curve.zero_rate_at(pillar.tenor_years)
        print(
            f"{float(pillar.tenor_years):>8.2f} {float(pillar.rate) * 100:>10.4f} "
            f"{format_price(curve.df_at(pillar.tenor_years)):>14} {float(forward) * 100:>10.4f}"
        )
        previous = pillar.tenor_years
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yubi-bond",
        description="High-precision bond pricing engine (Yubi Campus Challenge, Problem 1).",
    )
    parser.add_argument("--version", action="version", version=f"yubi-bond {__version__}")
    sub = parser.add_subparsers(dest="command")

    def common(p, *, bonds: int = 1000) -> None:
        p.add_argument("--input", help="dataset JSON (overrides --bonds/--seed)")
        p.add_argument("--bonds", type=int, default=bonds, help="synthetic instrument count")
        p.add_argument("--seed", type=int, default=20261206, help="synthetic dataset seed")
        p.add_argument("--workers", type=int, default=1, help="pricing threads (results are order-stable)")

    run = sub.add_parser("run", help="build sample data, price it, verify invariants, write artefacts")
    common(run)
    run.add_argument("--out", default="out", help="output directory")
    run.add_argument("--sample", type=int, default=120, help="bonds used for per-bond invariant checks")
    run.add_argument("--bench-bonds", type=int, default=5000, help="instruments in the throughput benchmark")
    run.add_argument("--skip-bench", action="store_true", help="skip benchmarking")
    run.set_defaults(func=cmd_run)

    price = sub.add_parser("price", help="price a dataset and emit JSON")
    common(price)
    price.add_argument("--out", default="out/prices.json")
    price.add_argument("--detail", type=int, default=0, help="also emit key-rate profiles for the first N bonds")
    price.set_defaults(func=cmd_price)

    bench = sub.add_parser("bench", help="run the benchmark suite")
    common(bench)
    bench.add_argument("--out", default=None)
    bench.add_argument("--bench-bonds", type=int, default=5000)
    bench.add_argument("--baseline-bonds", type=int, default=400)
    bench.set_defaults(func=cmd_bench)

    verify = sub.add_parser("verify", help="run the invariant suite and exit non-zero on violation")
    common(verify)
    verify.add_argument("--sample", type=int, default=200)
    verify.set_defaults(func=cmd_verify)

    synth = sub.add_parser("synth", help="write a deterministic synthetic dataset")
    synth.add_argument("--bonds", type=int, default=1000)
    synth.add_argument("--seed", type=int, default=20261206)
    synth.add_argument("--as-of", default="2026-12-06")
    synth.add_argument("--out", default="data/sample_market.json")
    synth.set_defaults(func=cmd_synth)

    demand = sub.add_parser("demand", help="elasticity-adjusted quote for a block offer")
    demand.add_argument("--price", default="99.25")
    demand.add_argument("--yield-rate", default="0.0705", dest="yield_rate")
    demand.add_argument("--quantity", default="1000000", help="reference quantity at the reference price")
    demand.add_argument("--elasticity", default="2.5")
    demand.add_argument("--offered", default="4000000", help="quantity offered into the market")
    demand.add_argument("--sensitivity", default="8.4", help="-dP/dy of the issue (duration x price / 100)")
    demand.set_defaults(func=cmd_demand)

    curve = sub.add_parser("curve", help="print the zero curve and implied forwards")
    common(curve)
    curve.set_defaults(func=cmd_curve)

    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        argv = ["run"]
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 2
    try:
        return args.func(args)
    except YubiError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"error: file not found - {exc}", file=sys.stderr)
        return 2
