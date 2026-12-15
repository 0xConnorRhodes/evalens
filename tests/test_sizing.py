"""Command Connector sizing: stream units and the cheapest unit combination."""

import itertools

import pytest

from evalens.services import sizing


@pytest.mark.parametrize(
    ("mp", "units"), [(None, 1), (2.0, 1), (5.0, 1), (5.1, 2), (8.0, 2), (12.5, 2)]
)
def test_stream_units(mp: float | None, units: int) -> None:
    assert sizing.stream_units(mp) == units


def test_units_and_prices() -> None:
    assert [(u.sku, u.capacity, u.price_usd) for u in sizing.UNITS] == [
        ("CC700-16TB", 50, 8499),
        ("CC500-8TB", 25, 5499),
        ("CC300-4TB", 10, 2999),
    ]


def _brute(needed: int) -> int:
    best = None
    for a, b, c in itertools.product(range(5), range(6), range(12)):
        if a * 50 + b * 25 + c * 10 >= needed:
            cost = a * 8499 + b * 5499 + c * 2999
            best = cost if best is None else min(best, cost)
    assert best is not None
    return best


@pytest.mark.parametrize("needed", [0, 1, 10, 11, 20, 21, 25, 26, 30, 31, 45, 50, 51, 75, 99, 140])
def test_cheapest_matches_exhaustive_search(needed: int) -> None:
    counts, cost = sizing.cheapest(needed)
    assert cost == _brute(needed)
    assert sum(counts[u.sku] * u.capacity for u in sizing.UNITS) >= needed
    assert cost == sum(counts[u.sku] * u.price_usd for u in sizing.UNITS)


@pytest.mark.parametrize(
    ("needed", "counts"),
    [
        (0, (0, 0, 0)),
        (10, (0, 0, 1)),
        (20, (0, 1, 0)),
        (21, (0, 1, 0)),
        (30, (0, 1, 1)),
        (35, (0, 1, 1)),
        (50, (1, 0, 0)),
        (60, (1, 0, 1)),
    ],
)
def test_known_combinations(needed: int, counts: tuple[int, int, int]) -> None:
    got, _ = sizing.cheapest(needed)
    assert tuple(got[u.sku] for u in sizing.UNITS) == counts


def test_size_summary() -> None:
    s = sizing.size([(4, 1), (3, 2)])  # 4 low-res streams, 3 high-res streams
    assert s.camera_licenses == 7
    assert s.stream_units == 10
    assert s.counts == {"CC700-16TB": 0, "CC500-8TB": 0, "CC300-4TB": 1}
    assert s.leftover_stream_units == 0
    assert s.cost_usd == 2999


def test_negative_is_rejected() -> None:
    with pytest.raises(ValueError):
        sizing.cheapest(-1)
