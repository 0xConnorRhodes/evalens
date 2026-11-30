"""Command Connector sizing: how many connectors a set of cameras needs.

Each camera stream costs stream units (one, or two above 5 MP); each
Command Connector unit carries a fixed number of stream units at a list
price. The sizing is the cheapest combination of units whose capacity
covers the total, searched exhaustively: larger units first, then medium,
then the small unit fills the remainder. On a price tie the combination
found first (fewest large units) wins.
"""

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ConnectorUnit:
    sku: str
    capacity: int  # stream units
    price_usd: int


LARGE = ConnectorUnit("CC700-16TB", 50, 8499)
MEDIUM = ConnectorUnit("CC500-8TB", 25, 5499)
SMALL = ConnectorUnit("CC300-4TB", 10, 2999)
UNITS: tuple[ConnectorUnit, ...] = (LARGE, MEDIUM, SMALL)

HIGH_RES_MP = 5.0  # above this a stream costs two units


def stream_units(resolution_mp: float | None) -> int:
    """Stream units per stream: 2 above 5 MP, else 1 (unknown resolution counts as 1)."""
    return 2 if resolution_mp is not None and resolution_mp > HIGH_RES_MP else 1


@dataclass(frozen=True, slots=True)
class Sizing:
    camera_licenses: int
    stream_units: int
    counts: dict[str, int]  # sku -> units, every sku present, in UNITS order
    cost_usd: int
    leftover_stream_units: int


def cheapest(needed: int) -> tuple[dict[str, int], int]:
    """The cheapest unit counts covering ``needed`` stream units, and their cost."""
    if needed < 0:
        raise ValueError("needed stream units must be >= 0")
    best_cost = math.inf
    best = (0, 0, 0)
    for n_large in range(math.ceil(needed / LARGE.capacity) + 1):
        cap = n_large * LARGE.capacity
        if cap >= needed:
            cost = n_large * LARGE.price_usd
            if cost < best_cost:
                best_cost, best = cost, (n_large, 0, 0)
            continue
        left = needed - cap
        for n_medium in range(math.ceil(left / MEDIUM.capacity) + 1):
            cap2 = cap + n_medium * MEDIUM.capacity
            base = n_large * LARGE.price_usd + n_medium * MEDIUM.price_usd
            if cap2 >= needed:
                if base < best_cost:
                    best_cost, best = base, (n_large, n_medium, 0)
                continue
            n_small = math.ceil((needed - cap2) / SMALL.capacity)
            cost = base + n_small * SMALL.price_usd
            if cost < best_cost:
                best_cost, best = cost, (n_large, n_medium, n_small)
    counts = {u.sku: n for u, n in zip(UNITS, best, strict=True)}
    return counts, int(best_cost)


def size(streams: list[tuple[int, int]]) -> Sizing:
    """Size connectors for ``(total_streams, stream_units_per_stream)`` rows."""
    licenses = sum(n for n, _ in streams)
    needed = sum(n * u for n, u in streams)
    counts, cost = cheapest(needed)
    provisioned = sum(counts[u.sku] * u.capacity for u in UNITS)
    return Sizing(licenses, needed, counts, cost, provisioned - needed)
