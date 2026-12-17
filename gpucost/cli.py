"""Command-line entry point: `gpucost --price 4.5 --gpus 2 --tps 1800 --util 80%`."""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__
from .core import (GPU_PRICES, Replica, breakeven_api_price, fleet_utilization, monthly_bill, parse_hourly,
                   parse_utilization, what_if)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gpucost",
        description="Cost per 1M output tokens for a model you serve on your own GPUs.",
        epilog="Examples:\n  gpucost --price 4.50 --gpus 2 --tps 1800 --util 80%%\n"
               "  gpucost --gpu H100 --gpus 2 --tps 1800 --hourly traffic.csv --paid 9 --serving 8",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--price", type=float, default=None, help="USD per GPU-hour (or use --gpu for a default)")
    p.add_argument("--gpu", type=str.upper, choices=sorted(GPU_PRICES), default=None,
                   help="fill in a default December 2026 on-demand price for this GPU; --price overrides it")
    p.add_argument("--gpus", type=int, default=1, help="GPUs per replica (default 1)")
    p.add_argument("--tps", type=float, required=True,
                   help="output tokens/sec per replica at your latency target (not the peak benchmark)")
    p.add_argument("--util", type=str, default="100%",
                   help="average utilization, e.g. 60%% or 0.6 (default 100%%)")
    p.add_argument("--monthly-tokens", type=float, default=None,
                   help="output tokens per month, to estimate the monthly bill")
    p.add_argument("--target-util", type=str, default="80%",
                   help="utilization you think you can reach (default 80%%)")
    p.add_argument("--target-price", type=float, default=None,
                   help="USD per GPU-hour you could get, e.g. a committed or spot rate")
    p.add_argument("--target-tps", type=float, default=None,
                   help="tokens/sec you could reach, e.g. after FP8 or a faster serving stack")
    p.add_argument("--hourly", type=str, default=None, metavar="FILE",
                   help="hourly traffic, one line per hour ('-' reads stdin): average output tokens/s, "
                        "or 'tokens_per_sec,paid,serving'. Prints allocation, serving and fleet utilization")
    p.add_argument("--paid", type=float, default=None, help="replicas paid for, when --hourly lines hold only tokens/s")
    p.add_argument("--serving", type=float, default=None,
                   help="replicas serving traffic, when --hourly lines hold only tokens/s")
    p.add_argument("--json", action="store_true", help="print machine-readable JSON")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.price is None:
        if args.gpu is None:
            parser.error("give --price, or --gpu for a default price")
        args.price = GPU_PRICES[args.gpu]
    if args.hourly is not None:
        return _utilization(args)
    try:
        replica = Replica(args.price, args.gpus, args.tps, parse_utilization(args.util))
    except ValueError as err:
        print(f"gpucost: {err}", file=sys.stderr)
        return 2

    cost = replica.cost_per_million()
    try:
        target_util = parse_utilization(args.target_util)
        if not 0 < target_util <= 1:
            raise ValueError("target utilization must be between 0 and 1")
    except ValueError as err:
        print(f"gpucost: {err}", file=sys.stderr)
        return 2
    levers = what_if(replica, price=args.target_price, tps=args.target_tps,
                     utilization=target_util if target_util > replica.utilization else None)
    bill = monthly_bill(replica, args.monthly_tokens) if args.monthly_tokens else None

    if args.json:
        out = {
            "cost_per_1m_output_tokens": round(cost, 4),
            "replica_cost_per_hour": round(replica.cost_per_hour, 4),
            "useful_tokens_per_hour": round(replica.useful_tokens_per_hour),
            "what_if": [{"lever": n, "new_cost": round(c, 4), "saving_pct": round(s, 2)}
                             for n, c, s in levers],
            "breakeven_api_price_per_1m": round(breakeven_api_price(replica), 4),
        }
        if bill is not None:
            out["monthly_bill"] = round(bill, 2)
        print(json.dumps(out, indent=2))
        return 0

    print(f"Cost per 1M output tokens: ${cost:,.2f}")
    print(f"  replica: {replica.gpus} GPU x ${replica.price_per_gpu_hour:,.2f}/hr = ${replica.cost_per_hour:,.2f}/hr")
    print(f"  useful output: {replica.useful_tokens_per_hour:,.0f} tokens/hr "
          f"({replica.tokens_per_sec:,.0f} tok/s at {replica.utilization:.0%} utilization)")
    if bill is not None:
        print(f"Monthly bill for {args.monthly_tokens:,.0f} tokens: ${bill:,.0f}")
    if levers:
        print("\nWhat if you pull one lever (biggest saving first):")
        labels = {"price": f"price -> ${args.target_price:,.2f}/hr" if args.target_price else "",
                  "throughput": f"throughput -> {args.target_tps:,.0f} tok/s" if args.target_tps else "",
                  "utilization": f"utilization -> {target_util:.0%}"}
        for name, new, saving in levers:
            print(f"  {labels[name]:<28} ${new:,.2f}  saves {saving:4.1f}%")
    print(f"\nAny API priced above ${breakeven_api_price(replica):,.2f} per 1M output tokens costs more than this setup.")
    return 0


def _utilization(args: argparse.Namespace) -> int:
    try:
        if args.hourly == "-":
            text = sys.stdin.read()
        else:
            with open(args.hourly, encoding="utf-8") as fh:
                text = fh.read()
        rows = parse_hourly(text, args.paid, args.serving)
        u = fleet_utilization(rows, args.tps, args.price, args.gpus)
    except (OSError, ValueError) as err:
        print(f"gpucost: {err}", file=sys.stderr)
        return 2
    at80 = Replica(args.price, args.gpus, args.tps, 0.8).cost_per_million()
    if args.json:
        print(json.dumps({
            "hours": u.hours,
            "allocation_utilization": round(u.allocation, 4),
            "serving_utilization": round(u.serving, 4),
            "fleet_utilization": round(u.fleet, 4),
            "gpu_cost": round(u.gpu_cost, 2),
            "cost_per_1m_output_tokens": round(u.cost_per_million, 4),
            "cost_per_1m_at_80pct_fleet_utilization": round(at80, 4),
        }, indent=2))
        return 0
    print(f"Fleet utilization: {u.fleet:.1%}  (the number to put into the cost formula)")
    print(f"  allocation: {u.allocation:.1%}  serving replica-hours / paid replica-hours")
    print(f"  serving:    {u.serving:.1%}  traffic / capacity of the serving replicas")
    print(f"GPU cost for {u.hours:,} hours: ${u.gpu_cost:,.0f}")
    print(f"Cost per 1M output tokens: ${u.cost_per_million:,.2f}  (${at80:,.2f} if the fleet ran at 80%)")
    if u.serving > 1:
        print("Warning: serving utilization is over 100%. Check --tps and the replica counts.", file=sys.stderr)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
