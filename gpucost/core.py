"""Pure functions behind the gpucost CLI. No I/O here, so they are easy to test."""

from __future__ import annotations

from dataclasses import dataclass

SECONDS_PER_HOUR = 3600
MILLION = 1_000_000

# Default USD per GPU-hour: listed on-demand rates read in December 2026, set near the middle of the
# cheaper clouds (the same defaults as the LavaMoon calculators). The big clouds charge far more for the
# same GPU, so pass --price with your own rate whenever you have one.
GPU_PRICES = {
    "H100": 4.50,
    "H200": 4.65,
    "B200": 8.35,
    "A100": 2.70,
    "L40S": 1.09,
}


@dataclass(frozen=True)
class Replica:
    """One copy of a model that can serve requests on its own."""

    price_per_gpu_hour: float  # USD per GPU-hour
    gpus: int  # GPUs per replica
    tokens_per_sec: float  # output tokens/sec the replica sustains at your latency target
    utilization: float = 1.0  # share of paid hours spent doing useful work, 0-1

    def __post_init__(self) -> None:
        if self.price_per_gpu_hour < 0:
            raise ValueError("price per GPU-hour can't be negative")
        if self.gpus < 1:
            raise ValueError("a replica needs at least one GPU")
        if self.tokens_per_sec <= 0:
            raise ValueError("tokens/sec must be greater than zero")
        if not 0 < self.utilization <= 1:
            raise ValueError("utilization must be between 0 and 1 (e.g. 0.6 for 60%)")

    @property
    def cost_per_hour(self) -> float:
        return self.price_per_gpu_hour * self.gpus

    @property
    def useful_tokens_per_hour(self) -> float:
        return self.tokens_per_sec * SECONDS_PER_HOUR * self.utilization

    def cost_per_million(self) -> float:
        """USD per 1M output tokens."""
        return self.cost_per_hour / self.useful_tokens_per_hour * MILLION


def parse_utilization(text: str) -> float:
    """Accept '0.6', '60', or '60%' and return 0.6."""
    raw = text.strip().rstrip("%")
    value = float(raw)
    if text.strip().endswith("%") or value > 1:
        value /= 100
    return value


def what_if(replica: Replica, price: float | None = None, tps: float | None = None,
            utilization: float | None = None) -> list[tuple[str, float, float]]:
    """Move each lever to a target you name and return (lever, new cost, saving %).

    Only levers with a target are included. Sorted from the biggest saving to the smallest,
    so the first row is the lever worth pulling first.
    """
    base = replica.cost_per_million()
    options = {}
    if price is not None:
        options["price"] = Replica(price, replica.gpus, replica.tokens_per_sec, replica.utilization)
    if tps is not None:
        options["throughput"] = Replica(replica.price_per_gpu_hour, replica.gpus, tps, replica.utilization)
    if utilization is not None:
        options["utilization"] = Replica(replica.price_per_gpu_hour, replica.gpus,
                                         replica.tokens_per_sec, utilization)
    rows = []
    for name, r in options.items():
        new = r.cost_per_million()
        rows.append((name, new, (base - new) / base * 100))
    rows.sort(key=lambda row: row[2], reverse=True)
    return rows


def monthly_bill(replica: Replica, tokens_per_month: float) -> float:
    """USD per month to serve `tokens_per_month` output tokens at this replica's cost per token."""
    return replica.cost_per_million() * tokens_per_month / MILLION


def breakeven_api_price(replica: Replica) -> float:
    """An API priced above this per 1M output tokens costs more than self-hosting."""
    return replica.cost_per_million()


@dataclass(frozen=True)
class FleetUtilization:
    """The three utilization numbers for a period of hourly data."""

    hours: int
    allocation: float  # replica-hours serving traffic / replica-hours paid for
    serving: float  # tokens / (serving replica-hours x capacity)
    fleet: float  # tokens / (paid replica-hours x capacity): the number for the cost formula
    gpu_cost: float  # USD for the period
    cost_per_million: float  # USD per 1M output tokens actually served


def fleet_utilization(rows: list[tuple[float, float, float]], tokens_per_sec: float,
                      price_per_gpu_hour: float, gpus: int) -> FleetUtilization:
    """rows are (average output tokens/s in the hour, replicas paid for, replicas serving traffic).

    Same math as the Weekly Utilization sheet in the LavaMoon calculators.
    """
    if not rows:
        raise ValueError("need at least one hour of data")
    if tokens_per_sec <= 0:
        raise ValueError("tokens/sec must be greater than zero")
    tokens = sum(r[0] for r in rows) * SECONDS_PER_HOUR
    paid = sum(r[1] for r in rows)
    serving = sum(r[2] for r in rows)
    if paid <= 0:
        raise ValueError("replicas paid for must add up to more than zero")
    cost = paid * gpus * price_per_gpu_hour
    return FleetUtilization(
        hours=len(rows),
        allocation=serving / paid,
        serving=tokens / (serving * tokens_per_sec * SECONDS_PER_HOUR) if serving else 0.0,
        fleet=tokens / (paid * tokens_per_sec * SECONDS_PER_HOUR),
        gpu_cost=cost,
        cost_per_million=cost / tokens * MILLION if tokens else float("inf"),
    )


def parse_hourly(text: str, paid: float | None, serving: float | None) -> list[tuple[float, float, float]]:
    """One line per hour: 'tokens_per_sec' or 'tokens_per_sec,paid,serving'. Blank lines and # comments skipped.

    A header line that is not numbers is skipped too, so a CSV export works as is.
    """
    rows = []
    for n, line in enumerate(text.splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = [x for x in line.replace(",", " ").replace(";", " ").split() if x]
        try:
            nums = [float(x) for x in parts]
        except ValueError:
            if not rows:
                continue  # header
            raise ValueError(f"line {n} is not numbers: {line!r}")
        if len(nums) >= 3:
            rows.append((nums[0], nums[1], nums[2]))
        elif paid is None or serving is None:
            raise ValueError(f"line {n} has no replica counts: pass --paid and --serving, "
                             "or write 'tokens_per_sec,paid,serving'")
        else:
            rows.append((nums[0], paid, serving))
    return rows
